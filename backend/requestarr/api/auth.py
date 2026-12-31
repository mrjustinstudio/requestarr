"""Sign-in: first-run setup, sign in and out, and changing your own password."""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import sessions
from ..auth import (
    COOKIE,
    app_token,
    bearer_token,
    clear_session_cookie,
    client_ip,
    forget_setup_code,
    from_home,
    need_fresh_sign_in,
    set_session_cookie,
    setup_code,
    setup_code_matches,
    signed_in_user,
    user_from_request,
)
from ..config import settings
from ..db import get_session
from ..models import ROLE_ADMIN, SIGN_IN_APP, User, utcnow
from ..models import SignIn as SignInRow
from ..passwords import hash_password, password_problem, verify_password
from ..services import eventlog, lifecycle, media, proxy_sign_in, roles
from ..services.words import tr, tr_n
from .common import clean_username, me_out, username_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class FirstAdmin(Credentials):
    # Needed only from outside the home network: the code in the log.
    setup_code: str | None = Field(default=None, max_length=40)


class SignIn(Credentials):
    # The phone and TV apps ask for a token to send as "Authorization: Bearer".
    want_token: bool = False
    # The app's name for the phone or TV it's on ("Pixel 8", "Apple TV"),
    # shown where you're signed in. Optional; without it, the browser and
    # system from the User-Agent.
    device: str | None = Field(default=None, max_length=64)


class PasswordChange(BaseModel):
    # Not needed by a profile that has no password yet (one made from a
    # Plex, Jellyfin or Emby sign-in).
    current_password: str = Field(default="", max_length=256)
    new_password: str = Field(max_length=256)


def _throttle(request: Request):
    return request.app.state.login_throttle


def _everyone(request: Request) -> bool:
    """Whether this sign-in counts toward (and meets) the everyone-wide
    limit: only sign-ins from outside the home network do."""
    return not from_home(request)


def _locked(request: Request, *, everyone: bool = True) -> None:
    wait = _throttle(request).retry_after(client_ip(request), everyone=everyone and _everyone(request))
    if wait:
        minutes = max(1, (wait + 59) // 60)
        raise HTTPException(
            status_code=429,
            detail=tr_n(
                minutes,
                "Too many wrong passwords. Try again in {n} minute.",
                "Too many wrong passwords. Try again in {n} minutes.",
            ),
            headers={"Retry-After": str(wait)},
        )


def _user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


@router.get("/status")
def status(request: Request, db: Session = Depends(get_session)) -> dict:
    user = user_from_request(request, db)
    out = {
        "setup_needed": _user_count(db) == 0,
        "user": me_out(db, user) if user else None,
        # The media servers people can sign in with.
        "media_sign_in": media.sign_in_kinds(db),
    }
    if user and getattr(request.state, "by_proxy", False):
        # Signed in by a reverse proxy: signing out happens there.
        out["by_proxy"] = True
        out["sign_out_url"] = proxy_sign_in.get(db)["sign_out_url"]
    elif not user:
        problem = proxy_sign_in.problem_words(getattr(request.state, "proxy_problem", None))
        if problem:
            out["proxy_problem"] = problem
    if user and user.is_admin:
        # The account menu's Restart (in Docker) or Shut down (on its own),
        # and this run's id: the Restarting page reloads once it changes.
        out["stop"] = lifecycle.kind()
        out["boot"] = lifecycle.BOOT
    if user:
        # What can be searched for and asked for: kinds whose app isn't
        # connected are hidden everywhere.
        out["kinds"] = roles.kinds_for(db, user)
        # The ones it can also ask for in 4K.
        out["kinds_4k"] = roles.kinds_4k_for(db, user)
    if out["setup_needed"]:
        out["setup_code_needed"] = _code_needed(request)
        if out["setup_code_needed"]:
            setup_code(request.app)
    data = getattr(request.state, "sign_in", None)
    app = getattr(request.state, "sign_in_kind", None) == SIGN_IN_APP
    if user and data is not None and app and bearer_token(request):
        # A fresh token each time the phone or TV app opens, so it stays
        # signed in while it's used at least once a month. Only an app's own
        # sign-in: a browser's cookie sent this way isn't renewed, so a copy
        # of one still runs out 30 days after its sign-in.
        out["token"] = sessions.renew(db, user, data)
    return out


def _code_needed(request: Request) -> bool:
    return not (settings.allow_remote_setup or from_home(request, first_admin=True))


# Two setups at once (a double click) take turns: the second finds the first
# admin and hears setup is done, instead of making a second admin or
# clashing on the name. One process, so a lock in memory is enough.
_SETTING_UP = threading.Lock()


@router.post("/setup")
def setup(body: FirstAdmin, request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    """Create the first admin. Only works while there are no profiles: from
    the home network, or from anywhere with the setup code Requestarr writes
    to its log (or with REQUESTARR_ALLOW_REMOTE_SETUP on). Wrong codes count
    like wrong passwords."""
    with _SETTING_UP:
        return _setup(body, request, response, db)


def _setup(body: FirstAdmin, request: Request, response: Response, db: Session) -> dict:
    if _user_count(db):
        raise HTTPException(status_code=409, detail=tr("Setup is already done. Please sign in."))
    _locked(request)
    ip = client_ip(request)
    if _code_needed(request):
        setup_code(request.app)
        if not body.setup_code:
            raise HTTPException(
                status_code=403,
                detail=tr(
                    "Requestarr can't tell that you're on your home network. "
                    "Enter the setup code from its log."
                ),
            )
        if not setup_code_matches(request.app, body.setup_code):
            _throttle(request).failed(ip, everyone=_everyone(request))
            log.warning("Wrong setup code from %s", ip)
            raise HTTPException(
                status_code=403, detail=tr("That setup code isn't right. Use the newest one in the log.")
            )
    name = clean_username(body.username)
    problem = password_problem(body.password, name)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    user = User(
        username=name,
        username_key=username_key(name),
        password_hash=hash_password(body.password),
        role=ROLE_ADMIN,
        auto_approve=True,
        last_login_at=utcnow(),
        password_changed_at=utcnow(),
    )
    db.add(user)
    db.flush()
    eventlog.record(db, "setup.admin", by=user)
    db.commit()
    forget_setup_code(request.app)
    log.info("First admin user created from %s", ip)
    set_session_cookie(response, request, db, user)
    return {"setup_needed": False, "user": me_out(db, user)}


@router.post("/login")
def login(body: SignIn, request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    _locked(request)
    ip = client_ip(request)
    user = db.scalar(select(User).where(User.username_key == username_key(body.username)))
    ok = verify_password(body.password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        _throttle(request).failed(ip, everyone=_everyone(request))
        # Reviewed: logs the address only, never the name or password typed.
        # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
        log.warning("Wrong user name or password from %s", ip)
        raise HTTPException(status_code=401, detail=tr("Wrong user name or password."))
    _throttle(request).succeeded(ip)
    user.last_login_at = utcnow()
    db.commit()
    if body.want_token:
        # The phone and TV: with what can be asked for, as /auth/status says.
        return {
            "user": me_out(db, user),
            "token": app_token(db, user, request, body.device),
            "kinds": roles.kinds_for(db, user),
            "kinds_4k": roles.kinds_4k_for(db, user),
        }
    set_session_cookie(response, request, db, user)
    return {"user": me_out(db, user)}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    """Sign out of this browser (or app), and end its sign-in on the
    server, so a copy of its cookie or token stops working too. Someone a
    reverse proxy signed in also gets its sign-out address, if an admin gave
    one: otherwise the proxy signs them straight back in."""
    clear_session_cookie(response, request)
    sessions.end(db, sessions.read_token(db, bearer_token(request) or request.cookies.get(COOKIE)))
    db.commit()
    user = user_from_request(request, db)
    if user is not None and getattr(request.state, "by_proxy", False):
        return {"ok": True, "sign_out_url": proxy_sign_in.get(db)["sign_out_url"]}
    return {"ok": True}


def _own_sign_ins(request: Request, user: User = Depends(signed_in_user)) -> User:
    """Your own sign-ins: a person signed in, never an admin key."""
    if getattr(request.state, "by_key", False):
        raise HTTPException(
            status_code=403, detail=tr("An admin key can't do that. Sign in to Requestarr instead.")
        )
    return user


@router.get("/sign-ins")
def sign_ins(
    request: Request, user: User = Depends(_own_sign_ins), db: Session = Depends(get_session)
) -> dict:
    """Where you're signed in, the one most lately used first: for each,
    the browser and system (or the app's device), and when it signed in
    and was last used. Never an address."""
    here = getattr(request.state, "sign_in_id", None)
    by_proxy = bool(getattr(request.state, "by_proxy", False))
    rows = db.scalars(
        select(SignInRow)
        .where(SignInRow.user_id == user.id)
        .order_by(SignInRow.last_seen_at.desc(), SignInRow.id.desc())
    ).all()
    return {
        "sign_ins": [
            {
                "id": r.id,
                "kind": r.kind,
                "label": r.label,
                "signed_in_at": r.created_at.isoformat(),
                "last_used_at": r.last_seen_at.isoformat(),
                "current": r.id == here,
            }
            for r in rows
        ],
        # Some alerts belong to no sign-in here yet (from before this
        # version): signing one place out may not stop those. For someone a
        # reverse proxy signs in, phones only: that browser's own alerts
        # never have a sign-in here, so it would always show.
        "older_alerts": sessions.alerts_without_sign_in(db, user, browsers=not by_proxy),
        # Signed in by a reverse proxy: this browser isn't on the list.
        "proxy": by_proxy,
    }


@router.delete("/sign-ins/{sign_in_id}")
def end_sign_in(
    request: Request,
    response: Response,
    sign_in_id: int = Path(ge=1, le=2**63 - 1),
    user: User = Depends(_own_sign_ins),
    db: Session = Depends(get_session),
) -> dict:
    """Signs one place out, such as a lost phone: its cookie or token stops
    working at once, and the alerts it signed up for stop. Signing out this
    one clears its cookie too."""
    if not sessions.end_one(db, user.id, sign_in_id):
        raise HTTPException(status_code=404, detail=tr("That sign-in has already ended."))
    db.commit()
    log.info("User %s signed out sign-in %s", user.id, sign_in_id)
    if sign_in_id == getattr(request.state, "sign_in_id", None):
        clear_session_cookie(response, request)
    return {"ok": True}


@router.post("/logout-everywhere")
def logout_everywhere(
    request: Request,
    response: Response,
    user: User = Depends(_own_sign_ins),
    db: Session = Depends(get_session),
) -> dict:
    """Signs you out on every browser, phone and TV, this one too, without
    changing your password. Alerts stop on all of them until each signs up
    again. Someone a reverse proxy signed in gets its sign-out address, as
    with Sign out, if an admin gave one."""
    sessions.end_everywhere(db, user)
    eventlog.record(db, "account.sign_out_everywhere", by=user)
    db.commit()
    log.info("User %s signed out everywhere", user.id)
    clear_session_cookie(response, request)
    if getattr(request.state, "by_proxy", False):
        return {"ok": True, "sign_out_url": proxy_sign_in.get(db)["sign_out_url"]}
    return {"ok": True}


@router.post("/password")
def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    user: User = Depends(signed_in_user),
    db: Session = Depends(get_session),
) -> dict:
    """Change your own password, or choose one for a profile that signs in
    with a media server. Signs out your other sessions."""
    _locked(request, everyone=False)
    if not user.password_hash:
        # No current password to ask for (a profile made from a media
        # sign-in): a recent sign-in instead.
        need_fresh_sign_in(request, db)
    if user.password_hash and not verify_password(body.current_password, user.password_hash):
        _throttle(request).failed(client_ip(request), everyone=False)
        raise HTTPException(status_code=400, detail=tr("Your current password isn't right."))
    problem = password_problem(body.new_password, user.username)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail=tr("Pick a password different from the current one."))
    # The sign-in this came from: an app's gets a new app token, anything
    # else (a browser's, even one sent as a token) a new cookie.
    app = bearer_token(request) is not None and getattr(request.state, "sign_in_kind", None) == SIGN_IN_APP
    here = db.get(SignInRow, getattr(request.state, "sign_in_id", None) or 0)
    label = here.label if here is not None else None
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    # Every other sign-in ends; this one gets a new one below.
    sessions.end_everywhere(db, user)
    user.password_changed_at = utcnow()
    eventlog.record(db, "account.password", by=user)
    db.commit()
    log.info("User %s changed their password", user.id)
    if app:
        # The app's old token stopped working with the password change.
        return {"user": me_out(db, user), "token": app_token(db, user, request, label)}
    set_session_cookie(response, request, db, user)
    return {"user": me_out(db, user)}
