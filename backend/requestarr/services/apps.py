"""Keys for other apps and for scripts.

- An admin makes a key in Settings, under Apps, gives it a name and picks
  what it's for. The key is shown once; Requestarr keeps only its hash.
- App keys, for apps that ask for people (like The Vault): the app sends the
  key (X-Api-Key) and whose request it is (X-Requestarr-User). The request
  then counts as that person's: their limits, their auto-approval, their
  alerts. App keys only open the /api/service routes.
- Admin keys, for scripts and dashboards: sent the same way (X-Api-Key),
  they act as the admin who made them, on every route that admin can use,
  except making or deleting keys and restoring a backup (those need the
  admin signed in). An admin key stops working when its admin is turned
  off or stops being an admin, and goes when they're deleted.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KEY_ADMIN, KEY_APP, KEY_SCOPES, ServiceKey, User, utcnow

log = logging.getLogger(__name__)

PREFIX = "rqa_"
MAX_KEYS = 20


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def make(db: Session, name: str, scope: str = KEY_APP, owner: User | None = None) -> tuple[ServiceKey, str]:
    if scope not in KEY_SCOPES:
        raise ValueError(scope)
    key = PREFIX + secrets.token_urlsafe(32)
    row = ServiceKey(
        name=name,
        key_hash=_hash(key),
        prefix=key[: len(PREFIX) + 4],
        scope=scope,
        user_id=owner.id if scope == KEY_ADMIN and owner is not None else None,
    )
    db.add(row)
    db.commit()
    log.info("%s key %s (%s) made", "Admin" if scope == KEY_ADMIN else "App", row.id, name)
    return row, key


def scope_of(row: ServiceKey) -> str:
    return row.scope or KEY_APP


def admin_for(db: Session, key: str | None) -> User | None:
    """The admin an admin key acts as, or None (no key, an app key, or an
    admin who is turned off or no longer an admin)."""
    row = find(db, key)
    if row is None or scope_of(row) != KEY_ADMIN or row.user_id is None:
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active or not user.is_admin or user.must_change_password:
        return None
    return user


def find(db: Session, key: str | None) -> ServiceKey | None:
    if not key or not key.startswith(PREFIX) or len(key) > 128:
        return None
    row = db.scalar(select(ServiceKey).where(ServiceKey.key_hash == _hash(key)))
    if row is not None and (
        row.last_used_at is None or utcnow() - _aware(row.last_used_at) > timedelta(minutes=5)
    ):
        row.last_used_at = utcnow()
        db.commit()
    return row


def _aware(when):
    from datetime import UTC

    return when if when.tzinfo else when.replace(tzinfo=UTC)


def listing(db: Session) -> list[ServiceKey]:
    return list(db.scalars(select(ServiceKey).order_by(ServiceKey.id)))


def out(row: ServiceKey, owners: dict[int, str] | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scope": scope_of(row),
        "acts_as": (owners or {}).get(row.user_id) if row.user_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }
