"""Things that happen to a request or a problem report, in one place, so
alerts (in-app, email, phone) hang off a single hook.

Callers have committed their change before calling. Nothing here raises:
an alert that can't be made never undoes a request.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

# Alert senders register here: fn(db, event, **ctx).
_listeners: list = []


def listen(fn) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def _emit(db: Session, event: str, **ctx) -> None:
    for fn in list(_listeners):
        try:
            fn(db, event, **ctx)
        except Exception:
            # Drop anything half-added, so it can't ride along with a later commit.
            db.rollback()
            log.exception("Alert for %s failed", event)


def request_created(db: Session, req) -> None:
    _emit(db, "request_created", req=req)


def request_decided(db: Session, req) -> None:
    """Approved (and sent), declined, or failed to send."""
    _emit(db, "request_decided", req=req)


def batch_created(db: Session, reqs: list) -> None:
    """Many books asked for at once (one alert, not one per book)."""
    _emit(db, "batch_created", reqs=reqs)


def batch_decided(db: Session, reqs: list) -> None:
    """Many books approved (and sent), declined, or failed to send at once."""
    _emit(db, "batch_decided", reqs=reqs)


def request_changed(db: Session, req, old_status: str) -> None:
    """Tracking moved it: downloading, ready, or back to waiting."""
    _emit(db, "request_changed", req=req, old_status=old_status)


def free_up_asked(db: Session, free_up, user) -> None:
    """Someone said a movie, show or season is no longer needed."""
    _emit(db, "free_up_asked", free_up=free_up, user=user)


def better_copy_not_found(db: Session, req) -> None:
    """A better copy is still being looked for an hour after the search."""
    _emit(db, "better_not_found", req=req)


def problem_reported(db: Session, problem) -> None:
    _emit(db, "problem_reported", problem=problem)


def problem_answered(db: Session, problem) -> None:
    """Fixed, or can't be fixed."""
    _emit(db, "problem_answered", problem=problem)


def problem_progress(db: Session, problem, by: int | None = None) -> None:
    """An admin is working on it: marked In progress, or a fix started."""
    _emit(db, "problem_progress", problem=problem, by=by)
