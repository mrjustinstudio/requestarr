"""Server settings, for admins: request limits, and the Radarr, Sonarr,
Bindarr and Arcadarr connections. API keys go in but never come back out."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..config import settings as app_settings
from ..db import get_session
from ..limits import MAX_DAYS, MAX_LIMIT, get_policy, set_policy
from ..models import User
from ..services import alerts, config, discover, mail_providers, titles, tmdb, tracking
from ..services.arr import ArrError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings", tags=["settings"])

Kind = Literal["movie", "tv", "book", "game", "comic"]
Service = Literal["radarr", "sonarr", "bindarr", "arcadarr"]
Availability = Literal["announced", "inCinemas", "released"]


class LimitPolicy(BaseModel):
    days: int = Field(ge=1, le=MAX_DAYS)
    # Per kind: a number, or null for no limit. Kinds left out don't change.
    defaults: dict[Kind, Annotated[int, Field(ge=0, le=MAX_LIMIT)] | None] = {}


class ServiceTest(BaseModel):
    url: str = Field(max_length=500)
    # Blank uses the saved key, but only with the saved address.
    api_key: str | None = Field(default=None, max_length=200)


class ServiceSave(ServiceTest):
    # Radarr and Sonarr only: Bindarr and Arcadarr pick their own.
    root_folder: str | None = Field(default=None, min_length=1, max_length=500)
    quality_profile_id: int | None = Field(default=None, gt=0)
    minimum_availability: Availability = "released"
    # Sonarr only: anime's own folder and profile, or both left out.
    anime_root_folder: str | None = Field(default=None, max_length=500)
    anime_quality_profile_id: int | None = Field(default=None, gt=0)


@router.get("/limits")
def read_limits(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return get_policy(db)


@router.put("/limits")
def write_limits(
    body: LimitPolicy, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    policy = set_policy(db, body.days, dict(body.defaults))
    log.info("Request limits changed by profile %s: %s", admin.id, policy)
    return policy


@router.get("/services")
def read_services(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return {s: config.public_config(db, s) for s in config.SERVICES}


def _url_and_key(db: Session, service: str, body: ServiceTest) -> tuple[str, str]:
    try:
        url = config.clean_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    key = (body.api_key or "").strip()
    if not key:
        saved = config.get_config(db, service)
        if not saved["api_key"]:
            raise HTTPException(status_code=422, detail=f"Paste {service.title()}'s API key.")
        if saved["url"] != url:
            # The saved key only ever goes to the address it was saved with.
            raise HTTPException(status_code=422, detail="The address changed, so paste the API key again.")
        key = saved["api_key"]
    return url, key


@router.post("/services/{service}/test")
def test_service(
    service: Service, body: ServiceTest, _: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Check the address and key, and list the folders and quality profiles
    to pick from."""
    url, key = _url_and_key(db, service, body)
    try:
        with config.client(service, url, key) as arr:
            return arr.options()
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.put("/services/{service}")
def save_service(
    service: Service,
    body: ServiceSave,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    url, key = _url_and_key(db, service, body)
    try:
        with config.client(service, url, key) as arr:
            options = arr.options()
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    values: dict = {"url": url, "api_key": key}
    if service in config.NEEDS_FOLDER:
        if not body.root_folder or not body.quality_profile_id:
            raise HTTPException(status_code=422, detail="Pick a folder and a quality profile.")
        if body.root_folder not in {f["path"] for f in options["root_folders"]}:
            raise HTTPException(
                status_code=422, detail=f"{service.title()} has no root folder {body.root_folder}."
            )
        if body.quality_profile_id not in {p["id"] for p in options["quality_profiles"]}:
            raise HTTPException(status_code=422, detail=f"{service.title()} has no such quality profile.")
        names = {p["id"]: p.get("name") for p in options["quality_profiles"]}
        values |= {
            "root_folder": body.root_folder,
            "quality_profile_id": body.quality_profile_id,
            "quality_profile_name": names.get(body.quality_profile_id),
            "minimum_availability": body.minimum_availability,
        }
    if service == "sonarr":
        anime_folder = body.anime_root_folder or None
        anime_profile = body.anime_quality_profile_id
        if bool(anime_folder) != bool(anime_profile):
            raise HTTPException(
                status_code=422, detail="For anime, pick both a folder and a quality profile, or neither."
            )
        if anime_folder and anime_folder not in {f["path"] for f in options["root_folders"]}:
            raise HTTPException(status_code=422, detail=f"Sonarr has no root folder {anime_folder}.")
        if anime_profile and anime_profile not in {p["id"] for p in options["quality_profiles"]}:
            raise HTTPException(status_code=422, detail="Sonarr has no such quality profile for anime.")
        values |= {
            "anime_root_folder": anime_folder,
            "anime_quality_profile_id": anime_profile,
            "anime_quality_profile_name": names.get(anime_profile) if anime_profile else None,
        }
    config.save_config(db, service, values)
    log.info("%s connection saved by profile %s (%s)", service.title(), admin.id, url)
    return config.public_config(db, service)


# --- tracking: the regular check and the webhooks -------------------------------------


def _tracking(db: Session) -> dict:
    token = tracking.hook_token(db)
    return {
        "minutes": app_settings.check_minutes,
        # The web page puts its own address in front of these.
        "hooks": {s: f"/api/hooks/{s}?token={token}" for s in config.SERVICES},
        "last": tracking.last_checks(),
    }


@router.get("/tracking")
def read_tracking(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """How often requests are checked, the last check of each service, and
    the webhook addresses to paste into Radarr, Sonarr, Bindarr and Arcadarr."""
    return _tracking(db)


@router.post("/tracking/new-token")
def new_hook_token(admin: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """New webhook addresses; the old ones stop working."""
    tracking.new_hook_token(db)
    log.info("Webhook addresses changed by profile %s", admin.id)
    return _tracking(db)


@router.post("/tracking/check")
def check_now(admin: User = Depends(require_admin)) -> dict:
    """Check every approved request now instead of waiting."""
    log.info("Request check started by profile %s", admin.id)
    return tracking.check_now()


# --- TMDB key, for Discover's Trending and Popular rows ----------------------------


class TmdbKey(BaseModel):
    key: str = Field(min_length=10, max_length=500)


@router.get("/tmdb")
def read_tmdb(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return {"key_set": tmdb.get_key(db) is not None}


@router.put("/tmdb")
def save_tmdb(
    body: TmdbKey, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Check the key with TMDB, then keep it. It's never shown again."""
    key = body.key.strip()
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            tm.check()
    except tmdb.TmdbError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    tmdb.set_key(db, key)
    discover.clear_caches(tmdb_rows_only=True)
    titles.clear_caches()
    log.info("TMDB key saved by profile %s", admin.id)
    return {"key_set": True}


@router.delete("/tmdb")
def remove_tmdb(admin: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    tmdb.set_key(db, None)
    discover.clear_caches(tmdb_rows_only=True)
    titles.clear_caches()
    log.info("TMDB key removed by profile %s", admin.id)
    return {"key_set": False}


# --- email: the mail account alerts are sent from ----------------------------------


class EmailSettings(BaseModel):
    # The address people open Requestarr at, for links in emails.
    public_url: str | None = Field(default=None, max_length=300)
    # One of mail_providers.PROVIDERS; its server, port and security win
    # over the fields below, which only "other" uses.
    smtp_provider: str = Field(max_length=32)
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] | None = None
    smtp_username: str | None = Field(default=None, max_length=255)
    # None keeps the saved one; an empty string removes it.
    smtp_password: str | None = Field(default=None, max_length=500)
    smtp_from: str | None = Field(default=None, max_length=255)
    smtp_from_name: str | None = Field(default=None, max_length=100)


def _clean(value: str | None) -> str | None:
    return (value or "").strip() or None


@router.get("/alerts")
def read_email_settings(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return alerts.public_settings(db)


@router.put("/alerts")
def save_email_settings(
    body: EmailSettings, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    provider = mail_providers.get(body.smtp_provider)
    if provider is None:
        raise HTTPException(status_code=422, detail="Pick a mail provider from the list.")
    if not mail_providers.works(provider):
        raise HTTPException(status_code=422, detail=provider["help"])
    sender = _clean(body.smtp_from)
    if not sender:
        raise HTTPException(status_code=422, detail="Add the address emails are sent from.")
    if not alerts.email_ok(sender):
        raise HTTPException(status_code=422, detail="The sending address doesn't look like an email address.")
    values = {
        "smtp_provider": provider["id"],
        "smtp_from": sender,
        "smtp_from_name": " ".join((body.smtp_from_name or "").split()) or None,
        "smtp_password": body.smtp_password,
        "public_url": None,
    }
    if body.public_url and body.public_url.strip():
        try:
            values["public_url"] = config.clean_url(body.public_url)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    if provider["id"] == "other":
        host = _clean(body.smtp_host)
        if not host:
            raise HTTPException(status_code=422, detail="Add the mail server's name, like smtp.example.com.")
        values |= {
            "smtp_host": host,
            "smtp_port": body.smtp_port or 587,
            "smtp_security": body.smtp_security or "starttls",
            "smtp_username": _clean(body.smtp_username),
        }
    else:
        rule = provider["username"]
        username = sender if rule == "address" else rule or _clean(body.smtp_username)
        if not username:
            raise HTTPException(status_code=422, detail=f"Add the SMTP login {provider['name']} shows you.")
        values |= {
            "smtp_host": provider["host"],
            "smtp_port": provider["port"],
            "smtp_security": provider["security"],
            "smtp_username": username,
        }
    saved = alerts.get_settings(db)
    keeps_password = body.smtp_password is None and bool(saved.get("smtp_password"))
    if keeps_password and any(
        values[k] != saved.get(k) for k in ("smtp_host", "smtp_port", "smtp_security", "smtp_username")
    ):
        raise HTTPException(
            status_code=422,
            detail="Type the password again: the mail server or login changed, and the saved password only goes to the server it was typed for.",
        )
    if values["smtp_security"] == "none" and (keeps_password or body.smtp_password):
        raise HTTPException(
            status_code=422,
            detail="Pick STARTTLS or SSL when there's a password, so it isn't sent in the clear.",
        )
    alerts.save_settings(db, values)
    log.info("Email settings changed by profile %s (%s)", admin.id, provider["id"])
    return alerts.public_settings(db)


@router.delete("/alerts")
def forget_email_settings(admin: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """Stop sending email: forget the mail account (and its password)."""
    alerts.save_settings(db, {name: "" for name in alerts.SETTINGS if name != "public_url"})
    log.info("Email settings removed by profile %s", admin.id)
    return alerts.public_settings(db)


class TestEmail(BaseModel):
    # Leave out to send to your own address (My account).
    to: str | None = Field(default=None, max_length=255)


@router.post("/alerts/test")
def send_test_email(
    body: TestEmail, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Send a test email now. Answers in plain words when it fails."""
    to = _clean(body.to) or admin.email
    if not to:
        raise HTTPException(status_code=422, detail="Type the address to send the test to.")
    if not alerts.email_ok(to):
        raise HTTPException(status_code=422, detail="That doesn't look like an email address.")
    s = alerts.get_settings(db)
    note = alerts.Note(
        "test", "Test email", "If you can read this, Requestarr's email alerts work.", "/alerts"
    )
    try:
        alerts.send_email(s, to, "Requestarr: test email", alerts.alert_text(note, None))
    except alerts.AlertError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    log.info("Test email sent by profile %s", admin.id)
    return {"sent": True}
