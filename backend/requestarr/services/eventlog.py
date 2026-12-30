"""System > Events: what happened and who did it, admin actions included
(DESIGN-RULES.md, B4). Each event keeps an action code ("user.add") and
the name of what it was done to; the website says it in the reader's
language. (Not events.py: that's the hook alerts hang off.)

- Events are kept 90 days; a daily task drops older ones.
- When a profile is removed, or deletes itself, its name comes out of every
  event: who did it and what it was done to.
- Routes add the event to their own session and commit it with the change
  itself, so a change that fails writes no event. write() is for a change
  a service already committed, in the same session. note() is for a change
  made without a database session (a backup, a restore, a restart).
- A few events are Requestarr's own (a profile turned off when its media
  server account lost access): they have no one who did them.
- An event names things, never what's secret about them: a key's name, a
  server's name, a part of Settings. Never a key, password, token, address
  or anything typed into a setting. Callers pass names only.
- Only admins read them. Nothing here leaves the server. Backups hold a copy
  of the list as it was then, so a name taken out later stays in older
  backups until they're deleted.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Event, User, utcnow

log = logging.getLogger(__name__)

KEEP_DAYS = 90

# Every action an event can have; the website has words for each. The part
# before the dot is its area, for the page's filter.
ACTIONS = frozenset(
    {
        "setup.admin",
        "account.password",
        "account.delete",
        "account.sign_out_everywhere",
        "user.add",
        "user.change",
        "user.role",
        "user.turn_off",
        "user.turn_on",
        "user.reset_password",
        "user.unlink",
        "user.remove",
        "user.lost_access",
        "user.access_back",
        "user.made",
        "user.joined",
        "user.sync",
        "role.add",
        "role.change",
        "role.remove",
        "settings.save",
        "connection.save",
        "connection.remove",
        "connection.default",
        "alert.add",
        "alert.change",
        "alert.remove",
        "rule.add",
        "rule.change",
        "rule.remove",
        "rule.turn_off",
        "key.add",
        "key.remove",
        "import.ombi",
        "import.seerr",
        "import.media",
        "freeup.free",
        "freeup.along",
        "backup.make",
        "backup.delete",
        "backup.restore",
        "backup.upload",
        "task.run",
        "logs.clear",
        "system.restart",
        "system.shut_down",
    }
)

AREAS = frozenset(a.split(".", 1)[0] for a in ACTIONS)


def _check(action: str) -> None:
    if action not in ACTIONS:
        raise ValueError(f"unknown event action {action!r}")


def _cut(text: str | None) -> str | None:
    text = " ".join((text or "").split())
    return text[:200] or None


def record(
    db: Session,
    action: str,
    *,
    by: User | None = None,
    target: str | None = None,
    target_user: User | None = None,
) -> None:
    """Add an event to ``db``'s session; it's written with the caller's
    commit. ``target_user`` names a profile (and links it, so its name can
    come out later); ``target`` is any other name."""
    _check(action)
    name = target_user.username if target_user is not None else target
    db.add(
        Event(
            action=action,
            user_id=by.id if by is not None else None,
            who=by.username if by is not None else None,
            target_user_id=target_user.id if target_user is not None else None,
            target=_cut(name),
        )
    )


def write(db: Session, action: str, **kw) -> None:
    """record() and commit, for a change a service already saved. The change
    is in already, so a failure here is logged, never an error for it."""
    try:
        record(db, action, **kw)
        db.commit()
    except Exception:
        db.rollback()
        log.exception("Couldn't write the %s event", action)


def note(action: str, *, by: User | None = None, target: str | None = None) -> None:
    """Write an event in a session of its own, for a change made without one.
    After a restore the person's id may be missing or someone else's: then
    the profile with their user name is the one named, and with none, no one
    is (so no name is ever left that removing a profile can't take out). A
    failure here is logged; it never undoes or fails the change."""
    _check(action)
    try:
        with SessionLocal() as db:
            same = db.get(User, by.id) if by is not None else None
            if by is not None and (same is None or same.username != by.username):
                same = db.scalar(select(User).where(User.username_key == by.username_key))
            record(db, action, by=same, target=target)
            db.commit()
    except Exception:
        log.exception("Couldn't write the %s event", action)


def forget(db: Session, user_id: int) -> None:
    """Take a profile's name out of every event, in ``db``'s session: call it
    before the profile is deleted, and commit both together."""
    db.execute(update(Event).where(Event.user_id == user_id).values(who=None, user_id=None))
    db.execute(update(Event).where(Event.target_user_id == user_id).values(target=None, target_user_id=None))


def prune(db: Session) -> int:
    """Delete events older than KEEP_DAYS; returns how many went."""
    gone = db.execute(delete(Event).where(Event.at < utcnow() - timedelta(days=KEEP_DAYS))).rowcount
    return gone or 0


def prune_old() -> None:
    """The daily task."""
    with SessionLocal() as db:
        gone = prune(db)
        db.commit()
    if gone:
        log.info("Events older than %s days deleted: %s", KEEP_DAYS, gone)
