"""Roles: what profiles that aren't admins can do (services/roles.py)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import require_admin, require_profiles
from ..db import get_session
from ..limits import MAX_LIMIT
from ..models import KINDS_4K, User
from ..services import config, requesting, roles

router = APIRouter(prefix="/roles", tags=["roles"])

Kind = Literal[
    "movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "youtube", "subtitles"
]
Limits = dict[Kind, Annotated[int, Field(ge=0, le=MAX_LIMIT)] | None]


class RoleChanges(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    kinds: list[Kind] | None = None
    auto_kinds: list[Kind] | None = None
    auto_4k_kinds: list[Literal["movie", "tv"]] | None = None
    # Only the kinds given change; null follows the server default.
    limits: Limits | None = None
    approve: bool | None = None
    see_others: bool | None = None
    report: bool | None = None
    better: bool | None = None
    free: bool | None = None
    along: bool | None = None
    problems: bool | None = None
    users: bool | None = None
    settings: bool | None = None
    # Asks for movies and shows in 4K (with a 4K Radarr or Sonarr).
    four_k: bool | None = None
    # Picks the Radarr or Sonarr, quality profile and folder when asking.
    advanced: bool | None = None
    # Podcasts marked explicit aren't shown or asked for (a limit, not a right).
    hide_explicit: bool | None = None


class NewRole(RoleChanges):
    name: str = Field(max_length=80)


def _changes(body: RoleChanges) -> dict:
    return {
        k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None or k == "limits"
    }


def _problem(e: roles.RoleProblem) -> HTTPException:
    return HTTPException(status_code=e.status, detail=str(e))


@router.get("")
def list_roles(user: User = Depends(require_profiles), db: Session = Depends(get_session)) -> dict:
    """Every role with how many profiles have it, whether the caller can
    give it, and the kinds that are set up (only those are offered: the
    others are kept as they are), and the kinds a 4K Radarr or Sonarr
    takes. Admins and those who manage profiles."""
    ready = requesting.ready_kinds(db)
    four_k = [k for k in KINDS_4K if k in ready and config.has_4k(db, config.SERVICE_OF[k])]
    return {"roles": roles.listing(db, user), "kinds": ready, "kinds_4k": four_k}


@router.post("", status_code=201)
def make_role(
    body: NewRole, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """A new role, starting from what the User role can do."""
    try:
        return roles.create(db, admin, body.name, _changes(body))
    except roles.RoleProblem as e:
        raise _problem(e) from e


@router.patch("/{role_id}")
def change_role(
    role_id: int, body: RoleChanges, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    try:
        return roles.update(db, admin, role_id, _changes(body))
    except roles.RoleProblem as e:
        raise _problem(e) from e


@router.delete("/{role_id}", status_code=204)
def remove_role(
    role_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> None:
    """Only a role nobody has, and never a starting one."""
    try:
        roles.delete(db, admin, role_id)
    except roles.RoleProblem as e:
        raise _problem(e) from e
