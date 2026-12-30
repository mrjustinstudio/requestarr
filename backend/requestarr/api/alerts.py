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
from ..models import Alert, AlertTarget, User, utcnow
from ..services import alerts, outgoing, personal, push, tmdb, webpush
from ..services.words import tr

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
        "poster": tmdb.sized_poster(a.poster),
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
        # Browsers signed up for them (My account, Alerts in this browser).
        "browsers": webpush.count(db, user),
        # Their own Telegram, Pushover, Pushbullet, ntfy and Discord mention.
        "channels": [personal.out(t) for t in personal.mine(db, user)],
        "channel_kinds": personal.kinds_for(db),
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
        raise HTTPException(status_code=422, detail=tr("That doesn't look like an email address."))
    if body.email_alerts and not email:
        raise HTTPException(status_code=422, detail=tr("Add your email address to get alerts by email."))
    mine = {c["event"] for c in alerts.choices_for(user)}
    for chosen in (body.email_events, body.push_events):
        if chosen is not None and any(e not in mine for e in chosen):
            raise HTTPException(status_code=422, detail=tr("Pick alerts from the list."))
    if body.email_events is not None:
        user.email_events = ",".join(e for e in alerts.EVENTS if e in body.email_events)
    if body.push_events is not None:
        user.push_events = ",".join(e for e in alerts.EVENTS if e in body.push_events)
    user.email = email
    user.email_alerts = body.email_alerts
    db.commit()
    log.info("User %s changed their email alerts", user.id)
    return _prefs(db, user)


class PushPhone(BaseModel):
    token: str = Field(min_length=10, max_length=255)
    platform: str | None = Field(default=None, max_length=16)


def _sign_in(request: Request) -> int | None:
    """The sign-in this came from (none for a reverse proxy's)."""
    return getattr(request.state, "sign_in_id", None)


@router.post("/account/push")
def add_phone(
    body: PushPhone, request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """The phone app signs its phone up for this person's alerts, each time
    it opens: so they belong to this sign-in, and signing it out stops them."""
    if not push.token_ok(body.token):
        raise HTTPException(status_code=422, detail=tr("That isn't a phone alert token."))
    push.register(db, user, body.token, body.platform, _sign_in(request))
    return _prefs(db, user)


@router.post("/account/push/forget", status_code=204)
def forget_phone(
    body: PushPhone, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> None:
    """Sign-out on the phone: stop its alerts. A token in the body, never
    in the address, so it stays out of logs."""
    push.forget(db, user, body.token)


class Browser(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000)
    p256dh: str | None = Field(default=None, max_length=200)
    auth: str | None = Field(default=None, max_length=100)


@router.get("/account/browser")
def browser_key(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    """The key a browser signs up for alerts with."""
    return {"public_key": webpush.public_key(db)}


@router.post("/account/browser")
def add_browser(
    body: Browser, request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """This browser shows this person's alerts from now on."""
    if not webpush.endpoint_ok(body.endpoint):
        raise HTTPException(
            status_code=422, detail=tr("That browser's push service isn't one Requestarr knows.")
        )
    if not webpush.keys_ok(body.p256dh, body.auth):
        raise HTTPException(
            status_code=422, detail=tr("The browser's alert keys didn't look right. Try again.")
        )
    webpush.register(db, user, body.endpoint, body.p256dh, body.auth, _sign_in(request))
    return _prefs(db, user)


@router.post("/account/browser/check")
def check_browser(
    body: Browser, request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Whether this browser gets this person's alerts. The endpoint goes in
    the body, never the address, so it stays out of logs. The website asks
    each time it opens, so the alerts belong to this sign-in."""
    return {"on": webpush.has(db, user, body.endpoint, _sign_in(request))}


@router.post("/account/browser/forget")
def forget_browser(
    body: Browser, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    webpush.forget(db, user, body.endpoint)
    return _prefs(db, user)


class NewChannel(BaseModel):
    kind: str = Field(max_length=16)
    name: str | None = Field(default=None, max_length=64)
    url: str = Field(default="", max_length=300)
    secret: str | None = Field(default=None, max_length=200)
    events: list[str] = Field(max_length=20)


class ChannelChange(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    events: list[str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None


def _channel(db: Session, user: User, channel_id: int) -> AlertTarget:
    t = db.get(AlertTarget, channel_id)
    if t is None or t.user_id != user.id:
        raise HTTPException(status_code=404, detail=tr("No such alert channel."))
    return t


@router.post("/account/channels", status_code=201)
def add_channel(
    body: NewChannel, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """One of your own alert channels. Ten at most."""
    if personal.count(db, user) >= personal.MAX_PER_PERSON:
        raise HTTPException(status_code=422, detail=tr("That's 10 already. Remove one first."))
    try:
        url, secret = personal.check(db, user, body.kind, body.url, body.secret)
        t = AlertTarget(
            kind=body.kind,
            name=outgoing.check_name(body.name or personal.LABELS[body.kind]),
            url=url,
            secret=secret,
            events=personal.check_events(user, body.events),
            user_id=user.id,
        )
    except outgoing.TargetProblem as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    db.add(t)
    db.commit()
    log.info("User %s added their own %s alerts", user.id, t.kind)
    return personal.out(t)


@router.patch("/account/channels/{channel_id}")
def change_channel(
    channel_id: int,
    body: ChannelChange,
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    t = _channel(db, user, channel_id)
    try:
        if body.name is not None:
            t.name = outgoing.check_name(body.name)
        if body.events is not None:
            t.events = personal.check_events(user, body.events)
        if body.enabled is not None:
            t.enabled = body.enabled
    except outgoing.TargetProblem as e:
        db.rollback()
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    db.commit()
    return personal.out(t)


@router.delete("/account/channels/{channel_id}", status_code=204)
def remove_channel(
    channel_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> None:
    db.delete(_channel(db, user, channel_id))
    db.commit()


TESTS_PER_HOUR = 10
_tests_lock = threading.Lock()


def _allow_test(request: Request, user: User) -> None:
    """At most 10 tests an hour per person, so none can flood anyone."""
    sent: dict[int, deque] = request.app.state.__dict__.setdefault("test_alerts", {})
    now = time.monotonic()
    with _tests_lock:
        q = sent.setdefault(user.id, deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= TESTS_PER_HOUR:
            raise HTTPException(
                status_code=429, detail=tr("That's enough tests for now. Try again in an hour.")
            )
        q.append(now)


@router.post("/account/channels/{channel_id}/test")
def test_channel(
    channel_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    t = _channel(db, user, channel_id)
    if t.kind == personal.TARGET_DISCORD:
        raise HTTPException(status_code=422, detail=tr("A mention comes with the server's Discord alerts."))
    _allow_test(request, user)
    link = alerts._full_link(alerts.get_settings(db), "/alerts")
    try:
        outgoing.test(db, personal.ready_copy(db, t), link)
    except outgoing.TargetProblem as e:
        t.last_sent_at, t.last_ok, t.last_error = utcnow(), False, str(e)[:500]
        db.commit()
        # Reviewed: a TargetProblem's text is Requestarr's own words, an error's
        # class name, the JSON reader's short reason or up to 160 characters of
        # the alert service's own answer (outgoing.deliver, personal.py); never a
        # trace, and no httpx, database or file system error text.
        # codeql[py/stack-trace-exposure]
        return {"ok": False, "detail": str(e), "channel": personal.out(t)}
    t.last_sent_at, t.last_ok, t.last_error = utcnow(), True, None
    db.commit()
    return {
        "ok": True,
        "detail": tr("Sent. Look in {name}.", name=tr(personal.LABELS[t.kind])),
        "channel": personal.out(t),
    }


@router.post("/account/alerts/test")
def test_alert(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Send yourself a test alert: to the Alerts page, and by email if yours
    is turned on. At most 10 an hour, so it can't be used to flood a mailbox."""
    _allow_test(request, user)
    # Reviewed: test_alert's notes are AlertError and PushError texts,
    # Requestarr's own words with an error's class name at most (alerts.py,
    # push.py); never a trace, and no httpx, mail or file system error text.
    # A mail problem that names the mail server, its port or the sender goes
    # only to those who may change the mail settings; others get a plain line.
    # codeql[py/stack-trace-exposure]
    return alerts.test_alert(db, user)
