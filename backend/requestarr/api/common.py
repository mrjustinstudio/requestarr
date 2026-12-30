"""Shared bits for the API routes: the public shape of a profile and the
user-name rules."""

from __future__ import annotations

import re

from fastapi import HTTPException

from ..models import KINDS, User
from ..services.avatars import avatar_out

_USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{1,31}$")

# For a route that checks the size of what it's sent itself (the length it
# says first, then while reading), or never reads it: FastAPI's own limit
# (1 MB for the rest of the app, main.py) stays out of its way, so the
# route's own words always answer. Nothing more is read because of it.
OWN_SIZE_CHECK = 2**62


def clean_username(raw: str) -> str:
    name = " ".join((raw or "").split())
    if not _USERNAME.match(name):
        raise HTTPException(
            status_code=422,
            detail="User names are 2 to 32 letters, numbers, spaces, dots, dashes or underscores.",
        )
    return name


def username_key(name: str) -> str:
    return " ".join(name.split()).lower()


def user_out(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name,
        "avatar": avatar_out(u),
        "role": u.role,
        "is_admin": u.is_admin,
        "is_active": u.is_active,
        "must_change_password": u.must_change_password,
        # False for a profile copied from Ombi that hasn't been given one yet.
        "has_password": bool(u.password_hash),
        "auto_approve": u.auto_approve,
        # The profile's own limits; None follows the server default.
        "limits": {kind: u.own_limit(kind) for kind in KINDS},
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
    }
