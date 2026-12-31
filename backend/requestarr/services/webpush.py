"""Alerts in the browser (Web Push), for people without the phone app.

- On My account, Turn on alerts in this browser asks the browser for
  permission, and the browser gives Requestarr an endpoint (its maker's push
  address for that browser) and two keys. They're kept per profile, like
  phones (services/push.py), with the same alert choices.
- Each alert is encrypted for that one browser (RFC 8291, aes128gcm), so the
  push service passing it on can't read it, and signed with this server's
  own VAPID key (RFC 8292), made the first time it's needed and kept in the
  database. The private key never leaves the server.
- Only the browser makers' push services are sent to (Google, Mozilla,
  Apple, Microsoft), never an address someone typed, so a profile can't
  make the server call into the home network.
- A push service saying the browser is gone (404 or 410) drops it. A
  password change stops alerts to browsers until they sign up again.
- Endpoints and keys are never written to the log.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import struct
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..models import Setting, User, WebPushSub, utcnow
from ..saving import add_once, first_settings, put_setting

log = logging.getLogger(__name__)

# Tests swap in a fake web.
TRANSPORT: httpx.BaseTransport | None = None
TIMEOUT = 15
# Browsers per profile; signing up one more drops the one unused longest.
MAX_BROWSERS = 10
# How long a push service keeps trying a browser that's off (seconds).
TTL = 86400
RECORD = 4096
PRIVATE_KEY = "webpush_private"
PUBLIC_KEY = "webpush_public"
# The browser makers' push services, and the addresses under them.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
CONTACT = "https://requestarr.app"


class WebPushError(Exception):
    pass


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# --- this server's key -------------------------------------------------------------


def _public_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def _private_from(raw: bytes) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def server_key(db: Session) -> ec.EllipticCurvePrivateKey:
    """This server's VAPID key, made and saved the first time."""
    row = db.get(Setting, PRIVATE_KEY)
    replaced = False
    if row and row.value:
        try:
            return _private_from(unb64u(row.value))
        except ValueError:
            log.warning("The saved browser alert key was unreadable, so a new one was made")
            replaced = True
    # Reviewed: web push requires P-256 (RFC 8292's VAPID keys and RFC 8291's
    # message keys); browsers refuse any other curve.
    # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    key = ec.generate_private_key(ec.SECP256R1())
    raw = key.private_numbers().private_value.to_bytes(32, "big")
    made = {PRIVATE_KEY: b64u(raw), PUBLIC_KEY: b64u(_public_bytes(key))}
    if replaced:
        for name, value in made.items():
            put_setting(db, name, value)
    else:
        # The first key: two first asks at once agree on one, the first
        # saved (saving.first_settings), so both sign with the same key.
        saved = first_settings(db, made)
        if saved[PRIVATE_KEY] != made[PRIVATE_KEY]:
            key = _private_from(unb64u(saved[PRIVATE_KEY]))
    db.commit()
    if replaced:
        # Browsers signed up with the old key can't take alerts signed by this one.
        db.execute(delete(WebPushSub))
        db.commit()
    return key


def public_key(db: Session) -> str:
    """The key browsers sign up with (applicationServerKey), as base64url."""
    return b64u(_public_bytes(server_key(db)))


# --- signing up ----------------------------------------------------------------------


def endpoint_ok(endpoint: str | None) -> bool:
    """Only a browser maker's push service, over HTTPS."""
    try:
        parts = urlsplit(endpoint or "")
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    if len(endpoint) > 1000:
        return False
    return any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def keys_ok(p256dh: str | None, auth: str | None) -> bool:
    """The browser's public key (a P-256 point) and its 16-byte secret."""
    try:
        point = unb64u(p256dh or "")
        secret = unb64u(auth or "")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    except (ValueError, TypeError):
        return False
    return len(point) == 65 and len(secret) == 16


def register(
    db: Session, user: User, endpoint: str, p256dh: str, auth: str, sign_in_id: int | None = None
) -> None:
    sub = db.scalar(select(WebPushSub).where(WebPushSub.endpoint == endpoint))
    if sub is None:
        # The same browser signing up twice at once makes one row (saving.add_once).
        add_once(db, WebPushSub, endpoint=endpoint, user_id=user.id, p256dh=p256dh, auth=auth)
        sub = db.scalar(select(WebPushSub).where(WebPushSub.endpoint == endpoint))
    if sub.user_id != user.id:
        log.info("A browser moved from user %s to user %s", sub.user_id, user.id)
    sub.user_id = user.id
    sub.p256dh, sub.auth = p256dh, auth
    sub.session_epoch = user.session_epoch or 0
    sub.sign_in_id = sign_in_id
    sub.seen_at = utcnow()
    db.flush()
    extra = db.scalars(
        select(WebPushSub.id)
        .where(WebPushSub.user_id == user.id)
        .order_by(WebPushSub.seen_at.desc(), WebPushSub.id.desc())
        .offset(MAX_BROWSERS)
    ).all()
    if extra:
        db.execute(delete(WebPushSub).where(WebPushSub.id.in_(extra)))
    db.commit()
    log.info("User %s signed up a browser for alerts", user.id)


def forget(db: Session, user: User, endpoint: str) -> bool:
    gone = db.execute(
        delete(WebPushSub).where(WebPushSub.user_id == user.id, WebPushSub.endpoint == endpoint)
    )
    db.commit()
    return bool(gone.rowcount)


def _current(user: User):
    return (WebPushSub.user_id == user.id, WebPushSub.session_epoch == (user.session_epoch or 0))


def count(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(WebPushSub).where(*_current(user))) or 0


def has(db: Session, user: User, endpoint: str | None, sign_in_id: int | None = None) -> bool:
    """Whether this browser (its endpoint) gets this person's alerts. When
    it does, it's noted as this sign-in's (``sign_in_id``), so signing this
    one out stops them: that's how alerts from before sign-ins were kept,
    or from a sign-in that ran out, find theirs."""
    if not endpoint:
        return False
    sub = db.scalar(select(WebPushSub).where(*_current(user), WebPushSub.endpoint == endpoint))
    if sub is None:
        return False
    if sign_in_id is not None and sub.sign_in_id != sign_in_id:
        # Only noted when the database isn't busy: it's noted next time otherwise.
        from ..sessions import _quick_write

        _quick_write(db, update(WebPushSub).where(WebPushSub.id == sub.id).values(sign_in_id=sign_in_id))
    return True


@dataclass(frozen=True)
class Browser:
    id: int
    endpoint: str
    p256dh: str
    auth: str


def browsers_for(db: Session, user: User) -> list[Browser]:
    rows = db.scalars(select(WebPushSub).where(*_current(user)).order_by(WebPushSub.id))
    return [Browser(r.id, r.endpoint, r.p256dh, r.auth) for r in rows]


def contact(public_url: str | None, mail_from: str | None) -> str:
    """Who the push services can reach about this server (VAPID's sub)."""
    if public_url and public_url.startswith("https://"):
        return public_url.rstrip("/")
    if mail_from and "@" in mail_from:
        return f"mailto:{mail_from.strip()}"
    return CONTACT


# --- sending ---------------------------------------------------------------------------


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def encrypt(
    plaintext: bytes,
    ua_public: bytes,
    auth_secret: bytes,
    *,
    as_private: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """One aes128gcm record for one browser (RFC 8291). A fresh key pair
    and salt each time; tests pass the RFC's own."""
    # Reviewed: RFC 8291 fixes the message key to P-256; browsers refuse any
    # other curve.
    # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    as_public = _public_bytes(as_private)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    shared = as_private.exchange(ec.ECDH(), ua_key)
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    # One record, ended by the last-record delimiter.
    if len(plaintext) + 1 + 16 > RECORD:
        raise WebPushError("That alert is too long for a browser.")
    header = salt + struct.pack(">I", RECORD) + bytes([len(as_public)]) + as_public
    return header + AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)


def vapid_header(key: ec.EllipticCurvePrivateKey, endpoint: str, sub: str, now: float | None = None) -> str:
    """Authorization: vapid t=<signed token>, k=<this server's key> (RFC 8292)."""
    parts = urlsplit(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int((now or time.time()) + 12 * 3600),
        "sub": sub,
    }
    signing = (
        b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        + "."
        + b64u(json.dumps(claims, separators=(",", ":")).encode())
    )
    r, s = decode_dss_signature(key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
    token = signing + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={b64u(_public_bytes(key))}"


def message(title: str, body: str | None, link: str | None) -> bytes:
    """What the browser's service worker shows (public/sw.js)."""
    return json.dumps(
        {"title": title[:180], "body": (body or "")[:500], "link": link or "/alerts"}, separators=(",", ":")
    ).encode()


def send(
    browsers: list[Browser], key_raw: bytes, sub: str, title: str, body: str | None, link: str | None
) -> int:
    """Send one alert to these browsers. Returns how many push services
    took it. Runs on the alerts' background thread."""
    if not browsers:
        return 0
    key = _private_from(key_raw)
    data = message(title, body, link)
    sent, gone = 0, []
    with httpx.Client(transport=TRANSPORT, timeout=TIMEOUT, follow_redirects=False) as client:
        for b in browsers:
            if not endpoint_ok(b.endpoint):
                gone.append(b.id)
                continue
            try:
                payload = encrypt(data, unb64u(b.p256dh), unb64u(b.auth))
                r = client.post(
                    b.endpoint,
                    content=payload,
                    headers={
                        "Authorization": vapid_header(key, b.endpoint, sub),
                        "Content-Encoding": "aes128gcm",
                        "Content-Type": "application/octet-stream",
                        "TTL": str(TTL),
                        "Urgency": "normal",
                    },
                )
            except (httpx.HTTPError, ValueError, WebPushError) as e:
                log.warning("Browser alert not sent (%s)", e.__class__.__name__)
                continue
            if r.status_code in (404, 410):
                gone.append(b.id)
            elif r.status_code >= 400:
                log.warning("Browser alert not sent: the push service answered %s", r.status_code)
            else:
                sent += 1
    if gone:
        from ..db import SessionLocal

        with SessionLocal() as db:
            db.execute(delete(WebPushSub).where(WebPushSub.id.in_(gone)))
            db.commit()
        log.info("Dropped %s browser(s) that no longer take alerts", len(gone))
    return sent


def key_raw(db: Session) -> bytes:
    """This server's private key as bytes, for the background job."""
    return server_key(db).private_numbers().private_value.to_bytes(32, "big")
