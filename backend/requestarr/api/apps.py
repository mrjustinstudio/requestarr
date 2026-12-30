"""Settings, Apps: keys for other apps (like The Vault) to make requests
for people, and admin keys for scripts and dashboards (services/apps.py).
A key is shown once, when it's made. Making and deleting keys needs an admin
who is signed in: an admin key can't make more keys."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_admin, require_signed_in_admin
from ..db import get_session
from ..models import KEY_APP, ServiceKey, User
from ..services import apps, eventlog
from ..services.words import tr

router = APIRouter(prefix="/settings/apps", tags=["settings"])


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    # "app": for an app that asks for people. "admin": for a script or
    # dashboard; it acts as the admin making it.
    scope: Literal["app", "admin"] = KEY_APP


def _owners(db: Session) -> dict[int, str]:
    return {i: n for i, n in db.execute(select(User.id, User.username))}


@router.get("")
def list_keys(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> list[dict]:
    owners = _owners(db)
    return [apps.out(k, owners) for k in apps.listing(db)]


@router.post("", status_code=201)
def make_key(
    body: NewKey, me: User = Depends(require_signed_in_admin), db: Session = Depends(get_session)
) -> dict:
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(status_code=422, detail=tr("Give the app a name."))
    if len(apps.listing(db)) >= apps.MAX_KEYS:
        raise HTTPException(
            status_code=409, detail=tr("That's a lot of app keys. Remove one you don't use first.")
        )
    eventlog.record(db, "key.add", by=me, target=name)
    row, key = apps.make(db, name, body.scope, me)
    # The only time the key is shown.
    return apps.out(row, _owners(db)) | {"key": key}


@router.delete("/{key_id}", status_code=204)
def remove_key(
    key_id: int, me: User = Depends(require_signed_in_admin), db: Session = Depends(get_session)
) -> None:
    row = db.get(ServiceKey, key_id)
    if row is None:
        raise HTTPException(status_code=404, detail=tr("No such app key."))
    eventlog.record(db, "key.remove", by=me, target=row.name)
    db.delete(row)
    db.commit()
