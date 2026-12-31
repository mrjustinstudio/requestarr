"""Requests: search, ask for something, see your requests; admins approve or
decline. Also how much of each limit the signed-in profile has left."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..auth import current_user, require_manager, user_from_request
from ..db import SessionLocal, get_session
from ..limits import all_status, status_for
from ..models import (
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_TV,
    KIND_YOUTUBE,
    KINDS,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_FREED,
    STATUS_PENDING,
    STATUS_REMOVED,
    STATUSES,
    MediaRequest,
    RequestFollower,
    User,
)
from ..services import (
    along,
    better,
    books,
    catalog,
    config,
    episodes,
    followers,
    freeing,
    library,
    music,
    people,
    progress,
    push,
    regional,
    requesting,
    roles,
    searches,
    titles,
    unlisted,
    youtube,
)
from ..services.arr import ArrError
from ..services.discover import rows as discover_rows
from ..services.words import now, tr

router = APIRouter(tags=["requests"])


Kind = Literal[
    "movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "youtube", "subtitles"
]
Format = Literal["ebook", "audiobook"]
Ident = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\s]+$")]
SeasonNo = Annotated[int, Field(ge=0, le=1000)]
EpisodeNos = Annotated[list[Annotated[int, Field(ge=0, le=10000)]], Field(min_length=1, max_length=500)]
# {season: [episode numbers]}, like {"2": [3, 5]}.
EpisodePicks = Annotated[dict[SeasonNo, EpisodeNos], Field(min_length=1, max_length=100)]


class NewRequest(BaseModel):
    kind: Kind
    # Movies and TV.
    tmdb_id: int | None = Field(default=None, gt=0)
    tvdb_id: int | None = Field(default=None, gt=0)
    seasons: list[int] = Field(default=[], max_length=100)
    # TV, instead of seasons: single episodes, or "the missing ones" of a
    # season (its number) or of the whole show ("all").
    episodes: EpisodePicks | None = None
    missing: SeasonNo | Literal["all"] | None = None
    # Books, games and comics: the provider and id from a search result
    # (comics: "comicvine" and 4050-… a run, 4045-… a story arc, 4000-… an issue).
    provider: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")
    foreign_id: Ident | None = None
    formats: list[Format] = Field(default=[], max_length=2)
    platform: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    # TV with 4 or more seasons: Watch as you go instead of these seasons.
    along: bool = False
    # Movies and whole seasons: in 4K, from the 4K Radarr or Sonarr (for
    # roles that can ask for 4K).
    four_k: bool = False
    # Admins and request managers: ask for this profile (it's theirs, on
    # their My requests), approved at once.
    for_user_id: int | None = Field(default=None, gt=0)
    # Movies and TV, for admins, request managers and roles that can pick:
    # the Radarr or Sonarr, quality profile and folder (GET /requests/where).
    server_id: int | None = Field(default=None, gt=0)
    quality_profile_id: int | None = Field(default=None, gt=0)
    root_folder: str | None = Field(default=None, min_length=1, max_length=512)
    # Magazines: the name, as typed (the server trims it and cuts it to 120
    # characters). Podcasts: the title Search showed, to find it again in
    # Audiobookshelf's search (what's kept is read from there). YouTube
    # channels: its name, with or instead of ``link``.
    name: str | None = Field(default=None, min_length=1, max_length=200)
    # YouTube channels: the channel's address (youtube.com/@name,
    # /channel/UC…, /c/… or /user/…), checked, never opened.
    # As pasted: other alphabets come percent-encoded (youtube.LINK_MAX).
    link: str | None = Field(default=None, min_length=1, max_length=2048)
    # Subtitles: which language, for what, and what's wrong (SubtitlesAsk).
    subtitles: SubtitlesAsk | None = None


class SubtitlesAsk(BaseModel):
    """Subtitles: one language of a movie (with tmdb_id) or an episode (with
    tvdb_id, season and episode), missing, wrong or out of sync."""

    media: Literal["movie", "episode"]
    season: int | None = Field(default=None, ge=0, le=1000)
    episode: int | None = Field(default=None, ge=0, le=100000)
    # Bazarr's two-letter code (or three, where there's none).
    language: str = Field(min_length=2, max_length=8, pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2,4})?$")
    problem: Literal["missing", "wrong", "sync"]


class Decline(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


Provider = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")]


class BookRef(BaseModel):
    provider: Provider
    foreign_id: Ident


class NewBooks(BaseModel):
    """Many books in the same formats: all of an author's, or a series."""

    items: list[BookRef] = Field(min_length=1, max_length=books.MAX_BULK)
    formats: list[Format] = Field(min_length=1, max_length=2)
    # Asked for as this series (its id on a series page): names the batch.
    series: int | None = Field(default=None, gt=0, lt=2**31)
    # Admins and request managers: ask for this profile instead.
    for_user_id: int | None = Field(default=None, gt=0)


MusicId = Annotated[
    str, Field(pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
]
MAX_ALBUMS = music.MAX_AT_ONCE


class NewMusic(BaseModel):
    """An artist's albums at once: all of them on its page (albums left
    out) or the ones picked."""

    artist_id: MusicId
    albums: list[MusicId] | None = Field(default=None, min_length=1, max_length=MAX_ALBUMS)
    # Lidarr also gets the albums the artist puts out from now on.
    new_albums: bool = False
    # Admins and request managers: ask for this profile instead.
    for_user_id: int | None = Field(default=None, gt=0)
    # Admins, request managers and roles that can: the Lidarr, quality
    # profile and folder for every album.
    server_id: int | None = Field(default=None, gt=0)
    quality_profile_id: int | None = Field(default=None, gt=0)
    root_folder: str | None = Field(default=None, min_length=1, max_length=512)


class NotListed(BaseModel):
    """A book search can't find, by what someone knows about it."""

    title: str = Field(min_length=1, max_length=300)
    author: str = Field(min_length=1, max_length=200)
    formats: list[Format] = Field(min_length=1, max_length=2)
    series: str | None = Field(default=None, max_length=200)
    # A link to it, or its ISBN. Shown to admins; never opened.
    ref: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)


BatchId = Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")]


class BetterCopy(BaseModel):
    kind: Literal["movie", "tv"]
    tmdb_id: int | None = Field(default=None, gt=0)
    tvdb_id: int | None = Field(default=None, gt=0)
    # TV: the season, and the episodes to replace (none: every one there).
    season: int | None = Field(default=None, ge=0, le=1000)
    episodes: list[Annotated[int, Field(ge=0, le=10_000)]] = Field(default=[], max_length=500)
    reason: Literal["quality", "audio", "subtitles", "wrong", "other"]
    note: str | None = Field(default=None, max_length=1000)


def _problem(e: requesting.RequestProblem) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


def _names(db: Session, reqs: list[MediaRequest]) -> dict[int, str]:
    ids = (
        {r.user_id for r in reqs if r.user_id}
        | {r.decided_by_id for r in reqs if r.decided_by_id}
        | {r.made_by_id for r in reqs if r.made_by_id}
    )
    if not ids:
        return {}
    return {u.id: (u.display_name or u.username) for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _out(db: Session, reqs: list[MediaRequest], viewer: User | None = None) -> list[dict]:
    """Requests as ``viewer`` may see them. Admins see who else is waiting
    (``followers``). Everyone else never sees who asked for a request they
    only joined (``following``)."""
    names = _names(db, reqs)
    joined = followers.follower_ids(db, [r.id for r in reqs])
    labels = {
        b: now(books.batch_words(requesting.batch_requests(db, b)))
        for b in {r.batch for r in reqs if r.batch}
    }
    out = []
    # Where admins add YouTube channels by hand (Settings, Connections, YouTube channels).
    pinchflat = (
        youtube.pinchflat(db)
        if viewer is not None and viewer.can_manage and any(r.kind == KIND_YOUTUBE for r in reqs)
        else None
    )
    for r in reqs:
        row = requesting.request_out(r, names)
        row["batch_label"] = labels.get(r.batch)
        ids = joined.get(r.id, [])
        row["pinchflat"] = pinchflat if r.kind == KIND_YOUTUBE else None
        if viewer is not None and viewer.can_manage:
            row["followers"] = [n for n in _user_names(db, ids)]
        else:
            row["quality_profile_id"] = row["root_folder"] = None
            if viewer is not None and viewer.sees_others:
                row["followers"] = [n for n in _user_names(db, ids)]
        row["editable"] = viewer is not None and requesting.can_edit(r, viewer)
        row["following"] = viewer is not None and r.user_id != viewer.id and viewer.id in ids
        if viewer is not None and not viewer.sees_others and r.user_id != viewer.id:
            row["user"] = None
            row["user_id"] = None
            row["made_by"] = None
            if row["unlisted"]:
                # What the first person wrote is theirs.
                row["unlisted"] = {"waiting": row["unlisted"]["waiting"]}
        out.append(row)
    if viewer is not None:
        freeing.add_to_requests(db, viewer, out)
    along.add_to_requests(db, out)
    return out


def _user_names(db: Session, ids: list[int]) -> list[str]:
    if not ids:
        return []
    found = {u.id: (u.display_name or u.username) for u in db.scalars(select(User).where(User.id.in_(ids)))}
    return [found[i] for i in ids if i in found]


def _can_see(db: Session, req: MediaRequest, user: User) -> bool:
    if req.user_id == user.id or user.id in followers.follower_ids(db, [req.id]).get(req.id, []):
        return True
    return user.sees_others and not (req.explicit and _hides_explicit(user))


def _hides_explicit(user: User) -> bool:
    """Others' requests for podcasts marked explicit are hidden from it:
    its role hides those. Not from admins and request managers, who handle
    everyone's requests."""
    return user.hides_explicit_podcasts and not user.can_manage


def _shown_to(user: User):
    """The requests a role that sees everyone's is shown: without others'
    requests for podcasts marked explicit when it hides those (its own, and
    ones it joined, stay). None when nothing is hidden."""
    if not _hides_explicit(user):
        return None
    joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
    return or_(MediaRequest.explicit.is_(False), MediaRequest.user_id == user.id, MediaRequest.id.in_(joined))


def _get(db: Session, request_id: int) -> MediaRequest:
    req = db.get(MediaRequest, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail=tr("No such request."))
    return req


@router.get("/search")
def search(
    kind: Literal["movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "person"],
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    platform: str | None = Query(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$"),
    keep: bool = True,
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Movies, TV, books, games, comic runs, music (artists, then albums) or
    people matching q. For games, platform
    narrows it to one of Arcadarr's platforms. Each title says whether it's
    already yours (mine) and whether you can ask too, to hear when it's
    ready (joinable). People come from TMDB and need its key. A search that
    worked goes into your own recent searches, unless keep is false (the
    same results being read again, or search as you type, which keeps its
    words with POST /searches once they settle). Each source's answer is
    kept for a few minutes (search_cache), and each profile has a pace."""
    if not request.app.state.search_pace.allow(user.id):
        raise HTTPException(status_code=429, detail=tr("That's a lot of searches at once. Wait a moment."))
    # Kinds the profile's role can't ask for aren't searched (people are
    # for movies and TV).
    if kind == "person" and not {KIND_MOVIE, KIND_TV} & set(user.kinds):
        raise HTTPException(status_code=403, detail=tr("Your account can't ask for movies or TV shows."))
    if kind != "person" and kind not in user.kinds:
        raise HTTPException(status_code=403, detail=roles.cant_ask(kind))
    try:
        if kind == "person":
            found = people.search(db, q, regional.for_user(db, user))
        else:
            found = followers.mark(
                db, user, kind, requesting.search(db, kind, q, platform, admin=user.is_admin, user=user)
            )
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    if keep:
        searches.record(db, user, kind, q, platform, len(found))
    return found


def _mark_series(db: Session, user: User, found: list[dict]) -> None:
    followers.mark(db, user, "book", [b for s in found for b in s["books"] + s["extras"]])


@router.get("/search/series")
def search_series(
    q: str = Query(min_length=2, max_length=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """The series a book search is about (at most three, best first), by name
    or through a book of theirs, as /series/{id} gives them, and your
    ``limit`` for books. Asked apart from the books themselves, because it
    can take longer. None when Bindarr's book source doesn't know any, or
    can't say now."""
    found = requesting.find_series(db, q)
    _mark_series(db, user, found)
    return {"results": found, "limit": status_for(db, user, "book")}


@router.get("/series/{series_id}")
def series_page(
    series_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A book series: its main books in reading order (``books``) and its
    short stories, companions and box sets (``extras``), each format marked
    as on Search, with your ``limit`` for books."""
    try:
        page = requesting.series_page(db, series_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    _mark_series(db, user, [page])
    return page | {"limit": status_for(db, user, "book")}


@router.get("/search/tv/{tvdb_id}")
def one_show(
    tvdb_id: int,
    four_k: bool = Query(default=False),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A show's seasons and which can be requested (Discover's picker; with
    four_k, which can be requested in 4K)."""
    if tvdb_id < 1:
        raise HTTPException(status_code=422, detail=tr("Which show?"))
    try:
        if four_k:
            requesting.four_k_ready(db, user, KIND_TV)
            return requesting.show(db, tvdb_id, True)
        return followers.mark(db, user, "tv", [requesting.show(db, tvdb_id)])[0]
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.get("/discover")
def discover(
    kind: str | None = Query(default=None, pattern="^(movie|tv|book|music)$"),
    row: str | None = Query(default=None, pattern="^(trending|popular|anime)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Trending and Popular movies and TV from TMDB, books from Open
    Library (kind=book), or Popular albums from ListenBrainz (kind=music),
    minus what's on the server. Without kind: movies and TV. row=trending,
    popular or anime: only that row, so a page can show its first row sooner.
    ready is false until an admin adds a TMDB key (Bindarr, for books;
    Lidarr, for music). off: Popular albums are turned off."""
    if kind and kind not in user.kinds:
        # The role can't ask for these: no work for a row it wouldn't see.
        return {"ready": True, "rows": []}
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return followers.mark_rows(db, user, discover_rows(db, kind, row, regional.for_user(db, user)))


@router.get("/title/tvdb/{tvdb_id}")
def title_page_by_tvdb(
    tvdb_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A show's title page by its TVDB number, for requests (which keep
    that one). The same answer as /title/tv/{tmdb_id}."""
    try:
        item = titles.title_by_tvdb(db, tvdb_id, regional.for_user(db, user))
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return titles.add_4k(db, user, "tv", followers.mark(db, user, "tv", [item])[0])


@router.get("/title/tvdb/{tvdb_id}/season/{number}")
def season_episodes(
    tvdb_id: int = Path(gt=0, lt=2**31),
    number: int = Path(ge=0, le=1000),
    tmdb_id: int | None = Query(default=None, gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A season's episodes, each with its badge (available, downloading,
    unreleased, searching, pending or missing), whether it's free to ask
    for, and ``missing``: how many "Missing this season" would ask for.
    From Sonarr when it has the show, else TMDB (pass ``tmdb_id``)."""
    try:
        return episodes.season(db, user, tvdb_id, number, tmdb_id)
    except episodes.EpisodeProblem as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e


@router.get("/title/{kind}/{tmdb_id}")
def title_page(
    kind: Literal["movie", "tv"],
    tmdb_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A movie or show by its TMDB number: overview, year, runtime or
    seasons, genres, rating, trailer, cast and crew, and where it stands:
    state is available, partial (shows), requested or none; mine and
    joinable as on Search (per season for shows). Needs the TMDB key.
    four_k, for profiles that can ask for 4K: where it stands in 4K.
    In the person's language; where_to_watch: the services TMDB (from
    JustWatch) lists in their country, or null."""
    try:
        item = titles.title(db, kind, tmdb_id, regional.for_user(db, user))
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    item = freeing.add_to_title(db, user, kind, followers.mark(db, user, kind, [item])[0])
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return titles.add_4k(db, user, kind, item)


TRAILERS_PER_HOUR = 10
_trailers_lock = threading.Lock()


@router.post("/title/{kind}/{tmdb_id}/trailer/send")
def send_trailer(
    request: Request,
    kind: Literal["movie", "tv"],
    tmdb_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Send this title's trailer to your own phones as a phone alert; tapping
    it plays the trailer in the phone app. For the Apple TV, which can't play
    YouTube itself. Only the title's own trailer can be sent, to your own
    phones, at most 10 an hour."""
    try:
        item = titles.title(db, kind, tmdb_id)
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    if not item.get("trailer"):
        raise HTTPException(status_code=404, detail=tr("TMDB has no trailer for this one."))
    tokens = push.tokens_for(db, user)
    if not tokens:
        raise HTTPException(
            status_code=409,
            detail=tr(
                "Turn on phone alerts in the Requestarr phone app first (Me > Alerts), then try again."
            ),
        )
    sent: dict[int, deque] = request.app.state.__dict__.setdefault("trailers_sent", {})
    now = time.monotonic()
    with _trailers_lock:
        q = sent.setdefault(user.id, deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= TRAILERS_PER_HOUR:
            raise HTTPException(
                status_code=429, detail=tr("That's enough trailers sent for now. Try again in an hour.")
            )
        q.append(now)
    try:
        took = push.send(
            tokens, f"Trailer: {item['title']}"[:180], "Tap to watch it.", f"/trailer/{kind}/{tmdb_id}"
        )
    except push.PushError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    if not took:
        raise HTTPException(
            status_code=502, detail=tr("Expo didn't take it. Open the app on your phone and try again.")
        )
    return {"sent": took}


@router.get("/person/{person_id}")
def person_page(
    person_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A person by their TMDB number: photo, bio, and everything they were
    in or made, grouped (acting, directing, writing, other work) and newest
    first, each title marked available, partial, requested, none or
    unknown. Needs the TMDB key."""
    try:
        # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
        # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
        # at most an error's class name or an app's own short message (arr._why);
        # never a trace, and no httpx, database or file system error text.
        # codeql[py/stack-trace-exposure]
        return people.person(db, user, person_id)
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


@router.get("/book/{provider}/{foreign_id}")
def book_page(
    provider: Annotated[str, Path(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")],
    foreign_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[^\s/]+$")],
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """One book's page: cover, description, series, and each format's state,
    marked mine and joinable as on Search."""
    try:
        page = requesting.book_page(db, provider, foreign_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return followers.mark(db, user, "book", [page])[0]


@router.get("/author")
def author_page(
    name: str = Query(min_length=2, max_length=255),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """An author's books, grouped by series when Bindarr's source knows
    them, each format marked as on Search."""
    try:
        page = requesting.author_page(db, name)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    followers.mark(db, user, "book", [b for s in page["series"] for b in s["books"]] + page["books"])
    return page


ComicScope = Literal["run", "issue", "arc", "person"]


@router.get("/comic/{scope}/{comic_id}")
def comic_page(
    scope: ComicScope,
    comic_id: Annotated[int, Path(gt=0, lt=10**10)],
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A comic series run with every issue, an issue with who worked on it,
    a story arc with its issues, or a person with the runs they worked on
    (grouped by role). Each run, arc and issue says whether it's on the
    server, requested or missing, marked mine and joinable as on Search.
    From ComicVine, through Bindarr."""
    try:
        page = requesting.comic_page(db, scope, comic_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    if scope == "person":
        followers.mark(db, user, "comic", [r for g in page["groups"] for r in g["runs"]])
        return page
    followers.mark(db, user, "comic", [page] + page.get("issues", []))
    return page


@router.get("/music/artist/{artist_id}")
def music_artist(
    artist_id: MusicId, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """An artist and their albums, in groups by type (album, ep, single,
    live, compilation, other), newest first. Each album says whether it's
    on the server, requested or missing, marked mine and joinable as on
    Search. From Lidarr, or MusicBrainz for artists Lidarr doesn't have."""
    if KIND_MUSIC not in user.kinds:
        raise HTTPException(status_code=403, detail=roles.cant_ask(KIND_MUSIC))
    try:
        page = requesting.music_page(db, "artist", artist_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    followers.mark(db, user, KIND_MUSIC, [a for g in page["groups"] for a in g["albums"]])
    return page


@router.get("/music/album/{album_id}")
def music_album(
    album_id: MusicId, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """An album (a MusicBrainz release group) with its tracks and where it
    stands, marked mine and joinable as on Search."""
    if KIND_MUSIC not in user.kinds:
        raise HTTPException(status_code=403, detail=roles.cant_ask(KIND_MUSIC))
    try:
        page = requesting.music_page(db, "album", album_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    followers.mark(db, user, KIND_MUSIC, [page])
    return page


@router.get("/search/platforms")
def game_platforms(_: User = Depends(current_user), db: Session = Depends(get_session)) -> list[dict]:
    """The platforms games can be requested for (Arcadarr's), or none when
    Arcadarr isn't connected."""
    if not config.is_ready(config.get_config(db, "arcadarr")):
        return []
    try:
        return catalog.platform_list(db)
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.get("/requests/limits")
def my_limits(user: User = Depends(current_user), db: Session = Depends(get_session)) -> list[dict]:
    return all_status(db, user)


@router.get("/requests/better")
def better_choices(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    """What a better copy can be asked for, and how many this profile has
    left today (``left`` is null for no limit)."""
    return {"reasons": better.reasons(), **better.allowance(db, user)}


@router.post("/requests/better", status_code=201)
def ask_better(
    body: BetterCopy, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Ask for a better copy of a movie, or of a season's episodes, that's
    on the server. Waits on Approvals unless the profile auto-approves that
    kind; approving deletes the copy there and searches for another."""
    try:
        req = better.ask(db, user, body.model_dump())
    except better.BetterProblem as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], user)[0]


@router.get("/requests")
def list_requests(
    status: str | None = None,
    kind: Kind | None = None,
    mine: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Your own requests, and those you asked for too (following); admins,
    and roles that see everyone's, see everyone's unless mine=true."""
    stmt = select(MediaRequest).order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc()).limit(limit)
    if mine or not user.sees_others:
        joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
        stmt = stmt.where(or_(MediaRequest.user_id == user.id, MediaRequest.id.in_(joined)))
    elif (shown := _shown_to(user)) is not None:
        stmt = stmt.where(shown)
    if status:
        if status not in STATUSES:
            raise HTTPException(status_code=422, detail=tr("Unknown status."))
        stmt = stmt.where(MediaRequest.status == status)
    if kind:
        stmt = stmt.where(MediaRequest.kind == kind)
    return _out(db, list(db.scalars(stmt)), user)


# My requests' filter: which statuses each choice covers. "On its way" holds
# what an admin approved, including a send that failed and waits for a retry.
# "Declined" also holds what was removed from Radarr or Sonarr: not coming.
SHOW = {
    "waiting": (STATUS_PENDING,),
    "on_way": (STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_FAILED),
    "ready": (STATUS_AVAILABLE,),
    "declined": (STATUS_DECLINED, STATUS_REMOVED),
    "freed": (STATUS_FREED,),
}
SORT = {
    "new": (MediaRequest.created_at.desc(), MediaRequest.id.desc()),
    "old": (MediaRequest.created_at.asc(), MediaRequest.id.asc()),
    "title": (func.lower(MediaRequest.title).asc(), MediaRequest.id.asc()),
}


# --- live status badges -------------------------------------------------------------

LIVE_WAIT = 25  # seconds a page's question is held open at most
LIVE_STEP = 1.0  # how often a held question looks for a change
LIVE_CHECK = 5.0  # how often a held question checks its sign-in is still on
LIVE_IDS = 200


def _id_list(ids: str) -> list[int]:
    out: list[int] = []
    for part in ids.split(","):
        part = part.strip()
        if part.isdigit() and len(out) < LIVE_IDS:
            out.append(int(part))
    return out


def _badges(ids: list[int]) -> dict[str, dict]:
    if not ids:
        return {}
    with SessionLocal() as db:
        rows = db.scalars(select(MediaRequest).where(MediaRequest.id.in_(ids)))
        out = {}
        for r in rows:
            badge = progress.of(r)
            play = library.request_link(r, badge)
            out[str(r.id)] = {"status": r.status, "badge": library.with_place(badge, play), "play": play}
        return out


def _still_signed_in(request: Request) -> bool:
    """Whether whoever asked is still signed in: not signed out (here or
    from another device), turned off, or given a new password since."""
    with SessionLocal() as db:
        return user_from_request(request, db) is not None


@router.get("/live")
async def live(
    request: Request,
    since: int = Query(default=-1, ge=-1),
    ids: str = Query(default="", max_length=4000),
    wait: int = Query(default=LIVE_WAIT, ge=0, le=LIVE_WAIT),
    _: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Status badges as they change, for open pages. A page sends the open
    requests it shows (``ids``, comma-separated, up to 200) and the last
    ``version`` it saw. The answer comes as soon as anything changes, or
    after ``wait`` seconds with nothing new; then the page asks again with
    the new version. Each request comes back with its status and badge
    (nothing about who asked); one that's gone is left out.

    Nothing here asks Radarr, Sonarr, Bindarr or Arcadarr: the badges come
    from what Requestarr already knows (services/progress.py).

    A question held open ends with 401 once its sign-in has ended (signed
    out here or from another device): it's checked every LIVE_CHECK
    seconds, and again before an answer that waited."""
    wanted = _id_list(ids)
    # Don't hold a database connection while waiting.
    db.close()
    deadline = time.monotonic() + wait
    checked = time.monotonic()
    waited = False
    while progress.version() == since and time.monotonic() < deadline:
        await asyncio.sleep(LIVE_STEP)
        waited = True
        if time.monotonic() - checked >= LIVE_CHECK:
            if not await run_in_threadpool(_still_signed_in, request):
                raise HTTPException(status_code=401, detail=tr("Please sign in."))
            checked = time.monotonic()
    if waited and not await run_in_threadpool(_still_signed_in, request):
        raise HTTPException(status_code=401, detail=tr("Please sign in."))
    now = progress.version()
    return {"version": now, "requests": await run_in_threadpool(_badges, wanted)}


@router.get("/requests/mine")
def my_requests(
    show: Literal["all", "waiting", "on_way", "ready", "declined", "freed"] = "all",
    kind: Kind | None = None,
    sort: Literal["new", "old", "title"] = "new",
    whose: Literal["mine", "everyone"] = "mine",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Your own requests and the ones you asked for too, for everyone
    (admins included), filtered and sorted by the server, a page at a time.
    whose=everyone lists everyone's, with who asked, for admins and roles
    that see everyone's. ``total`` is how many match, ``all`` how many
    there are in all, and ``kinds`` the kinds there are any of, so the
    page offers only those."""
    if whose == "everyone" and not user.sees_others:
        raise HTTPException(status_code=403, detail=tr(roles.NOT_ALLOWED["see_others"]))
    joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
    yours = or_(MediaRequest.user_id == user.id, MediaRequest.id.in_(joined))
    if whose == "everyone":
        shown = _shown_to(user)
        yours = MediaRequest.id.is_not(None) if shown is None else shown
    match = [yours]
    if show != "all":
        match.append(MediaRequest.status.in_(SHOW[show]))
    if kind:
        match.append(MediaRequest.kind == kind)

    def count(*where) -> int:
        return db.scalar(select(func.count(MediaRequest.id)).where(*where)) or 0

    total = count(*match)
    everything = total if len(match) == 1 else count(yours)
    kinds = set(db.scalars(select(MediaRequest.kind).where(yours).distinct()))
    rows = db.scalars(select(MediaRequest).where(*match).order_by(*SORT[sort]).limit(limit).offset(offset))
    return {
        "requests": _out(db, list(rows), user),
        "total": total,
        "all": everything,
        "kinds": [k for k in KINDS if k in kinds],
    }


@router.get("/requests/people")
def request_people(user: User = Depends(require_manager), db: Session = Depends(get_session)) -> dict:
    """Who a request can be made for (admins and request managers), with
    the kinds their role can ask for and whether it can ask for 4K."""
    return {"people": requesting.people(db)}


@router.get("/requests/where")
def request_where(
    kind: Literal["movie", "tv", "music"],
    four_k: bool = False,
    server_id: int | None = Query(default=None, gt=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """For asking with picks (admins, request managers and roles that can
    pick): the Radarrs, Sonarrs or Lidarrs a movie, show or album can go to, and one's
    quality profiles and folders (the default server's without
    ``server_id``)."""
    try:
        return requesting.where_choices(db, user, kind, four_k, server_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e


def _asker(db: Session, user: User, for_user_id: int | None) -> tuple[User, User | None]:
    """Who a request is for, and who made it for them: admins and request
    managers can ask for another profile. Asking "for" yourself is just
    asking."""
    if for_user_id is None or for_user_id == user.id:
        return user, None
    if not user.can_manage:
        raise HTTPException(
            status_code=403, detail=tr("Only admins and request managers can ask for someone else.")
        )
    asker = db.get(User, for_user_id)
    if asker is None or not asker.is_active:
        raise HTTPException(status_code=404, detail=tr("That user is gone. Reload the page."))
    return asker, user


@router.post("/requests", status_code=201)
def make_request(
    body: NewRequest, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    asker, made_by = _asker(db, user, body.for_user_id)
    try:
        picked = requesting.pick_where(
            db, user, body.kind, body.four_k, body.server_id, body.quality_profile_id, body.root_folder
        )
        req = requesting.create(
            db,
            asker,
            body.kind,
            tmdb_id=body.tmdb_id,
            tvdb_id=body.tvdb_id,
            seasons=body.seasons,
            provider=body.provider,
            foreign_id=body.foreign_id,
            formats=body.formats,
            platform=body.platform,
            picks=body.episodes,
            missing=body.missing,
            along=body.along,
            four_k=body.four_k,
            made_by=made_by,
            picked=picked,
            name=body.name if body.kind in ("magazine", "podcast", "youtube") else None,
            link=body.link if body.kind == "youtube" else None,
            subtitles=body.subtitles.model_dump() if body.kind == "subtitles" and body.subtitles else None,
        )
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], user)[0]


@router.post("/requests/books", status_code=201)
def make_book_requests(
    body: NewBooks, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Ask for many books at once. Books already on the server or yours are
    skipped (named in ``skipped``); books someone else asked for are joined.
    Every new book and format counts against the limit: if they don't all
    fit, nothing is asked for. With ``for_user_id`` (admins and request
    managers), they're that person's, approved at once and not stopped by
    their limit."""
    asker, made_by = _asker(db, user, body.for_user_id)
    try:
        result = requesting.create_books(
            db, asker, [(i.provider, i.foreign_id) for i in body.items], body.formats, body.series, made_by
        )
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return {
        "requests": _out(db, result["requests"], user),
        "joined": result["joined"],
        "skipped": result["skipped"][: books.MAX_BULK],
        "unknown": result["unknown"],
    }


@router.post("/requests/music", status_code=201)
def make_music_requests(
    body: NewMusic, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Ask for an artist's albums at once: one request per album, in one
    batch named for the artist. Albums already on the server or yours are
    skipped (named in ``skipped``); ones someone else asked for are joined.
    Every new album counts against the Music limit: if they don't all fit,
    nothing is asked for. ``new_albums`` has Lidarr get the artist's new
    albums too. With ``for_user_id`` (admins and request managers), they're
    that person's, approved at once and not stopped by their limit."""
    asker, made_by = _asker(db, user, body.for_user_id)
    try:
        picked = requesting.pick_where(
            db, user, KIND_MUSIC, False, body.server_id, body.quality_profile_id, body.root_folder
        )
        result = requesting.create_music(
            db, asker, body.artist_id, body.albums, body.new_albums, made_by, picked
        )
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return {
        "requests": _out(db, result["requests"], user),
        "joined": result["joined"],
        "skipped": result["skipped"][:MAX_ALBUMS],
    }


@router.post("/requests/unlisted", status_code=201)
def ask_for_unlisted(
    body: NotListed, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Ask for a book search can't find. It waits for an admin, always."""
    try:
        req = unlisted.create(db, user, **body.model_dump())
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], user)[0]


@router.post("/requests/{request_id}/match")
def match(
    request_id: int, body: BookRef, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> dict:
    """An unlisted book is this one: it becomes a normal request for it, for
    the same person, and goes to Bindarr."""
    try:
        req = unlisted.match(db, _get(db, request_id), admin, body.provider, body.foreign_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], admin)[0]


@router.post("/requests/batch/{batch}/approve")
def approve_batch(
    batch: BatchId, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> list[dict]:
    """Approve every waiting or failed book asked for together."""
    reqs = requesting.batch_requests(db, batch)
    if not reqs:
        raise HTTPException(status_code=404, detail=tr("No such requests."))
    try:
        done = requesting.approve_many(db, reqs, admin)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, done, admin)


@router.post("/requests/batch/{batch}/decline")
def decline_batch(
    batch: BatchId, body: Decline, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> list[dict]:
    reqs = requesting.batch_requests(db, batch)
    if not reqs:
        raise HTTPException(status_code=404, detail=tr("No such requests."))
    try:
        done = requesting.decline_many(db, reqs, admin, body.reason)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, done, admin)


@router.get("/requests/{request_id}")
def get_request(
    request_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    req = _get(db, request_id)
    if not _can_see(db, req, user):
        raise HTTPException(status_code=404, detail=tr("No such request."))
    return _out(db, [req], user)[0]


class RequestEdit(BaseModel):
    seasons: list[int] | None = Field(default=None, max_length=200)
    # Requests for single episodes: which ones, within its seasons.
    episodes: EpisodePicks | None = None
    # Admins and request managers; null goes back to the one on Settings.
    quality_profile_id: int | None = None
    root_folder: str | None = Field(default=None, max_length=512)
    # Admins and request managers: the Radarr or Sonarr; null lets the rules
    # (or the default server) decide.
    server_id: int | None = Field(default=None, gt=0)


@router.get("/requests/{request_id}/edit")
def edit_choices(
    request_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """What can be changed on a request that waits: its seasons, and for
    admins and request managers Radarr's or Sonarr's profiles and folders."""
    req = _get(db, request_id)
    if not _can_see(db, req, user):
        raise HTTPException(status_code=404, detail=tr("No such request."))
    try:
        return requesting.edit_choices(db, req, user)
    except requesting.RequestProblem as e:
        raise _problem(e) from e


@router.patch("/requests/{request_id}")
def edit_request(
    request_id: int, body: RequestEdit, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    req = _get(db, request_id)
    if not _can_see(db, req, user):
        raise HTTPException(status_code=404, detail=tr("No such request."))
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    try:
        req = requesting.edit(db, req, user, changes)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, [req], user)[0]


@router.post("/requests/{request_id}/approve")
def approve(
    request_id: int, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> dict:
    try:
        req = requesting.approve(db, _get(db, request_id), admin)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
    # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
    # at most an error's class name or an app's own short message (arr._why);
    # never a trace, and no httpx, database or file system error text.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], admin)[0]


@router.post("/requests/{request_id}/done")
def mark_done(
    request_id: int, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> dict:
    """A YouTube channel someone added by hand (in Pinchflat, say): it's ready."""
    try:
        req = requesting.mark_done(db, _get(db, request_id), admin)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    # Reviewed: the only errors here are mark_done's own two sentences.
    # codeql[py/stack-trace-exposure]
    return _out(db, [req], admin)[0]


@router.post("/requests/{request_id}/decline")
def decline(
    request_id: int, body: Decline, admin: User = Depends(require_manager), db: Session = Depends(get_session)
) -> dict:
    try:
        req = requesting.decline(db, _get(db, request_id), admin, body.reason)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, [req], admin)[0]


@router.delete("/requests/{request_id}", status_code=204)
def cancel(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)) -> None:
    """Take a request back. People can cancel their own while it waits for
    approval; if others asked for it too, the first of them takes it over
    instead. Admins and request managers can remove any. Nothing is removed
    from Radarr, Sonarr, Bindarr or Arcadarr."""
    req = _get(db, request_id)
    if not user.can_manage:
        if req.user_id != user.id:
            raise HTTPException(status_code=404, detail=tr("No such request."))
        if req.status != STATUS_PENDING:
            raise HTTPException(
                status_code=409, detail=tr("Only requests still waiting for approval can be cancelled.")
            )
        if followers.hand_over(db, req):
            unlisted.handed_over(db, req)
            return
    was_unlisted = bool(req.unlisted)
    if req.redo:
        better.closed(db, req, "The better copy was cancelled.", user)
    db.delete(req)
    db.commit()
    if was_unlisted:
        unlisted.refresh(db)


@router.delete("/requests/{request_id}/follow", status_code=204)
def stop_following(
    request_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> None:
    """Stop hearing about a request you asked for after someone else did."""
    req = _get(db, request_id)
    if not followers.leave(db, user, req):
        raise HTTPException(status_code=404, detail=tr("You're not following that request."))
