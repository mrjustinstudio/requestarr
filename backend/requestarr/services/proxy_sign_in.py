"""Sign-in from a reverse proxy's header: Authelia, Authentik, oauth2-proxy
and other single sign-on services sign people in, then the proxy says who
they are in a header (Authelia: Remote-User; Authentik: X-authentik-username;
oauth2-proxy: X-Auth-Request-User).

- Off until an admin turns it on, on Settings, Sign-in.
- The header only counts on a connection from one of
  REQUESTARR_TRUSTED_PROXIES, and never when that's "*": anyone else could
  send it themselves.
- A name the proxy sends is linked to its profile the first time (a
  MediaLink of kind "proxy"), so renaming the profile later changes nothing.
  The first time, it's the profile with exactly that user name, or a new
  profile when an admin allows that. Requestarr trusts the proxy: whoever it
  says is signed in gets that profile.
- The header goes before the session cookie, since the proxy decides who is
  signed in on that browser. A name with no profile falls back to the
  cookie, so a password sign-in still works there. Phone and Apple TV
  tokens and admin keys go first, as before.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..models import MEDIA_PROXY, ROLE_USER, MediaLink, Setting, User, utcnow
from .words import tr

log = logging.getLogger(__name__)

DEFAULT_HEADER = "Remote-User"
FIELDS = ("on", "header", "email_header", "new_profiles", "sign_out_url")
SWITCHES = ("on", "new_profiles")

# Headers that mean something else, so can't carry the name.
NOT_ALLOWED = {
    "accept",
    "accept-language",
    "authorization",
    "content-length",
    "content-type",
    "cookie",
    "forwarded",
    "host",
    "origin",
    "referer",
    "user-agent",
    "x-api-key",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
}
HEADER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# A name from the proxy: printable, no control characters, short enough to keep.
VALUE_OK = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")
# How often a sign-in through the proxy updates "last signed in".
LAST_SEEN = timedelta(hours=1)


class ProxySignInError(ValueError):
    pass


def _setting_key(name: str) -> str:
    return f"proxy_sign_in_{name}"


def get(db: Session) -> dict:
    keys = [_setting_key(n) for n in FIELDS]
    rows = {r.key: r.value for r in db.scalars(select(Setting).where(Setting.key.in_(keys)))}
    out: dict = {}
    for name in FIELDS:
        value = rows.get(_setting_key(name), "")
        out[name] = value == "1" if name in SWITCHES else (value or None)
    out["header"] = out["header"] or DEFAULT_HEADER
    return out


def _header_name(raw, *, required: bool) -> str | None:
    name = (raw or "").strip()
    if not name:
        if required:
            raise ProxySignInError(tr("Enter the header your proxy puts the user name in."))
        return None
    if not HEADER_NAME.match(name) or name.lower() in NOT_ALLOWED:
        raise ProxySignInError(
            tr("{name} can't be used: pick the header your proxy adds, like Remote-User.", name=name)
        )
    return name


def _sign_out_url(raw) -> str | None:
    url = (raw or "").strip()
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 500:
        raise ProxySignInError(tr("The sign-out address must start with http:// or https://."))
    return url


def save(db: Session, values: dict) -> dict:
    clean = {
        "on": bool(values.get("on")),
        "header": _header_name(values.get("header"), required=True),
        "email_header": _header_name(values.get("email_header"), required=False),
        "new_profiles": bool(values.get("new_profiles")),
        "sign_out_url": _sign_out_url(values.get("sign_out_url")),
    }
    if clean["email_header"] and clean["email_header"].lower() == clean["header"].lower():
        raise ProxySignInError(tr("The email header must be a different one."))
    for name, value in clean.items():
        text = ("1" if value else "0") if name in SWITCHES else (value or "")
        row = db.get(Setting, _setting_key(name))
        if row is None:
            db.add(Setting(key=_setting_key(name), value=text))
        else:
            row.value = text
    db.commit()
    return get(db)


# --- who the proxy says it is ------------------------------------------------------


def wildcard() -> bool:
    return any(item.strip() == "*" for item in settings.trusted_proxies.split(","))


def through_proxy(request: Request) -> bool:
    """Whether the connection came from one of the trusted proxies, which
    are named one by one (never "*")."""
    from ..auth import _connection

    _, trusted = _connection(request)
    return trusted and not wildcard()


def _value(request: Request, header: str | None) -> str | None:
    if not header:
        return None
    raw = (request.headers.get(header) or "").strip()
    return raw if raw and VALUE_OK.match(raw) else None


def seen(db: Session, request: Request) -> dict:
    """What this request brought, for the Settings card's check."""
    cfg = get(db)
    proxy = through_proxy(request)
    return {
        "through_proxy": proxy,
        "wildcard": wildcard(),
        "name": _value(request, cfg["header"]) if proxy else None,
        "email": _value(request, cfg["email_header"]) if proxy else None,
    }


def _note(request: Request, problem: str, name: str) -> None:
    request.state.proxy_problem = {"problem": problem, "name": name}


def _new_profile(db: Session, request: Request, cfg: dict, name: str, ref: str) -> User:
    from . import alerts
    from .ombi import _clean_name, _free_name

    taken = {k: True for k in db.scalars(select(User.username_key)).all()}
    wanted = _clean_name(name)
    if len(wanted) < 2:
        wanted = "Sign-in user"
    profile_name = _free_name(wanted, taken)
    email = _value(request, cfg["email_header"])
    if email and (
        not alerts.email_ok(email)
        or db.scalar(select(User.id).where(User.email == email).limit(1)) is not None
    ):
        email = None
    user = User(
        username=profile_name,
        username_key=" ".join(profile_name.split()).lower(),
        display_name=name if name != profile_name and len(name) <= 128 else None,
        password_hash="",
        role=ROLE_USER,
        email=email,
    )
    db.add(user)
    db.flush()
    db.add(MediaLink(user_id=user.id, kind=MEDIA_PROXY, ref=ref, name=name))
    return user


def user_for(db: Session, request: Request) -> User | None:
    """The profile the proxy's header signs in to, or None (header off, not
    sent, not from a trusted proxy, or no profile for that name)."""
    cfg = get(db)
    if not cfg["on"] or not through_proxy(request):
        return None
    name = _value(request, cfg["header"])
    if name is None:
        return None
    ref = name.lower()
    try:
        user = _find(db, request, cfg, name, ref)
    except IntegrityError:
        # Two first visits at once: the other one made the link.
        db.rollback()
        link = db.scalar(select(MediaLink).where(MediaLink.kind == MEDIA_PROXY, MediaLink.ref == ref))
        user = db.get(User, link.user_id) if link else None
    if user is None or not user.is_active:
        if user is not None:
            _note(request, "off", name)
        return None
    now = utcnow()
    if user.last_login_at is None or now - user.last_login_at > LAST_SEEN:
        user.last_login_at = now
        db.commit()
    request.state.by_proxy = True
    return user


def _find(db: Session, request: Request, cfg: dict, name: str, ref: str) -> User | None:
    link = db.scalar(select(MediaLink).where(MediaLink.kind == MEDIA_PROXY, MediaLink.ref == ref))
    if link is not None:
        if link.name != name:
            link.name = name
            db.commit()
        return db.get(User, link.user_id)
    key = " ".join(name.split()).lower()
    user = db.scalar(select(User).where(User.username_key == key))
    if user is not None:
        if db.scalar(
            select(MediaLink.id).where(MediaLink.user_id == user.id, MediaLink.kind == MEDIA_PROXY).limit(1)
        ):
            # That profile already belongs to another name at the proxy.
            _note(request, "taken", name)
            return None
        if not user.is_active:
            return user
        db.add(MediaLink(user_id=user.id, kind=MEDIA_PROXY, ref=ref, name=name))
        db.commit()
        log.info("User %s linked to their sign-in proxy name", user.id)
        return user
    if not cfg["new_profiles"]:
        _note(request, "new", name)
        return None
    user = _new_profile(db, request, cfg, name, ref)
    db.commit()
    log.info("User %s made at their first sign-in through the proxy", user.id)
    return user


def problem_words(problem: dict | None) -> str | None:
    """Why the proxy's name didn't sign in, for the sign-in page."""
    if not problem:
        return None
    name = problem["name"]
    if problem["problem"] == "off":
        return tr("Your sign-in name {name} goes to an account that is turned off. Ask an admin.", name=name)
    if problem["problem"] == "taken":
        return tr(
            "The user called {name} is linked to another sign-in name. Ask an admin, or sign in with a password.",
            name=name,
        )
    return tr(
        "Your sign-in name {name} has no Requestarr account yet. Ask an admin, or sign in with a password.",
        name=name,
    )
