"""Subtitles through Bazarr (Settings, Connections; services/arr.py Bazarr).

- Nothing about subtitles shows anywhere until Bazarr's address and key are
  saved: no languages on title pages, no Subtitles tick on roles, and asking
  answers like a kind that isn't set up.
- A movie's page and each episode on the server say which subtitle
  languages are there (a file, or inside the video) and which Bazarr's
  language profile says are missing. Titles are matched by their IMDb id
  (movies) and TVDB id (shows) in Bazarr's own lists, kept here a while.
- Bazarr is asked with a short wait, and the last answer is kept a minute;
  when it doesn't answer, pages show nothing about subtitles and it isn't
  asked again for a minute. It never slows a page: the website asks for
  subtitles on its own, after the page.
- A request is for one language of a movie or an episode: missing, wrong,
  or out of sync. It waits on Approvals like any other (the role's
  Subtitles tick, its limit and auto-approve). Approving queues the work
  in Bazarr: a search for a missing language; a sync for one out of sync
  (Bazarr writes the synced file over the old one only when the sync
  works); for a wrong one, the best other subtitle in that language from
  Bazarr's manual search, from another site than the wrong one came from.
  Bazarr's blacklist isn't used: it deletes the file before a new one is
  found. Nothing here deletes a subtitle.
- A wrong or out-of-sync subtitle file Bazarr didn't make (no Bazarr history
  row of its own for it: one uploaded through Bazarr is a person's) is
  changed only once an approver says so: it's never approved on its own,
  and Approvals says whose file it is. For a wrong one that's every file in
  that language, since the new one may be saved under any of their names.
- Every few minutes Bazarr's history says what came of each one: in, and
  whoever asked hears so; or nothing, once Bazarr's queue is done (or after
  NONE_FOUND_AFTER), and they hear that none was found. An approver can
  approve it again to try again.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_SUBTITLES,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_FAILED,
    MediaRequest,
    utcnow,
)
from . import config, events
from .arr import BAZARR_SUMMARY_TIMEOUT, NONE_FOUND, ArrError, ArrUnreachable
from .catalog import AlreadyAsked, CatalogProblem
from .words import english, keep, say, tr

log = logging.getLogger(__name__)

PROVIDER = "bazarr"
MEDIA = ("movie", "episode")
# What's asked: a language that's missing, or one there that's wrong or out
# of sync. The request's note says it ("French subtitles, out of sync").
NOTES = {
    "missing": keep("{language} subtitles, missing"),
    "wrong": keep("{language} subtitles, wrong"),
    "sync": keep("{language} subtitles, out of sync"),
}
PROBLEMS = tuple(NOTES)
# Bazarr's history: a row's action. Bazarr itself wrote the file with these
# (downloaded, downloaded by hand, upgraded, translated; 4, an upload, is a
# person's file); 5 is a sync. A request is in once one of FOUND comes.
MADE = {1, 2, 3, 6}
FOUND = {1, 2, 3, 4}
SYNCED = 5
# Bazarr's lists of movies and shows, for matching ids: kept this long, and
# read again in the background after INDEX_TTL.
INDEX_TTL = 15 * 60
INDEX_KEEP = 24 * 3600
# A page waits this long for the first read of those lists.
COLD_WAIT = 3.0
# One title's subtitles are kept this long.
ITEM_TTL = 60
# Not answering: Bazarr isn't asked again for this long.
QUIET = 60
# Nothing in Bazarr's history yet: once its queue is empty and the work was
# sent this long ago, or after NONE_FOUND_AFTER however busy it is, none
# was found.
SETTLE = timedelta(minutes=5)
NONE_FOUND_AFTER = timedelta(hours=6)
MOST_MOVIES = 100
MOST_SHOWS = 20


def _start(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="bazarr", daemon=True).start()


# Background reads and the manual search run on their own thread; tests run
# them at once.
LATER: Callable[[Callable[[], None]], None] = _start

_lock = threading.Lock()
_index: dict[str, tuple[float, dict]] = {}
_reading: dict[str, threading.Event] = {}
_items: dict[tuple, tuple[float, object]] = {}
_down: dict[str, float] = {}
_languages: dict[str, tuple[float, list[dict]]] = {}


def forget() -> None:
    """Forget what Bazarr said (tests, and a new connection)."""
    with _lock:
        _index.clear()
        _reading.clear()
        _items.clear()
        _down.clear()
        _languages.clear()


class Quiet(Exception):
    """Bazarr didn't answer lately: it isn't asked for a while."""


def _cfg(db: Session) -> dict | None:
    cfg = config.get_config(db, "bazarr")
    return cfg if config.is_ready(cfg) else None


def ready(db: Session) -> bool:
    return _cfg(db) is not None


def _quiet(cfg: dict) -> bool:
    with _lock:
        return time.time() < _down.get(cfg["url"], 0)


def _ask(cfg: dict, fn, *, quiet: bool = True):
    """fn(bazarr). Not answering at all keeps it quiet for a while (not
    its own error answers; nor, with ``quiet`` False, a slow big read)."""
    if _quiet(cfg):
        raise Quiet
    try:
        with config.client("bazarr", cfg["url"], cfg["api_key"]) as baz:
            return fn(baz)
    except ArrUnreachable:
        if quiet:
            with _lock:
                _down[cfg["url"]] = time.time() + QUIET
        raise


# --- matching titles --------------------------------------------------------------------------


def _read_index(cfg: dict) -> threading.Event:
    """Read Bazarr's lists in the background (one read at a time)."""
    key = cfg["url"]
    with _lock:
        running = _reading.get(key)
        if running is not None:
            return running
        done = _reading[key] = threading.Event()

    def work() -> None:
        try:
            got = _ask(cfg, lambda baz: (baz.all_movies(), baz.all_series()))
            movies = {
                str(m["imdbId"]): int(m["radarrId"])
                for m in got[0]
                if m.get("imdbId") and isinstance(m.get("radarrId"), int)
            }
            shows = {
                int(s["tvdbId"]): {"series_id": int(s["sonarrSeriesId"]), "title": s.get("title") or ""}
                for s in got[1]
                if isinstance(s.get("tvdbId"), int) and isinstance(s.get("sonarrSeriesId"), int)
            }
            with _lock:
                _index[key] = (time.time(), {"movies": movies, "shows": shows})
        except (ArrError, Quiet) as e:
            log.info("Bazarr's lists couldn't be read: %s", e)
        except Exception:
            log.exception("Reading Bazarr's lists failed")
        finally:
            with _lock:
                _reading.pop(key, None)
            done.set()

    LATER(work)
    return done


def _lists(cfg: dict, wait: float = COLD_WAIT) -> dict | None:
    """Bazarr's {"movies": {imdb id: Radarr id}, "shows": {TVDB id: {...}}}:
    the kept copy (read again in the background when old), or the first
    read waited for a short while. None when there's none yet."""
    key = cfg["url"]
    now = time.time()
    with _lock:
        hit = _index.get(key)
    if hit and now - hit[0] < INDEX_KEEP:
        if now - hit[0] >= INDEX_TTL:
            _read_index(cfg)
        return hit[1]
    if _quiet(cfg):
        return None
    _read_index(cfg).wait(wait)
    with _lock:
        hit = _index.get(key)
    return hit[1] if hit else None


def _missing_from_lists(cfg: dict) -> None:
    """A title Bazarr's kept lists don't have: read them again if they're
    more than a couple of minutes old (it may be new)."""
    with _lock:
        hit = _index.get(cfg["url"])
    if hit and time.time() - hit[0] > 120:
        _read_index(cfg)


# --- what a title has -------------------------------------------------------------------------


def code_of(value) -> str:
    """A language's code, from Bazarr's language objects or text."""
    if isinstance(value, dict):
        value = value.get("code2") or value.get("code3") or value.get("name") or ""
    return str(value or "").split(":")[0].strip().lower()


def _subtitle(s: dict) -> dict:
    inside = s.get("embedded_track_id") is not None or not s.get("path")
    return {
        "code": code_of(s),
        "name": s.get("name") or code_of(s),
        "hi": bool(s.get("hi")),
        "forced": bool(s.get("forced")),
        "inside": inside,
        "path": None if inside else s.get("path"),
    }


def _shape(row: dict) -> dict:
    have = [_subtitle(s) for s in row.get("subtitles") or [] if isinstance(s, dict) and code_of(s)]
    missing = [
        {"code": code_of(s), "name": s.get("name") or code_of(s), "hi": bool(s.get("hi")),
         "forced": bool(s.get("forced"))}
        for s in row.get("missing_subtitles") or []
        if isinstance(s, dict) and code_of(s)
    ]  # fmt: skip
    return {"have": have, "missing": missing}


def public(info: dict) -> dict:
    """What a page shows: languages there and missing (no file paths)."""
    seen: dict[str, dict] = {}
    for s in info["have"]:
        mine = seen.setdefault(
            s["code"], {"code": s["code"], "name": s["name"], "file": False, "inside": False}
        )
        mine["inside" if s["inside"] else "file"] = True
    have_codes = set(seen)
    missing = []
    for m in info["missing"]:
        if m["code"] not in have_codes and m["code"] not in {x["code"] for x in missing}:
            missing.append({"code": m["code"], "name": m["name"]})
    return {"have": sorted(seen.values(), key=lambda s: s["name"]), "missing": missing}


def _kept(key: tuple, fetch: Callable[[], object], fresh: bool = False):
    now = time.time()
    with _lock:
        hit = _items.get(key)
    if hit and not fresh and now - hit[0] < ITEM_TTL:
        return hit[1]
    got = fetch()
    with _lock:
        if len(_items) > 500:
            _items.clear()
        _items[key] = (now, got)
    return got


def _drop(key: tuple) -> None:
    with _lock:
        _items.pop(key, None)


def movie_item(db: Session, tmdb_id: int, *, fresh: bool = False) -> dict | None:
    """A movie Bazarr has: {"media", "radarr_id", "title", "year",
    "poster", "have", "missing"}; None when Bazarr isn't connected, doesn't
    have it, or doesn't answer (Quiet)."""
    from .titles import TitleProblem, tmdb_facts

    cfg = _cfg(db)
    if cfg is None:
        return None
    try:
        facts = tmdb_facts(db, "movie", tmdb_id)
    except TitleProblem:
        return None
    imdb = facts.get("imdb_id")
    lists = _lists(cfg) if imdb else None
    if not lists:
        return None
    radarr_id = lists["movies"].get(str(imdb))
    if radarr_id is None:
        if fresh:  # someone asking: it may be new
            _missing_from_lists(cfg)
        return None

    def fetch():
        rows = _ask(cfg, lambda baz: baz.movies([radarr_id]))
        row = next((r for r in rows if r.get("radarrId") == radarr_id), None)
        return _shape(row) if row else None

    try:
        info = _kept((cfg["url"], "movie", radarr_id), fetch, fresh)
    except (ArrError, Quiet):
        return None
    if info is None:
        return None
    return {
        "media": "movie",
        "radarr_id": radarr_id,
        "tmdb_id": tmdb_id,
        "title": facts.get("title") or "",
        "year": facts.get("year"),
        "poster": facts.get("poster"),
    } | info


def _show(db: Session, tvdb_id: int, *, fresh: bool = False) -> tuple[dict, dict] | None:
    """A show Bazarr has: ({"series_id", "title"}, {episode id: row}), or None."""
    cfg = _cfg(db)
    if cfg is None:
        return None
    lists = _lists(cfg)
    if not lists:
        return None
    show = lists["shows"].get(int(tvdb_id))
    if show is None:
        if fresh:  # someone asking: it may be new
            _missing_from_lists(cfg)
        return None
    sid = show["series_id"]

    def fetch():
        rows = _ask(cfg, lambda baz: baz.episodes([sid]))
        return {r["sonarrEpisodeId"]: r for r in rows if isinstance(r.get("sonarrEpisodeId"), int)}

    try:
        return show, _kept((cfg["url"], "show", sid), fetch, fresh)
    except (ArrError, Quiet):
        return None


def season(db: Session, tvdb_id: int, number: int) -> dict | None:
    """A season's episodes Bazarr has: {"episodes": {number: {"have",
    "missing"}}}, or None."""
    found = _show(db, tvdb_id)
    if found is None:
        return None
    _show_row, rows = found
    out = {}
    for row in rows.values():
        if row.get("season") == number and isinstance(row.get("episode"), int):
            out[str(row["episode"])] = public(_shape(row))
    return {"episodes": out}


def episode_item(db: Session, tvdb_id: int, number: int, episode: int, *, fresh: bool = False) -> dict | None:
    found = _show(db, tvdb_id, fresh=fresh)
    if found is None:
        return None
    show, rows = found
    row = next((r for r in rows.values() if r.get("season") == number and r.get("episode") == episode), None)
    if row is None:
        return None
    return {
        "media": "episode",
        "series_id": show["series_id"],
        "episode_id": row["sonarrEpisodeId"],
        "tvdb_id": int(tvdb_id),
        "season": number,
        "episode": episode,
        "title": show["title"],
        "episode_title": row.get("title") or "",
    } | _shape(row)


def summary(db: Session, reqs: list[MediaRequest]) -> dict[int, dict]:
    """For My requests: the subtitle languages of the movies and shows
    asked for that are on the server, by request id. Shows: how many
    episodes have each language, and how many lack each missing one."""
    cfg = _cfg(db)
    if cfg is None or not reqs:
        return {}
    lists = _lists(cfg)
    if not lists:
        return {}
    out: dict[int, dict] = {}
    movies = {r.id: lists["movies"].get(str(r.imdb_id)) for r in reqs if r.kind == "movie" and r.imdb_id}
    movies = {k: v for k, v in movies.items() if v is not None}
    shows = {r.id: lists["shows"].get(int(r.tvdb_id)) for r in reqs if r.kind == "tv" and r.tvdb_id}
    shows = {k: v for k, v in shows.items() if v is not None}
    try:
        # Many titles at once: a longer wait, and a slow answer doesn't
        # make Bazarr quiet for the pages.
        ids = sorted(set(movies.values()))[:MOST_MOVIES]
        if ids:
            rows = _ask(cfg, lambda baz: baz.movies(ids, timeout=BAZARR_SUMMARY_TIMEOUT), quiet=False)
            by_id = {r.get("radarrId"): public(_shape(r)) for r in rows}
            for req_id, radarr_id in movies.items():
                if radarr_id in by_id:
                    out[req_id] = by_id[radarr_id]
        series = sorted({s["series_id"] for s in shows.values()})[:MOST_SHOWS]
        if series:
            rows = _ask(cfg, lambda baz: baz.episodes(series, timeout=BAZARR_SUMMARY_TIMEOUT), quiet=False)
            per: dict[int, list[dict]] = {}
            for r in rows:
                per.setdefault(r.get("sonarrSeriesId"), []).append(_shape(r))
            for req_id, show in shows.items():
                eps = per.get(show["series_id"])
                if eps:
                    out[req_id] = _counted(eps)
    except (ArrError, Quiet):
        return out
    return out


def _counted(eps: list[dict]) -> dict:
    have: dict[str, dict] = {}
    missing: dict[str, dict] = {}
    for e in eps:
        codes = set()
        for s in e["have"]:
            if s["code"] in codes:
                continue
            codes.add(s["code"])
            have.setdefault(s["code"], {"code": s["code"], "name": s["name"], "episodes": 0})["episodes"] += 1
        for m in e["missing"]:
            if m["code"] not in codes:
                entry = missing.setdefault(m["code"], {"code": m["code"], "name": m["name"], "episodes": 0})
                entry["episodes"] += 1
    return {
        "episodes": len(eps),
        "have": sorted(have.values(), key=lambda s: s["name"]),
        "missing": sorted(missing.values(), key=lambda s: s["name"]),
    }


def languages(db: Session) -> list[dict]:
    """Every language Bazarr knows ({code, name, enabled}), the ones it
    uses first; [] when it doesn't answer."""
    cfg = _cfg(db)
    if cfg is None:
        return []
    with _lock:
        hit = _languages.get(cfg["url"])
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        rows = _ask(cfg, lambda baz: baz.languages())
    except (ArrError, Quiet):
        return hit[1] if hit else []
    out = [
        {"code": code_of(r), "name": r.get("name") or code_of(r), "enabled": bool(r.get("enabled"))}
        for r in rows
        if code_of(r)
    ]
    out.sort(key=lambda r: (not r["enabled"], r["name"]))
    with _lock:
        _languages[cfg["url"]] = (time.time(), out)
    return out


# --- asking -----------------------------------------------------------------------------------


def _made_by_bazarr(history: list[dict], path: str) -> bool:
    return any(r.get("subtitles_path") == path and _action(r) in MADE for r in history if isinstance(r, dict))


def _action(row: dict) -> int | None:
    try:
        return int(row.get("action"))
    except (TypeError, ValueError):
        return None


def _item_ids(item: dict) -> dict:
    keys = ("media", "radarr_id", "tmdb_id", "series_id", "episode_id", "tvdb_id", "season", "episode")
    return {k: item[k] for k in keys if k in item}


def request_fields(
    db: Session, *, media, tmdb_id, tvdb_id, season_number, episode, language, problem
) -> tuple[dict, bool]:
    """What a new subtitles request saves, and whether it must wait for an
    approver (a file Bazarr didn't make). Someone else's open request for
    the same language of the same movie or episode is joined
    (AlreadyAsked)."""
    if media not in MEDIA:
        raise CatalogProblem(tr("Ask for subtitles for a movie or an episode."), 422)
    if problem not in PROBLEMS:
        raise CatalogProblem(tr("Say whether they're missing, wrong or out of sync."), 422)
    code = code_of(language)
    known = {lang["code"]: lang for lang in languages(db)}
    if not known:
        raise CatalogProblem(tr("Bazarr didn't answer. Try again in a minute."), 502)
    if code not in known:
        raise CatalogProblem(tr("Bazarr doesn't know that language."), 422)
    if media == "movie":
        if not isinstance(tmdb_id, int):
            raise CatalogProblem(tr("Say which movie."), 422)
        item = movie_item(db, tmdb_id, fresh=True)
        foreign_id = f"movie:{tmdb_id}:{code}:{problem}"
    else:
        if not (isinstance(tvdb_id, int) and isinstance(season_number, int) and isinstance(episode, int)):
            raise CatalogProblem(tr("Say which show, season and episode."), 422)
        item = episode_item(db, tvdb_id, season_number, episode, fresh=True)
        foreign_id = f"tv:{tvdb_id}:{season_number}:{episode}:{code}:{problem}"
    if item is None:
        raise CatalogProblem(
            tr(
                "Bazarr doesn't have that one: subtitles are for what's on the server. Try again in a minute."
            ),
            404,
        )
    name = known[code]["name"]
    there = [s for s in item["have"] if s["code"] == code]
    files = sorted((s for s in there if s["path"]), key=lambda s: (s["forced"], s["hi"]))
    target = files[0] if files else None
    if problem == "missing" and there:
        raise CatalogProblem(
            tr(
                "{language} subtitles are there already. Say they're wrong or out of sync instead.",
                language=name,
            ),
            409,
        )
    if problem != "missing" and not there:
        raise CatalogProblem(
            tr("There are no {language} subtitles to fix. Ask for them as missing.", language=name), 422
        )
    if problem == "sync" and target is None:
        raise CatalogProblem(
            tr("Those {language} subtitles are inside the video, so they can't be synced. Say they're wrong to get a separate file.",
               language=name),
            422,
        )  # fmt: skip
    # Whose files it would change: a sync only the one synced; a wrong
    # one's replacement may be saved under any of that language's names.
    touched = [target] if problem == "sync" else files
    made = True
    if touched:
        cfg = _cfg(db)
        try:
            history = _ask(cfg, lambda baz: baz.history(item))
        except (ArrError, Quiet) as e:
            raise CatalogProblem(tr("Bazarr didn't answer. Try again in a minute."), 502) from e
        made = all(_made_by_bazarr(history, s["path"]) for s in touched)
    open_reqs = list(
        db.scalars(
            select(MediaRequest)
            .where(
                MediaRequest.kind == KIND_SUBTITLES,
                MediaRequest.foreign_id == foreign_id,
                MediaRequest.status.in_(OPEN_STATUSES),
            )
            .order_by(MediaRequest.id)
        )
    )
    title = item["title"]
    if open_reqs:
        raise AlreadyAsked(
            tr("{language} subtitles for {title} are already asked for.", language=name, title=title),
            open_reqs[0],
            open_reqs,
            yours=tr("You asked for those already. They're on your My requests."),
        )
    # The kind Bazarr's profile wants (hearing impaired, forced) for a
    # missing one; the file's own for one there.
    wanted = target or next((m for m in item["missing"] if m["code"] == code), None) or {}
    details = _item_ids(item) | {
        "language": code,
        "language_name": name,
        "problem": problem,
        "path": target["path"] if target else None,
        "hi": bool(wanted.get("hi")),
        "forced": bool(wanted.get("forced")),
        "bazarr_made": made,
        "episode_title": item.get("episode_title"),
    }
    fields = {
        "kind": KIND_SUBTITLES,
        "title": title,
        "year": item.get("year"),
        "poster": item.get("poster"),
        "provider": PROVIDER,
        "foreign_id": foreign_id,
        "details": json.dumps(details),
    }
    return fields, not made


def details(req: MediaRequest) -> dict:
    try:
        info = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return info if isinstance(info, dict) else {}


def _save_details(req: MediaRequest, d: dict) -> None:
    req.details = json.dumps(d)


def note(req: MediaRequest) -> str | None:
    """What it's for: "French subtitles, out of sync" (an episode's: "Season
    2, episode 4: ...")."""
    if req.kind != KIND_SUBTITLES:
        return None
    d = details(req)
    what = tr(
        NOTES.get(d.get("problem"), NOTES["missing"]), language=d.get("language_name") or d.get("language")
    )
    if d.get("media") == "episode":
        return tr("Season {season}, episode {episode}: {what}", season=d.get("season"), episode=d.get("episode"),
                  what=what)  # fmt: skip
    return what


def out(req: MediaRequest) -> dict | None:
    """The request's subtitle part for the website. ``bazarr_made``: false
    for a file Bazarr didn't make, which Approvals warns about."""
    if req.kind != KIND_SUBTITLES:
        return None
    d = details(req)
    row = {
        "media": d.get("media"),
        "language": d.get("language"),
        "language_name": d.get("language_name"),
        "problem": d.get("problem"),
        "season": d.get("season"),
        "episode": d.get("episode"),
        "episode_title": d.get("episode_title"),
        "tmdb_id": d.get("tmdb_id"),
        "tvdb_id": d.get("tvdb_id"),
        "bazarr_made": d.get("bazarr_made", True),
    }
    return row


def held(req: MediaRequest) -> bool:
    """A file Bazarr didn't make: an approver must say yes."""
    return req.kind == KIND_SUBTITLES and not details(req).get("bazarr_made", True)


# --- sending and following --------------------------------------------------------------------


def send(db: Session, req: MediaRequest) -> dict:
    """Queue the work in Bazarr. Nothing is ever deleted."""
    cfg = _cfg(db)
    if cfg is None:
        raise ArrError(say("{name} isn't connected yet.", name="Bazarr"))
    d = details(req)
    item = {k: d.get(k) for k in ("media", "radarr_id", "series_id", "episode_id")}
    try:
        with config.client("bazarr", cfg["url"], cfg["api_key"]) as baz:
            language = d["language"]
            if d.get("problem") in ("sync", "wrong") and d.get("path"):
                _file_now(baz, item, d)
            history = baz.history(item)
            d["mark"] = max((int(r.get("id") or 0) for r in history), default=0)
            for gone in ("none", "trouble", "picked", "from"):
                d.pop(gone, None)
            said = None
            if d.get("problem") == "sync":
                said = baz.sync(item, language, d["path"], hi=d.get("hi"), forced=d.get("forced"))
            elif d.get("problem") == "wrong" and d.get("path"):
                d["from"] = _source(history, d)
                # Bazarr's manual search is slow: it runs once the approval
                # is saved (approved()).
                d["pick"] = True
            else:
                said = baz.search(item, language, hi=d.get("hi"), forced=d.get("forced"))
            if said == NONE_FOUND:  # an older Bazarr said so at once
                d["none"] = True
    except KeyError as e:
        raise ArrError(say("That request is missing what Bazarr needs. Decline it and ask again.")) from e
    d["sent"] = utcnow().isoformat()
    _save_details(req, d)
    _drop((cfg["url"], "movie", item.get("radarr_id")))
    _drop((cfg["url"], "show", item.get("series_id")))
    return {}


def _file_now(baz, item: dict, d: dict) -> None:
    """The subtitle file as Bazarr has it now (Radarr or Sonarr may have
    renamed it since it was asked for): the same one if it's still there,
    else that language's file most like it. A sync with no file left
    can't be sent; a wrong one with none left is searched for instead."""
    if item["media"] == "movie":
        rows = baz.movies([item["radarr_id"]])
        row = next((r for r in rows if r.get("radarrId") == item["radarr_id"]), None)
    else:
        rows = baz.episodes([item["series_id"]])
        row = next((r for r in rows if r.get("sonarrEpisodeId") == item["episode_id"]), None)
    if row is None:
        raise ArrError(say("Bazarr doesn't have that one any more."))
    files = [s for s in _shape(row)["have"] if s["code"] == d["language"] and s["path"]]
    files.sort(
        key=lambda s: (
            s["path"] != d["path"],
            s["forced"] != bool(d.get("forced")),
            s["hi"] != bool(d.get("hi")),
        )
    )
    if not files:
        if d.get("problem") == "sync":
            raise ArrError(
                say(
                    "The {language} subtitle file isn't there any more.",
                    language=d.get("language_name") or d["language"],
                )
            )
        d["path"] = None
        return
    d["path"], d["hi"], d["forced"] = files[0]["path"], files[0]["hi"], files[0]["forced"]


def _source(history: list[dict], d: dict) -> str | None:
    """The subtitle site the wrong file came from: its own history row, or
    else the newest one Bazarr saved in that language."""
    rows = sorted((r for r in history if isinstance(r, dict) and _action(r) in MADE),
                  key=lambda r: -int(r.get("id") or 0))  # fmt: skip
    own = next((r for r in rows if r.get("subtitles_path") == d["path"] and r.get("provider")), None)
    if own is None:
        own = next(
            (r for r in rows if code_of(r.get("language")) == d["language"] and r.get("provider")), None
        )
    return (own or {}).get("provider")


def approved(db: Session, req: MediaRequest) -> None:
    """After an approval is saved: a wrong one's replacement is picked from
    Bazarr's manual search, on its own thread."""
    if req.kind != KIND_SUBTITLES:
        return
    d = details(req)
    cfg = _cfg(db)
    if cfg is None or not d.pop("pick", False):
        return
    req.details = json.dumps(d)
    db.commit()
    item = {k: d.get(k) for k in ("media", "radarr_id", "series_id", "episode_id")}
    LATER(lambda: _replace(cfg, req.id, item, dict(d)))


def _replace(cfg: dict, req_id: int, item: dict, d: dict) -> None:
    """Wrong: download the best other subtitle in that language (not from
    the site the wrong one came from). Nothing is deleted first."""
    from ..db import SessionLocal

    language = d["language"]
    trouble = None
    picked = None
    try:
        with config.client("bazarr", cfg["url"], cfg["api_key"]) as baz:
            found = baz.manual_search(item)
            # The same kind as the wrong file (hearing impaired, forced), so it
            # is saved under that file's name; from another site.
            fits = [
                f
                for f in found
                if code_of(f.get("language")) == language
                and truthy(f.get("forced")) == bool(d.get("forced"))
                and truthy(f.get("hearing_impaired")) == bool(d.get("hi"))
                and f.get("subtitle")
                and (not d.get("from") or f.get("provider") != d["from"])
            ]
            fits.sort(key=lambda f: -_score(f))
            if fits:
                picked = fits[0]
                baz.manual_download(item, picked)
    except ArrError as e:
        trouble = str(e)
        log.warning("Bazarr's manual search for request %s failed: %s", req_id, e)
    with SessionLocal() as db:
        req = db.get(MediaRequest, req_id)
        if req is None or req.status != STATUS_APPROVED:
            return
        now_d = details(req)
        if trouble:
            now_d["trouble"] = trouble[:300]
        elif picked is None:
            now_d["none"] = True
        else:
            now_d["picked"] = picked.get("provider")
        _save_details(req, now_d)
        db.commit()


def truthy(value) -> bool:
    """Bazarr's manual search says "True" and "False" as text."""
    return value is True or str(value).strip().lower() == "true"


def _score(found: dict) -> float:
    try:
        return float(found.get("score") or 0)
    except (TypeError, ValueError):
        return 0.0


def _when(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _came(d: dict, history: list[dict]) -> bool:
    mark = int(d.get("mark") or 0)
    new = [
        r for r in history if int(r.get("id") or 0) > mark and code_of(r.get("language")) == d.get("language")
    ]
    if d.get("problem") == "sync":
        return any(_action(r) == SYNCED for r in new)
    return any(_action(r) in FOUND for r in new)


def check(db: Session) -> dict:
    """What came of each approved subtitles request. Returns counts."""
    counts = {"checked": 0, "ready": 0, "none": 0}
    cfg = _cfg(db)
    if cfg is None:
        return counts
    reqs = list(
        db.scalars(
            select(MediaRequest)
            .where(MediaRequest.kind == KIND_SUBTITLES, MediaRequest.status == STATUS_APPROVED)
            .order_by(MediaRequest.id)
        )
    )
    if not reqs:
        return counts
    try:
        with config.client("bazarr", cfg["url"], cfg["api_key"]) as baz:
            busy = None
            for req in reqs:
                d = details(req)
                item = {k: d.get(k) for k in ("media", "radarr_id", "series_id", "episode_id")}
                counts["checked"] += 1
                req.checked_at = utcnow()
                sent = _when(d.get("sent"))
                age = utcnow() - sent if sent else NONE_FOUND_AFTER
                try:
                    came = _came(d, baz.history(item))
                except ArrUnreachable:
                    raise
                except ArrError as e:
                    # This one only (a title Bazarr no longer has): the
                    # others are still asked, and it ends after a while.
                    log.info("Bazarr's history for request %s couldn't be read: %s", req.id, e)
                    if age >= NONE_FOUND_AFTER:
                        _none_found(db, req, d)
                        counts["none"] += 1
                    continue
                if came:
                    _arrived(db, req, cfg, item)
                    counts["ready"] += 1
                    continue
                if not (d.get("none") or d.get("trouble")) and age < SETTLE:
                    continue
                if not (d.get("none") or d.get("trouble")) and age < NONE_FOUND_AFTER:
                    if busy is None:
                        try:
                            busy = baz.busy()
                        except ArrUnreachable:
                            raise
                        except ArrError:
                            busy = False
                    if busy:
                        continue
                _none_found(db, req, d)
                counts["none"] += 1
    except ArrError as e:
        log.info("Bazarr couldn't be asked about subtitles: %s", e)
    db.commit()
    return counts


def _arrived(db: Session, req: MediaRequest, cfg: dict, item: dict) -> None:
    old = req.status
    req.status = STATUS_AVAILABLE
    req.available_at = utcnow()
    req.error = None
    db.commit()
    _drop((cfg["url"], "movie", item.get("radarr_id")))
    _drop((cfg["url"], "show", item.get("series_id")))
    log.info("Request %s: the subtitles are in", req.id)
    events.request_changed(db, req, old)


def _none_found(db: Session, req: MediaRequest, d: dict) -> None:
    old = req.status
    language = d.get("language_name") or d.get("language")
    if d.get("trouble"):
        words = say("Bazarr couldn't search for them: {why}", why=d["trouble"])
    elif d.get("problem") == "sync":
        words = say("Bazarr couldn't sync the {language} subtitles.", language=language)
    elif d.get("problem") == "wrong":
        words = say("Bazarr found no other {language} subtitles.", language=language)
    else:
        words = say("Bazarr found no {language} subtitles.", language=language)
    req.status = STATUS_FAILED
    req.error = english(words)[:500]
    db.commit()
    log.info("Request %s: no subtitles came (%s)", req.id, req.error)
    events.request_changed(db, req, old)


def check_now() -> dict:
    from ..db import SessionLocal

    with SessionLocal() as db:
        return check(db)
