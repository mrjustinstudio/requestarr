"""People pages and searching for people, from TMDB.

A person page has their photo, bio, birth and death, and everything they
were in or made, in groups: Acting, Directing, Writing, then Other work
(producing, music and so on). Each group is newest first, with titles that
have no date yet (in the works) at the top. News and talk shows are left
out: those are guest spots, not work.

TMDB's part is kept for a day like a title page (titles.kept). Where each
title stands is worked out on every visit from the saved Radarr and Sonarr
libraries (discover.py), so a long list is marked without asking Radarr or
Sonarr anything: available (on the server; for shows every season),
partial (some seasons), requested (asked for, or being looked for), none
(missing), or unknown for a show whose TVDB number hasn't been looked up
yet (TVDB_LOOKUPS a visit; each is kept for good, so the next visit knows
more).
"""

from __future__ import annotations

import copy

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_MOVIE, KIND_TV, OPEN_STATUSES, MediaRequest, User
from . import config, discover, followers, photos, regional, search_cache, titles, tmdb
from .arr import ArrError
from .titles import TitleProblem
from .words import keep, tr

GROUPS = (
    ("acting", keep("Acting")),
    ("directing", keep("Directing")),
    ("writing", keep("Writing")),
    ("crew", keep("Other work")),
)
# Group titles are kept in English with the page and put in the reader's
# language as the page is sent.
GROUP_TITLES = dict(GROUPS)
SKIP_GENRES = {10763, 10767}  # TMDB's News and Talk
SKIP_JOBS = {"Thanks", "Special Thanks", "In Memory Of"}
GROUP_MAX = 500
TVDB_LOOKUPS = 100
SEARCH_MAX = 20


def _key(fp: str, person_id: int, language: str = regional.DEFAULT_LANGUAGE) -> str:
    own = "" if language == regional.DEFAULT_LANGUAGE else f":{language}"
    return f"person:{fp}:{person_id}{own}"


def _group(c: dict) -> str | None:
    job = c.get("job")
    if job in SKIP_JOBS:
        return None
    if job == "Director":
        return "directing"
    if c.get("department") in ("Writing", "Creator") or job == "Creator":
        return "writing"
    return "crew"


def _wanted(c: dict) -> bool:
    return bool(
        c.get("id")
        and c.get("media_type") in (KIND_MOVIE, KIND_TV)
        and not c.get("adult")
        and not set(c.get("genre_ids") or []) & SKIP_GENRES
    )


def _credit(c: dict) -> dict:
    movie = c.get("media_type") == KIND_MOVIE
    date = (c.get("release_date") if movie else c.get("first_air_date")) or None
    title = (c.get("title") if movie else c.get("name")) or c.get("original_title") or c.get("original_name")
    return {
        "kind": KIND_MOVIE if movie else KIND_TV,
        "tmdb_id": c["id"],
        "title": title or "",
        "year": titles._year(date),
        "date": date,
        "poster": tmdb.photo(c.get("poster_path")),
        "roles": [],
        "episodes": None,
    }


def _add(entry: dict, role: str | None, episodes: int | None) -> None:
    role = (role or "").strip()
    if role and role not in entry["roles"]:
        entry["roles"].append(role)
    if episodes:
        entry["episodes"] = max(entry["episodes"] or 0, episodes)


def _credits(raw: dict) -> list[dict]:
    """The groups, each newest first; one entry a title, with every
    character or job they had on it."""
    found: dict[str, dict[tuple, dict]] = {g: {} for g, _ in GROUPS}
    combined = raw.get("combined_credits") or {}
    for c in combined.get("cast") or []:
        if _wanted(c):
            entry = found["acting"].setdefault((c["media_type"], c["id"]), _credit(c))
            _add(entry, c.get("character"), c.get("episode_count"))
    for c in combined.get("crew") or []:
        group = _group(c) if _wanted(c) else None
        if group:
            entry = found[group].setdefault((c["media_type"], c["id"]), _credit(c))
            _add(entry, c.get("job"), c.get("episode_count"))
    out = []
    for group, label in GROUPS:
        items = list(found[group].values())
        # Newest first; no date yet (in the works) at the very top.
        items.sort(key=lambda i: i["date"] or "9999", reverse=True)
        for i in items:
            i["role"] = " / ".join(i.pop("roles"))
        if items:
            out.append({"id": group, "title": label, "count": len(items), "items": items[:GROUP_MAX]})
    return out


def _shape(raw: dict) -> dict:
    ids = raw.get("external_ids") or {}
    return {
        "id": raw.get("id"),
        "name": raw.get("name") or "",
        "photo": tmdb.profile(raw.get("profile_path")),
        "bio": (raw.get("biography") or "").strip(),
        "born": raw.get("birthday") or None,
        "died": raw.get("deathday") or None,
        "place": raw.get("place_of_birth") or None,
        "known_for": raw.get("known_for_department") or None,
        "imdb_id": raw.get("imdb_id") or ids.get("imdb_id") or None,
        "credits": _credits(raw),
    }


def _tvdb_numbers(tm: tmdb.Tmdb, tmdb_ids: list[int]) -> dict[int, int | None]:
    """TVDB numbers for these shows: every one already known, and up to
    TVDB_LOOKUPS new ones, in page order. Shows left out aren't in the
    answer."""
    discover._tvdb_ids(tm, [])  # loads the saved numbers
    with discover._lock:
        known = set(discover._tvdb)
    new = [t for t in tmdb_ids if t not in known][:TVDB_LOOKUPS]
    ask = [t for t in tmdb_ids if t in known] + new
    return discover._tvdb_ids(tm, ask) if ask else {}


def _show_state(seasons: list[dict], asked: bool) -> str:
    if seasons and all(s["complete"] for s in seasons):
        return "available"
    if any(s["complete"] for s in seasons):
        return "partial"
    if asked or any(s["monitored"] for s in seasons):
        return "requested"
    return "none"


def _mark(db: Session, tm: tmdb.Tmdb, page: dict) -> None:
    """Where each title stands, from the saved libraries and open requests."""
    items = [i for g in page["credits"] for i in g["items"]]
    notes = []

    def library(service: str, read) -> dict:
        if not config.is_ready(config.get_config(db, service)):
            notes.append(f"{service.title()} isn't connected.")
            return {}
        try:
            return read(db)
        except ArrError as e:
            notes.append(str(e))
            return {}

    movies = [i for i in items if i["kind"] == KIND_MOVIE]
    shows = [i for i in items if i["kind"] == KIND_TV]
    on_server = library("radarr", discover.movies_available) if movies else {}
    asked = set(
        db.scalars(
            select(MediaRequest.tmdb_id).where(
                MediaRequest.kind == KIND_MOVIE, MediaRequest.status.in_(OPEN_STATUSES)
            )
        )
    )
    for i in movies:
        have = on_server.get(i["tmdb_id"]) or {}
        if have.get("has_file"):
            i["state"] = "available"
        elif have.get("monitored") or i["tmdb_id"] in asked:
            i["state"] = "requested"
            i["waiting"] = have.get("waiting")
        else:
            i["state"] = "none"

    if shows:
        library_shows = library("sonarr", discover.shows_available)
        tvdb = _tvdb_numbers(tm, list(dict.fromkeys(i["tmdb_id"] for i in shows)))
        asked_tv = set(
            db.scalars(
                select(MediaRequest.tvdb_id).where(
                    MediaRequest.kind == KIND_TV, MediaRequest.status.in_(OPEN_STATUSES)
                )
            )
        )
        for i in shows:
            if i["tmdb_id"] not in tvdb:
                i["tvdb_id"], i["state"] = None, "unknown"
                continue
            i["tvdb_id"] = tvdb[i["tmdb_id"]]
            if not i["tvdb_id"]:  # Sonarr can't take it
                i["state"] = "none"
                continue
            have = library_shows.get(i["tvdb_id"]) or {}
            seasons = have.get("seasons") or []
            i["state"] = _show_state(seasons, i["tvdb_id"] in asked_tv)
            if have.get("media_only") and i["state"] == "available":
                i["state"] = "partial"  # only the seasons a library has are known
            i["waiting"] = have.get("waiting")
    page["server_note"] = " ".join(notes) or None


def _only_set_up(db: Session, page: dict) -> None:
    """Movies only when Radarr is connected, shows only with Sonarr: kinds
    nobody can ask for aren't listed."""
    ready = {KIND_MOVIE: _ready(db, "radarr"), KIND_TV: _ready(db, "sonarr")}
    groups = []
    for g in page["credits"]:
        items = [i for i in g["items"] if ready.get(i["kind"])]
        if items:
            groups.append({**g, "count": g["count"] - (len(g["items"]) - len(items)), "items": items})
    page["credits"] = groups


def _ready(db: Session, service: str) -> bool:
    return config.is_ready(config.get_config(db, service))


def person(db: Session, user: User, person_id: int) -> dict:
    """A person page by their TMDB number."""
    key = tmdb.get_key(db)
    if not key:
        raise TitleProblem(tr("People pages need a TMDB key. An admin adds it in Settings."), 409)

    place = regional.for_user(db, user)
    with tmdb.Tmdb(key, transport=config.TRANSPORT, language=place.language) as tm:

        def fetch() -> dict:
            raw = tm.person(person_id)
            if raw.get("adult"):
                raise tmdb.TmdbNotFound("TMDB doesn't know that one.")
            return _shape(raw)

        try:
            page = copy.deepcopy(
                titles.kept(_key(discover._fingerprint(key), person_id, place.language), fetch)
            )
        except tmdb.TmdbNotFound as e:
            raise TitleProblem(tr("TMDB doesn't know that person."), 404) from e
        except tmdb.TmdbError as e:
            raise TitleProblem(str(e), 502) from e
        for group in page["credits"]:
            if group["id"] in GROUP_TITLES:
                group["title"] = tr(GROUP_TITLES[group["id"]])
        _only_set_up(db, page)
        _mark(db, tm, page)
    photos.fill_person(db, page)
    # Yours or someone else's request, for movies. Shows open their title
    # page to pick seasons, which says the same per season; here they only
    # get their status badge.
    movies = [i for g in page["credits"] for i in g["items"] if i["kind"] == KIND_MOVIE]
    followers.mark(db, user, KIND_MOVIE, movies)
    shows = [i for g in page["credits"] for i in g["items"] if i["kind"] == KIND_TV]
    for show, marked in zip(shows, followers.mark(db, user, KIND_TV, [dict(s) for s in shows]), strict=True):
        show["badge"], show["request_ids"] = marked["badge"], marked["request_ids"]
        show.pop("waiting", None)
    return page


def search(db: Session, query: str, place: regional.Place | None = None) -> list[dict]:
    """People whose name matches, most known first, with what they're
    known for (named in the place's language)."""
    key = tmdb.get_key(db)
    if not key:
        raise TitleProblem(tr("Searching for people needs a TMDB key. An admin adds it in Settings."), 409)
    language = (place or regional.server_place(db)).language
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT, language=language) as tm:
            found = search_cache.fetch(
                "person", (search_cache.words(query), language), lambda: tm.search_people(query)
            )
    except tmdb.TmdbError as e:
        raise TitleProblem(str(e), 502) from e
    out = []
    for p in found:
        if p.get("adult"):
            continue
        known = [k.get("title") or k.get("name") for k in p.get("known_for") or [] if isinstance(k, dict)]
        out.append(
            {
                "kind": "person",
                "id": p["id"],
                "name": p.get("name") or "",
                "photo": tmdb.photo(p.get("profile_path")),
                "known_for": p.get("known_for_department") or None,
                "known_titles": [k for k in known if k][:3],
            }
        )
    return out[:SEARCH_MAX]
