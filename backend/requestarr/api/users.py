"""Profiles, for admins: make them, change their role, turn them off, reset
a forgotten password, remove them."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..db import get_session
from ..limits import MAX_LIMIT, all_status
from ..models import ROLE_ADMIN, User
from ..passwords import hash_password, password_problem
from ..services import avatars, problem_files, unlisted
from .common import clean_username, user_out, username_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/users", tags=["users"])

Role = Literal["admin", "user"]
Kind = Literal["movie", "tv", "book", "game", "comic"]
# Per kind: a number (0 = can't request it) or null to follow the server default.
Limits = dict[Kind, Annotated[int, Field(ge=0, le=MAX_LIMIT)] | None]


class UserCreate(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=128)
    role: Role = "user"
    auto_approve: bool = False
    limits: Limits | None = None
    # The first password comes from the admin, so by default the person
    # picks their own at their first sign-in.
    must_change_password: bool = True


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    role: Role | None = None
    is_active: bool | None = None
    auto_approve: bool | None = None
    # Only the kinds given change.
    limits: Limits | None = None


class PasswordReset(BaseModel):
    password: str = Field(max_length=256)


def _get(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="No such profile.")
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


@router.get("")
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> list[dict]:
    return [user_out(u) for u in db.scalars(select(User).order_by(User.username_key)).all()]


@router.post("", status_code=201)
def create_user(
    body: UserCreate, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    name = clean_username(body.username)
    if db.scalar(select(User).where(User.username_key == username_key(name))):
        raise HTTPException(status_code=409, detail="That user name is taken.")
    problem = password_problem(body.password, name)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    user = User(
        username=name,
        username_key=username_key(name),
        display_name=(body.display_name or "").strip() or None,
        password_hash=hash_password(body.password),
        role=body.role,
        auto_approve=body.auto_approve,
        must_change_password=body.must_change_password,
    )
    for kind, value in (body.limits or {}).items():
        user.set_own_limit(kind, value)
    db.add(user)
    db.commit()
    log.info("Profile %s (%s) created by profile %s", user.id, user.role, admin.id)
    return user_out(user)


@router.get("/{user_id}")
def get_user(user_id: int, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return user_out(_get(db, user_id))


@router.patch("/{user_id}")
def update_user(
    user_id: int, body: UserUpdate, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    user = _get(db, user_id)
    fields = body.model_fields_set
    losing_admin = ("role" in fields and body.role != ROLE_ADMIN and user.role == ROLE_ADMIN) or (
        "is_active" in fields and body.is_active is False and user.role == ROLE_ADMIN
    )
    if "is_active" in fields and body.is_active is False and user.id == admin.id:
        raise HTTPException(status_code=409, detail="You can't turn off your own profile.")
    if losing_admin and user.is_active and _other_active_admins(db, user.id) == 0:
        raise HTTPException(status_code=409, detail="There has to be at least one admin.")
    if "display_name" in fields:
        user.display_name = (body.display_name or "").strip() or None
    if "role" in fields and body.role:
        user.role = body.role
    if "is_active" in fields and body.is_active is not None:
        if not body.is_active:
            user.session_epoch += 1  # signs them out now
        user.is_active = body.is_active
    if "auto_approve" in fields and body.auto_approve is not None:
        user.auto_approve = body.auto_approve
    for kind, value in (body.limits or {}).items():
        user.set_own_limit(kind, value)
    db.commit()
    return user_out(user)


@router.get("/{user_id}/limits")
def user_limits(
    user_id: int, _: User = Depends(require_admin), db: Session = Depends(get_session)
) -> list[dict]:
    """What this profile has used of each limit, and what's left."""
    return all_status(db, _get(db, user_id))


@router.post("/{user_id}/password")
def reset_password(
    user_id: int,
    body: PasswordReset,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    """Give a profile a new password (for someone who forgot theirs). They
    choose their own at their next sign-in, and are signed out everywhere."""
    user = _get(db, user_id)
    problem = password_problem(body.password, user.username)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    user.password_hash = hash_password(body.password)
    user.must_change_password = user.id != admin.id
    user.session_epoch += 1
    db.commit()
    log.info("Password of profile %s reset by profile %s", user.id, admin.id)
    return user_out(user)


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> None:
    user = _get(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=409, detail="You can't remove your own profile.")
    if user.role == ROLE_ADMIN and user.is_active and _other_active_admins(db, user.id) == 0:
        raise HTTPException(status_code=409, detail="There has to be at least one admin.")
    db.delete(user)
    db.commit()
    avatars.remove_photo(user_id)
    # Their name goes from the files in reports/ too.
    problem_files.refresh(db)
    unlisted.refresh(db)
    log.info("Profile %s removed by profile %s", user_id, admin.id)
