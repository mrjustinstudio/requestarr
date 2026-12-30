"""Webhooks from Radarr, Sonarr, Bindarr and Arcadarr. Each one only means
"something changed": Requestarr checks that service's open requests at
once, and Discover reads Radarr's or Sonarr's library again. The address
carries a secret token; without it the answer is 404."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_session
from ..services import config, discover, tracking
from .common import OWN_SIZE_CHECK

router = APIRouter(prefix="/hooks", tags=["hooks"])


# What Radarr or Sonarr sends is never read, so its size doesn't matter: a
# whole-series import from Sonarr can be over 1 MB.
@router.api_route(
    "/{service}",
    methods=["POST", "PUT"],
    status_code=202,
    include_in_schema=False,
    max_body_size=OWN_SIZE_CHECK,
)
def hook(
    service: str,
    background: BackgroundTasks,
    token: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_session),
) -> dict:
    if service not in config.SERVICES or not tracking.token_ok(db, token):
        raise HTTPException(status_code=404, detail="Not found")
    background.add_task(tracking.check_now, service)
    # Radarr and Sonarr: Discover reads their library again, so it stops
    # offering what just arrived.
    background.add_task(discover.library_changed, service)
    return {"ok": True}
