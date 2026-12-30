"""GET /api/covers?url=: a picture from another site, through Requestarr
(services/cover_proxy.py says what is fetched and what never is). Copied
from Bindarr's, behind Requestarr's own sign-in."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..auth import current_user
from ..models import User
from ..services import cover_proxy
from ..services.words import tr

router = APIRouter()
log = logging.getLogger(__name__)

# The picture never runs anything, even opened on its own.
_PICTURE_HEADERS = {
    "Cache-Control": "private, max-age=86400",
    "Content-Disposition": "inline",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


@router.get(
    "/covers",
    response_class=Response,
    responses={
        200: {
            "content": {
                "image/jpeg": {},
                "image/png": {},
                "image/webp": {},
                "image/gif": {},
                "image/avif": {},
            }
        },
        400: {"description": "Requestarr doesn't fetch that address."},
        502: {"description": "No picture came from that address."},
    },
)
async def get_cover(url: str = Query(..., max_length=2048), _: User = Depends(current_user)) -> Response:
    """The picture at `url`, if it's one Requestarr may fetch. The answer
    never says what is at an address, only that no picture came."""
    try:
        kind, data = await cover_proxy.fetch(url)
    except cover_proxy.CoverRefused as e:
        log.debug("picture refused: %s", e)
        raise HTTPException(status_code=400, detail=tr("No picture.")) from e
    except cover_proxy.CoverUnavailable as e:
        log.debug("picture unavailable: %s", e)
        raise HTTPException(status_code=502, detail=tr("No picture.")) from e
    return Response(content=data, media_type=kind, headers=_PICTURE_HEADERS)
