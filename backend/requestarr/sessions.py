"""Signed sign-in tokens for the cookie and the phone and TV apps, and the
sign-ins they stand for.

A token is ``base64url(user_id:epoch:issued:sid).hmac`` where the
HMAC-SHA256 key is a random secret kept in the settings table (made on
first use). ``epoch`` is the profile's ``session_epoch``: changing or
resetting a password bumps it, which voids every token issued before.
``sid`` is a random id whose SHA-256 is a row of ``sign_ins``: a token
counts only while its row is there, so signing out (deleting the row) ends
it on the server, even for a copy of the cookie. Tokens from before sign-ins
were kept have no ``sid`` and count for nothing.

Only an app's sign-in is renewed (a fresh token each time the app opens,
so it stays signed in while it's used at least once a month). A browser's
runs out MAX_AGE after it signed in, whatever sends its token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .models import (
    SIGN_IN_APP,
    SIGN_IN_KINDS,
    SIGN_IN_WEB,
    PushDevice,
    Setting,
    SignIn,
    User,
    WebPushSub,
    utcnow,
)
from .saving import first_setting

log = logging.getLogger(__name__)

SECRET_KEY = "session_secret"
MAX_AGE = 30 * 86400
# The most sign-ins one profile keeps; signing in once more drops the one
# least lately used.
MAX_PER_PROFILE = 30
# How new a sign-in has to be to choose a first password or link a media
# account (fresh()).
FRESH = timedelta(minutes=10)
# How often a sign-in's "last used" is written, at most.
SEEN_EVERY = timedelta(minutes=10)
# How long that write may wait for a busy database (ms) before it's left
# for later: it never holds up the page.
QUICK_WAIT_MS = 100
# Sign-ins whose "last used" couldn't be written, and when to try again.
_retry_at: dict[int, float] = {}


@dataclass
class TokenData:
    user_id: int
    epoch: int
    issued: int
    sid: str


def _secret(db: Session) -> bytes:
    row = db.get(Setting, SECRET_KEY)
    if row is None or not row.value:
        # Two first asks at once agree on one secret (saving.first_setting),
        # so a sign-in made by either one stays good.
        value = first_setting(db, SECRET_KEY, lambda: secrets.token_hex(32))
        db.commit()
        return value.encode()
    return row.value.encode()


def _sign(secret: bytes, payload: str) -> str:
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()


def make_token(db: Session, user_id: int, epoch: int, sid: str, *, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = f"{user_id}:{epoch}:{issued}:{sid}"
    b64 = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    return f"{b64}.{_sign(_secret(db), payload)}"


def read_token(db: Session, token: str | None, *, now: float | None = None) -> TokenData | None:
    """The token's contents when its signature is good and it hasn't expired."""
    if not token or "." not in token or len(token) > 512:
        return None
    b64, sig = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
        uid_s, epoch_s, issued_s, sid = payload.split(":")
        uid, epoch, issued = int(uid_s), int(epoch_s), int(issued_s)
    except (ValueError, UnicodeDecodeError):
        return None  # a 0.9.0 token has three parts: it counts for nothing
    if not sid or not hmac.compare_digest(_sign(_secret(db), payload), sig):
        return None
    if (now if now is not None else time.time()) - issued > MAX_AGE:
        return None
    return TokenData(user_id=uid, epoch=epoch, issued=issued, sid=sid)


def _digest(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()


def start(db: Session, user: User, *, kind: str = SIGN_IN_WEB, label: str = "") -> str:
    """A new sign-in for this profile; gives its token (the cookie's, or
    the one an app sends). Drops the profile's sign-ins that have run out,
    and its least lately used past MAX_PER_PROFILE. An app's runs out
    MAX_AGE after it was last used, since it gets a fresh token each time it
    opens (renew); a browser's MAX_AGE after it signed in."""
    now = utcnow()
    cutoff = now - timedelta(seconds=MAX_AGE)
    db.execute(
        delete(SignIn).where(
            SignIn.user_id == user.id,
            or_(
                and_(SignIn.kind == SIGN_IN_APP, SignIn.last_seen_at < cutoff),
                and_(SignIn.kind != SIGN_IN_APP, SignIn.created_at < cutoff),
            ),
        )
    )
    sid = secrets.token_urlsafe(24)
    db.add(
        SignIn(
            user_id=user.id,
            sid_hash=_digest(sid),
            kind=kind if kind in SIGN_IN_KINDS else SIGN_IN_WEB,
            label=(label or "")[:64],
            created_at=now,
            last_seen_at=now,
        )
    )
    db.flush()
    extra = db.scalars(
        select(SignIn.id)
        .where(SignIn.user_id == user.id)
        .order_by(SignIn.last_seen_at.desc(), SignIn.id.desc())
        .offset(MAX_PER_PROFILE)
    ).all()
    if extra:
        db.execute(delete(SignIn).where(SignIn.id.in_(extra)))
    db.commit()
    return make_token(db, user.id, user.session_epoch, sid)


def find(db: Session, data: TokenData) -> SignIn | None:
    """The sign-in a good token stands for, or None once it has been ended.
    Notes when it was last used, at most every SEEN_EVERY, and never holds
    up the page for it."""
    row = db.scalar(select(SignIn).where(SignIn.sid_hash == _digest(data.sid)))
    if row is None or row.user_id != data.user_id:
        return None
    now = utcnow()
    if now - row.last_seen_at > SEEN_EVERY and _retry_at.get(row.id, 0) <= time.monotonic():
        if _quick_write(db, update(SignIn).where(SignIn.id == row.id).values(last_seen_at=now)):
            _retry_at.pop(row.id, None)
        else:
            _retry_at[row.id] = time.monotonic() + SEEN_EVERY.total_seconds()
            log.debug("Sign-in %s: last used not noted this time", row.id)
    return row


def _quick_write(db: Session, stmt) -> bool:
    """Run a small write that waits at most QUICK_WAIT_MS for a busy
    database, and commit it. False (and nothing written) when it was busy."""
    conn = db.connection()
    try:
        usual = int(conn.exec_driver_sql("PRAGMA busy_timeout").scalar() or 0)
        conn.exec_driver_sql(f"PRAGMA busy_timeout = {QUICK_WAIT_MS}")
        try:
            db.execute(stmt)
        finally:
            # Back to the usual wait before the connection is used for
            # anything else; the write lock is held by now, and in WAL mode
            # the commit doesn't wait on readers.
            conn.exec_driver_sql(f"PRAGMA busy_timeout = {usual}")
        db.commit()
        return True
    except OperationalError:
        db.rollback()
        return False


def renew(db: Session, user: User, data: TokenData) -> str:
    """A fresh token for the same sign-in (an app opening), good for another
    MAX_AGE. Notes it as used now, unless the database is busy."""
    _quick_write(
        db,
        update(SignIn)
        .where(SignIn.sid_hash == _digest(data.sid), SignIn.user_id == user.id)
        .values(last_seen_at=utcnow()),
    )
    return make_token(db, user.id, user.session_epoch, data.sid)


def fresh(db: Session, sign_in_id: int | None) -> bool:
    """Whether this sign-in was made in the last FRESH: needed to choose a
    first password or link a media account, so a copied cookie or token
    can't turn itself into a sign-in that never runs out."""
    row = db.get(SignIn, sign_in_id) if sign_in_id else None
    return row is not None and utcnow() - row.created_at < FRESH


def clear_old(db: Session) -> int:
    """Delete every sign-in that has run out (the daily task): a browser's
    MAX_AGE after it was made, an app's MAX_AGE after it was last used.
    Doesn't commit."""
    cutoff = utcnow() - timedelta(seconds=MAX_AGE)
    gone = db.execute(
        delete(SignIn).where(
            or_(
                and_(SignIn.kind == SIGN_IN_APP, SignIn.last_seen_at < cutoff),
                and_(SignIn.kind != SIGN_IN_APP, SignIn.created_at < cutoff),
            )
        )
    ).rowcount
    return gone or 0


def clear_old_now() -> None:
    """The daily task."""
    from .db import SessionLocal

    with SessionLocal() as db:
        gone = clear_old(db)
        db.commit()
    if gone:
        log.info("Sign-ins that ran out deleted: %s", gone)


def end(db: Session, data: TokenData | None) -> None:
    """Ends the sign-in a token stands for (signing out), and stops the
    alerts it signed up for. Doesn't commit."""
    if data is None:
        return
    row = db.scalar(
        select(SignIn).where(SignIn.sid_hash == _digest(data.sid), SignIn.user_id == data.user_id)
    )
    if row is not None:
        end_one(db, row.user_id, row.id)


def end_one(db: Session, user_id: int, sign_in_id: int) -> bool:
    """Signs one place out: its sign-in goes, and the phone or browser
    alerts it signed up for stop. Only this person's. False when it had
    already ended. Doesn't commit. (A sign-in that runs out, or goes past
    MAX_PER_PROFILE, leaves its alerts: only signing out stops them.)"""
    gone = db.execute(delete(SignIn).where(SignIn.id == sign_in_id, SignIn.user_id == user_id)).rowcount
    if not gone:
        return False
    for model in (PushDevice, WebPushSub):
        db.execute(delete(model).where(model.user_id == user_id, model.sign_in_id == sign_in_id))
    return True


def alerts_without_sign_in(db: Session, user: User, browsers: bool = True) -> bool:
    """Whether some of this person's phone or browser alerts belong to no
    sign-in they have now (turned on before sign-ins were kept, or from one
    that ran out): signing a place out may not stop those, Sign out
    everywhere does. Phones only with ``browsers=False``."""
    live = select(SignIn.id).where(SignIn.user_id == user.id)
    for model in (PushDevice, WebPushSub) if browsers else (PushDevice,):
        found = db.scalar(
            select(model.id)
            .where(
                model.user_id == user.id,
                model.session_epoch == (user.session_epoch or 0),
                or_(model.sign_in_id.is_(None), model.sign_in_id.not_in(live)),
            )
            .limit(1)
        )
        if found is not None:
            return True
    return False


def end_everywhere(db: Session, user: User) -> None:
    """Signs a profile out everywhere: every sign-in goes, and the new
    session number voids every token made before. Doesn't commit."""
    user.session_epoch += 1
    db.execute(delete(SignIn).where(SignIn.user_id == user.id))
