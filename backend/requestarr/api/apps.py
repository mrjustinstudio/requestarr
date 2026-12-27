"""Settings, Apps: keys for other apps (like The Vault) to make requests
for people. A key is shown once, when it's made."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..db import get_session
from ..models import ServiceKey, User
from ..services import apps

router = APIRouter(prefix="/settings/apps", tags=["settings"])


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=64)


@router.get("")
def list_keys(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> list[dict]:
    return [apps.out(k) for k in apps.listing(db)]


@router.post("", status_code=201)
def make_key(body: NewKey, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(status_code=422, detail="Give the app a name.")
    if len(apps.listing(db)) >= apps.MAX_KEYS:
        raise HTTPException(
            status_code=409, detail="That's a lot of app keys. Remove one you don't use first."
        )
    row, key = apps.make(db, name)
    # The only time the key is shown.
    return apps.out(row) | {"key": key}


@router.delete("/{key_id}", status_code=204)
def remove_key(key_id: int, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> None:
    row = db.get(ServiceKey, key_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such app key.")
    db.delete(row)
    db.commit()
