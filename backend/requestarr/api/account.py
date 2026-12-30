"""Your own profile: its picture, your language and country, and deleting
it yourself (the App Store asks apps with sign-in to offer this)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import clear_session_cookie, client_ip, signed_in_user
from ..db import get_session
from ..models import ROLE_ADMIN, User, utcnow
from ..passwords import verify_password
from ..services import avatars, eventlog, my_data, problem_files, regional, routing, unlisted
from ..services.words import tr
from .common import OWN_SIZE_CHECK, me_out, user_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/account", tags=["account"])


class Picture(BaseModel):
    # One of the built-in pictures, or None for no picture.
    picture: str | None = Field(default=None, max_length=32)


class MyPlace(BaseModel):
    # None or "": follow the server's.
    language: str | None = Field(default=None, max_length=16)
    region: str | None = Field(default=None, max_length=2)


@router.get("/place")
def my_place(user: User = Depends(signed_in_user), db: Session = Depends(get_session)) -> dict:
    """Your language and country, the server's, and the lists to pick from."""
    server = regional.server_place(db)
    return {
        "language": user.language,
        "region": user.region,
        "server": {"language": server.language, "region": server.region},
        **regional.choices(),
    }


@router.put("/place")
def set_my_place(
    body: MyPlace, user: User = Depends(signed_in_user), db: Session = Depends(get_session)
) -> dict:
    """The language titles and descriptions come in, and the country
    Discover's Popular rows and Where to watch follow."""
    try:
        user.language = regional.check_language(body.language)
        user.region = regional.check_region(body.region)
    except regional.PlaceProblem as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    db.commit()
    return me_out(db, user)


@router.put("/picture")
def set_my_picture(
    body: Picture, user: User = Depends(signed_in_user), db: Session = Depends(get_session)
) -> dict:
    """Pick a built-in picture, or none. Any uploaded photo is removed."""
    try:
        avatars.set_picture(user, body.picture)
    except avatars.PhotoError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    db.commit()
    return user_out(user)


# The picture's own limit (avatars.MAX_BYTES) answers, in its own words.
@router.post("/photo", max_body_size=OWN_SIZE_CHECK)
async def upload_my_photo(
    request: Request, user: User = Depends(signed_in_user), db: Session = Depends(get_session)
) -> dict:
    """Your own photo as the picture: the picture file itself is the body
    (JPEG, PNG or WebP, up to 10 MB). It's cropped square, shrunk and saved
    fresh, without anything hidden in the original."""
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > avatars.MAX_BYTES:
        raise HTTPException(status_code=413, detail=tr("That picture is too big. Use one under 10 MB."))
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > avatars.MAX_BYTES:
            raise HTTPException(status_code=413, detail=tr("That picture is too big. Use one under 10 MB."))
    if not data:
        raise HTTPException(status_code=422, detail=tr("Pick a picture first."))
    try:
        await run_in_threadpool(avatars.save_photo, user, bytes(data))
    except avatars.PhotoError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    db.commit()
    log.info("User %s uploaded a photo", user.id)
    return user_out(user)


@router.get("/photo/{user_id}")
def get_photo(
    user_id: int, user: User = Depends(signed_in_user), db: Session = Depends(get_session)
) -> FileResponse:
    """A profile's photo: your own, or anyone's for an admin or request
    manager (Approvals shows who asked)."""
    if user_id != user.id and not user.can_manage:
        raise HTTPException(status_code=404, detail=tr("No photo."))
    owner = user if user_id == user.id else db.get(User, user_id)
    path = avatars.photo_path(user_id)
    if owner is None or not (owner.avatar or "").startswith(avatars.PHOTO_PREFIX) or not path.is_file():
        raise HTTPException(status_code=404, detail=tr("No photo."))
    # The address changes with each new photo, so it can be kept a long time.
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000"})


@router.get(
    "/export",
    operation_id="exportMyData",
    summary="Export my data",
    description=(
        "Everything Requestarr keeps about the signed-in person, as one JSON file: the account, "
        "requests, followed requests, problem reports, alerts, searches, linked media accounts, watch "
        "history, which phones and browsers get alerts (kind and dates), and the names of their keys "
        "and alert apps. Never a password, token, key, push address or another person's name: alerts "
        "sent to admins, which name who asked, keep only their title."
    ),
)
def export_my_data(user: User = Depends(signed_in_user), db: Session = Depends(get_session)) -> JSONResponse:
    day = utcnow().date().isoformat()
    safe = (
        "".join(ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "-" for ch in user.username).strip(
            "-"
        )
        or "account"
    )
    log.info("User %s exported their data", user.id)
    return JSONResponse(
        my_data.export_for(db, user),
        headers={
            "Content-Disposition": f'attachment; filename="requestarr-{safe}-{day}.json"',
            "Cache-Control": "no-store",
        },
    )


class DeleteProfile(BaseModel):
    # Not asked of a profile without a password (it signs in with a media
    # server).
    password: str = Field(default="", max_length=256)


@router.post("/delete")
def delete_my_profile(
    body: DeleteProfile,
    request: Request,
    response: Response,
    user: User = Depends(signed_in_user),
    db: Session = Depends(get_session),
) -> dict:
    """Delete your own profile, after typing your password. Your alerts go
    with it; your requests and reports stay for the admins, without your
    name."""
    throttle = request.app.state.login_throttle
    ip = client_ip(request)
    wait = throttle.retry_after(ip, everyone=False)
    if wait:
        raise HTTPException(status_code=429, detail=tr("Too many wrong passwords. Try again later."))
    if user.password_hash and not verify_password(body.password, user.password_hash):
        throttle.failed(ip, everyone=False)
        raise HTTPException(status_code=400, detail=tr("That password isn't right."))
    if user.role == ROLE_ADMIN:
        others = db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == ROLE_ADMIN, User.is_active.is_(True), User.id != user.id)
        )
        if not others:
            raise HTTPException(
                status_code=409, detail=tr("You're the only admin. Make someone else an admin first.")
            )
    user_id = user.id
    # Their name comes out of every event; this one has no name at all.
    eventlog.forget(db, user_id)
    eventlog.record(db, "account.delete")
    routing.forget(db, user_id=user_id)
    db.delete(user)
    db.commit()
    avatars.remove_photo(user_id)
    # Their name goes from the files in reports/ too.
    problem_files.refresh(db)
    unlisted.refresh(db)
    log.info("User %s deleted their account", user_id)
    clear_session_cookie(response, request)
    return {"ok": True}
