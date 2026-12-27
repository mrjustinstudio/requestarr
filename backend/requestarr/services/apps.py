"""Keys for other apps, like The Vault, that make requests for people.

- An admin makes a key in Settings, under Apps, and gives it a name. The key
  is shown once; Requestarr keeps only its hash.
- The app sends the key (X-Api-Key) and whose request it is
  (X-Requestarr-User). The request then counts as that person's: their
  limits, their auto-approval, their alerts.
- Keys only open the /api/service routes, nothing else.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ServiceKey, utcnow

log = logging.getLogger(__name__)

PREFIX = "rqa_"
MAX_KEYS = 20


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def make(db: Session, name: str) -> tuple[ServiceKey, str]:
    key = PREFIX + secrets.token_urlsafe(32)
    row = ServiceKey(name=name, key_hash=_hash(key), prefix=key[: len(PREFIX) + 4])
    db.add(row)
    db.commit()
    log.info("App key %s (%s) made", row.id, name)
    return row, key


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


def out(row: ServiceKey) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }
