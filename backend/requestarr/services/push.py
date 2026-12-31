"""Phone alerts: lock-screen notifications for the Requestarr phone app.

- The app signs its phone up after sign-in (POST /api/account/push) with the
  Expo push token Expo gave it, and signs it off at sign-out.
- Alerts go to Expo's push service, which hands them to Apple (APNs) or
  Google (FCM). Requestarr needs no Apple or Google keys of its own: those
  live with the app's Expo project.
- A phone belongs to one profile at a time. Signing in as someone else on the
  same phone moves it.
- A phone signed up before the profile's password changed gets nothing more
  until the app signs in again, the same rule as sessions.
- When Expo says the app is gone from a phone (DeviceNotRegistered), that
  phone is dropped.
- Tokens are never written to the log.
"""

from __future__ import annotations

import logging
import re

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import PushDevice, User, utcnow
from ..saving import add_once
from . import config
from .words import Words, now, say

log = logging.getLogger(__name__)

PUSH_URL = "https://exp.host/--/api/v2/push/send"
TOKEN = re.compile(r"^Expo(?:nent)?PushToken\[[A-Za-z0-9_\-]{8,200}\]$")
PLATFORMS = ("ios", "android")
# Phones per profile; signing up one more drops the one unused longest.
MAX_DEVICES = 10
TIMEOUT = 15
# The Android channel the app makes for these alerts.
CHANNEL = "alerts"


class PushError(Exception):
    def __init__(self, message: Words | str):
        super().__init__(now(message))
        self.words = message

    def __str__(self) -> str:
        return now(self.words)


def token_ok(token: str | None) -> bool:
    return bool(token and TOKEN.match(token))


def register(
    db: Session, user: User, token: str, platform: str | None, sign_in_id: int | None = None
) -> None:
    device = db.scalar(select(PushDevice).where(PushDevice.token == token))
    if device is None:
        # The same phone signing up twice at once makes one row (saving.add_once).
        add_once(db, PushDevice, token=token, user_id=user.id)
        device = db.scalar(select(PushDevice).where(PushDevice.token == token))
    if device.user_id != user.id:
        log.info("A phone moved from user %s to user %s", device.user_id, user.id)
    device.user_id = user.id
    device.platform = platform if platform in PLATFORMS else None
    device.session_epoch = user.session_epoch or 0
    device.sign_in_id = sign_in_id
    device.seen_at = utcnow()
    db.flush()
    extra = db.scalars(
        select(PushDevice.id)
        .where(PushDevice.user_id == user.id)
        .order_by(PushDevice.seen_at.desc(), PushDevice.id.desc())
        .offset(MAX_DEVICES)
    ).all()
    if extra:
        db.execute(delete(PushDevice).where(PushDevice.id.in_(extra)))
    db.commit()
    log.info("User %s signed up a phone for alerts", user.id)


def forget(db: Session, user: User, token: str) -> bool:
    gone = db.execute(delete(PushDevice).where(PushDevice.user_id == user.id, PushDevice.token == token))
    db.commit()
    return bool(gone.rowcount)


def count(db: Session, user: User) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(PushDevice)
            .where(PushDevice.user_id == user.id, PushDevice.session_epoch == (user.session_epoch or 0))
        )
        or 0
    )


def tokens_for(db: Session, user: User) -> list[str]:
    return list(
        db.scalars(
            select(PushDevice.token).where(
                PushDevice.user_id == user.id, PushDevice.session_epoch == (user.session_epoch or 0)
            )
        )
    )


def send(tokens: list[str], title: str, body: str | None, link: str | None) -> int:
    """Send one alert to these phones. Returns how many Expo took."""
    if not tokens:
        return 0
    messages = []
    for token in tokens:
        m = {
            "to": token,
            "title": title[:180],
            "data": {"link": link or "/alerts"},
            "sound": "default",
            "priority": "high",
            "channelId": CHANNEL,
        }
        if body:
            m["body"] = body[:500]
        messages.append(m)
    headers = {"Accept": "application/json"}
    if settings.expo_access_token:
        headers["Authorization"] = f"Bearer {settings.expo_access_token}"
    try:
        with httpx.Client(transport=config.TRANSPORT, timeout=TIMEOUT) as c:
            r = c.post(PUSH_URL, json=messages, headers=headers)
    except httpx.HTTPError as e:
        raise PushError(say("Couldn't reach Expo's push service ({why}).", why=e.__class__.__name__)) from e
    if r.status_code >= 400:
        raise PushError(say("Expo's push service said no ({status}).", status=r.status_code))
    try:
        tickets = r.json().get("data") or []
    except (ValueError, AttributeError):
        tickets = []
    if isinstance(tickets, dict):  # one message sent: Expo may answer with one ticket
        tickets = [tickets]
    gone = [
        token
        for token, ticket in zip(tokens, tickets, strict=False)
        if isinstance(ticket, dict)
        and ticket.get("status") == "error"
        and (ticket.get("details") or {}).get("error") == "DeviceNotRegistered"
    ]
    if gone:
        with SessionLocal() as db:
            db.execute(delete(PushDevice).where(PushDevice.token.in_(gone)))
            db.commit()
        log.info("Dropped %s phone(s) the app is no longer on", len(gone))
    failed = [t for t in tickets if isinstance(t, dict) and t.get("status") == "error"]
    for t in failed:
        log.warning("Phone alert not sent: %s", (t.get("details") or {}).get("error") or "error")
    return sum(1 for t in tickets if isinstance(t, dict) and t.get("status") == "ok")
