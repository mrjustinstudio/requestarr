"""Your alerts: the Requestarr inbox, and which ones you also get by email.
Everyone manages their own."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_session
from ..models import Alert, User, utcnow
from ..services import alerts, push

log = logging.getLogger(__name__)
router = APIRouter(tags=["alerts"])


def _unread(db: Session, user: User) -> int:
    stmt = select(func.count()).select_from(Alert).where(Alert.user_id == user.id, Alert.read_at.is_(None))
    return db.scalar(stmt) or 0


def _out(a: Alert) -> dict:
    return {
        "id": a.id,
        "event": a.event,
        "title": a.title,
        "body": a.body,
        "link": a.link,
        "poster": a.poster,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "read": a.read_at is not None,
    }


@router.get("/alerts")
def list_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    stmt = select(Alert).where(Alert.user_id == user.id).order_by(Alert.id.desc()).limit(limit)
    return {"unread": _unread(db, user), "alerts": [_out(a) for a in db.scalars(stmt)]}


@router.get("/alerts/count")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    return {"unread": _unread(db, user)}


class ReadBody(BaseModel):
    # Leave out to mark every alert read.
    ids: list[int] | None = Field(default=None, max_length=500)


@router.post("/alerts/read")
def mark_read(body: ReadBody, user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    stmt = update(Alert).where(Alert.user_id == user.id, Alert.read_at.is_(None))
    if body.ids is not None:
        stmt = stmt.where(Alert.id.in_(body.ids))
    db.execute(stmt.values(read_at=utcnow()))
    db.commit()
    return {"unread": _unread(db, user)}


@router.post("/alerts/clear")
def clear_alerts(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    """Delete every alert in your own inbox, for good. Nobody else's."""
    gone = db.execute(delete(Alert).where(Alert.user_id == user.id)).rowcount or 0
    db.commit()
    return {"cleared": gone, "unread": 0}


# --- where your alerts go ------------------------------------------------------------


class AlertPrefs(BaseModel):
    email: str | None = Field(default=None, max_length=255)
    email_alerts: bool = False
    # Which alerts to email; leave out to keep the current choice.
    email_events: list[str] | None = Field(default=None, max_length=20)
    # Which alerts to send to the phone app; leave out to keep them.
    push_events: list[str] | None = Field(default=None, max_length=20)


def _prefs(db: Session, user: User) -> dict:
    s = alerts.get_settings(db)
    return {
        "email": user.email,
        "email_alerts": bool(user.email_alerts),
        "email_events": sorted(alerts.email_events(user)),
        "choices": alerts.choices_for(user),
        # Whether an admin has set up the mail account yet.
        "email_ready": alerts.email_ready(s),
        "push_events": sorted(alerts.push_events(user)),
        # Phones signed up for this person's alerts.
        "push_devices": push.count(db, user),
    }


@router.get("/account/alerts")
def read_prefs(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    return _prefs(db, user)


@router.put("/account/alerts")
def save_prefs(
    body: AlertPrefs, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    email = (body.email or "").strip() or None
    if email and not alerts.email_ok(email):
        raise HTTPException(status_code=422, detail="That doesn't look like an email address.")
    if body.email_alerts and not email:
        raise HTTPException(status_code=422, detail="Add your email address to get alerts by email.")
    mine = {c["event"] for c in alerts.choices_for(user)}
    for chosen in (body.email_events, body.push_events):
        if chosen is not None and any(e not in mine for e in chosen):
            raise HTTPException(status_code=422, detail="Pick alerts from the list.")
    if body.email_events is not None:
        user.email_events = ",".join(e for e in alerts.EVENTS if e in body.email_events)
    if body.push_events is not None:
        user.push_events = ",".join(e for e in alerts.EVENTS if e in body.push_events)
    user.email = email
    user.email_alerts = body.email_alerts
    db.commit()
    log.info("Profile %s changed its email alerts", user.id)
    return _prefs(db, user)


class PushPhone(BaseModel):
    token: str = Field(min_length=10, max_length=255)
    platform: str | None = Field(default=None, max_length=16)


@router.post("/account/push")
def add_phone(
    body: PushPhone, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """The phone app signs its phone up for this person's alerts."""
    if not push.token_ok(body.token):
        raise HTTPException(status_code=422, detail="That isn't a phone alert token.")
    push.register(db, user, body.token, body.platform)
    return _prefs(db, user)


@router.post("/account/push/forget", status_code=204)
def forget_phone(
    body: PushPhone, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> None:
    """Sign-out on the phone: stop its alerts. A token in the body, never
    in the address, so it stays out of logs."""
    push.forget(db, user, body.token)


TESTS_PER_HOUR = 10
_tests_lock = threading.Lock()


@router.post("/account/alerts/test")
def test_alert(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Send yourself a test alert: to the Alerts page, and by email if yours
    is turned on. At most 10 an hour, so it can't be used to flood a mailbox."""
    sent: dict[int, deque] = request.app.state.__dict__.setdefault("test_alerts", {})
    now = time.monotonic()
    with _tests_lock:
        q = sent.setdefault(user.id, deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= TESTS_PER_HOUR:
            raise HTTPException(status_code=429, detail="That's enough tests for now. Try again in an hour.")
        q.append(now)
    return alerts.test_alert(db, user)
