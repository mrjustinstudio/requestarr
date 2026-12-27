"""Sign-in: first-run setup, sign in and out, and changing your own password."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import sessions
from ..auth import (
    bearer_token,
    clear_session_cookie,
    client_ip,
    forget_setup_code,
    from_home,
    set_session_cookie,
    setup_code,
    setup_code_matches,
    signed_in_user,
    user_from_request,
)
from ..config import settings
from ..db import get_session
from ..models import ROLE_ADMIN, User, utcnow
from ..passwords import hash_password, password_problem, verify_password
from .common import clean_username, user_out, username_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class FirstAdmin(Credentials):
    # Needed only from outside the home network: the code in the log.
    setup_code: str | None = Field(default=None, max_length=40)


class SignIn(Credentials):
    # The phone app asks for a token to send as "Authorization: Bearer".
    want_token: bool = False


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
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
            detail=f"Too many wrong passwords. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )


def _user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


@router.get("/status")
def status(request: Request, db: Session = Depends(get_session)) -> dict:
    user = user_from_request(request, db)
    out = {"setup_needed": _user_count(db) == 0, "user": user_out(user) if user else None}
    if out["setup_needed"]:
        out["setup_code_needed"] = _code_needed(request)
        if out["setup_code_needed"]:
            setup_code(request.app)
    if user and bearer_token(request):
        # A fresh token each time the phone app opens, so it stays signed in
        # while it's used at least once a month.
        out["token"] = sessions.make_token(db, user.id, user.session_epoch)
    return out


def _code_needed(request: Request) -> bool:
    return not (settings.allow_remote_setup or from_home(request, first_admin=True))


@router.post("/setup")
def setup(body: FirstAdmin, request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    """Create the first admin. Only works while there are no profiles: from
    the home network, or from anywhere with the setup code Requestarr writes
    to its log (or with REQUESTARR_ALLOW_REMOTE_SETUP on). Wrong codes count
    like wrong passwords."""
    if _user_count(db):
        raise HTTPException(status_code=409, detail="Setup is already done. Please sign in.")
    _locked(request)
    ip = client_ip(request)
    if _code_needed(request):
        setup_code(request.app)
        if not body.setup_code:
            raise HTTPException(
                status_code=403,
                detail="Requestarr can't tell that you're on your home network. "
                "Enter the setup code from its log.",
            )
        if not setup_code_matches(request.app, body.setup_code):
            _throttle(request).failed(ip, everyone=_everyone(request))
            log.warning("Wrong setup code from %s", ip)
            raise HTTPException(
                status_code=403, detail="That setup code isn't right. Use the newest one in the log."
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
    db.commit()
    forget_setup_code(request.app)
    log.info("First admin profile created from %s", ip)
    set_session_cookie(response, request, db, user)
    return {"setup_needed": False, "user": user_out(user)}


@router.post("/login")
def login(body: SignIn, request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    _locked(request)
    ip = client_ip(request)
    user = db.scalar(select(User).where(User.username_key == username_key(body.username)))
    ok = verify_password(body.password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        _throttle(request).failed(ip, everyone=_everyone(request))
        log.warning("Wrong user name or password from %s", ip)
        raise HTTPException(status_code=401, detail="Wrong user name or password.")
    _throttle(request).succeeded(ip)
    user.last_login_at = utcnow()
    db.commit()
    if body.want_token:
        return {"user": user_out(user), "token": sessions.make_token(db, user.id, user.session_epoch)}
    set_session_cookie(response, request, db, user)
    return {"user": user_out(user)}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    clear_session_cookie(response, request)
    return {"ok": True}


@router.post("/password")
def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    user: User = Depends(signed_in_user),
    db: Session = Depends(get_session),
) -> dict:
    """Change your own password. Signs out your other sessions."""
    _locked(request, everyone=False)
    if not verify_password(body.current_password, user.password_hash):
        _throttle(request).failed(client_ip(request), everyone=False)
        raise HTTPException(status_code=400, detail="Your current password isn't right.")
    problem = password_problem(body.new_password, user.username)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail="Pick a password different from the current one.")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.session_epoch += 1
    user.password_changed_at = utcnow()
    db.commit()
    log.info("Profile %s changed its password", user.id)
    if bearer_token(request):
        # The phone's old token stopped working with the password change.
        return {"user": user_out(user), "token": sessions.make_token(db, user.id, user.session_epoch)}
    set_session_cookie(response, request, db, user)
    return {"user": user_out(user)}
