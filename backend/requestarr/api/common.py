"""Shared bits for the API routes: the public shape of a profile and the
user-name rules."""

from __future__ import annotations

import re

from fastapi import HTTPException

from ..models import KINDS, User
from ..services import roles
from ..services.avatars import avatar_out
from ..services.words import tr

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
            detail=tr("User names are 2 to 32 letters, numbers, spaces, dots, dashes or underscores."),
        )
    return name


def username_key(name: str) -> str:
    return " ".join(name.split()).lower()


def me_out(db, u: User) -> dict:
    """The signed-in profile, as sign-in and /auth/status give it: also
    whether it can ask for Watch as you go."""
    from ..services import along, regional

    place = regional.for_user(db, u)
    # place: the language and country in use, the person's or the server's.
    return user_out(u) | {
        "watch_along": along.available(db, u),
        "place": {"language": place.language, "region": place.region},
    }


def user_out(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name,
        "avatar": avatar_out(u),
        # admin, manager or user, for older apps; role_id and role_name say which.
        "role": roles.role_word(u),
        "role_id": None if u.is_admin else u.role_id,
        "role_name": tr("Admin") if u.is_admin else (u.role_ref.name if u.role_ref else tr("User")),
        "is_admin": u.is_admin,
        # Admins and request managers: Approvals.
        "can_manage": u.can_manage,
        # What its role lets it do (models.RIGHTS), and the kinds it can
        # search for and ask for.
        "rights": u.rights,
        "role_kinds": u.kinds,
        "is_active": u.is_active,
        "must_change_password": u.must_change_password,
        # False for a profile copied from Ombi that hasn't been given one yet.
        "has_password": bool(u.password_hash),
        "auto_approve": u.auto_approve,
        # The kinds that approve themselves, and whether that's this
        # profile's own pick (False: its role's).
        "auto_approve_kinds": u.auto_kinds,
        "auto_approve_own": u.own_auto_kinds,
        # The profile's own limits; None follows its role's (role_limits),
        # then the server default.
        "limits": {kind: u.own_limit(kind) for kind in KINDS},
        "role_limits": {kind: u.role_limit(kind) for kind in KINDS},
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        # Their own language and country; None follows the server's.
        "language": u.language,
        "region": u.region,
    }
