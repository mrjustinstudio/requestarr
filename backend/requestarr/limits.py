"""Request limits: how many movies, TV seasons, books and games a profile may
request over a rolling window, for example 10 movies every 7 days.

- The server has a window (days) and a default limit per kind; no default
  means no limit.
- A profile can have its own limit per kind instead. 0 means that profile
  can't request that kind at all.
- Admins have no limits.
- Declined requests don't count.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import KINDS, STATUS_DECLINED, MediaRequest, Setting, User, utcnow

DEFAULT_DAYS = 7
MAX_DAYS = 365
MAX_LIMIT = 10_000
_DAYS_KEY = "limit_days"

NOUN = {"movie": "movie", "tv": "TV season", "book": "book", "game": "game", "comic": "comic"}
PLURAL = {"movie": "movies", "tv": "TV shows", "book": "books", "game": "games", "comic": "comics"}


class LimitReached(Exception):
    """Raised when a request would go over the profile's limit. The message is
    written for the person making the request."""


def _default_key(kind: str) -> str:
    return f"limit_default_{kind}"


def _read(db: Session, key: str) -> str | None:
    row = db.get(Setting, key)
    return row.value if row else None


def _write(db: Session, key: str, value: str | None) -> None:
    row = db.get(Setting, key)
    if value is None:
        if row is not None:
            db.delete(row)
        return
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def _as_int(raw: str | None) -> int | None:
    try:
        return int(raw) if raw not in (None, "") else None
    except ValueError:
        return None


def get_policy(db: Session) -> dict:
    """The server's window and default limits."""
    days = _as_int(_read(db, _DAYS_KEY)) or DEFAULT_DAYS
    return {
        "days": max(1, min(days, MAX_DAYS)),
        "defaults": {kind: _as_int(_read(db, _default_key(kind))) for kind in KINDS},
    }


def set_policy(db: Session, days: int, defaults: dict[str, int | None]) -> dict:
    _write(db, _DAYS_KEY, str(days))
    for kind in KINDS:
        if kind in defaults:
            value = defaults[kind]
            _write(db, _default_key(kind), None if value is None else str(value))
    db.commit()
    return get_policy(db)


def limit_for(user: User, kind: str, policy: dict) -> int | None:
    if user.is_admin:
        return None
    own = user.own_limit(kind)
    if own is not None:
        return own
    return policy["defaults"].get(kind)


def _aware(dt: datetime) -> datetime:
    # SQLite hands back UTC times without their zone.
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _counted(user: User, kind: str, since: datetime):
    return (
        MediaRequest.user_id == user.id,
        MediaRequest.kind == kind,
        MediaRequest.status != STATUS_DECLINED,
        MediaRequest.created_at >= since,
    )


def status_for(db: Session, user: User, kind: str, *, now: datetime | None = None, policy=None) -> dict:
    policy = policy or get_policy(db)
    now = now or utcnow()
    days = policy["days"]
    since = now - timedelta(days=days)
    limit = limit_for(user, kind, policy)
    used = db.scalar(
        select(func.coalesce(func.sum(MediaRequest.units), 0)).where(*_counted(user, kind, since))
    )
    used = int(used or 0)
    out = {
        "kind": kind,
        "limit": limit,
        "used": used,
        "remaining": None if limit is None else max(0, limit - used),
        "days": days,
        "next_free_at": None,
    }
    if limit is not None and limit > 0 and used >= limit:
        oldest = db.scalar(select(func.min(MediaRequest.created_at)).where(*_counted(user, kind, since)))
        if oldest is not None:
            out["next_free_at"] = (_aware(oldest) + timedelta(days=days)).isoformat()
    return out


def all_status(db: Session, user: User, *, now: datetime | None = None) -> list[dict]:
    policy = get_policy(db)
    return [status_for(db, user, kind, now=now, policy=policy) for kind in KINDS]


def _when(iso: str) -> str:
    dt = datetime.fromisoformat(iso).astimezone()
    hour = dt.hour % 12 or 12
    return f"{dt:%a %b} {dt.day} at {hour}:{dt:%M} {'am' if dt.hour < 12 else 'pm'}"


def check(db: Session, user: User, kind: str, units: int = 1, *, now: datetime | None = None) -> None:
    """Raise LimitReached if this request would go over the profile's limit."""
    if kind not in KINDS:
        raise ValueError(kind)
    st = status_for(db, user, kind, now=now)
    limit = st["limit"]
    if limit is None:
        return
    if limit == 0:
        raise LimitReached(f"Your profile isn't set up to request {PLURAL[kind]}.")
    if st["used"] + units <= limit:
        return
    noun = NOUN[kind] + ("s" if limit != 1 else "")
    window = "day" if st["days"] == 1 else f"{st['days']} days"
    if st["remaining"]:
        raise LimitReached(
            f"That's {units} {NOUN[kind]}s, but you have {st['remaining']} of your {limit} {noun} "
            f"for the last {window} left."
        )
    msg = f"You've used your {limit} {noun} for the last {window}."
    if st["next_free_at"]:
        msg += f" The next one frees up {_when(st['next_free_at'])}."
    raise LimitReached(msg)
