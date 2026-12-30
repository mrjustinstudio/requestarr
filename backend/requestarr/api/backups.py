"""System, Backup (admins; the API stays under /settings/backups): the list, making, downloading, deleting and
restoring backups, and the daily backup's settings (services/backups.py).
Restoring needs an admin who is signed in, not an admin key."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import require_admin, require_signed_in_admin
from ..db import get_session
from ..models import User
from ..services import backups, eventlog
from ..services.words import tr
from .common import OWN_SIZE_CHECK

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/backups", tags=["backups"])


class BackupChoice(BaseModel):
    daily: bool
    keep: int = Field(ge=1, le=backups.KEEP_MAX)


class Confirm(BaseModel):
    # The website asks first; this makes sure a stray call can't restore.
    confirm: bool


def _problem(e: backups.BackupProblem) -> HTTPException:
    return HTTPException(status_code=e.status, detail=str(e))


@router.get(
    "",
    operation_id="listBackups",
    summary="List backups",
    description="Every backup, newest first, and the daily backup's settings.",
)
def list_backups(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return {"settings": backups.get_settings(db), "backups": backups.listing()}


@router.put("/settings")
def save_choice(
    body: BackupChoice, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    out = backups.save_settings(db, body.daily, body.keep)
    eventlog.write(db, "settings.save", by=admin, target="backups")
    return out


@router.post(
    "",
    status_code=201,
    operation_id="makeBackup",
    summary="Back up now",
    description="Makes a backup of the database and profile photos, and answers with its details.",
)
async def make_backup(me: User = Depends(require_admin)) -> dict:
    made = await run_in_threadpool(backups.make, "manual")
    await run_in_threadpool(eventlog.note, "backup.make", by=me, target=made["name"])
    log.info("User %s made backup %s", me.id, made["name"])
    return made


@router.get(
    "/{name}",
    operation_id="downloadBackup",
    summary="Download a backup",
    description="The backup file itself (a zip). It holds every key and password hash: keep it private.",
    response_class=FileResponse,
)
def download_backup(name: str, _: User = Depends(require_admin)) -> FileResponse:
    try:
        path = backups.path_of(name)
    except backups.BackupProblem as e:
        raise _problem(e) from e
    return FileResponse(path, media_type="application/zip", filename=name)


@router.delete("/{name}", status_code=204)
def delete_backup(name: str, me: User = Depends(require_admin)) -> None:
    try:
        backups.delete(name)
    except backups.BackupProblem as e:
        raise _problem(e) from e
    eventlog.note("backup.delete", by=me, target=name)
    log.info("User %s deleted backup %s", me.id, name)


@router.post("/{name}/restore")
async def restore_backup(name: str, body: Confirm, me: User = Depends(require_signed_in_admin)) -> dict:
    """Put this backup back. A fresh backup is made first. Everyone may
    have to sign in again afterwards."""
    if not body.confirm:
        raise HTTPException(status_code=422, detail=tr("Confirm the restore first."))
    try:
        path = backups.path_of(name)
        out = await run_in_threadpool(backups.restore, path)
    except backups.BackupProblem as e:
        raise _problem(e) from e
    # In the database just put back.
    await run_in_threadpool(eventlog.note, "backup.restore", by=me, target=name)
    log.warning("User %s restored backup %s", me.id, name)
    return out


# The file's own limit (backups.MAX_UPLOAD_BYTES) answers, in its own words.
@router.post("/upload", max_body_size=OWN_SIZE_CHECK)
async def restore_upload(request: Request, me: User = Depends(require_signed_in_admin)) -> dict:
    """Restore a backup file sent as the body (the zip itself). It's checked,
    kept in the list as "uploaded", and put back; a fresh backup is made
    first."""
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > backups.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=tr("That file is too big to be a Requestarr backup."))
    part = backups.save_upload_start()
    received = 0
    try:
        with open(part, "wb") as out:
            async for chunk in request.stream():
                received += len(chunk)
                if received > backups.MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413, detail=tr("That file is too big to be a Requestarr backup.")
                    )
                out.write(chunk)
        if received == 0:
            raise HTTPException(status_code=422, detail=tr("Pick a backup file first."))
        await run_in_threadpool(backups.check, part)
        path = backups.keep_upload(part)
    except backups.BackupProblem as e:
        raise _problem(e) from e
    finally:
        part.unlink(missing_ok=True)
    try:
        out = await run_in_threadpool(backups.restore, path)
    except backups.BackupProblem as e:
        raise _problem(e) from e
    await run_in_threadpool(eventlog.note, "backup.upload", by=me, target=path.name)
    log.warning("User %s restored an uploaded backup (%s)", me.id, path.name)
    return out
