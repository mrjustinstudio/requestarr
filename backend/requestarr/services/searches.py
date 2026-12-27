"""Recent searches: each profile's own last searches, so nobody has to
remember what they already looked for. Private: only that profile ever gets
them back, and the words never go into a log."""

from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import RecentSearch, User, utcnow
from . import catalog
from .arr import ArrError

log = logging.getLogger(__name__)

KEEP = 20


def _platform_name(db: Session, slug: str | None) -> str | None:
    if slug is None:
        return None
    try:
        # The search just asked for these, so they're remembered.
        return next((p["name"] for p in catalog.platform_list(db) if p["slug"] == slug), None)
    except ArrError:
        return None


def record(db: Session, user: User, kind: str, words: str, platform: str | None, found: int) -> None:
    """Keep a search that was run. The same words in the same kind move to
    the top instead of being listed twice. Never gets in the way of the
    search itself: when it can't be saved, it just isn't."""
    words = " ".join(words.split())
    if not words:
        return
    key = words.casefold()[:400]
    platform = platform if kind == "game" else None
    name = _platform_name(db, platform)
    try:
        row = db.scalar(
            select(RecentSearch).where(
                RecentSearch.user_id == user.id, RecentSearch.kind == kind, RecentSearch.key == key
            )
        )
        if row is None:
            row = RecentSearch(user_id=user.id, kind=kind, key=key)
            db.add(row)
        row.words, row.platform, row.platform_name = words, platform, name
        row.found, row.at = found, utcnow()
        db.flush()
        newest = (
            select(RecentSearch.id)
            .where(RecentSearch.user_id == user.id)
            .order_by(RecentSearch.at.desc(), RecentSearch.id.desc())
            .limit(KEEP)
        )
        db.execute(
            delete(RecentSearch).where(RecentSearch.user_id == user.id, RecentSearch.id.not_in(newest))
        )
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        # Only the kind of error: its own text has the words in it.
        log.warning("Couldn't keep a recent search (%s)", e.__class__.__name__)


def recent(db: Session, user: User) -> list[dict]:
    rows = db.scalars(
        select(RecentSearch)
        .where(RecentSearch.user_id == user.id)
        .order_by(RecentSearch.at.desc(), RecentSearch.id.desc())
        .limit(KEEP)
    )
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "words": r.words,
            "platform": r.platform,
            "platform_name": r.platform_name,
            "found": r.found,
            "at": r.at,
        }
        for r in rows
    ]


def forget(db: Session, user: User, search_id: int | None = None) -> None:
    """Remove one of this profile's searches, or all of them."""
    stmt = delete(RecentSearch).where(RecentSearch.user_id == user.id)
    if search_id is not None:
        stmt = stmt.where(RecentSearch.id == search_id)
    db.execute(stmt)
    db.commit()
