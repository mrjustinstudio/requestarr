"""Where Radarr, Sonarr, Bindarr and Arcadarr are and how requests are added
to them. Kept in the settings table. The API key is stored but never sent
back to the browser: pages only learn whether one is set.

Radarr and Sonarr also need a folder and quality profile. Bindarr and
Arcadarr choose those themselves (per format and per platform), so they only
need an address and key."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from ..models import Setting
from .arr import Arcadarr, ArrError, Bindarr, Radarr, Sonarr

SERVICES = ("radarr", "sonarr", "bindarr", "arcadarr")
# The profile names are kept only to show on the Settings page.
FIELDS = (
    "url",
    "api_key",
    "root_folder",
    "quality_profile_id",
    "quality_profile_name",
    "minimum_availability",
)
SERVICE_FIELDS = {
    "radarr": FIELDS,
    # Anime shows can have their own folder and profile (optional).
    "sonarr": (
        "url",
        "api_key",
        "root_folder",
        "quality_profile_id",
        "quality_profile_name",
        "anime_root_folder",
        "anime_quality_profile_id",
        "anime_quality_profile_name",
    ),
    "bindarr": ("url", "api_key"),
    "arcadarr": ("url", "api_key"),
}
# Services that need a folder and quality profile picked.
NEEDS_FOLDER = ("radarr", "sonarr")
AVAILABILITY = ("announced", "inCinemas", "released")
CLIENTS = {"radarr": Radarr, "sonarr": Sonarr, "bindarr": Bindarr, "arcadarr": Arcadarr}

# Tests swap in a fake Radarr/Sonarr here.
TRANSPORT: httpx.BaseTransport | None = None


def _key(service: str, field: str) -> str:
    return f"{service}_{field}"


def get_config(db: Session, service: str) -> dict:
    out: dict = {}
    for field in SERVICE_FIELDS[service]:
        row = db.get(Setting, _key(service, field))
        out[field] = row.value if row and row.value != "" else None
    for field in ("quality_profile_id", "anime_quality_profile_id"):
        if out.get(field) is not None:
            try:
                out[field] = int(out[field])
            except ValueError:
                out[field] = None
    if service == "radarr":
        out["minimum_availability"] = out["minimum_availability"] or "released"
    return out


def public_config(db: Session, service: str) -> dict:
    cfg = get_config(db, service)
    key = cfg.pop("api_key")
    cfg["api_key_set"] = bool(key)
    cfg["ready"] = is_ready(cfg | {"api_key": key})
    return cfg


def is_ready(cfg: dict) -> bool:
    """Connected and, for Radarr/Sonarr, with a folder and profile picked."""
    if not (cfg.get("url") and cfg.get("api_key")):
        return False
    if "root_folder" in cfg:
        return bool(cfg.get("root_folder") and cfg.get("quality_profile_id"))
    return True


def clean_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("The address starts with http:// or https://, for example http://192.168.1.10:7878.")
    if parts.username or parts.password:
        raise ValueError("Leave user names and passwords out of the address.")
    if parts.query or parts.fragment:
        raise ValueError("The address can't have ? or # in it.")
    return url


def save_config(db: Session, service: str, values: dict) -> None:
    """Save the fields given. An empty or missing api_key keeps the stored one."""
    for field, value in values.items():
        if field not in SERVICE_FIELDS[service]:
            continue
        if field == "api_key" and not value:
            continue
        text = "" if value is None else str(value)
        row = db.get(Setting, _key(service, field))
        if row is None:
            db.add(Setting(key=_key(service, field), value=text))
        else:
            row.value = text
    db.commit()


def client(service: str, url: str | None, api_key: str | None):
    if not url or not api_key:
        raise ArrError(f"{service.title()} isn't connected yet.")
    return CLIENTS[service](url, api_key, transport=TRANSPORT)


def client_for(db: Session, service: str):
    cfg = get_config(db, service)
    return client(service, cfg["url"], cfg["api_key"])
