"""No longer needed, and the admins' Ready to free up list
(services/freeing.py). Nothing is deleted until an admin approves."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import current_user, require_admin
from ..db import get_session
from ..models import FreeUp, User
from ..services import eventlog, freeing
from ..services.words import tr

log = logging.getLogger(__name__)

router = APIRouter(prefix="/free-ups", tags=["free-ups"])

Id = Field(default=None, gt=0, lt=2**31)


class Title(BaseModel):
    kind: Literal["movie", "tv"]
    tmdb_id: int | None = Id
    tvdb_id: int | None = Id
    # One season of a show; none for the whole movie or show.
    season: int | None = Field(default=None, ge=0, lt=1000)


class Suggestion(BaseModel):
    kind: Literal["movie", "tv"]
    tmdb_id: int | None = Id
    tvdb_id: int | None = Id
    action: Literal["free", "keep"]


class Suggest(BaseModel):
    suggest: bool


def _fail(e: freeing.FreeError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=str(e))


def _row(db: Session, free_up_id: int) -> FreeUp:
    row = db.get(FreeUp, free_up_id)
    if row is None:
        raise HTTPException(status_code=404, detail=tr("No such title on the list."))
    return row


@router.post("", status_code=201)
def no_longer_needed(
    body: Title, user: User = Depends(current_user), db: Session = Depends(get_session)
) -> dict:
    """Say a movie, show or season on the server is no longer needed. It
    goes on the admins' list; nothing is deleted until one approves."""
    try:
        row = freeing.mark(
            db, user, body.kind, tmdb_id=body.tmdb_id, tvdb_id=body.tvdb_id, season=body.season
        )
    except freeing.FreeError as e:
        raise _fail(e) from e
    return {"id": row.id, "label": freeing.label(row)}


@router.delete("/{free_up_id}/mine", status_code=204)
def needed_after_all(
    free_up_id: int = Path(gt=0, lt=2**31),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> None:
    """Take back "no longer needed"."""
    try:
        freeing.unmark(db, user, free_up_id)
    except freeing.FreeError as e:
        raise _fail(e) from e


@router.get("")
def ready_to_free_up(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """What waits to be freed up, with sizes, who asked for it, who said it's
    no longer needed and who watched it; suggestions; warnings."""
    return freeing.ready_list(db)


@router.post("/{free_up_id}/free")
def free_it(
    free_up_id: int = Path(gt=0, lt=2**31),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    """Approve: Radarr or Sonarr stops looking for it, then deletes its files."""
    try:
        row = freeing.free(db, admin, _row(db, free_up_id))
    except freeing.FreeError as e:
        raise _fail(e) from e
    return {"id": row.id, "status": row.status, "size": row.freed_bytes}


@router.post("/{free_up_id}/keep")
def keep_it(
    free_up_id: int = Path(gt=0, lt=2**31),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    """Keep it: off the list, nothing deleted."""
    try:
        row = freeing.keep(db, admin, _row(db, free_up_id))
    except freeing.FreeError as e:
        raise _fail(e) from e
    return {"id": row.id, "status": row.status}


@router.post("/suggested")
def decide_suggestion(
    body: Suggestion, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Free up or keep a suggestion."""
    try:
        row = freeing.decide_suggestion(
            db, admin, body.kind, tmdb_id=body.tmdb_id, tvdb_id=body.tvdb_id, free_it=body.action == "free"
        )
    except freeing.FreeError as e:
        raise _fail(e) from e
    return {"id": row.id, "status": row.status, "size": row.freed_bytes}


@router.put("/settings")
def save_settings(
    body: Suggest, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Whether the list suggests titles to free up."""
    freeing.set_suggest(db, body.suggest)
    eventlog.write(db, "settings.save", by=admin, target="freeups")
    log.info("Free-up suggestions turned %s by user %s", "on" if body.suggest else "off", admin.id)
    return {"suggest": body.suggest}
