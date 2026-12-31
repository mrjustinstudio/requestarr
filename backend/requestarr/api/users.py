"""Profiles, for admins: make them, change their role (admin, request
manager or user), turn them off, pick what approves itself, reset a
forgotten password, remove them."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import sessions
from ..auth import require_profiles
from ..db import get_session
from ..limits import MAX_LIMIT, all_status
from ..models import KINDS, ROLE_ADMIN, User
from ..passwords import hash_password, password_problem
from ..saving import clash_means
from ..services import avatars, eventlog, media, problem_files, roles, routing, unlisted
from ..services.words import tr
from .common import clean_username, user_out, username_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/users", tags=["users"])

Role = Literal["admin", "manager", "user"]
Kind = Literal[
    "movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "youtube", "subtitles"
]
# Per kind: a number (0 = can't request it) or null to follow the server default.
Limits = dict[Kind, Annotated[int, Field(ge=0, le=MAX_LIMIT)] | None]


class UserCreate(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=128)
    # "admin", or a role: role_id (GET /roles), or the starting ones by
    # their old names, "manager" and "user".
    role: Role = "user"
    role_id: int | None = None
    # Every kind at once (before 1.0); auto_approve_kinds wins when both
    # come. Neither: the role's.
    auto_approve: bool = False
    auto_approve_kinds: list[Kind] | None = None
    limits: Limits | None = None
    # The first password comes from the admin, so by default the person
    # picks their own at their first sign-in.
    must_change_password: bool = True


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    role: Role | None = None
    role_id: int | None = None
    is_active: bool | None = None
    auto_approve: bool | None = None
    # The profile's own pick; null goes back to its role's.
    auto_approve_kinds: list[Kind] | None = None
    # Only the kinds given change.
    limits: Limits | None = None


class PasswordReset(BaseModel):
    password: str = Field(max_length=256)


def _get(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail=tr("No such user."))
    return user


def _other_active_admins(db: Session, user_id: int) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == ROLE_ADMIN, User.is_active.is_(True), User.id != user_id)
        )
        or 0
    )


def _give_role(db: Session, actor: User, user: User, legacy: str | None, role_id: int | None) -> None:
    try:
        if not actor.is_admin:
            role = roles.to_give(db, legacy, role_id)
            if role is None:
                raise HTTPException(status_code=403, detail=tr("Only admins can make admins."))
            if not roles.givable(actor, role):
                raise HTTPException(
                    status_code=403,
                    detail=tr("You can't give the {role} role: it can do more than yours.", role=role.name),
                )
        roles.give(db, user, role_id=None if legacy == ROLE_ADMIN else role_id, legacy=legacy)
    except roles.RoleProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


def _may_change(actor: User, user: User) -> None:
    """Someone who manages profiles but isn't an admin changes only other
    profiles that aren't admins (their own goes through My account)."""
    if actor.is_admin:
        return
    if user.is_admin:
        raise HTTPException(status_code=403, detail=tr("Only admins can change an admin."))
    if user.id == actor.id:
        raise HTTPException(
            status_code=403, detail=tr("Change your own details on My account. Ask an admin for the rest.")
        )


def _out(db: Session, user: User) -> dict:
    # With the media-server accounts it signs in with.
    return user_out(user) | {"media": media.links_out(db, user.id)}


@router.get("")
def list_users(_: User = Depends(require_profiles), db: Session = Depends(get_session)) -> list[dict]:
    links = media.links_by_profile(db)
    return [
        user_out(u) | {"media": links.get(u.id, [])}
        for u in db.scalars(select(User).order_by(User.username_key)).all()
    ]


@router.post("", status_code=201)
def create_user(
    body: UserCreate, admin: User = Depends(require_profiles), db: Session = Depends(get_session)
) -> dict:
    name = clean_username(body.username)
    if db.scalar(select(User).where(User.username_key == username_key(name))):
        raise HTTPException(status_code=409, detail=tr("That user name is taken."))
    problem = password_problem(body.password, name)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    user = User(
        username=name,
        username_key=username_key(name),
        display_name=(body.display_name or "").strip() or None,
        password_hash=hash_password(body.password),
        must_change_password=body.must_change_password,
    )
    _give_role(
        db,
        admin,
        user,
        body.role if "role" in body.model_fields_set or body.role_id is None else None,
        body.role_id,
    )
    if body.auto_approve_kinds is not None:
        user.set_auto_kinds(body.auto_approve_kinds)
    elif body.auto_approve:
        user.set_auto_kinds(KINDS)
    for kind, value in (body.limits or {}).items():
        user.set_own_limit(kind, value)
    # Another save that took the name a moment ago: the same answer as above.
    with clash_means(db, lambda: HTTPException(status_code=409, detail=tr("That user name is taken."))):
        db.add(user)
        db.flush()
        eventlog.record(db, "user.add", by=admin, target_user=user)
        db.commit()
    log.info("User %s (%s) created by user %s", user.id, user.role, admin.id)
    return _out(db, user)


def _snapshot(user: User) -> dict:
    """What an edit can change, to tell afterwards what it did."""
    return {
        "role": (user.role, user.role_id),
        "active": user.is_active,
        "other": (
            user.display_name,
            user.auto_approve,
            user.auto_approve_kinds,
            *(getattr(user, f"limit_{kind}") for kind in KINDS),
        ),
    }


def _record_changes(db: Session, admin: User, user: User, before: dict) -> None:
    """One event for each kind of change the edit made."""
    after = _snapshot(user)
    if after["role"] != before["role"]:
        eventlog.record(db, "user.role", by=admin, target_user=user)
    if after["active"] != before["active"]:
        eventlog.record(db, "user.turn_on" if user.is_active else "user.turn_off", by=admin, target_user=user)
    if after["other"] != before["other"]:
        eventlog.record(db, "user.change", by=admin, target_user=user)


@router.get("/{user_id}")
def get_user(user_id: int, _: User = Depends(require_profiles), db: Session = Depends(get_session)) -> dict:
    return _out(db, _get(db, user_id))


@router.patch("/{user_id}")
def update_user(
    user_id: int,
    body: UserUpdate,
    admin: User = Depends(require_profiles),
    db: Session = Depends(get_session),
) -> dict:
    user = _get(db, user_id)
    _may_change(admin, user)
    before = _snapshot(user)
    fields = body.model_fields_set
    to_role = ("role" in fields and body.role) or ("role_id" in fields and body.role_id is not None)
    losing_admin = (to_role and body.role != ROLE_ADMIN and user.role == ROLE_ADMIN) or (
        "is_active" in fields and body.is_active is False and user.role == ROLE_ADMIN
    )
    if "is_active" in fields and body.is_active is False and user.id == admin.id:
        raise HTTPException(status_code=409, detail=tr("You can't turn yourself off."))
    if losing_admin and user.is_active and _other_active_admins(db, user.id) == 0:
        raise HTTPException(status_code=409, detail=tr("There has to be at least one admin."))
    if "display_name" in fields:
        user.display_name = (body.display_name or "").strip() or None
    if to_role:
        _give_role(db, admin, user, body.role, body.role_id)
    if "is_active" in fields and body.is_active is not None:
        if not body.is_active:
            sessions.end_everywhere(db, user)  # signs them out now
        user.is_active = body.is_active
    if "auto_approve_kinds" in fields:
        user.set_auto_kinds(body.auto_approve_kinds)
    elif "auto_approve" in fields and body.auto_approve is not None:
        user.set_auto_kinds(KINDS if body.auto_approve else [])
    for kind, value in (body.limits or {}).items():
        user.set_own_limit(kind, value)
    _record_changes(db, admin, user, before)
    db.commit()
    return _out(db, user)


@router.get("/{user_id}/limits")
def user_limits(
    user_id: int, _: User = Depends(require_profiles), db: Session = Depends(get_session)
) -> list[dict]:
    """What this profile has used of each limit, and what's left."""
    return all_status(db, _get(db, user_id))


@router.post("/{user_id}/password")
def reset_password(
    user_id: int,
    body: PasswordReset,
    admin: User = Depends(require_profiles),
    db: Session = Depends(get_session),
) -> dict:
    """Give a profile a new password (for someone who forgot theirs). They
    choose their own at their next sign-in, and are signed out everywhere."""
    user = _get(db, user_id)
    _may_change(admin, user)
    problem = password_problem(body.password, user.username)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    user.password_hash = hash_password(body.password)
    user.must_change_password = user.id != admin.id
    sessions.end_everywhere(db, user)
    eventlog.record(db, "user.reset_password", by=admin, target_user=user)
    db.commit()
    # Reviewed: logs two row numbers, never the password.
    # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
    log.info("Password of user %s reset by user %s", user.id, admin.id)
    return _out(db, user)


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int, admin: User = Depends(require_profiles), db: Session = Depends(get_session)
) -> None:
    user = _get(db, user_id)
    if user.id == admin.id:
        raise HTTPException(
            status_code=409, detail=tr("You can't delete yourself here. Use Delete my account on My account.")
        )
    _may_change(admin, user)
    if user.role == ROLE_ADMIN and user.is_active and _other_active_admins(db, user.id) == 0:
        raise HTTPException(status_code=409, detail=tr("There has to be at least one admin."))
    # Their name comes out of every event, and the removal is one.
    eventlog.forget(db, user.id)
    eventlog.record(db, "user.remove", by=admin)
    routing.forget(db, user_id=user.id)
    db.delete(user)
    db.commit()
    avatars.remove_photo(user_id)
    # Their name goes from the files in reports/ too.
    problem_files.refresh(db)
    unlisted.refresh(db)
    log.info("User %s removed by user %s", user_id, admin.id)
