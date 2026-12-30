"""Profile pictures: one of the built-in pictures, or your own photo.

A photo is cropped square, shrunk to 256x256 and saved fresh as WebP, so
nothing hidden in the original (like where it was taken) is kept. Photos
live in the data folder, one file per profile, and go when the profile
goes."""

from __future__ import annotations

import io
import os
import time
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from ..config import settings
from ..models import User
from .words import tr

# The built-in pictures. The apps draw them (an emoji on a coloured circle);
# the server only needs the names.
PICTURES = (
    "fox",
    "cat",
    "dog",
    "panda",
    "owl",
    "octopus",
    "rocket",
    "controller",
    "film",
    "book",
    "music",
    "popcorn",
)

MAX_BYTES = 10 * 1024 * 1024
# Bigger than any phone photo; refuses "decompression bombs" before decoding.
MAX_PIXELS = 50_000_000
SIZE = 256
FORMATS = ("JPEG", "PNG", "WEBP")
PHOTO_PREFIX = "photo:"


class PhotoError(ValueError):
    pass


def _folder() -> Path:
    return settings.data_dir / "avatars"


def photo_path(user_id: int) -> Path:
    return _folder() / f"{int(user_id)}.webp"


def make_photo(data: bytes) -> bytes:
    """The uploaded picture as a fresh 256x256 WebP, or PhotoError."""
    if len(data) > MAX_BYTES:
        raise PhotoError(tr("That picture is too big. Use one under 10 MB."))
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format not in FORMATS:
                raise PhotoError(tr("Use a JPEG, PNG or WebP picture."))
            if im.width * im.height > MAX_PIXELS:
                raise PhotoError(tr("That picture is too big. Use a smaller one."))
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
            side = min(im.size)
            left, top = (im.width - side) // 2, (im.height - side) // 2
            im = im.crop((left, top, left + side, top + side))
            im = im.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            im.save(out, "WEBP", quality=85)
            return out.getvalue()
    except PhotoError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as e:
        raise PhotoError(tr("That file isn't a picture Requestarr can use.")) from e


def save_photo(user: User, data: bytes) -> None:
    """Sets the profile's picture to this photo (raises PhotoError)."""
    webp = make_photo(data)
    path = photo_path(user.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(webp)
    os.replace(tmp, path)
    # The time in the name changes the address, so apps fetch the new one.
    user.avatar = f"{PHOTO_PREFIX}{int(time.time())}"


def remove_photo(user_id: int) -> None:
    photo_path(user_id).unlink(missing_ok=True)


def set_picture(user: User, name: str | None) -> None:
    """A built-in picture, or None for no picture. Any photo goes."""
    if name is not None and name not in PICTURES:
        raise PhotoError(tr("There's no such picture."))
    remove_photo(user.id)
    user.avatar = name


def avatar_out(user: User) -> dict | None:
    """What the apps draw: {"picture": name}, {"photo": address} or None."""
    value = user.avatar
    if not value:
        return None
    if value.startswith(PHOTO_PREFIX):
        stamp = value[len(PHOTO_PREFIX) :]
        return {"photo": f"/api/account/photo/{user.id}?v={stamp}"}
    if value in PICTURES:
        return {"picture": value}
    return None
