"""Health check, version, and the System pages (admins: Status with its
health checks, Tasks, Updates, Logs, and the count on the sidebar's System
link), and Restart or Shut down from the account menu (admins only)."""

from __future__ import annotations

import logging
import shutil
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import __version__, logbuffer, migrations
from ..auth import current_user, require_admin, require_signed_in_admin
from ..config import settings
from ..db import SessionLocal, get_session
from ..models import Event, User
from ..services import backups, diagnostics, eventlog, jobs, lifecycle, updates
from ..services import health as checkup
from ..services.words import tr

log = logging.getLogger(__name__)
router = APIRouter(prefix="/system", tags=["system"])


class Health(BaseModel):
    ok: bool = Field(description="True while Requestarr is running and can read its database.")
    version: str = Field(description="The Requestarr version, like 1.0.0.")


@router.get(
    "/health",
    response_model=Health,
    operation_id="health",
    summary="Is it running?",
    description=(
        "Answers 200 with ok true while Requestarr is running and can read its database, and 503 with "
        "ok false when it can't. No key needed: it's for uptime monitors and Docker's health check."
    ),
    responses={503: {"model": Health, "description": "Running, but the database can't be read."}},
)
def health() -> JSONResponse:
    """Open to everyone, for Docker and Synology health checks. Says only
    whether it works and the version, nothing else."""
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        ok = True
    except Exception:
        log.exception("Health check: the database can't be read")
        ok = False
    return JSONResponse({"ok": ok, "version": __version__}, status_code=200 if ok else 503)


@router.get("/status")
def status(_: User = Depends(current_user)) -> dict:
    return {"app": "Requestarr", "version": __version__}


def _size(path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


@router.get(
    "/info",
    operation_id="systemInfo",
    summary="Status",
    description=(
        "The version, the database's schema version and size, free disk space, the last backup, the "
        "health checks, the tasks (when each last ran and runs next) and whether a newer Requestarr is out."
    ),
)
def info(
    _: User = Depends(require_admin),
    db: Session = Depends(get_session),
    checks: bool = Query(
        True, description="false leaves out the health checks (System, Tasks doesn't show them)."
    ),
) -> dict:
    db_path = settings.db_path
    database = sum(_size(db_path.with_name(db_path.name + end)) for end in ("", "-wal"))
    try:
        free = shutil.disk_usage(settings.data_dir).free
    except OSError:
        free = None
    schema = migrations.current_version(db.connection())
    return {
        "version": __version__,
        "schema_version": schema,
        "database_bytes": database,
        "free_bytes": free,
        "last_backup": backups.latest(),
        "jobs": jobs.listing(),
        "update": updates.state(db),
        "checks": checkup.checks(deep=True) if checks else None,
        "about": checkup.about(),
    }


@router.get(
    "/diagnostics",
    operation_id="systemDiagnostics",
    summary="Copy diagnostics",
    description=(
        "A plain-text report for a bug report: the version, sizes, counts, health checks, tasks and "
        "recent warnings, in English. Names, addresses, keys and file paths are left out."
    ),
)
def system_diagnostics(_: User = Depends(require_admin)) -> dict:
    return {"text": diagnostics.report()}


@router.get("/events")
def list_events(
    before: int | None = Query(None, ge=1, lt=2**63),
    area: str | None = Query(None, pattern=r"^[a-z_]{2,20}$"),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    """System > Events, newest first, a page at a time (``before`` is the
    last id of the page before). ``area`` keeps one kind, such as "user"."""
    q = select(Event).order_by(Event.id.desc())
    if before:
        q = q.where(Event.id < before)
    if area:
        q = q.where(Event.action.startswith(f"{area}.", autoescape=True))
    rows = db.scalars(q.limit(limit + 1)).all()
    return {
        "events": [_event_out(r) for r in rows[:limit]],
        "more": len(rows) > limit,
        "kept_days": eventlog.KEEP_DAYS,
    }


def _event_out(r: Event) -> dict:
    target = r.target
    if r.action == "task.run" and target in jobs.JOBS:
        # A task's name, in the reader's language.
        target = tr(jobs.JOBS[target].label)
    return {
        "id": r.id,
        "at": (r.at if r.at.tzinfo else r.at.replace(tzinfo=UTC)).isoformat(),
        "who": r.who,
        "action": r.action,
        "target": target,
    }


@router.get("/badge")
def badge(_: User = Depends(require_admin)) -> dict:
    """The count on the sidebar's System link: health checks that need a
    look, plus one when a newer Requestarr is out."""
    return checkup.badge()


@router.get("/updates")
def update_history(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """System > Updates: every full release with its notes, newest first, and
    which one this server runs; test versions too when this server runs one.
    Empty while looking for new versions is off."""
    return updates.history(db)


@router.post(
    "/jobs/{key}/run",
    status_code=202,
    operation_id="runJob",
    summary="Run a timer now",
    description="Starts one of the timers listed in Status at once. 409 when it's running already.",
)
def run_job(key: str, me: User = Depends(require_admin)) -> dict:
    if key not in jobs.JOBS:
        raise HTTPException(status_code=404, detail=tr("There's no such timer."))
    if not jobs.run_now(key):
        raise HTTPException(status_code=409, detail=tr("That's running already."))
    eventlog.note("task.run", by=me, target=key)
    log.info("User %s started %s", me.id, jobs.JOBS[key].label)
    return {"started": key}


class Stopping(BaseModel):
    stopping: str = Field(description="restart or shut_down.")
    waiting_for: list[str] = Field(description="What it lets finish first, by name.")
    boot: str = Field(
        description="This run's id; admins' /api/auth/status answers with a new one once it's back."
    )


def _stop(me: User, what: str) -> dict:
    if lifecycle.kind() != what:
        raise HTTPException(
            status_code=409,
            detail=tr("In Docker, Requestarr restarts instead: Shut down would start it again at once.")
            if what == "shut_down"
            else tr("Requestarr can't start itself again here. Shut it down, then start it on the server."),
        )
    waiting = lifecycle.begin(me.id, what)
    if waiting is None:
        raise HTTPException(status_code=409, detail=tr("Requestarr is stopping already."))
    return {"stopping": what, "waiting_for": waiting, "boot": lifecycle.BOOT}


@router.post(
    "/restart",
    status_code=202,
    response_model=Stopping,
    operation_id="restart",
    summary="Restart",
    description=(
        "Restarts Requestarr in Docker, after a running backup, restore or timer finishes (up to two "
        "minutes). The container's restart policy starts it again. 409 outside a container."
    ),
)
async def restart(me: User = Depends(require_signed_in_admin)) -> dict:
    out = _stop(me, "restart")
    await run_in_threadpool(eventlog.note, "system.restart", by=me)
    return out


@router.post(
    "/shutdown",
    status_code=202,
    response_model=Stopping,
    operation_id="shutDown",
    summary="Shut down",
    description=(
        "Stops Requestarr when it runs on its own (not in a container), after a running backup, restore or "
        "timer finishes. 409 in Docker, where it would start again at once: use Restart."
    ),
)
async def shut_down(me: User = Depends(require_signed_in_admin)) -> dict:
    out = _stop(me, "shut_down")
    await run_in_threadpool(eventlog.note, "system.shut_down", by=me)
    return out


class UpdateChoice(BaseModel):
    on: bool


@router.get("/update")
def update_state(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """This version, the latest release, and whether it's newer (for the
    admins' banner)."""
    return updates.state(db)


@router.put("/update")
def update_choice(
    body: UpdateChoice, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    updates.set_on(db, body.on)
    eventlog.write(db, "settings.save", by=admin, target="updates")
    return updates.state(db)


@router.post("/update/check")
async def update_check(_: User = Depends(require_admin)) -> dict:
    """Ask GitHub now, even if it was asked today."""
    return await run_in_threadpool(updates.check_now, True)


@router.get("/logs")
def get_logs(
    _: User = Depends(require_admin),
    level: str | None = Query(None, description="Minimum level: DEBUG, INFO, WARNING, ERROR"),
    q: str | None = Query(None, max_length=200, description="Text to look for"),
    before_id: int | None = Query(None, ge=1, description="Only lines older than this id"),
    limit: int = Query(200, ge=1, le=1000),
) -> dict:
    if level and not logbuffer.level_number(level):
        raise HTTPException(status_code=400, detail=tr("Unknown level {level}", level=repr(level)))
    entries = logbuffer.buffer.query(level=level, q=q, before_id=before_id, limit=limit)
    return {
        "entries": entries,
        "has_more": len(entries) == limit,
        "kept": len(logbuffer.buffer),
        "capacity": logbuffer.MAX_RECORDS,
        "counts": logbuffer.buffer.counts(),
        "files_on": logbuffer.log_dir() is not None,
    }


@router.delete("/logs")
def clear_logs(me: User = Depends(require_admin)) -> dict:
    """Empty the on-screen list. Log files are kept."""
    cleared = logbuffer.buffer.clear()
    eventlog.note("logs.clear", by=me)
    return {"cleared": cleared}


@router.get("/logs/files")
def get_log_files(_: User = Depends(require_admin)) -> dict:
    d = logbuffer.log_dir()
    return {"folder": str(d) if d else None, "files": logbuffer.list_files()}


@router.get("/logs/files/{name}")
def download_log_file(name: str, _: User = Depends(require_admin)) -> FileResponse:
    p = logbuffer.file_path(name)
    if p is None:
        raise HTTPException(status_code=404, detail=tr("No such log file"))
    # Reviewed: logbuffer.file_path only gives a file in the log folder whose
    # name fully matches FILE_NAME_RE (requestarr.log or requestarr.log.N).
    # codeql[py/path-injection]
    return FileResponse(p, media_type="text/plain; charset=utf-8", filename=name)
