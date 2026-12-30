"""Your own profile: its picture, and deleting it yourself (the App Store
asks apps with sign-in to offer this)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import clear_session_cookie, client_ip, signed_in_user
from ..db import get_session
from ..models import ROLE_ADMIN, User
from ..passwords import verify_password
from ..services import avatars, problem_files, unlisted
from .common import OWN_SIZE_CHECK, user_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/account", tags=["account"])


class Picture(BaseModel):
    # One of the built-in pictures, or None for no picture.
    picture: str | None = Field(default=None, max_length=32)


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
        raise HTTPException(status_code=413, detail="That picture is too big. Use one under 10 MB.")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > avatars.MAX_BYTES:
            raise HTTPException(status_code=413, detail="That picture is too big. Use one under 10 MB.")
    if not data:
        raise HTTPException(status_code=422, detail="Pick a picture first.")
    try:
        await run_in_threadpool(avatars.save_photo, user, bytes(data))
    except avatars.PhotoError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    db.commit()
    log.info("Profile %s uploaded a photo", user.id)
    return user_out(user)


@router.get("/photo/{user_id}")
def get_photo(
    user_id: int, user: User = Depends(signed_in_user), db: Session = Depends(get_session)
) -> FileResponse:
    """A profile's photo: your own, or anyone's for an admin."""
    if user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=404, detail="No photo.")
    owner = user if user_id == user.id else db.get(User, user_id)
    path = avatars.photo_path(user_id)
    if owner is None or not (owner.avatar or "").startswith(avatars.PHOTO_PREFIX) or not path.is_file():
        raise HTTPException(status_code=404, detail="No photo.")
    # The address changes with each new photo, so it can be kept a long time.
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000"})


class DeleteProfile(BaseModel):
    password: str = Field(max_length=256)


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
        raise HTTPException(status_code=429, detail="Too many wrong passwords. Try again later.")
    if not verify_password(body.password, user.password_hash):
        throttle.failed(ip, everyone=False)
        raise HTTPException(status_code=400, detail="That password isn't right.")
    if user.role == ROLE_ADMIN:
        others = db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == ROLE_ADMIN, User.is_active.is_(True), User.id != user.id)
        )
        if not others:
            raise HTTPException(
                status_code=409, detail="You're the only admin. Make someone else an admin first."
            )
    user_id = user.id
    db.delete(user)
    db.commit()
    avatars.remove_photo(user_id)
    # Their name goes from the files in reports/ too.
    problem_files.refresh(db)
    unlisted.refresh(db)
    log.info("Profile %s deleted itself", user_id)
    clear_session_cookie(response, request)
    return {"ok": True}
