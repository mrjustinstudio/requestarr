"""Who is signed in: the session cookie (web) or bearer token (phone app),
and the FastAPI dependencies that guard every API route.

- ``signed_in_user``: any signed-in profile, even one that still has to
  choose its own password (used by the change-password route).
- ``current_user``: a signed-in profile that has chosen its own password.
- ``require_admin``: the same, with the admin role.
- ``require_signed_in_admin``: an admin who is signed in, not a script with
  an admin key (making keys, restoring a backup).

Admin keys (services/apps.py), sent in X-Api-Key, sign a call in as the
admin who made the key, when there's no session cookie or phone token.

Where a visitor comes from:

- ``ForwardedFor`` believes a reverse proxy's X-Forwarded-For and
  X-Forwarded-Proto only when the connection comes from one of
  REQUESTARR_TRUSTED_PROXIES, and remembers where it came from.
- ``from_home`` says whether a request plainly comes from the home network.
  Forwarded headers from any other address mean no: the visitor could be
  anyone, and the headers could be made up.
- ``setup_code`` is the one-time code, written to the log, that lets the
  first admin be made from anywhere else.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import secrets
import time

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from . import sessions
from .config import settings
from .db import get_session
from .models import SIGN_IN_APP, SIGN_IN_WEB, User
from .services.words import keep, tr

COOKIE = "requestarr_session"
log = logging.getLogger(__name__)

# Where the connection itself came from, and whether that's a trusted proxy.
PEER = "requestarr.peer"


class ForwardedFor:
    """Puts the visitor's address and scheme in place of a trusted reverse
    proxy's, from its X-Forwarded-For and X-Forwarded-Proto (uvicorn's
    ProxyHeadersMiddleware does that part, with REQUESTARR_TRUSTED_PROXIES).
    It also remembers where the connection came from, and whether that's
    one of the trusted proxies, for ``from_home``."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        proxy = ProxyHeadersMiddleware(self.app, trusted_hosts=settings.trusted_proxies)
        client = scope.get("client")
        peer = client[0] if client else None
        scope[PEER] = (peer, peer in proxy.trusted_hosts)
        return await proxy(scope, receive, send)


def client_ip(request: Request) -> str:
    # Behind a trusted reverse proxy ForwardedFor has already put the
    # visitor's address here.
    host = request.client.host if request.client else "unknown"
    if "x-forwarded-for" not in request.headers and _is_proxy(host):
        # The proxy itself, not saying who the visitor is: don't take its
        # (home) address for theirs.
        return "unknown"
    return host


def _is_proxy(host: str) -> bool:
    """Whether ``host`` is one of the trusted proxies (loopback aside: a
    request from the server itself is local)."""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.is_loopback:
        return False
    for item in settings.trusted_proxies.split(","):
        item = item.strip()
        if not item or item == "*":
            continue
        try:
            if addr in ipaddress.ip_network(item, strict=False):
                return True
        except ValueError:
            continue
    return False


HOME_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)


# Docker's own networks. An address here can be a reverse proxy in another
# container, passing on visitors from the internet without saying so.
DOCKER_NETWORKS = (ipaddress.ip_network("172.16.0.0/12"),)

# Headers a proxy uses to say who the visitor is.
FORWARDED_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")


def _address(ip: str):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr


def is_home_address(ip: str) -> bool:
    addr = _address(ip)
    return addr is not None and any(addr in net for net in HOME_NETWORKS)


def _connection(request: Request) -> tuple[str | None, bool]:
    """Where the connection came from, and whether that's a trusted proxy."""
    scope = getattr(request, "scope", None) or {}
    if PEER in scope:
        return scope[PEER]
    return (request.client.host if request.client else None), False


def from_home(request: Request, *, first_admin: bool = False) -> bool:
    """Whether the request plainly comes from the home network.

    - Forwarded headers from an address that isn't a trusted proxy: no. The
      visitor behind them could be anyone, and the headers could be made up.
    - ``first_admin`` (making the first admin): a Docker network address
      that isn't a trusted proxy doesn't count either. It may be a reverse
      proxy in another container that doesn't say who its visitors are.
    """
    _, trusted = _connection(request)
    if not trusted and any(name in request.headers for name in FORWARDED_HEADERS):
        return False
    ip = client_ip(request)
    if not is_home_address(ip):
        return False
    if first_admin and not trusted:
        addr = _address(ip)
        if any(addr in net for net in DOCKER_NETWORKS):
            return False
    return True


# --- the setup code ----------------------------------------------------------------

# No 0/O or 1/I, so it can't be misread.
SETUP_CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SETUP_CODE_LOG_SECONDS = 60


def setup_code(app) -> str:
    """The one-time code that lets the first admin be made from outside the
    home network. It's made when first needed, written to the log (never
    shown on a page or sent anywhere), and forgotten once the first admin
    exists. It's written again when asked for, at most once a minute, so
    it's near the end of the log."""
    code = getattr(app.state, "setup_code", None)
    if code is None:
        code = "-".join("".join(secrets.choice(SETUP_CODE_LETTERS) for _ in range(4)) for _ in range(3))
        app.state.setup_code = code
        app.state.setup_code_logged = None
    last = getattr(app.state, "setup_code_logged", None)
    now = time.monotonic()
    if last is None or now - last >= SETUP_CODE_LOG_SECONDS:
        app.state.setup_code_logged = now
        log.warning(
            "No admin user yet. Make it on Requestarr's website from your home network, "
            "or from anywhere with this setup code: %s",
            code,
        )
    return code


def setup_code_matches(app, typed: str | None) -> bool:
    code = getattr(app.state, "setup_code", None)
    if not code or not typed:
        return False

    def clean(text: str) -> str:
        return re.sub(r"[\s-]", "", text).upper()

    return secrets.compare_digest(clean(typed), clean(code))


def forget_setup_code(app) -> None:
    app.state.setup_code = None
    app.state.setup_code_logged = None


def _drop_root_cookie(response: Response, request: Request) -> None:
    """Under a URL base, a cookie from when Requestarr ran at the root would
    still be sent (and win, or outlive a sign-out), so it goes."""
    if settings.url_base:
        response.delete_cookie(
            COOKIE, path="/", httponly=True, samesite="lax", secure=request.url.scheme == "https"
        )


# The browser and system a sign-in is shown as, from its User-Agent. Only
# these words are kept, never the whole header or an address.
_BROWSERS = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("Firefox/", "Firefox"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
_SYSTEMS = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("CrOS", "ChromeOS"),
    ("Windows", "Windows"),
    ("Mac OS X", "Mac"),
    ("Linux", "Linux"),
)


def browser_label(user_agent: str) -> str:
    ua = (user_agent or "")[:512]
    browser = next((name for mark, name in _BROWSERS if mark in ua), "")
    system = next((name for mark, name in _SYSTEMS if mark in ua), "")
    return " · ".join(x for x in (browser, system) if x)


# What an app's sign-in may be called (the phone or TV app says): letters,
# digits and a little punctuation, nothing that could be read as markup or
# a link.
_DEVICE = re.compile(r"[^\w .,·()+'-]")


def device_label(device: str | None, request: Request) -> str:
    label = " ".join(_DEVICE.sub("", device or "").split())[:40]
    return label or browser_label(request.headers.get("user-agent", ""))


def app_token(db: Session, user: User, request: Request, device: str | None = None) -> str:
    """A new sign-in for the phone or TV app; gives the token it sends."""
    return sessions.start(db, user, kind=SIGN_IN_APP, label=device_label(device, request))


def set_session_cookie(response: Response, request: Request, db: Session, user: User) -> None:
    """Starts a new sign-in for this browser and sets its cookie."""
    token = sessions.start(
        db, user, kind=SIGN_IN_WEB, label=browser_label(request.headers.get("user-agent", ""))
    )
    _drop_root_cookie(response, request)
    response.set_cookie(
        COOKIE,
        token,
        max_age=sessions.MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path=settings.url_base or "/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    _drop_root_cookie(response, request)
    response.delete_cookie(
        COOKIE,
        path=settings.url_base or "/",
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )


def bearer_token(request: Request) -> str | None:
    """The phone and TV apps sign their calls with "Authorization: Bearer
    <token>" instead of a cookie. It's the same kind of signed token the
    cookie holds, but only an app's own sign-in is renewed (api/auth.py)."""
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    return (token.strip() or None) if scheme.lower() == "bearer" else None


API_KEY_HEADER = "x-api-key"


def user_from_request(request: Request, db: Session) -> User | None:
    """Who is signed in: the phone's token, else an admin key, else the
    name a trusted reverse proxy sends (services/proxy_sign_in.py), else the
    session cookie."""
    bearer = bearer_token(request)
    token = bearer or request.cookies.get(COOKIE)
    if token is None and API_KEY_HEADER in request.headers:
        from .services import apps

        user = apps.admin_for(db, request.headers.get(API_KEY_HEADER))
        if user is not None:
            request.state.by_key = True
        return user
    if bearer is None:
        from .services import proxy_sign_in

        user = proxy_sign_in.user_for(db, request)
        if user is not None:
            return user
    data = sessions.read_token(db, token)
    if data is None:
        return None
    user = db.get(User, data.user_id)
    if user is None or not user.is_active or user.session_epoch != data.epoch:
        return None
    # Ended on the server (signed out, or signed out everywhere).
    row = sessions.find(db, data)
    if row is None:
        return None
    request.state.sign_in = data
    request.state.sign_in_id = row.id
    request.state.sign_in_kind = row.kind
    return user


def need_fresh_sign_in(request: Request, db: Session) -> None:
    """For what would outlast this sign-in (choosing a first password,
    linking a media account): only from a sign-in made in the last
    sessions.FRESH, so a copied cookie or token can't turn itself into a
    way in that never runs out. A reverse proxy's sign-in is its own."""
    if getattr(request.state, "by_proxy", False):
        return
    if not sessions.fresh(db, getattr(request.state, "sign_in_id", None)):
        raise HTTPException(
            status_code=403,
            detail=tr(
                "Sign out and sign in again, then try once more: this needs a sign-in from the last 10 minutes."
            ),
        )


def signed_in_user(request: Request, db: Session = Depends(get_session)) -> User:
    user = user_from_request(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail=tr("Please sign in."))
    return user


def current_user(user: User = Depends(signed_in_user)) -> User:
    if user.must_change_password:
        raise HTTPException(status_code=403, detail=tr("Choose your own password first."))
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail=tr("Only admins can do that."))
    return user


def require_manager(user: User = Depends(current_user)) -> User:
    """Admins and request managers: approving, declining and changing
    everyone's requests."""
    if not user.can_manage:
        raise HTTPException(status_code=403, detail=tr("Only admins and request managers can do that."))
    return user


def _needs(right: str, sentence: str):
    def check(user: User = Depends(current_user)) -> User:
        if not user.can(right):
            raise HTTPException(status_code=403, detail=tr(sentence))
        return user

    return check


# Parts of an admin's work a role can be trusted with (Role.can_problems,
# can_users, can_settings). Admins and admin keys pass all three.
require_problems = _needs("problems", keep("Only admins and roles that handle problem reports can do that."))
require_profiles = _needs("users", keep("Only admins and roles that manage users can do that."))
require_settings = _needs("settings", keep("Only admins and roles that change settings can do that."))


def require_signed_in_admin(request: Request, user: User = Depends(require_admin)) -> User:
    if getattr(request.state, "by_key", False):
        raise HTTPException(
            status_code=403, detail=tr("An admin key can't do that. Sign in to Requestarr instead.")
        )
    return user
