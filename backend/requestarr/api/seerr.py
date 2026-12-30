"""Import from Overseerr, Jellyseerr or Seerr: where it is, then a trial
run and the real copy. Admins only. The API key is never sent back. Works
like the Ombi import (api/ombi.py)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..db import get_session
from ..models import User
from ..services import config, eventlog, seerr
from ..services.words import tr
from .ombi import Matches, OmbiPlace, Run

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/seerr", tags=["settings"])


def _fail(e: seerr.OmbiError) -> HTTPException:
    return HTTPException(status_code=502, detail=str(e))


@router.get("")
def read_seerr(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return seerr.public_settings(db)


def _checked(db: Session, body: OmbiPlace) -> tuple[str, str, int]:
    """The address and key typed (or the saved key), once Seerr answers with
    them, and how many users it has."""
    try:
        url = config.clean_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    saved = seerr.get_settings(db)
    typed = (body.api_key or "").strip()
    if not typed and saved["api_key"] and saved["url"] != url:
        raise HTTPException(status_code=422, detail=tr("Paste Seerr's API key again for the new address."))
    key = typed or saved["api_key"]
    if not key:
        raise HTTPException(
            status_code=422, detail=tr("Paste Seerr's API key (Seerr: Settings, General, API Key).")
        )
    api = seerr.SeerrApi(url, key, transport=config.TRANSPORT)
    try:
        users = api.check()
    except seerr.OmbiError as e:
        raise _fail(e) from e
    finally:
        api.close()
    return url, key, users


@router.post("/test")
def test_seerr(body: OmbiPlace, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """Check what's typed in the edit window, before Save. Nothing is kept."""
    _, _, users = _checked(db, body)
    return {"users": users}


@router.put("")
def save_seerr(
    body: OmbiPlace, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Check Seerr answers with this key, then save the address and key."""
    url, key, users = _checked(db, body)
    seerr.save_settings(db, url, key)
    eventlog.write(db, "connection.save", by=admin, target="Seerr")
    log.info("Seerr connected by user %s", admin.id)
    return seerr.public_settings(db) | {"users": users}


@router.delete("")
def forget_seerr(admin: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    seerr.save_settings(db, None, None)
    seerr.save_matches(db, {})
    eventlog.write(db, "connection.remove", by=admin, target="Seerr")
    log.info("Seerr forgotten by user %s", admin.id)
    return seerr.public_settings(db)


def _matches_out(db: Session) -> dict:
    profiles = db.scalars(select(User).order_by(User.username_key))
    return {
        "matches": seerr.get_matches(db),
        "profiles": [{"id": u.id, "username": u.username, "role": u.role} for u in profiles],
    }


@router.get("/matches")
def read_matches(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """Which profile each Seerr user goes to, as picked, and the profiles
    to pick from."""
    return _matches_out(db)


@router.put("/matches")
def save_matches(
    body: Matches, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    here = set(db.scalars(select(User.id)))
    clean: dict[str, int] = {}
    for seerr_id, profile in body.matches.items():
        if not seerr_id.startswith("seerr:") or len(seerr_id) > 64:
            raise HTTPException(status_code=422, detail=tr("That isn't a Seerr user."))
        if profile is None:
            continue
        if profile < 0 or (profile and profile not in here):
            raise HTTPException(status_code=422, detail=tr("That user isn't here any more. Reload the page."))
        clean[seerr_id] = profile
    seerr.save_matches(db, clean)
    eventlog.write(db, "settings.save", by=admin, target="seerr_matches")
    log.info("Seerr user choices saved by user %s (%s)", admin.id, len(clean))
    return _matches_out(db)


@router.post("/import", status_code=202)
def import_from_seerr(
    body: Run, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Start a trial run (the default) or the real copy in the background.
    The page then asks GET /import how it's going; "result" has what it did."""
    try:
        job = seerr.start(db, dry_run=body.dry_run, by=admin.id)
    except seerr.OmbiError as e:
        raise _fail(e) from e
    if not body.dry_run:
        eventlog.write(db, "import.seerr", by=admin)
    return job.out()


@router.get("/import")
def import_status(_: User = Depends(require_admin)) -> dict | None:
    """The run going now, or the last one since Requestarr started (null
    when there's been none)."""
    job = seerr.current()
    return job.out() if job else None
