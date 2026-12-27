"""More than one person per request.

Asking for something someone already asked for (and that isn't on the
server yet) adds you to their request instead of being turned away: you
get its approved, found and ready alerts too, and it shows on your My
requests. Joining uses none of your limit.

Nobody sees who else asked: not the person who asked first, not the
people who joined. Admins see the names on Approvals, to know how many
people are waiting.
"""

from __future__ import annotations

import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import OPEN_STATUSES, MediaRequest, RequestFollower, User

log = logging.getLogger(__name__)


class AlreadyYours(Exception):
    """Everything asked for is already yours (asked or joined)."""


def mine_ids(db: Session, user: User | None) -> set[int]:
    """The open requests ``user`` asked for or joined."""
    if user is None:
        return set()
    joined = select(RequestFollower.request_id).where(RequestFollower.user_id == user.id)
    stmt = select(MediaRequest.id).where(
        MediaRequest.status.in_(OPEN_STATUSES),
        or_(MediaRequest.user_id == user.id, MediaRequest.id.in_(joined)),
    )
    return set(db.scalars(stmt))


def follower_ids(db: Session, request_ids: list[int]) -> dict[int, list[int]]:
    """Request id -> the user ids that joined it, earliest first."""
    if not request_ids:
        return {}
    out: dict[int, list[int]] = {}
    stmt = (
        select(RequestFollower.request_id, RequestFollower.user_id)
        .where(RequestFollower.request_id.in_(request_ids))
        .order_by(RequestFollower.created_at, RequestFollower.id)
    )
    for request_id, user_id in db.execute(stmt):
        out.setdefault(request_id, []).append(user_id)
    return out


def followers(db: Session, req: MediaRequest) -> list[User]:
    ids = follower_ids(db, [req.id]).get(req.id, [])
    return [u for u in (db.get(User, i) for i in ids) if u is not None]


def join(db: Session, user: User, reqs: list[MediaRequest]) -> MediaRequest:
    """Add ``user`` to each request that isn't already theirs. Returns the
    first one joined. Raises AlreadyYours when every one already is."""
    joined: list[MediaRequest] = []
    for req in reqs:
        if req.user_id == user.id:
            continue
        if db.scalar(
            select(RequestFollower.id).where(
                RequestFollower.request_id == req.id, RequestFollower.user_id == user.id
            )
        ):
            continue
        db.add(RequestFollower(request_id=req.id, user_id=user.id))
        joined.append(req)
    if not joined:
        raise AlreadyYours()
    db.commit()
    for req in joined:
        log.info("Request %s: profile %s asked for it too", req.id, user.id)
    return joined[0]


def join_quietly(db: Session, user: User, reqs: list[MediaRequest]) -> None:
    """Join what isn't already yours; nothing to say if all of it is."""
    try:
        join(db, user, reqs)
    except AlreadyYours:
        pass


def leave(db: Session, user: User, req: MediaRequest) -> bool:
    row = db.scalar(
        select(RequestFollower).where(
            RequestFollower.request_id == req.id, RequestFollower.user_id == user.id
        )
    )
    if row is None:
        return False
    db.delete(row)
    db.commit()
    log.info("Request %s: profile %s stopped following it", req.id, user.id)
    return True


def hand_over(db: Session, req: MediaRequest) -> bool:
    """The person who asked takes it back: the first person who joined takes
    it over, so the others still hear. False when nobody joined."""
    row = db.scalar(
        select(RequestFollower)
        .where(RequestFollower.request_id == req.id)
        .order_by(RequestFollower.created_at, RequestFollower.id)
        .limit(1)
    )
    if row is None:
        return False
    old = req.user_id
    req.user_id = row.user_id
    db.delete(row)
    db.commit()
    log.info("Request %s: profile %s took it back; profile %s has it now", req.id, old, req.user_id)
    return True


# --- marking search and Discover results -----------------------------------------


def _keys(req: MediaRequest) -> list[tuple]:
    """What a request covers, in the same terms as a search result."""
    if req.kind == "movie":
        return [("movie", req.tmdb_id)]
    if req.kind == "tv":
        return [("tv", req.tvdb_id, n) for n in req.season_list]
    if req.kind == "book":
        return [("book", req.provider, req.foreign_id, f) for f in req.format_list]
    if req.kind == "game":
        return [("game", req.provider, req.foreign_id, req.platform)]
    if req.kind == "comic":
        return [("comic", req.foreign_id)]
    return []


def mark(db: Session, user: User, kind: str, items: list[dict]) -> list[dict]:
    """Say on each result whether it's already yours (``mine``: you asked
    or joined) and whether you can join someone else's request for it
    (``joinable``). For shows that's per season, for books per format.
    Never says who asked."""
    if not items:
        return items
    asked: dict[tuple, set[int]] = {}
    stmt = select(MediaRequest).where(MediaRequest.kind == kind, MediaRequest.status.in_(OPEN_STATUSES))
    for req in db.scalars(stmt):
        for key in _keys(req):
            asked.setdefault(key, set()).add(req.id)
    mine = mine_ids(db, user)

    def flags(target: dict, key: tuple) -> None:
        ids = asked.get(key, set())
        target["mine"] = bool(ids & mine)
        target["joinable"] = bool(ids) and not target["mine"]

    for item in items:
        if kind == "movie":
            flags(item, ("movie", item.get("tmdb_id")))
        elif kind == "tv":
            for s in item.get("seasons") or []:
                flags(s, ("tv", item.get("tvdb_id"), s["number"]))
            seasons = item.get("seasons") or []
            item["mine"] = any(s["mine"] for s in seasons)
            item["joinable"] = any(s["joinable"] for s in seasons)
        elif kind == "book":
            for f in item.get("formats") or []:
                flags(f, ("book", item.get("provider"), item.get("foreign_id"), f["format"]))
            formats = item.get("formats") or []
            item["mine"] = any(f["mine"] for f in formats)
            item["joinable"] = any(f["joinable"] for f in formats)
        elif kind == "game":
            flags(item, ("game", item.get("provider"), item.get("foreign_id"), item.get("platform")))
        elif kind == "comic":
            # A run, an arc or an issue (``target`` is ComicVine's id).
            flags(item, ("comic", item.get("target")))
    return items


def mark_rows(db: Session, user: User, reply: dict) -> dict:
    """mark() for each of Discover's rows."""
    for row in reply.get("rows") or []:
        kind = row.get("kind") or row["id"].split("-")[1]
        mark(db, user, kind, row.get("items") or [])
    return reply
