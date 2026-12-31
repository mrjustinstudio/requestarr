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

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from ..models import OPEN_STATUSES, MediaRequest, RequestFollower, User
from ..saving import add_once
from . import library, progress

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
        # Already following (or joining this moment, from a second click) adds nothing.
        if add_once(db, RequestFollower, request_id=req.id, user_id=user.id):
            joined.append(req)
    if not joined:
        raise AlreadyYours()
    db.commit()
    for req in joined:
        log.info("Request %s: user %s asked for it too", req.id, user.id)
    return joined[0]


def join_quietly(db: Session, user: User, reqs: list[MediaRequest]) -> None:
    """Join what isn't already yours; nothing to say if all of it is."""
    try:
        join(db, user, reqs)
    except AlreadyYours:
        pass


def leave(db: Session, user: User, req: MediaRequest) -> bool:
    # A delete that finds nothing is fine, so two clicks at once can't clash.
    gone = db.execute(
        delete(RequestFollower).where(
            RequestFollower.request_id == req.id, RequestFollower.user_id == user.id
        )
    )
    if not gone.rowcount:
        db.rollback()
        return False
    db.commit()
    log.info("Request %s: user %s stopped following it", req.id, user.id)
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
    log.info("Request %s: user %s took it back; user %s has it now", req.id, old, req.user_id)
    return True


# --- marking search and Discover results -----------------------------------------


def _keys(req: MediaRequest) -> list[tuple]:
    """What a request covers, in the same terms as a search result."""
    if req.kind == "movie":
        return [("movie", req.tmdb_id)]
    if req.kind == "tv":
        # Whole seasons, and single episodes as (tv, show, season, episode).
        return [("tv", req.tvdb_id, n) for n in req.full_seasons] + [
            ("tv", req.tvdb_id, n, e) for n, eps in sorted(req.episode_map.items()) for e in eps
        ]
    if req.kind == "book":
        return [("book", req.provider, req.foreign_id, f) for f in req.format_list]
    if req.kind == "game":
        return [("game", req.provider, req.foreign_id, req.platform)]
    if req.kind == "comic":
        return [("comic", req.foreign_id)]
    if req.kind == "music":
        return [("music", req.foreign_id)]
    if req.kind == "manga":
        return [("manga", req.foreign_id)]
    if req.kind in ("magazine", "podcast", "youtube", "subtitles"):
        return [(req.kind, req.foreign_id)]
    return []


def _whole(key: tuple) -> tuple:
    """A request key without its season or format: the card it belongs to."""
    return key[:2] if key[0] == "tv" else key[:3] if key[0] == "book" else key


def mark(db: Session, user: User, kind: str, items: list[dict]) -> list[dict]:
    """Say on each result whether it's already yours (``mine``: you asked
    or joined) and whether you can join someone else's request for it
    (``joinable``). For shows that's per season, for books per format.
    Never says who asked.

    Each result also gets its status badge (``badge``, services/progress.py)
    and ``request_ids``, the open requests behind it, so a page can follow
    them on /api/live."""
    if not items:
        return items
    asked: dict[tuple, set[int]] = {}
    reqs: dict[int, MediaRequest] = {}
    by_card: dict[tuple, list[MediaRequest]] = {}
    stmt = select(MediaRequest).where(MediaRequest.kind == kind, MediaRequest.status.in_(OPEN_STATUSES))
    for req in db.scalars(stmt):
        reqs[req.id] = req
        cards = set()
        for key in _keys(req):
            # A better copy only shows on the badge: it's nobody's to join.
            if not req.redo:
                asked.setdefault(key, set()).add(req.id)
            cards.add(_whole(key))
        for card in cards:
            by_card.setdefault(card, []).append(req)
    mine = mine_ids(db, user)

    def flags(target: dict, key: tuple) -> None:
        ids = asked.get(key, set())
        target["mine"] = bool(ids & mine)
        target["joinable"] = bool(ids) and not target["mine"]

    def badge(item: dict, card: tuple, some_here: bool = False, formats: list[str] | None = None) -> None:
        found = by_card.get(card, [])
        waiting = item.pop("waiting", None)
        item["badge"] = progress.item_badge(item.get("state"), found, some_here=some_here, waiting=waiting)
        item["request_ids"] = [r.id for r in found]
        here = item.get("state") == "available" or some_here
        # An album row already knows its link (found by its releases too).
        item["play"] = (item.get("play") or library.link_for(kind, item, formats=formats)) if here else None
        item["badge"] = library.with_place(item["badge"], item["play"])

    for item in items:
        if kind == "movie":
            flags(item, ("movie", item.get("tmdb_id")))
            badge(item, ("movie", item.get("tmdb_id")))
        elif kind == "tv":
            for s in item.get("seasons") or []:
                flags(s, ("tv", item.get("tvdb_id"), s["number"]))
            seasons = item.get("seasons") or []
            item["mine"] = any(s["mine"] for s in seasons)
            item["joinable"] = any(s["joinable"] for s in seasons)
            here = any(s.get("state") == "available" or s.get("complete") for s in seasons)
            badge(item, ("tv", item.get("tvdb_id")), some_here=here)
        elif kind == "book":
            for f in item.get("formats") or []:
                flags(f, ("book", item.get("provider"), item.get("foreign_id"), f["format"]))
            formats = item.get("formats") or []
            item["mine"] = any(f["mine"] for f in formats)
            item["joinable"] = any(f["joinable"] for f in formats)
            there = [f["format"] for f in formats if f.get("state") == "available" or f.get("available")]
            badge(
                item,
                ("book", item.get("provider"), item.get("foreign_id")),
                some_here=bool(there),
                formats=there,
            )
        elif kind == "game":
            key = ("game", item.get("provider"), item.get("foreign_id"), item.get("platform"))
            flags(item, key)
            badge(item, key)
        elif kind == "comic":
            # A run, an arc or an issue (``target`` is ComicVine's id).
            flags(item, ("comic", item.get("target")))
            badge(item, ("comic", item.get("target")))
        elif kind in ("manga", "magazine", "podcast"):
            key = (kind, item.get("foreign_id"))
            flags(item, key)
            badge(item, key)
        elif kind == "music" and item.get("scope") == "album":
            # Artists have no requests of their own: their albums do.
            key = ("music", item.get("foreign_id"))
            flags(item, key)
            badge(item, key)
    return items


def mark_rows(db: Session, user: User, reply: dict) -> dict:
    """mark() for each of Discover's rows. Rows of kinds the profile's role
    can't ask for are left out."""
    allowed = set(user.kinds)
    rows = []
    for row in reply.get("rows") or []:
        kind = row.get("kind") or row["id"].split("-")[1]
        if kind not in allowed:
            continue
        mark(db, user, kind, row.get("items") or [])
        rows.append(row)
    if "rows" in reply:
        reply["rows"] = rows
    return reply
