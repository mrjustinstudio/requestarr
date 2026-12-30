"""Settings, Webhooks (admins): Discord, Telegram, Slack, ntfy, Pushover,
Gotify, Pushbullet and webhook targets for alerts, and which alerts each one
gets (services/outgoing.py)."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_settings
from ..db import get_session
from ..models import TARGET_WEBHOOK, AlertTarget, User
from ..services import alerts, eventlog, outgoing, personal
from ..services.words import tr

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/webhooks", tags=["webhooks"])

Kind = Literal["discord", "telegram", "slack", "ntfy", "pushover", "gotify", "pushbullet", "webhook"]


class NewTarget(BaseModel):
    kind: Kind
    name: str = Field(max_length=64)
    # A web address, a Telegram chat, a Pushover user key, or a Pushbullet
    # channel (empty: your own devices).
    url: str = Field(default="", max_length=1000)
    secret: str | None = Field(default=None, max_length=500)
    template: str | None = Field(default=None, max_length=20000)
    events: list[str] = Field(max_length=20)
    enabled: bool = True


class TargetChange(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    # Left out (or null): keep the saved one.
    url: str | None = Field(default=None, max_length=1000)
    # Left out or null: keep it; "": remove it.
    secret: str | None = Field(default=None, max_length=500)
    template: str | None = Field(default=None, max_length=20000)
    events: list[str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None


def _problem(e: outgoing.TargetProblem) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


def _get(db: Session, target_id: int) -> AlertTarget:
    t = db.get(AlertTarget, target_id)
    # People's own channels are theirs alone.
    if t is None or t.user_id is not None:
        raise HTTPException(status_code=404, detail=tr("No such webhook."))
    return t


@router.get("")
def list_targets(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    targets = db.scalars(select(AlertTarget).where(AlertTarget.user_id.is_(None)).order_by(AlertTarget.id))
    return {
        "targets": [outgoing.out(t) for t in targets],
        **outgoing.choices(),
        "personal": personal.public_settings(db),
    }


class PersonalSettings(BaseModel):
    on: bool | None = None
    # Left out or null: keep the saved one; "": remove it.
    telegram_token: str | None = Field(default=None, max_length=200)
    pushover_token: str | None = Field(default=None, max_length=100)
    ntfy_server: str | None = Field(default=None, max_length=200)


@router.put("/personal")
def save_personal(
    body: PersonalSettings, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """People's own channels: on or off, the server's Telegram bot and
    Pushover token, and the ntfy server people's topics are on."""
    try:
        out = personal.save_settings(
            db,
            on=body.on,
            telegram_token=body.telegram_token,
            pushover_token=body.pushover_token,
            ntfy_server=body.ntfy_server,
        )
    except outgoing.TargetProblem as e:
        db.rollback()
        raise _problem(e) from e
    eventlog.write(db, "settings.save", by=admin, target="personal_alerts")
    log.info("People's own alert settings changed by user %s", admin.id)
    return out


@router.post("", status_code=201)
def add_target(
    body: NewTarget, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    try:
        t = AlertTarget(
            kind=body.kind,
            name=outgoing.check_name(body.name),
            url=outgoing.check_url(body.kind, body.url),
            secret=outgoing.check_secret(body.kind, body.secret),
            template=outgoing.check_template(body.template) if body.kind == TARGET_WEBHOOK else None,
            events=outgoing.check_events(body.events),
            enabled=body.enabled,
        )
    except outgoing.TargetProblem as e:
        raise _problem(e) from e
    db.add(t)
    eventlog.record(db, "alert.add", by=admin, target=t.name)
    db.commit()
    log.info("Alert target %s (%s) added by user %s", t.id, t.kind, admin.id)
    return outgoing.out(t)


@router.patch("/{target_id}")
def change_target(
    target_id: int,
    body: TargetChange,
    admin: User = Depends(require_settings),
    db: Session = Depends(get_session),
) -> dict:
    t = _get(db, target_id)
    fields = body.model_fields_set
    try:
        if "name" in fields and body.name is not None:
            t.name = outgoing.check_name(body.name)
        new_secret = "secret" in fields and body.secret is not None
        if body.url:
            url = outgoing.check_url(t.kind, body.url)
            if not new_secret:
                outgoing.keeps_token_for(t.kind, t.url, url, t.secret)
            t.url = url
        if new_secret:
            t.secret = outgoing.check_secret(t.kind, body.secret)
        if "template" in fields and t.kind == TARGET_WEBHOOK:
            t.template = outgoing.check_template(body.template)
        if "events" in fields and body.events is not None:
            t.events = outgoing.check_events(body.events)
        if "enabled" in fields and body.enabled is not None:
            t.enabled = body.enabled
    except outgoing.TargetProblem as e:
        db.rollback()
        raise _problem(e) from e
    eventlog.record(db, "alert.change", by=admin, target=t.name)
    db.commit()
    log.info("Alert target %s changed by user %s", t.id, admin.id)
    return outgoing.out(t)


@router.delete("/{target_id}", status_code=204)
def remove_target(
    target_id: int, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> None:
    t = _get(db, target_id)
    eventlog.record(db, "alert.remove", by=admin, target=t.name)
    db.delete(t)
    db.commit()
    log.info("Alert target %s removed by user %s", target_id, admin.id)


class TryTarget(BaseModel):
    """What the edit window holds, so Test checks it before Save. A saved
    one (``id``) keeps its own kind, and its address, secret and template
    where those are left out."""

    id: int | None = None
    kind: Kind | None = None
    name: str = Field(default="", max_length=64)
    url: str | None = Field(default=None, max_length=1000)
    # Left out or null: the saved one; "": none.
    secret: str | None = Field(default=None, max_length=500)
    template: str | None = Field(default=None, max_length=20000)


@router.post("/test")
def test_typed(
    body: TryTarget, _: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Send a test alert to what's typed, and say how it went. Nothing is
    kept, not even how the test went: that's for saved ones."""
    saved = _get(db, body.id) if body.id is not None else None
    kind = saved.kind if saved else body.kind
    if kind is None:
        raise HTTPException(status_code=422, detail=tr("Pick what it is first."))
    try:
        name = outgoing.check_name(body.name or (saved.name if saved else None))
        url = outgoing.check_url(kind, body.url) if body.url or not saved else saved.url
        if saved and body.secret is None:
            outgoing.keeps_token_for(kind, saved.url, url, saved.secret)
            secret = saved.secret
        else:
            secret = outgoing.check_secret(kind, body.secret)
        template = None
        if kind == TARGET_WEBHOOK:
            template = (
                saved.template if saved and body.template is None else outgoing.check_template(body.template)
            )
    except outgoing.TargetProblem as e:
        raise _problem(e) from e
    # Never added to the session: it's only for this one send.
    t = AlertTarget(kind=kind, name=name, url=url, secret=secret, template=template, events="")
    link = alerts._full_link(alerts.get_settings(db), "/alerts")
    try:
        outgoing.test(db, t, link, record=False)
    except outgoing.TargetProblem as e:
        # Reviewed: a TargetProblem's text is Requestarr's own words, an error's
        # class name, the JSON reader's short reason or up to 160 characters of
        # the alert service's own answer (outgoing.deliver, personal.py); never a
        # trace, and no httpx, database or file system error text.
        # codeql[py/stack-trace-exposure]
        return {"ok": False, "detail": str(e)}
    return {"ok": True, "detail": tr("Sent. Look in {name}.", name=name)}


@router.post("/{target_id}/test")
def test_target(
    target_id: int, _: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Send a test alert now and say how it went."""
    t = _get(db, target_id)
    link = alerts._full_link(alerts.get_settings(db), "/alerts")
    try:
        outgoing.test(db, t, link)
    except outgoing.TargetProblem as e:
        # Reviewed: a TargetProblem's text is Requestarr's own words, an error's
        # class name, the JSON reader's short reason or up to 160 characters of
        # the alert service's own answer (outgoing.deliver, personal.py); never a
        # trace, and no httpx, database or file system error text.
        # codeql[py/stack-trace-exposure]
        return {"ok": False, "detail": str(e), "target": outgoing.out(t)}
    # Reviewed: the target's last_error is a TargetProblem's text, as above.
    # codeql[py/stack-trace-exposure]
    return {"ok": True, "detail": tr("Sent. Look in {name}.", name=t.name), "target": outgoing.out(t)}
