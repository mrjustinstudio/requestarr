"""Your own recent searches. Nobody else's can be asked for, admins included."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_session
from ..models import User
from ..services import searches

router = APIRouter(tags=["searches"])


@router.get("/searches")
def my_searches(user: User = Depends(current_user), db: Session = Depends(get_session)) -> list[dict]:
    """The last searches this profile ran, newest first: kind, words, the
    platform for games, how many were found, and when."""
    return searches.recent(db, user)


class Settled(BaseModel):
    # "all": every kind at once (no filter picked).
    kind: Literal[
        "movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "person", "all"
    ]
    q: str = Field(min_length=1, max_length=200)
    platform: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    found: int = Field(ge=0, le=10000)


@router.post("/searches", status_code=204)
def keep_my_search(
    body: Settled, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> None:
    """Search as you type asks with keep=false while the words change; once
    they settle on an answer, the website or app keeps them here."""
    searches.record(db, user, body.kind, body.q, body.platform, body.found)


@router.delete("/searches", status_code=204)
def clear_my_searches(user: User = Depends(current_user), db: Session = Depends(get_session)) -> None:
    searches.forget(db, user)


@router.delete("/searches/{search_id}", status_code=204)
def remove_my_search(
    search_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> None:
    """Gone either way: one already removed on another device is no error."""
    searches.forget(db, user, search_id)
