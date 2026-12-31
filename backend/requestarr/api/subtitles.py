"""Subtitles through Bazarr, for title pages and My requests
(services/subtitles.py).

Each answers on its own, after the page: Bazarr is asked with a short wait
and never holds a page up. An empty answer means nothing to show: Bazarr
isn't connected, the role can't ask for subtitles, the title isn't on the
server, or Bazarr didn't answer. Asking for subtitles is POST /api/requests
with kind "subtitles"."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_session
from ..models import KIND_MOVIE, KIND_SUBTITLES, KIND_TV, MediaRequest, User
from ..services import followers, roles, subtitles

router = APIRouter(prefix="/subtitles", tags=["subtitles"])

MOST = 100


def _shown(db: Session, user: User) -> bool:
    return subtitles.ready(db) and KIND_SUBTITLES in roles.kinds_for(db, user)


@router.get("/languages")
def languages(user: User = Depends(current_user), db: Session = Depends(get_session)) -> list[dict]:
    """Every language Bazarr knows, {code, name, enabled}, the ones it uses
    first."""
    return subtitles.languages(db) if _shown(db, user) else []


@router.get("/movie/{tmdb_id}")
def movie(
    tmdb_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A movie's subtitle languages: {"on_server": true, "have": [{code,
    name, file, inside}], "missing": [{code, name}]} (both may be empty:
    asking is still offered), or {}."""
    if not _shown(db, user):
        return {}
    item = subtitles.movie_item(db, tmdb_id)
    return {"on_server": True} | subtitles.public(item) if item else {}


@router.get("/tv/{tvdb_id}/season/{number}")
def season(
    tvdb_id: int = Path(gt=0, lt=2**31),
    number: int = Path(ge=0, le=1000),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """A season's episodes on the server: {"episodes": {"4": {have,
    missing}}}, or {}."""
    if not _shown(db, user):
        return {}
    return subtitles.season(db, tvdb_id, number) or {}


class RequestIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=MOST)


@router.post("/requests")
def for_requests(
    body: RequestIds, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """For My requests: the subtitle languages of these movie and TV
    requests that are on the server, by request id (a show's: how many
    episodes have each). Only requests this profile can see."""
    if not _shown(db, user):
        return {}
    reqs = list(
        db.scalars(
            select(MediaRequest).where(
                MediaRequest.id.in_(body.ids), MediaRequest.kind.in_((KIND_MOVIE, KIND_TV))
            )
        )
    )
    if not user.sees_others:
        joined = followers.follower_ids(db, [r.id for r in reqs])
        reqs = [r for r in reqs if r.user_id == user.id or user.id in joined.get(r.id, [])]
    return {str(k): v for k, v in subtitles.summary(db, reqs).items()}
