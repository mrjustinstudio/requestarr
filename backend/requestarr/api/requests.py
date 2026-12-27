"""Requests: search, ask for something, see your requests; admins approve or
decline. Also how much of each limit the signed-in profile has left."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..auth import current_user, require_admin
from ..db import get_session
from ..limits import all_status, status_for
from ..models import (
    KINDS,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REMOVED,
    STATUSES,
    MediaRequest,
    RequestFollower,
    User,
)
from ..services import (
    books,
    catalog,
    config,
    followers,
    people,
    push,
    requesting,
    searches,
    titles,
    unlisted,
)
from ..services.arr import ArrError
from ..services.discover import rows as discover_rows

router = APIRouter(tags=["requests"])

Kind = Literal["movie", "tv", "book", "game", "comic"]
Format = Literal["ebook", "audiobook"]
Ident = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\s]+$")]


class NewRequest(BaseModel):
    kind: Kind
    # Movies and TV.
    tmdb_id: int | None = Field(default=None, gt=0)
    tvdb_id: int | None = Field(default=None, gt=0)
    seasons: list[int] = Field(default=[], max_length=100)
    # Books, games and comics: the provider and id from a search result
    # (comics: "comicvine" and 4050-… a run, 4045-… a story arc, 4000-… an issue).
    provider: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")
    foreign_id: Ident | None = None
    formats: list[Format] = Field(default=[], max_length=2)
    platform: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")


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


def _problem(e: requesting.RequestProblem) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


def _names(db: Session, reqs: list[MediaRequest]) -> dict[int, str]:
    ids = {r.user_id for r in reqs if r.user_id} | {r.decided_by_id for r in reqs if r.decided_by_id}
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
        b: books.batch_label(requesting.batch_requests(db, b)) for b in {r.batch for r in reqs if r.batch}
    }
    out = []
    for r in reqs:
        row = requesting.request_out(r, names)
        row["batch_label"] = labels.get(r.batch)
        ids = joined.get(r.id, [])
        if viewer is not None and viewer.is_admin:
            row["followers"] = [n for n in _user_names(db, ids)]
        row["following"] = viewer is not None and r.user_id != viewer.id and viewer.id in ids
        if viewer is not None and not viewer.is_admin and r.user_id != viewer.id:
            row["user"] = None
            row["user_id"] = None
            if row["unlisted"]:
                # What the first person wrote is theirs.
                row["unlisted"] = {"waiting": row["unlisted"]["waiting"]}
        out.append(row)
    return out


def _user_names(db: Session, ids: list[int]) -> list[str]:
    if not ids:
        return []
    found = {u.id: (u.display_name or u.username) for u in db.scalars(select(User).where(User.id.in_(ids)))}
    return [found[i] for i in ids if i in found]


def _can_see(db: Session, req: MediaRequest, user: User) -> bool:
    if user.is_admin or req.user_id == user.id:
        return True
    return user.id in followers.follower_ids(db, [req.id]).get(req.id, [])


def _get(db: Session, request_id: int) -> MediaRequest:
    req = db.get(MediaRequest, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="No such request.")
    return req


@router.get("/search")
def search(
    kind: Literal["movie", "tv", "book", "game", "comic", "person"],
    q: str = Query(min_length=1, max_length=200),
    platform: str | None = Query(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$"),
    keep: bool = True,
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Movies, TV, books, games, comic runs or people matching q. For games, platform
    narrows it to one of Arcadarr's platforms. Each title says whether it's
    already yours (mine) and whether you can ask too, to hear when it's
    ready (joinable). People come from TMDB and need its key. A search that
    worked goes into your own recent searches, unless keep is false (the
    same results being read again)."""
    try:
        if kind == "person":
            found = people.search(db, q)
        else:
            found = followers.mark(db, user, kind, requesting.search(db, kind, q, platform))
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
def one_show(tvdb_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    """A show's seasons and which can be requested (Discover's picker)."""
    if tvdb_id < 1:
        raise HTTPException(status_code=422, detail="Which show?")
    try:
        return followers.mark(db, user, "tv", [requesting.show(db, tvdb_id)])[0]
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.get("/discover")
def discover(
    kind: str | None = Query(default=None, pattern="^(movie|tv|book)$"),
    row: str | None = Query(default=None, pattern="^(trending|popular)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Trending and Popular movies and TV from TMDB, or books from Open
    Library (kind=book), minus what's on the server. Without kind: movies
    and TV. row=trending or popular: only that row, so a page can show its
    first row sooner. ready is false until an admin adds a TMDB key
    (Bindarr, for books)."""
    return followers.mark_rows(db, user, discover_rows(db, kind, row))


@router.get("/title/tvdb/{tvdb_id}")
def title_page_by_tvdb(
    tvdb_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A show's title page by its TVDB number, for requests (which keep
    that one). The same answer as /title/tv/{tmdb_id}."""
    try:
        item = titles.title_by_tvdb(db, tvdb_id)
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return followers.mark(db, user, "tv", [item])[0]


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
    joinable as on Search (per season for shows). Needs the TMDB key."""
    try:
        item = titles.title(db, kind, tmdb_id)
    except titles.TitleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return followers.mark(db, user, kind, [item])[0]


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
        raise HTTPException(status_code=404, detail="TMDB has no trailer for this one.")
    tokens = push.tokens_for(db, user)
    if not tokens:
        raise HTTPException(
            status_code=409,
            detail="Turn on phone alerts in the Requestarr phone app first (Me > Alerts), then try again.",
        )
    sent: dict[int, deque] = request.app.state.__dict__.setdefault("trailers_sent", {})
    now = time.monotonic()
    with _trailers_lock:
        q = sent.setdefault(user.id, deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= TRAILERS_PER_HOUR:
            raise HTTPException(
                status_code=429, detail="That's enough trailers sent for now. Try again in an hour."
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
            status_code=502, detail="Expo didn't take it. Open the app on your phone and try again."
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


@router.get("/requests")
def list_requests(
    status: str | None = None,
    mine: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Your own requests, and those you asked for too (following); admins
    see everyone's unless mine=true."""
    stmt = select(MediaRequest).order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc()).limit(limit)
    if mine or not user.is_admin:
        joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
        stmt = stmt.where(or_(MediaRequest.user_id == user.id, MediaRequest.id.in_(joined)))
    if status:
        if status not in STATUSES:
            raise HTTPException(status_code=422, detail="Unknown status.")
        stmt = stmt.where(MediaRequest.status == status)
    return _out(db, list(db.scalars(stmt)), user)


# My requests' filter: which statuses each choice covers. "On its way" holds
# what an admin approved, including a send that failed and waits for a retry.
# "Declined" also holds what was removed from Radarr or Sonarr: not coming.
SHOW = {
    "waiting": (STATUS_PENDING,),
    "on_way": (STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_FAILED),
    "ready": (STATUS_AVAILABLE,),
    "declined": (STATUS_DECLINED, STATUS_REMOVED),
}
SORT = {
    "new": (MediaRequest.created_at.desc(), MediaRequest.id.desc()),
    "old": (MediaRequest.created_at.asc(), MediaRequest.id.asc()),
    "title": (func.lower(MediaRequest.title).asc(), MediaRequest.id.asc()),
}


@router.get("/requests/mine")
def my_requests(
    show: Literal["all", "waiting", "on_way", "ready", "declined"] = "all",
    kind: Kind | None = None,
    sort: Literal["new", "old", "title"] = "new",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Your own requests and the ones you asked for too, for everyone
    (admins included), filtered and sorted by the server, a page at a time.
    ``total`` is how many match, ``all`` how many you have in all, and
    ``kinds`` the kinds you have any of, so the page offers only those."""
    joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
    yours = or_(MediaRequest.user_id == user.id, MediaRequest.id.in_(joined))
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


@router.post("/requests", status_code=201)
def make_request(
    body: NewRequest, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    try:
        req = requesting.create(
            db,
            user,
            body.kind,
            tmdb_id=body.tmdb_id,
            tvdb_id=body.tvdb_id,
            seasons=body.seasons,
            provider=body.provider,
            foreign_id=body.foreign_id,
            formats=body.formats,
            platform=body.platform,
        )
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, [req], user)[0]


@router.post("/requests/books", status_code=201)
def make_book_requests(
    body: NewBooks, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Ask for many books at once. Books already on the server or yours are
    skipped (named in ``skipped``); books someone else asked for are joined.
    Every new book and format counts against the limit: if they don't all
    fit, nothing is asked for."""
    try:
        result = requesting.create_books(
            db, user, [(i.provider, i.foreign_id) for i in body.items], body.formats, body.series
        )
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return {
        "requests": _out(db, result["requests"], user),
        "joined": result["joined"],
        "skipped": result["skipped"][: books.MAX_BULK],
        "unknown": result["unknown"],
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
    return _out(db, [req], user)[0]


@router.post("/requests/{request_id}/match")
def match(
    request_id: int, body: BookRef, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """An unlisted book is this one: it becomes a normal request for it, for
    the same person, and goes to Bindarr."""
    try:
        req = unlisted.match(db, _get(db, request_id), admin, body.provider, body.foreign_id)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, [req], admin)[0]


@router.post("/requests/batch/{batch}/approve")
def approve_batch(
    batch: BatchId, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> list[dict]:
    """Approve every waiting or failed book asked for together."""
    reqs = requesting.batch_requests(db, batch)
    if not reqs:
        raise HTTPException(status_code=404, detail="No such requests.")
    try:
        done = requesting.approve_many(db, reqs, admin)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, done, admin)


@router.post("/requests/batch/{batch}/decline")
def decline_batch(
    batch: BatchId, body: Decline, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> list[dict]:
    reqs = requesting.batch_requests(db, batch)
    if not reqs:
        raise HTTPException(status_code=404, detail="No such requests.")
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
        raise HTTPException(status_code=404, detail="No such request.")
    return _out(db, [req], user)[0]


@router.post("/requests/{request_id}/approve")
def approve(
    request_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    try:
        req = requesting.approve(db, _get(db, request_id), admin)
    except requesting.RequestProblem as e:
        raise _problem(e) from e
    return _out(db, [req], admin)[0]


@router.post("/requests/{request_id}/decline")
def decline(
    request_id: int, body: Decline, admin: User = Depends(require_admin), db: Session = Depends(get_session)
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
    instead. Admins can remove any. Nothing is removed from Radarr, Sonarr,
    Bindarr or Arcadarr."""
    req = _get(db, request_id)
    if not user.is_admin:
        if req.user_id != user.id:
            raise HTTPException(status_code=404, detail="No such request.")
        if req.status != STATUS_PENDING:
            raise HTTPException(
                status_code=409, detail="Only requests still waiting for approval can be cancelled."
            )
        if followers.hand_over(db, req):
            unlisted.handed_over(db, req)
            return
    was_unlisted = bool(req.unlisted)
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
        raise HTTPException(status_code=404, detail="You're not following that request.")
