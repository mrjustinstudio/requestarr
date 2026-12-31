"""Searching, requesting, approving and sending: movies to Radarr, TV to
Sonarr, books to Bindarr and games to Arcadarr. The API routes are thin;
the rules live here (books and games in catalog.py).

- Titles, years and posters come from Radarr/Sonarr/Bindarr/Arcadarr,
  never from the browser.
- Something already on the server can't be requested again. For TV that's
  per season: complete seasons are left out.
- One open request per movie, and per season of a show.
- Limits are checked before a request is saved.
- Admins' and auto-approved profiles' requests are approved and sent at once.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import limits
from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MAGAZINE,
    KIND_MANGA,
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_PODCAST,
    KIND_SUBTITLES,
    KIND_TV,
    KIND_YOUTUBE,
    KINDS_4K,
    MEDIA_NAMES,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REMOVED,
    MediaRequest,
    User,
    utcnow,
)
from ..saving import Turns
from . import along as along_plans
from . import (
    anime,
    better,
    books,
    catalog,
    comics,
    config,
    episodes,
    events,
    followers,
    library,
    looking,
    magazines,
    manga,
    music,
    podcasts,
    progress,
    roles,
    routing,
    search_cache,
    subtitles,
    tmdb,
    youtube,
)
from .arr import ArrError, movie_result, series_result
from .words import Words, english, keep, now, say, tr

log = logging.getLogger(__name__)

SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_COMIC: "bindarr",
    KIND_MUSIC: "lidarr",
    KIND_MANGA: "bindarr",
    KIND_MAGAZINE: "bindarr",
    KIND_PODCAST: "audiobookshelf",
}
WHAT = {
    KIND_MOVIE: "Movies",
    KIND_TV: "TV shows",
    KIND_BOOK: "Books",
    KIND_GAME: "Games",
    KIND_COMIC: "Comics",
    KIND_MUSIC: "Music",
    KIND_MANGA: "Manga",
    KIND_MAGAZINE: "Magazines",
    KIND_PODCAST: "Podcasts",
    KIND_YOUTUBE: "YouTube channels",
    KIND_SUBTITLES: "Subtitles",
}
# "Movies can't be requested yet: …": one sentence for each kind.
NOT_READY = {
    KIND_MOVIE: keep("Movies can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_TV: keep("TV shows can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_BOOK: keep("Books can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_GAME: keep("Games can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_COMIC: keep("Comics can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_MUSIC: keep("Music can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_MANGA: keep("Manga can't be requested yet: an admin connects {service} on the Settings page."),
    KIND_MAGAZINE: keep(
        "Magazines can't be requested yet: an admin connects {service} on the Settings page."
    ),
    KIND_PODCAST: keep("Podcasts can't be requested yet: an admin connects {service} on the Settings page."),
}
# YouTube channels have no app to connect: someone adds them by hand, so
# they're offered only while an admin has them turned on (off unless so).
YOUTUBE_NOT_READY = keep(
    "YouTube channels can't be requested yet: an admin turns them on under Settings, Connections."
)
# Subtitles come through Bazarr: offered only while it's connected.
SUBTITLES_NOT_READY = keep("Subtitles can't be requested yet: an admin connects Bazarr on the Settings page.")
OPEN = OPEN_STATUSES
MAX_RESULTS = 20


class RequestProblem(Exception):
    """A request that can't be made, with a message for the person making it."""

    def __init__(self, message: Words | str, status_code: int = 409):
        super().__init__(now(message))
        self.words = message
        self.status_code = status_code

    def __str__(self) -> str:
        return now(self.words)


# Asks for the same title take turns (saving.Turns). Two at once (a double
# click, or two people asking for the same title) would otherwise both find
# nothing asked yet and both save. Taking turns, the second finds the first
# one's request and joins it, or hears it's theirs already. Asks for other
# titles don't wait. A batch (a series, an artist's albums) takes the turn of
# every title in it. A wait holds a worker thread and a database connection,
# so it's short: well inside the connection pool's 30 s and a proxy's 60 s.
ASK_WAIT = 15.0
_TURNS = Turns()


def _busy() -> RequestProblem:
    return RequestProblem(tr("Requestarr is still saving another request. Try again in a moment."), 503)


def one_at_a_time(kind: str | None, *titles: object | Iterable[object]):
    """Wait until no other ask for these titles of ``kind`` is being saved.
    A title is its id (TMDB, TVDB, a catalog id); a list counts as many.
    No titles, or no kind: nothing to wait for (it's turned down anyway)."""
    names: set[str] = set()
    for title in titles:
        many = title if isinstance(title, list | tuple | set) else [title]
        names.update(str(t).casefold() for t in many if t not in (None, ""))
    keys = [f"{kind}:{name}" for name in names] if kind else []
    return _TURNS.taken(keys, ASK_WAIT, _busy)


def _title_of(kind: str, asked: dict) -> object:
    """What one ask (create) is for, as one_at_a_time names it."""
    if kind == KIND_MOVIE:
        return asked.get("tmdb_id")
    if kind == KIND_TV:
        return asked.get("tvdb_id")
    if kind == KIND_MAGAZINE:
        return magazines.key(magazines.tidy(asked.get("name"))) or None
    if kind == KIND_YOUTUBE:
        return youtube.channel(asked.get("link")) or magazines.key(youtube.tidy(asked.get("name"))) or None
    if kind == KIND_SUBTITLES:
        ask = asked.get("subtitles") or {}
        where = asked.get("tmdb_id") if ask.get("media") == "movie" else asked.get("tvdb_id")
        return f"{ask.get('media')}:{where}:{ask.get('season')}:{ask.get('episode')}:{ask.get('language')}"
    return asked.get("foreign_id")


class AlreadyAsked(RequestProblem):
    """It's this person's request already (or one they follow)."""


class Duplicate(RequestProblem):
    """Someone already asked for it; ``request`` is that request."""

    def __init__(self, message: str, request: MediaRequest):
        super().__init__(message, 409)
        self.request = request


def _name(user: User) -> str:
    return user.display_name or user.username


def ready_kinds(db: Session) -> list[str]:
    """The kinds whose app is connected (Radarr and Sonarr with a folder and
    profile picked). Only these can be searched for and asked for, so the
    website and apps show only these."""
    ready = {s for s in set(SERVICE.values()) if config.is_ready(config.get_config(db, s))}
    kinds = [k for k in SERVICE if SERVICE[k] in ready]
    if youtube.ready(db):
        kinds.append(KIND_YOUTUBE)
    if subtitles.ready(db):
        kinds.append(KIND_SUBTITLES)
    return kinds


def allowed(user: User, kind: str, right: str | None = None) -> None:
    """The profile's role lets it ask for this kind (and do ``right``)."""
    try:
        roles.check_kind(user, kind)
        if right:
            roles.check(user, right)
    except roles.NotAllowed as e:
        raise RequestProblem(str(e), 403) from e


def service_ready(db: Session, kind: str) -> None:
    if kind == KIND_YOUTUBE:
        if not youtube.ready(db):
            raise RequestProblem(tr(YOUTUBE_NOT_READY), 503)
        return
    if kind == KIND_SUBTITLES:
        if not subtitles.ready(db):
            raise RequestProblem(tr(SUBTITLES_NOT_READY), 503)
        return
    service = SERVICE[kind]
    if not config.is_ready(config.get_config(db, service)):
        raise RequestProblem(tr(NOT_READY[kind], service=service.title()), 503)


def _open_requests(db: Session, kind: str, ident: int, four_k: bool = False) -> list[MediaRequest]:
    """Requests for a movie or show still on their way (in 4K, or not).
    Not better copies: those are of what's there already."""
    col = MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id
    return list(
        db.scalars(
            select(MediaRequest).where(
                MediaRequest.kind == kind,
                col == ident,
                MediaRequest.status.in_(OPEN),
                MediaRequest.redo.is_(False),
                MediaRequest.is_4k.is_(four_k),
            )
        )
    )


def four_k_ready(db: Session, user: User, kind: str) -> None:
    """This profile can ask for this kind in 4K, and a 4K server takes it."""
    if kind not in KINDS_4K:
        raise RequestProblem(tr("Only movies and shows can be asked for in 4K."), 422)
    allowed(user, kind, "four_k")
    service = SERVICE[kind]
    if not config.has_4k(db, service):
        raise RequestProblem(
            tr(
                "There's no 4K {service} connected, so nothing can be asked for in 4K.",
                service=service.title(),
            ),
            409,
        )


# --- search ------------------------------------------------------------------


def search(
    db: Session,
    kind: str,
    term: str,
    platform: str | None = None,
    *,
    admin: bool = False,
    user: User | None = None,
) -> list[dict]:
    """``admin``: an older Bindarr's manga or magazine answer says to
    update it, not only that they can't be asked for yet. ``user``:
    podcasts are searched in their country's Apple directory."""
    service_ready(db, kind)
    term = " ".join((term or "").split())
    if len(term) < 2:
        return []
    if kind == KIND_BOOK:
        return catalog.search_books(db, term)
    if kind == KIND_GAME:
        return catalog.search_games(db, term, platform or None)
    if kind == KIND_MANGA:
        try:
            return manga.search(db, term)
        except manga.TooOld as e:
            raise RequestProblem(str(e) if admin else tr("Manga can't be asked for yet."), 502) from e
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
    if kind == KIND_MAGAZINE:
        try:
            return magazines.search(db, term)
        except magazines.TooOld as e:
            raise RequestProblem(str(e) if admin else tr("Magazines can't be asked for yet."), 502) from e
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
    if kind == KIND_PODCAST:
        try:
            return podcasts.search(db, term, user)
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
    if kind in (KIND_COMIC, KIND_MUSIC):
        try:
            return comics.search(db, term) if kind == KIND_COMIC else music.search(db, term)
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
    with config.client_for(db, SERVICE[kind]) as arr:
        raw = search_cache.fetch(
            kind, (search_cache.words(term), arr.url), lambda: _looked_up(arr, kind, term)
        )
        if kind == KIND_MOVIE:
            results = [movie_result(item) for item in raw if item.get("tmdbId")]
        else:
            results = [series_result(item) for item in raw if item.get("tvdbId")]
    for r in results:
        if kind == KIND_MOVIE:
            _movie_state(db, r)
        else:
            _tv_states(db, r)
    return results


def _looked_up(arr, kind: str, term: str) -> list[dict]:
    """Radarr's or Sonarr's lookup, with each title they already have taken
    from the library's own record. A lookup result carries the library's id
    but not whether the movie has its file (so every movie on the server
    showed as being searched for) nor a show's episode counts."""
    id_field, path = ("tmdbId", "/movie") if kind == KIND_MOVIE else ("tvdbId", "/series")
    found = []
    for item in arr.lookup(term)[:MAX_RESULTS]:
        if item.get(id_field) and item.get("id"):
            try:
                item = {**item, **(arr.get(f"{path}/{item['id']}") or {})}
            except ArrError:
                pass
        found.append(item)
    return found


def _movie_state(db: Session, r: dict) -> None:
    open_reqs = _open_requests(db, KIND_MOVIE, r["tmdb_id"])
    r["requested"] = bool(open_reqs)
    if not r["has_file"] and library.have_movie(tmdb_id=r["tmdb_id"], imdb_id=r.get("imdb_id")):
        # A Plex, Jellyfin or Emby library has it.
        r["has_file"] = r["on_media_only"] = True
    if r["has_file"]:
        r["state"] = "available"
    elif any(q.status == STATUS_DOWNLOADING for q in open_reqs):
        r["state"] = "downloading"
    else:
        # Asked for here, or Radarr is looking for it. One Radarr has but
        # isn't looking for can be asked for: that sets Radarr looking.
        r["state"] = "requested" if (open_reqs or r["monitored"]) else "none"


def _tv_states(db: Session, r: dict, four_k: bool = False) -> None:
    """Each season: on the server, requested (or being looked for), or free
    to request."""
    open_reqs = _open_requests(db, KIND_TV, r["tvdb_id"], four_k)
    if not four_k:
        # Seasons a Plex, Jellyfin or Emby library has count as there.
        on_media = library.show_seasons(
            tvdb_id=r["tvdb_id"], tmdb_id=r.get("tmdb_id"), imdb_id=r.get("imdb_id")
        )
        r["seasons"] = library.add_media_seasons(r["seasons"], on_media)
    # Requests for some episodes don't make the whole season requested.
    asked = {n for q in open_reqs for n in q.full_seasons}
    coming = {n for q in open_reqs if q.status == STATUS_DOWNLOADING for n in q.full_seasons}
    for s in r["seasons"]:
        s["requested"] = s["number"] in asked
        if s["complete"]:
            s["state"] = "available"
        elif s["number"] in coming:
            s["state"] = "downloading"
        else:
            s["state"] = "requested" if (s["requested"] or s["monitored"]) else "none"
    states = {s["state"] for s in r["seasons"]} or {"none"}
    r["state"] = "available" if states == {"available"} else "none" if "none" in states else "requested"


def show(db: Session, tvdb_id: int, four_k: bool = False) -> dict:
    """One show with its seasons' states, for Discover's season picker (in
    4K: what the 4K Sonarr has, and the 4K requests)."""
    service_ready(db, KIND_TV)
    cfg = config.default_server(db, "sonarr", True) if four_k else None
    with config.client_for(db, "sonarr", cfg) as sonarr:
        item = sonarr.in_library(tvdb_id) or sonarr.lookup_tvdb(tvdb_id)
    r = series_result(item)
    _tv_states(db, r, four_k)
    return r


# --- requesting ----------------------------------------------------------------


def create(db: Session, user: User, kind: str, **asked) -> MediaRequest:
    """Ask for something (_create says what can be given), in its title's
    turn (one_at_a_time)."""
    with one_at_a_time(kind, _title_of(kind, asked)):
        return _create(db, user, kind, **asked)


def _create(
    db: Session,
    user: User,
    kind: str,
    *,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    seasons=None,
    provider: str | None = None,
    foreign_id: str | None = None,
    formats=None,
    platform: str | None = None,
    picks: dict[int, list[int]] | None = None,
    missing: int | str | None = None,
    along: bool = False,
    four_k: bool = False,
    made_by: User | None = None,
    picked: dict | None = None,
    name: str | None = None,
    link: str | None = None,
    subtitles: dict | None = None,
) -> MediaRequest:
    """``subtitles``: for subtitles, {media, season, episode, language,
    problem} with ``tmdb_id`` (a movie) or ``tvdb_id`` (a show's episode).
    ``name``: a magazine's, as typed, or the podcast title shown (to
    find it again in Audiobookshelf's search); a YouTube channel's, with or
    instead of its ``link``. ``picks`` ({season: [episodes]}) or ``missing`` (a season number, or
    "all") ask a show for single episodes instead of whole seasons.
    ``along`` asks a long show for Watch as you go (services/along.py): the
    first seasons now, the next as the requester watches. ``four_k`` asks
    for a movie or whole seasons in 4K, from the 4K Radarr or Sonarr.

    ``made_by``: an admin or request manager asking for ``user``. The
    request is theirs (My requests, alerts) and must be something their
    role can ask for; it's approved by ``made_by`` at once and isn't
    stopped by their limit. ``picked`` (pick_where): the server, profile and
    folder picked when asking."""
    if kind not in SERVICE and kind not in (KIND_YOUTUBE, KIND_SUBTITLES):
        raise RequestProblem(
            tr(
                "Movies, TV, books, games, comics, music, manga, magazines, podcasts, YouTube channels and"
                " subtitles can be requested."
            ),
            422,
        )
    if made_by is not None:
        _their_role_allows(user, kind, four_k)
    allowed(user, kind)
    if four_k:
        four_k_ready(db, user, kind)
        if picks or missing is not None or along:
            raise RequestProblem(tr("In 4K, ask for the movie or whole seasons."), 422)
    else:
        service_ready(db, kind)
    if kind == KIND_SUBTITLES:
        return _create_subtitles(db, user, tmdb_id, tvdb_id, subtitles or {}, made_by)
    if kind in (KIND_COMIC, KIND_MUSIC, KIND_MANGA, KIND_MAGAZINE, KIND_PODCAST, KIND_YOUTUBE):
        try:
            if kind == KIND_COMIC:
                fields = comics.request_fields(db, foreign_id)
            elif kind == KIND_YOUTUBE:
                if provider not in (None, youtube.PROVIDER):
                    raise catalog.CatalogProblem(
                        tr("YouTube channels are asked for by address or name."), 422
                    )
                fields = youtube.request_fields(db, link, name)
            elif kind == KIND_PODCAST:
                if provider not in (None, podcasts.PROVIDER):
                    raise catalog.CatalogProblem(
                        tr("Podcasts come from Apple's podcast directory (provider itunes)."), 422
                    )
                try:
                    fields = podcasts.request_fields(db, user, foreign_id, name)
                except podcasts.Hidden:
                    if made_by is None:
                        raise
                    # Asking for someone whose role hides it.
                    raise catalog.CatalogProblem(
                        tr(
                            "{name}'s role can't ask for that. Pick someone else, or change their role.",
                            name=_name(user),
                        ),
                        403,
                    ) from None
            elif kind == KIND_MAGAZINE:
                if provider not in (None, magazines.PROVIDER):
                    raise catalog.CatalogProblem(tr("Magazines are asked for by name."), 422)
                fields = magazines.request_fields(db, name)
            elif kind == KIND_MANGA:
                if provider not in (None, manga.PROVIDER):
                    raise catalog.CatalogProblem(tr("Manga come from AniList (provider anilist)."), 422)
                fields = manga.request_fields(db, foreign_id)
            else:
                fields = music.request_fields(db, foreign_id)
        except catalog.AlreadyAsked as e:
            return join(db, user, e.requests, e.yours or str(e), made_by)
        except (manga.TooOld, magazines.TooOld) as e:
            admin = (made_by or user).is_admin
            later = (
                tr("Manga can't be asked for yet.")
                if kind == KIND_MANGA
                else tr("Magazines can't be asked for yet.")
            )
            raise RequestProblem(str(e) if admin else later, 502) from e
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
        # A run, an arc, an issue, an album, a manga series, a magazine, a
        # podcast or a YouTube channel counts as one, like a TV season.
        if kind == KIND_MUSIC and picked:
            fields |= picked
        return save(db, user, fields, 1, made_by=made_by)
    if kind in (KIND_BOOK, KIND_GAME):
        try:
            if kind == KIND_BOOK:
                fields, units = catalog.book_request(db, provider, foreign_id, formats)
            else:
                fields, units = catalog.game_request(db, provider, foreign_id, platform)
        except catalog.AlreadyAsked as e:
            return join(db, user, e.requests, e.yours or str(e), made_by)
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
        # Formats someone else already asked for: join theirs as well.
        joining = []
        if kind == KIND_BOOK:
            asked = set(formats or [])
            joining = [
                q for q in catalog.open_for(db, KIND_BOOK, provider, foreign_id) if asked & set(q.format_list)
            ]
        req = save(db, user, fields, units, made_by=made_by)
        followers.join_quietly(db, user, joining)
        return req
    if picked:
        server = config.server_by_id(db, picked["server_id"])
    else:
        server = config.default_server(db, SERVICE[kind], True) if four_k else None
    with config.client_for(db, SERVICE[kind], server) as arr:
        try:
            if kind == KIND_MOVIE:
                if not tmdb_id:
                    raise RequestProblem(tr("Which movie? (tmdb_id is missing)"), 422)
                info = movie_result(arr.lookup_tmdb(tmdb_id))
                held = arr.in_library(tmdb_id)
            else:
                if not tvdb_id:
                    raise RequestProblem(tr("Which show? (tvdb_id is missing)"), 422)
                held = arr.in_library(tvdb_id)
                info = series_result(held or arr.lookup_tvdb(tvdb_id))
        except ArrError as e:
            raise RequestProblem(str(e), 502) from e

    if kind == KIND_TV and (picks or missing is not None):
        return _create_episodes(db, user, info, picks, missing, made_by, picked)
    if along:
        if kind != KIND_TV:
            raise RequestProblem(tr("Watch as you go is for shows."), 422)
        allowed(user, KIND_TV, "along")
        if not along_plans.available(db, user):
            raise RequestProblem(
                tr(
                    "Watch as you go needs watch history from Plex, and your account linked to Plex (My account)."
                ),
                422,
            )
        try:
            seasons = along_plans.first_seasons(db, info)
        except along_plans.TooShort as e:
            raise RequestProblem(str(e), 422) from e
    title = info["title"]
    if kind == KIND_MOVIE:
        if held and held.get("hasFile"):
            if four_k:
                raise RequestProblem(tr("{title} is already on the server in 4K.", title=title))
            raise RequestProblem(tr("{title} is already on the server.", title=title))
        where = None if four_k else library.have_movie(tmdb_id=tmdb_id, imdb_id=info.get("imdb_id"))
        if where:
            raise RequestProblem(
                tr("{title} is already on {server}.", title=title, server=MEDIA_NAMES[where])
            )
        open_reqs = _open_requests(db, kind, tmdb_id, four_k)
        if open_reqs:
            if four_k:
                yours = tr("{title} is already requested in 4K. It's on your My requests.", title=title)
            else:
                yours = tr("{title} is already requested. It's on your My requests.", title=title)
            return join(db, user, open_reqs, yours, made_by)
        wanted: list[int] = []
        joining: list[MediaRequest] = []
        units = 1
    else:
        seasons_now = info["seasons"]
        if not four_k:
            # Seasons a Plex, Jellyfin or Emby library has count as there.
            on_media = library.show_seasons(
                tvdb_id=tvdb_id, tmdb_id=info.get("tmdb_id"), imdb_id=info.get("imdb_id")
            )
            seasons_now = library.add_media_seasons(seasons_now, on_media)
        known = {s["number"]: s for s in seasons_now}
        asked = sorted({int(n) for n in (seasons or [])})
        if not asked:
            raise RequestProblem(tr("Pick at least one season."), 422)
        unknown = [n for n in asked if n not in known]
        if unknown:
            raise RequestProblem(tr("{title} has no season {season}.", title=title, season=unknown[0]), 422)
        open_reqs = _open_requests(db, kind, tvdb_id, four_k)
        # Only whole-season requests: one for a few episodes leaves the
        # rest of the season to ask for.
        already = {n for q in open_reqs for n in q.full_seasons}
        wanted = [n for n in asked if not known[n]["complete"] and n not in already]
        # Seasons someone else already asked for: join their requests.
        unfinished = {n for n in asked if not known[n]["complete"]}
        joining = [q for q in open_reqs if unfinished & set(q.full_seasons)]
        if along and not wanted:
            raise RequestProblem(
                tr(
                    "The first seasons of {title} are already on the server or requested. Ask for the seasons you want instead.",
                    title=title,
                )
            )
        if not wanted:
            if joining:
                if four_k:
                    yours = tr(
                        "Those seasons of {title} are already requested in 4K. It's on your My requests.",
                        title=title,
                    )
                else:
                    yours = tr(
                        "Those seasons of {title} are already requested. It's on your My requests.",
                        title=title,
                    )
                return join(db, user, joining, yours, made_by)
            if four_k:
                raise RequestProblem(
                    tr("Those seasons of {title} are already on the server or requested in 4K.", title=title)
                )
            raise RequestProblem(
                tr("Those seasons of {title} are already on the server or requested.", title=title)
            )
        units = len(wanted)

    fields = {
        "kind": kind,
        "title": info["title"][:512],
        "year": info.get("year"),
        "tmdb_id": info.get("tmdb_id"),
        "tvdb_id": info.get("tvdb_id"),
        "imdb_id": (info.get("imdb_id") or None),
        "poster": (info.get("poster") or None),
        "seasons": ",".join(str(n) for n in wanted) or None,
        "is_4k": four_k,
    }
    req = save(db, user, fields | (picked or {}), units, made_by=made_by)
    followers.join_quietly(db, user, joining)
    if along:
        along_plans.start(db, req, info, seasons)
    return req


def _show_fields(info: dict) -> dict:
    return {
        "kind": KIND_TV,
        "title": info["title"][:512],
        "year": info.get("year"),
        "tmdb_id": info.get("tmdb_id"),
        "tvdb_id": info.get("tvdb_id"),
        "imdb_id": (info.get("imdb_id") or None),
        "poster": (info.get("poster") or None),
    }


def _create_subtitles(
    db: Session, user: User, tmdb_id: int | None, tvdb_id: int | None, ask: dict, made_by: User | None
) -> MediaRequest:
    """One language of a movie or an episode, missing, wrong or out of
    sync (services/subtitles.py). A file Bazarr didn't make waits for an
    approver, whoever asks."""
    if ask.get("media") == "movie" and tvdb_id is not None:
        raise RequestProblem(tr("Say which movie."), 422)
    try:
        fields, hold = subtitles.request_fields(
            db,
            media=ask.get("media"),
            tmdb_id=tmdb_id,
            tvdb_id=tvdb_id,
            season_number=ask.get("season"),
            episode=ask.get("episode"),
            language=ask.get("language"),
            problem=ask.get("problem"),
        )
    except catalog.AlreadyAsked as e:
        return join(db, user, e.requests, e.yours or str(e), made_by)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    return save(db, user, fields, 1, made_by=made_by, hold=hold)


def _create_episodes(
    db: Session,
    user: User,
    info: dict,
    picks,
    missing,
    made_by: User | None = None,
    picked: dict | None = None,
) -> MediaRequest:
    """A request for single episodes. Each season it touches counts as one
    toward the TV limit, like a whole season. Episodes someone else asked
    for already (alone or with their season) join that request."""
    title = info["title"]
    try:
        wanted, joining = episodes.resolve(
            db, info["tvdb_id"], info.get("tmdb_id"), picks=picks, missing=missing, title=title
        )
    except episodes.EpisodeProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    if not wanted:
        return join(
            db,
            user,
            joining,
            tr("Those episodes of {title} are already requested. It's on your My requests.", title=title),
            made_by,
        )
    fields = _show_fields(info) | {
        "seasons": ",".join(str(n) for n in wanted),
        "episodes": json.dumps({str(s): n for s, n in wanted.items()}),
        "details": json.dumps({"missing": True}) if missing is not None else None,
    }
    req = save(db, user, fields | (picked or {}), len(wanted), made_by=made_by)
    followers.join_quietly(db, user, joining)
    return req


def join(
    db: Session, user: User, reqs: list[MediaRequest], taken: str, made_by: User | None = None
) -> MediaRequest:
    """Someone already asked: add this person to their request(s), so they
    hear when it's ready. Uses none of their limit. ``taken`` is what to say
    when it's all theirs already ("Dune is already requested. It's on your
    My requests."), in the request's language; when ``made_by`` asked for
    them, it names them instead."""
    try:
        req = followers.join(db, user, reqs)
    except followers.AlreadyYours:
        if made_by is not None:
            raise AlreadyAsked(
                tr("{name} has that already. It's on their My requests.", name=_name(user))
            ) from None
        raise AlreadyAsked(taken) from None
    req.joined = True
    return req


def create_listed_game(db: Session, user: User, **asked) -> MediaRequest:
    """A game asked for by an app (_create_listed_game), in its turn."""
    with one_at_a_time(KIND_GAME, f"{asked.get('platform')}:{asked.get('title')}"):
        return _create_listed_game(db, user, **asked)


def _create_listed_game(
    db: Session,
    user: User,
    *,
    platform: str,
    title: str,
    names: list[str] | None = None,
    source: str | None = None,
    link: str | None = None,
) -> MediaRequest:
    """A game from Arcadarr's list of every game for a system, asked for
    through another app (The Vault). Approving it adds it to Arcadarr as
    wanted."""
    allowed(user, KIND_GAME)
    service_ready(db, KIND_GAME)
    try:
        fields = catalog.dat_game_request(db, platform, title, names)
    except catalog.AlreadyAsked as e:
        raise Duplicate(str(e), e.request) from e
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    fields["source"] = (source or None) and source[:64]
    fields["link"] = link
    # Never approved on its own: whoever holds an app key can name any
    # profile, so an admin always says yes in Requestarr itself.
    return save(db, user, fields, 1, auto=False)


def save(
    db: Session,
    user: User,
    fields: dict,
    units: int,
    *,
    auto: bool = True,
    made_by: User | None = None,
    hold: bool = False,
) -> MediaRequest:
    """Check the limit, save the request, and approve it at once for admins
    and auto-approved profiles (unless ``auto`` is off). Made by an admin or
    request manager for ``user``: no limit check, and that person approves
    it. ``hold``: it waits on Approvals whoever asked (subtitles that would
    change a file Bazarr didn't make)."""
    if made_by is None:
        try:
            limits.check(db, user, fields["kind"], units)
        except limits.LimitReached as e:
            raise RequestProblem(str(e), 429) from e
    req = MediaRequest(
        user_id=user.id,
        units=units,
        status=STATUS_PENDING,
        made_by_id=made_by.id if made_by is not None else None,
        **fields,
    )
    db.add(req)
    db.commit()
    log.info(
        "Request %s: user %s asked for %s %r %s%s",
        req.id,
        user.id,
        req.kind,
        req.title,
        req.seasons or req.formats or req.platform or "",
        f" (made by user {made_by.id})" if made_by is not None else "",
    )
    if hold:
        pass
    elif made_by is not None:
        approve(db, req, made_by)
    elif auto and user.auto_approves(req.kind, bool(req.is_4k)):
        approve(db, req, user)
    # After any auto-approval, so admins only hear about requests that wait
    # for them (or that couldn't be sent).
    events.request_created(db, req)
    return req


def approve(db: Session, req: MediaRequest, admin: User) -> MediaRequest:
    """Approve and send to Radarr/Sonarr. If sending fails the request is
    marked failed with the reason, and approving again retries. A request
    whose movie or show was removed from Radarr/Sonarr is only sent again
    this way, one at a time, by an admin."""
    if req.status not in (STATUS_PENDING, STATUS_FAILED, STATUS_REMOVED):
        raise RequestProblem(tr("Only waiting, failed or removed requests can be approved."))
    if req.needs_match:
        raise RequestProblem(tr("That book isn't listed. Match it to a book first, or decline it."))
    req.decided_by_id = admin.id
    req.decided_at = utcnow()
    req.decline_reason = None
    try:
        added = send(db, req)
    except ArrError as e:
        req.status = STATUS_FAILED
        req.error = english(e)[:500]
        db.commit()
        log.warning("Request %s couldn't be sent: %s", req.id, e)
        events.request_decided(db, req)
        return req
    req.status = STATUS_APPROVED
    req.error = None
    req.arr_id = added.get("id") if isinstance(added, dict) else None
    req.sent_at = utcnow()
    db.commit()
    if req.kind == KIND_YOUTUBE:
        log.info("Request %s approved by user %s, to add by hand", req.id, admin.id)
    elif req.kind == KIND_SUBTITLES:
        log.info("Request %s approved by user %s and sent to Bazarr", req.id, admin.id)
        subtitles.approved(db, req)
    else:
        log.info("Request %s approved by user %s and sent to %s", req.id, admin.id, SERVICE[req.kind].title())
    events.request_decided(db, req)
    return req


def mark_done(db: Session, req: MediaRequest, admin: User) -> MediaRequest:
    """A YouTube channel someone added by hand: it's ready, and the
    people who asked hear so."""
    if req.kind != KIND_YOUTUBE:
        raise RequestProblem(tr("Only YouTube channels are marked done by hand."))
    if req.status != STATUS_APPROVED:
        raise RequestProblem(tr("Only approved YouTube channels can be marked done."))
    old = req.status
    req.status = STATUS_AVAILABLE
    req.available_at = utcnow()
    req.error = None
    db.commit()
    log.info("Request %s marked done by user %s", req.id, admin.id)
    events.request_changed(db, req, old)
    return req


def problems_server(db: Session, req: MediaRequest) -> int | None:
    from . import problems

    return problems._server(db, req.kind, req.tmdb_id if req.kind == KIND_MOVIE else req.tvdb_id).get("id")


def send(db: Session, req: MediaRequest) -> dict:
    if req.kind == KIND_YOUTUBE:
        # Nothing is sent: someone adds it by hand (mark_done).
        return {}
    if req.kind == KIND_SUBTITLES:
        # Queued in Bazarr; the subtitles timer follows it (no arr id).
        return subtitles.send(db, req)
    service = SERVICE[req.kind]
    cfg = config.for_request(db, req) if service in config.SERVERS else config.get_config(db, service)
    if not config.is_ready(cfg):
        if req.is_4k:
            raise ArrError(say("There's no 4K {name} connected.", name=service.title()))
        raise ArrError(say("{name} isn't connected yet.", name=service.title()))
    if req.kind == KIND_BOOK:
        return catalog.send_book(cfg, req)
    if req.kind == KIND_GAME:
        return catalog.send_game(cfg, req)
    if req.kind == KIND_COMIC:
        return comics.send(cfg, req)
    if req.kind == KIND_MUSIC:
        return music.send(db, req)
    if req.kind == KIND_MANGA:
        return manga.send(cfg, req)
    if req.kind == KIND_MAGAZINE:
        return magazines.send(cfg, req)
    if req.kind == KIND_PODCAST:
        return podcasts.send(cfg, req)
    if req.redo:
        # Followed on the server that has the copy being replaced.
        req.server_id = problems_server(db, req)
        return better.send(db, req)
    # The server, folder, profile and tags: the rules' pick (services/
    # routing.py), else the default server. A profile or folder an admin
    # picked for this request wins, over the anime ones too.
    goes = routing.target(db, req)
    cfg = goes.cfg
    if not config.is_ready(cfg):
        raise ArrError(say("{name} isn't connected yet.", name=service.title()))
    # Followed on the server it went to, even once another is the default.
    req.server_id = cfg["id"]
    if goes.rule:
        log.info("Request %s goes to %s by the rule %s", req.id, cfg["name"], goes.rule["name"])
    with config.client(service, cfg["url"], cfg["api_key"]) as arr:
        if req.kind == KIND_MOVIE:
            movie = arr.lookup_tmdb(req.tmdb_id)
            plan = anime.plan(db, req, goes, movie)
            return arr.add(
                movie,
                root_folder=plan.root_folder,
                quality_profile_id=plan.quality_profile_id,
                minimum_availability=cfg["minimum_availability"],
                tags=plan.tags,
            )
        series = arr.lookup_tvdb(req.tvdb_id)
        # Anime by TVDB's genre or TMDB's facts; a rule's series type wins.
        plan = anime.plan(db, req, goes, series)
        extra = {"series_type": plan.series_type, "tags": plan.tags}
        if req.episode_map:
            return arr.add_episodes(
                series,
                req.episode_map,
                root_folder=plan.root_folder,
                quality_profile_id=plan.quality_profile_id,
                **extra,
            )
        return arr.add(
            series,
            req.season_list,
            root_folder=plan.root_folder,
            quality_profile_id=plan.quality_profile_id,
            **extra,
        )


# --- changing a request while it waits ------------------------------------------------

# What the person who asked can still change: a request nobody has decided.
OWNER_EDITS = (STATUS_PENDING,)
# Admins and request managers: also one that failed or was removed, before
# sending it again.
MANAGER_EDITS = (STATUS_PENDING, STATUS_FAILED, STATUS_REMOVED)


def can_edit(req: MediaRequest, user: User) -> bool:
    if req.kind not in (KIND_MOVIE, KIND_TV) or req.redo:
        return False
    if user.can_manage:
        return req.status in MANAGER_EDITS
    # Movies have nothing a person can change, only an admin's choices.
    return req.kind == KIND_TV and req.user_id == user.id and req.status in OWNER_EDITS


def _arr_choices(db: Session, req: MediaRequest, *, defaults: bool = True) -> dict:
    """The profiles and folders of the server the request goes to (by
    the rules), the rule that picked it, and what Settings would pick (the
    anime folder, profile and tags counted, as a send would). Without
    ``defaults``, the profiles and folders only: no lookup, so a save
    doesn't wait on Radarr's or Sonarr's metadata server."""
    service = SERVICE[req.kind]
    goes = routing.target(db, req)
    cfg = goes.cfg
    looked_up = None
    try:
        with config.client_for(db, service, cfg) as arr:
            profiles, folders = arr.quality_profiles(), arr.root_folders()
            if not defaults:
                return {"quality_profiles": profiles, "root_folders": [f["path"] for f in folders]}
            try:
                looked_up = (
                    arr.lookup_tmdb(req.tmdb_id) if req.kind == KIND_MOVIE else arr.lookup_tvdb(req.tvdb_id)
                )
            except ArrError:
                pass  # then TMDB's facts alone tell anime
    except ArrError as e:
        raise RequestProblem(str(e), 502) from e
    settings = anime.plan(db, req, goes, looked_up, defaults=True)
    return {
        "quality_profiles": profiles,
        "root_folders": [f["path"] for f in folders],
        "default_quality_profile_id": settings.quality_profile_id,
        "default_root_folder": settings.root_folder,
        "server": cfg.get("name"),
        "rule": goes.rule["name"] if goes.rule else None,
        "tags": settings.tags,
        "anime": settings.anime,
    }


def _seasons_for(db: Session, req: MediaRequest) -> list[dict]:
    """The show's seasons: which this request has, and which it could have
    (not on the server, and not in someone else's open request)."""
    info = show(db, req.tvdb_id)
    mine = set(req.season_list)
    others = {n for q in _open_requests(db, KIND_TV, req.tvdb_id) if q.id != req.id for n in q.full_seasons}
    return [
        {
            "number": s["number"],
            "chosen": s["number"] in mine,
            "free": s["number"] in mine or not (s["complete"] or s["number"] in others),
            "state": "chosen" if s["number"] in mine else s["state"],
        }
        for s in info["seasons"]
    ]


def _episodes_for(db: Session, req: MediaRequest) -> list[dict]:
    """An episode request's seasons, each episode marked chosen (in this
    request) and free (could be: not on the server, and not in someone
    else's open request)."""
    try:
        show = episodes.load(db, req.tvdb_id, req.tmdb_id, sorted(req.episode_map))
    except episodes.EpisodeProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    others = [q for q in episodes.open_requests(db, req.tvdb_id) if q.id != req.id]
    picked = req.episode_map
    out = []
    for season_no in sorted(picked):
        rows = []
        for row in show.season(season_no):
            chosen = row["episode"] in picked[season_no]
            taken = row["has_file"] or bool(episodes.covering(others, season_no, row["episode"]))
            rows.append(
                {
                    "episode": row["episode"],
                    "title": row["title"],
                    "air_date": row["air_date"],
                    "chosen": chosen,
                    "free": chosen or not taken,
                    "has_file": row["has_file"],
                }
            )
        out.append({"season": season_no, "episodes": rows})
    return out


def _server_options(db: Session, cfg: dict) -> dict:
    try:
        with config.client_for(db, cfg["service"], cfg) as arr:
            profiles, folders = arr.quality_profiles(), arr.root_folders()
    except ArrError as e:
        raise RequestProblem(str(e), 502) from e
    return {"quality_profiles": profiles, "root_folders": [f["path"] for f in folders]}


def _pickable(db: Session, kind: str, four_k: bool, server_id: int) -> dict:
    """A connected Radarr, Sonarr or Lidarr for this kind (and 4K or not)."""
    service = SERVICE[kind]
    cfg = config.server_by_id(db, server_id)
    if (
        cfg is None
        or cfg["service"] != service
        or bool(cfg.get("is_4k")) != bool(four_k)
        or not config.is_ready(cfg)
    ):
        raise RequestProblem(
            tr("That {service} isn't connected. Pick another.", service=service.title()), 422
        )
    return cfg


# The kinds whose server, quality profile and folder can be picked.
PICKS_WHERE = (KIND_MOVIE, KIND_TV, KIND_MUSIC)


def _picks_for(kind: str, four_k: bool) -> None:
    if kind not in PICKS_WHERE:
        raise RequestProblem(
            tr("Only movies, shows and music have a server, profile and folder to pick."), 422
        )
    if four_k and kind not in KINDS_4K:
        raise RequestProblem(tr("Only movies and shows come in 4K."), 422)


def where_choices(db: Session, user: User, kind: str, four_k: bool, server_id: int | None) -> dict:
    """For asking with picks: the servers a movie, show or album can go to,
    and the quality profiles and folders of one (the default server when
    none is given)."""
    if not user.picks_where:
        raise RequestProblem(tr("Your role can't pick where requests go. Ask an admin."), 403)
    _picks_for(kind, four_k)
    service = SERVICE[kind]
    found = config.servers(db, service, bool(four_k), ready=True)
    if not found:
        raise RequestProblem(tr(NOT_READY[kind], service=service.title()), 503)
    cfg = _pickable(db, kind, four_k, server_id) if server_id else found[0]
    return {
        "servers": [{"id": s["id"], "name": s["name"], "default": s["is_default"]} for s in found],
        "server_id": cfg["id"],
        **_server_options(db, cfg),
        "default_quality_profile_id": cfg.get("quality_profile_id"),
        "default_root_folder": cfg.get("root_folder"),
    }


def pick_where(
    db: Session,
    user: User,
    kind: str,
    four_k: bool,
    server_id: int | None,
    quality_profile_id: int | None,
    root_folder: str | None,
) -> dict | None:
    """The server, quality profile and folder picked when asking (admins,
    request managers, and roles that can pick), checked against that
    server. Picking any of them keeps the request on that server: rules for
    where requests go don't move it."""
    if server_id is None and quality_profile_id is None and root_folder is None:
        return None
    if not user.picks_where:
        raise RequestProblem(tr("Your role can't pick where requests go. Ask an admin."), 403)
    _picks_for(kind, four_k)
    service = SERVICE[kind]
    if server_id is not None:
        cfg = _pickable(db, kind, four_k, server_id)
    else:
        cfg = config.default_server(db, service, bool(four_k))
        if cfg is None or not config.is_ready(cfg):
            raise RequestProblem(tr(NOT_READY[kind], service=service.title()), 503)
    if quality_profile_id is not None or root_folder is not None:
        options = _server_options(db, cfg)
        if quality_profile_id is not None and quality_profile_id not in {
            p["id"] for p in options["quality_profiles"]
        }:
            raise RequestProblem(tr("{service} has no such quality profile.", service=service.title()), 422)
        if root_folder is not None and root_folder not in options["root_folders"]:
            raise RequestProblem(
                tr("{service} has no folder {folder}.", service=service.title(), folder=root_folder), 422
            )
    return {
        "server_id": cfg["id"],
        "server_picked": True,
        "quality_profile_id": quality_profile_id,
        "root_folder": root_folder,
    }


def people(db: Session) -> list[dict]:
    """Profiles a request can be made for (Ask for), by name, with what
    their role lets them ask for."""
    rows = db.scalars(select(User).where(User.is_active.is_(True)))
    out = [
        {
            "id": u.id,
            "name": _name(u),
            "kinds": [k for k in SERVICE if _may_ask(u, k)],
            "four_k": u.can("four_k"),
        }
        for u in rows
    ]
    return sorted(out, key=lambda p: p["name"].lower())


def _may_ask(user: User, kind: str) -> bool:
    try:
        roles.check_kind(user, kind)
    except roles.NotAllowed:
        return False
    return True


def edit_choices(db: Session, req: MediaRequest, user: User) -> dict:
    if not can_edit(req, user):
        raise RequestProblem(tr("That request can't be changed now."), 409)
    service_ready(db, req.kind)
    out: dict = {
        "id": req.id,
        "kind": req.kind,
        "title": req.title,
        "seasons": _seasons_for(db, req) if req.kind == KIND_TV and not req.episode_map else None,
        # Single episodes: change which, within the request's seasons.
        "episodes": _episodes_for(db, req) if req.kind == KIND_TV and req.episode_map else None,
        "quality_profile_id": None,
        "root_folder": None,
    }
    if user.can_manage:
        out.update(_arr_choices(db, req))
        out["quality_profile_id"] = req.quality_profile_id
        out["root_folder"] = req.root_folder
        # Pick the server too, when there's more than one (None: the
        # rules, or the default one, decide).
        found = config.servers(db, SERVICE[req.kind], bool(req.is_4k), ready=True)
        out["servers"] = [{"id": s["id"], "name": s["name"]} for s in found]
        out["server_id"] = req.server_id if req.server_picked else None
    return out


def _edit_episodes(db: Session, req: MediaRequest, picks: dict[int, list[int]]) -> None:
    """Change which episodes a waiting episode request asks for, within its
    own seasons. A season left with none drops out (and stops counting)."""
    if req.kind != KIND_TV or not req.episode_map:
        raise RequestProblem(tr("Only requests for single episodes have episodes to change."), 422)
    picks = {int(s): sorted({int(n) for n in eps}) for s, eps in picks.items() if eps}
    if not picks:
        raise RequestProblem(tr("Keep at least one episode. To ask for none, cancel the request."), 422)
    outside = sorted(set(picks) - set(req.episode_map))
    if outside:
        raise RequestProblem(
            tr("Season {season} isn't in this request. Ask for it on its own.", season=outside[0]), 422
        )
    by_season = {c["season"]: {e["episode"]: e for e in c["episodes"]} for c in _episodes_for(db, req)}
    for season_no, numbers in picks.items():
        for n in numbers:
            ep = by_season.get(season_no, {}).get(n)
            if ep is None:
                raise RequestProblem(
                    tr(
                        "Season {season} of {title} has no episode {episode}.",
                        season=season_no,
                        title=req.title,
                        episode=n,
                    ),
                    422,
                )
            if not ep["free"]:
                raise RequestProblem(
                    tr(
                        "Season {season}, episode {episode} of {title} is on the server or someone else asked for it.",
                        season=season_no,
                        episode=n,
                        title=req.title,
                    ),
                    409,
                )
    req.seasons = ",".join(str(n) for n in sorted(picks))
    req.episodes = json.dumps({str(s): n for s, n in sorted(picks.items())})
    req.units = len(picks)
    # Picked by hand now, not "the missing ones".
    req.details = None


def edit(db: Session, req: MediaRequest, user: User, changes: dict) -> MediaRequest:
    """Change a request that waits: its seasons (the person who asked, or a
    manager), and for managers its quality profile and folder. ``changes``
    holds only what was sent; None for the profile or folder means the one
    on Settings."""
    if not can_edit(req, user):
        raise RequestProblem(tr("That request can't be changed now."), 409)
    picks = {"quality_profile_id", "root_folder", "server_id"} & set(changes)
    if picks and not user.can_manage:
        raise RequestProblem(tr("Only admins and request managers can pick the profile or folder."), 403)
    if "server_id" in changes:
        if req.kind not in KINDS_4K:
            raise RequestProblem(tr("Only movies and shows have a server, profile and folder to pick."), 422)
        before = req.server_id if req.server_picked else None
        if changes["server_id"] is None:
            if req.server_picked:
                req.server_id, req.server_picked = None, False
        else:
            req.server_id = _pickable(db, req.kind, bool(req.is_4k), changes["server_id"])["id"]
            req.server_picked = True
        if req.server_id != before:
            # Another server has its own profiles and folders.
            req.quality_profile_id = changes.get("quality_profile_id")
            req.root_folder = changes.get("root_folder")
    if changes.get("episodes") is not None:
        _edit_episodes(db, req, changes["episodes"])
    if "seasons" in changes and changes["seasons"] is not None:
        if req.kind != KIND_TV:
            raise RequestProblem(tr("Only TV requests have seasons."), 422)
        if req.episode_map:
            raise RequestProblem(tr("This request is for single episodes: change its episodes instead."), 422)
        asked = sorted({int(n) for n in changes["seasons"]})
        if not asked:
            raise RequestProblem(tr("Keep at least one season. To ask for none, cancel the request."), 422)
        by_number = {s["number"]: s for s in _seasons_for(db, req)}
        unknown = [n for n in asked if n not in by_number]
        if unknown:
            raise RequestProblem(
                tr("{title} has no season {season}.", title=req.title, season=unknown[0]), 422
            )
        taken = [n for n in asked if not by_number[n]["free"]]
        if taken:
            raise RequestProblem(
                tr(
                    "Season {season} of {title} is on the server or someone else asked for it already.",
                    season=taken[0],
                    title=req.title,
                ),
                409,
            )
        extra = len(asked) - len(req.season_list)
        if extra > 0 and not user.can_manage:
            try:
                limits.check(db, user, KIND_TV, extra)
            except limits.LimitReached as e:
                raise RequestProblem(str(e), 429) from e
        req.seasons = ",".join(str(n) for n in asked)
        req.units = len(asked)
    if picks:
        choices = _arr_choices(db, req, defaults=False)
        if "quality_profile_id" in changes:
            pid = changes["quality_profile_id"]
            if pid is not None and pid not in {p["id"] for p in choices["quality_profiles"]}:
                raise RequestProblem(
                    tr("{service} has no such quality profile.", service=SERVICE[req.kind].title()), 422
                )
            req.quality_profile_id = pid
        if "root_folder" in changes:
            folder = changes["root_folder"]
            if folder is not None and folder not in choices["root_folders"]:
                raise RequestProblem(
                    tr("{service} has no folder {folder}.", service=SERVICE[req.kind].title(), folder=folder),
                    422,
                )
            req.root_folder = folder
    db.commit()
    log.info("Request %s changed by user %s: %s", req.id, user.id, ", ".join(sorted(changes)) or "nothing")
    return req


# --- books: pages, and many at once -------------------------------------------------


def _book_call(db: Session, fn, *args):
    service_ready(db, KIND_BOOK)
    try:
        return fn(db, *args)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    except ArrError as e:
        raise RequestProblem(e.words, 502) from e


def book_page(db: Session, provider: str, foreign_id: str) -> dict:
    return _book_call(db, books.book_page, provider, foreign_id)


def author_page(db: Session, name: str) -> dict:
    return _book_call(db, books.author_page, name)


def find_series(db: Session, term: str) -> list[dict]:
    """Series for a book search. They're extra: when Bindarr can't say, there
    are just none."""
    try:
        return _book_call(db, books.find_series, term)
    except RequestProblem as e:
        log.info("No series for this search: %s", e)
        return []


def series_page(db: Session, series_id: int) -> dict:
    return _book_call(db, books.series_page, series_id)


# --- comics: pages ------------------------------------------------------------------


def comic_page(db: Session, scope: str, comic_id: int) -> dict:
    """A run, issue, story arc or person, from ComicVine through Bindarr."""
    page = {
        "run": comics.run_page,
        "issue": comics.issue_page,
        "arc": comics.arc_page,
        "person": comics.person_page,
    }
    service_ready(db, KIND_COMIC)
    try:
        return page[scope](db, comic_id)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    except ArrError as e:
        raise RequestProblem(str(e), 502) from e


def music_page(db: Session, scope: str, music_id: str) -> dict:
    """An artist's page or an album's page."""
    service_ready(db, KIND_MUSIC)
    try:
        return music.artist_page(db, music_id) if scope == "artist" else music.album_page(db, music_id)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e


def _their_role_allows(user: User, kind: str, four_k: bool = False) -> None:
    """Asking for someone else: their role must let them ask for it."""
    try:
        allowed(user, kind)
        if four_k:
            allowed(user, kind, "four_k")
    except RequestProblem as e:
        raise RequestProblem(
            tr(
                "{name}'s role can't ask for that. Pick someone else, or change their role.", name=_name(user)
            ),
            403,
        ) from e


def create_books(
    db: Session,
    user: User,
    items: list[tuple[str, str]],
    formats,
    series_id: int | None = None,
    made_by: User | None = None,
) -> dict:
    """Many books at once (_create_books), in every one's turn."""
    with one_at_a_time(KIND_BOOK, [foreign_id for _, foreign_id in items]):
        return _create_books(db, user, items, formats, series_id, made_by)


def _create_books(
    db: Session,
    user: User,
    items: list[tuple[str, str]],
    formats,
    series_id: int | None = None,
    made_by: User | None = None,
) -> dict:
    """Ask for many books in the same formats: one request per book, in
    one batch. Books already on the server or yours are skipped; books
    someone else asked for are joined. The limit counts every book and
    format, and nothing is asked for if they don't all fit. ``series_id``
    names the batch when they're asked for as a series. ``made_by``: an
    admin or request manager asking for ``user``, as in create(): no limit
    check, and they approve them at once."""
    if made_by is not None:
        _their_role_allows(user, KIND_BOOK)
    allowed(user, KIND_BOOK)
    planned = _book_call(db, books.plan, items, formats)
    new = planned["new"]
    if not new and not planned["join"]:
        if planned["unknown"] and not planned["skipped"]:
            raise RequestProblem(tr("Bindarr couldn't look those books up. Try again in a minute."), 502)
        raise RequestProblem(tr("Those are already on the server or requested."))
    if new and made_by is None:
        try:
            limits.check(db, user, KIND_BOOK, sum(units for _, units, _ in new))
        except limits.LimitReached as e:
            raise RequestProblem(str(e), 429) from e
    name = books.series_name(db, series_id) if len(new) > 1 and series_id else None
    out = _save_batch(db, user, KIND_BOOK, new, planned["join"], planned["skipped"], name, made_by)
    return out | {"unknown": planned["unknown"]}


def _save_batch(
    db: Session,
    user: User,
    kind: str,
    new: list[tuple[dict, int, list[MediaRequest]]],
    joins: list[list[MediaRequest]],
    skipped: list[str],
    name: str | None,
    made_by: User | None,
) -> dict:
    """Save many requests of one kind as one batch (when there's more than
    one), join the ones someone else asked for, and approve them when
    ``made_by`` asked or the profile's own approve themselves."""
    batch = secrets.token_hex(6) if len(new) > 1 else None
    reqs = []
    for fields, units, _ in new:
        req = MediaRequest(
            user_id=user.id,
            units=units,
            status=STATUS_PENDING,
            batch=batch,
            batch_name=name if batch else None,
            made_by_id=made_by.id if made_by is not None else None,
            **fields,
        )
        db.add(req)
        reqs.append(req)
    db.commit()
    for req in reqs:
        log.info(
            "Request %s: user %s asked for %s %r%s%s",
            req.id,
            user.id,
            kind,
            req.title,
            f" {req.formats}" if req.formats else "",
            f" (made by user {made_by.id})" if made_by is not None else "",
        )
    for _, _, others in new:
        followers.join_quietly(db, user, others)
    joined = 0
    for others in joins:
        try:
            followers.join(db, user, others)
            joined += 1
        except followers.AlreadyYours:
            skipped.append(others[0].title)
    if reqs and made_by is not None:
        approve_many(db, reqs, made_by)
    elif reqs and user.auto_approves(kind):
        approve_many(db, reqs, user)
    if len(reqs) > 1:
        events.batch_created(db, reqs)
    elif reqs:
        events.request_created(db, reqs[0])
    return {"requests": reqs, "joined": joined, "skipped": skipped}


def create_music(
    db: Session,
    user: User,
    artist_id: str,
    album_ids: list[str] | None,
    new_albums: bool = False,
    made_by: User | None = None,
    picked: dict | None = None,
) -> dict:
    """An artist's albums at once (_create_music), in the artist's turn and
    every picked album's."""
    with one_at_a_time(KIND_MUSIC, f"artist:{artist_id}", album_ids or []):
        return _create_music(db, user, artist_id, album_ids, new_albums, made_by, picked)


def _create_music(
    db: Session,
    user: User,
    artist_id: str,
    album_ids: list[str] | None,
    new_albums: bool = False,
    made_by: User | None = None,
    picked: dict | None = None,
) -> dict:
    """Ask for an artist's albums: all of them on its page (``album_ids``
    None) or the ones picked, one request per album in one batch named for
    the artist. ``new_albums`` asks Lidarr for the albums the artist puts
    out from now on too. Albums on the server or yours are skipped, ones
    someone else asked for joined. The limit counts every album, and
    nothing is asked for if they don't all fit. ``made_by`` as in
    create_books. ``picked`` (pick_where): the Lidarr, profile and folder
    picked when asking, for every album."""
    if made_by is not None:
        _their_role_allows(user, KIND_MUSIC)
    allowed(user, KIND_MUSIC)
    service_ready(db, KIND_MUSIC)
    try:
        planned = music.plan(db, user, artist_id, album_ids, new_albums)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    new = [(fields | (picked or {}), 1, []) for fields in planned["new"]]
    if not new and not planned["join"]:
        raise RequestProblem(tr("Those are already on the server or requested."))
    if len(new) > music.MAX_AT_ONCE:
        raise RequestProblem(
            tr("That's {n} albums. Pick up to {most} at a time.", n=len(new), most=music.MAX_AT_ONCE), 422
        )
    if new and made_by is None:
        try:
            limits.check(db, user, KIND_MUSIC, len(new))
        except limits.LimitReached as e:
            raise RequestProblem(str(e), 429) from e
    name = (planned["artist"]["title"] or None) if len(new) > 1 else None
    return _save_batch(db, user, KIND_MUSIC, new, planned["join"], planned["skipped"], name, made_by)


def batch_requests(db: Session, batch: str) -> list[MediaRequest]:
    stmt = select(MediaRequest).where(MediaRequest.batch == batch).order_by(MediaRequest.id)
    return list(db.scalars(stmt))


def approve_many(db: Session, reqs: list[MediaRequest], admin: User) -> list[MediaRequest]:
    """Approve the waiting and failed books or albums of a batch: books are
    added to Bindarr and searched for in one go, albums sent to Lidarr one
    call per artist."""
    todo = [r for r in reqs if r.status in (STATUS_PENDING, STATUS_FAILED)]
    if not todo:
        raise RequestProblem(tr("None of these wait for approval."))
    kinds = {r.kind for r in todo}
    if len(kinds) > 1 or not kinds <= {KIND_BOOK, KIND_MUSIC}:
        raise RequestProblem(tr("Only books, or albums, are approved together."), 422)
    kind = kinds.pop()
    now = utcnow()
    service = SERVICE[kind]
    if kind == KIND_MUSIC:
        answers = music.send_many(db, todo)
    elif config.is_ready(cfg := config.get_config(db, service)):
        answers = books.send_many(cfg, todo)
    else:
        answers = {r.id: ArrError(say("{name} isn't connected yet.", name="Bindarr")) for r in todo}
    for req in todo:
        req.decided_by_id = admin.id
        req.decided_at = now
        req.decline_reason = None
        answer = answers.get(req.id)
        if isinstance(answer, ArrError) or answer is None:
            req.status = STATUS_FAILED
            req.error = english(answer or say("{name} didn't answer.", name=service.title()))[:500]
        else:
            req.status = STATUS_APPROVED
            req.error = None
            req.arr_id = answer.get("id")
            req.sent_at = now
    db.commit()
    sent = sum(r.status == STATUS_APPROVED for r in todo)
    log.info(
        "%d of %d %s requests approved by user %s and sent to %s",
        sent,
        len(todo),
        kind,
        admin.id,
        service.title(),
    )
    if len(todo) > 1:
        events.batch_decided(db, todo)
    else:
        events.request_decided(db, todo[0])
    return todo


def decline_many(
    db: Session, reqs: list[MediaRequest], admin: User, reason: str | None
) -> list[MediaRequest]:
    todo = [r for r in reqs if r.status in (STATUS_PENDING, STATUS_FAILED)]
    if not todo:
        raise RequestProblem(tr("None of these wait for approval."))
    now = utcnow()
    for req in todo:
        req.status = STATUS_DECLINED
        req.decided_by_id = admin.id
        req.decided_at = now
        req.decline_reason = (reason or "").strip()[:500] or None
    db.commit()
    log.info("%d books declined by user %s", len(todo), admin.id)
    if len(todo) > 1:
        events.batch_decided(db, todo)
    else:
        events.request_decided(db, todo[0])
    return todo


def decline(db: Session, req: MediaRequest, admin: User, reason: str | None) -> MediaRequest:
    """Say no to a waiting or failed request, or close one whose movie or
    show was removed from Radarr/Sonarr (the reason then says so unless the
    admin wrote one). An approved YouTube channel nobody added yet can be
    declined too (it couldn't be found, say)."""
    to_add = req.kind == KIND_YOUTUBE and req.status == STATUS_APPROVED
    if req.status not in (STATUS_PENDING, STATUS_FAILED, STATUS_REMOVED) and not to_add:
        raise RequestProblem(tr("Only waiting, failed or removed requests can be declined."))
    if req.needs_match and not (reason or "").strip():
        raise RequestProblem(tr("Say why, so they know."), 422)
    removed = req.error if req.status == STATUS_REMOVED else None
    req.status = STATUS_DECLINED
    req.decided_by_id = admin.id
    req.decided_at = utcnow()
    req.decline_reason = (reason or "").strip()[:500] or removed
    db.commit()
    log.info("Request %s declined by user %s", req.id, admin.id)
    if req.redo:
        better.closed(db, req, req.decline_reason or "Declined.", admin)
    events.request_decided(db, req)
    return req


def request_out(req: MediaRequest, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    badge = progress.of(req)
    play = library.request_link(req, badge)
    redo = better.reason_of(req)
    return {
        "id": req.id,
        "kind": req.kind,
        "title": req.title,
        "year": req.year,
        "tmdb_id": req.tmdb_id,
        "tvdb_id": req.tvdb_id,
        "imdb_id": req.imdb_id,
        "poster": tmdb.sized_poster(req.poster),
        "seasons": req.season_list,
        # TV: episodes asked for one by one, as [{season, episodes}].
        "episodes": [{"season": s, "episodes": n} for s, n in sorted(req.episode_map.items())],
        # Asked as "the missing episodes": "S2: 4 missing episodes".
        "episodes_missing": req.missing_only,
        # A better copy: what's wrong with the one there ({type, label, note}).
        "redo": redo | {"label": tr(redo["label"])} if redo else None,
        "provider": req.provider,
        "foreign_id": req.foreign_id,
        "author": req.author,
        "formats": req.format_list,
        "platform": req.platform,
        "platform_name": req.platform_name,
        "batch": req.batch,
        # Comics: "Series run · Image", "Story arc · 8 issues", "Issue".
        "note": comics.note(req)
        or manga.note(req)
        or magazines.note(req)
        or podcasts.note(req)
        or youtube.note(req)
        or subtitles.note(req),
        # Subtitles: the language, what was wrong, and the movie or episode.
        "subtitles": subtitles.out(req),
        # A YouTube channel: its address, as checked when asked for.
        "channel": youtube.link_of(req) if req.kind == KIND_YOUTUBE else None,
        "source": req.source,
        "link": req.link,
        "status": req.status,
        # The status badge: its stage, and for downloads the percent, time
        # left in seconds and a show's episode (services/progress.py); "on"
        # names the media server that has it.
        "badge": library.with_place(badge, play),
        # Once it's (partly) there: where it lives and the link that opens
        # it ("Play on Plex", "Read in Bookend"; services/library.py).
        "play": play,
        "quality_profile_id": req.quality_profile_id,
        "root_folder": req.root_folder,
        # Asked for in 4K (from the 4K Radarr or Sonarr).
        "is_4k": bool(req.is_4k),
        # Podcasts: its own label marks it explicit.
        "explicit": bool(req.explicit),
        "user_id": req.user_id,
        "user": names.get(req.user_id) if req.user_id else None,
        "decided_by": names.get(req.decided_by_id) if req.decided_by_id else None,
        # An admin or request manager who asked for it for this person.
        "made_by": names.get(req.made_by_id) if req.made_by_id else None,
        "decline_reason": req.decline_reason,
        "error": req.error,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "available_at": req.available_at.isoformat() if req.available_at else None,
        # Books: each format Bindarr is still looking for, and when it last
        # looked.
        "searches": looking.of(req),
        # A book search couldn't find: what they typed, and whether it still
        # has to be matched to a book.
        "unlisted": (req.asked_for | {"waiting": req.needs_match}) if req.asked_for else None,
        # True right after asking when someone else had asked already: this
        # person was added to their request.
        "joined": bool(getattr(req, "joined", False)),
    }
