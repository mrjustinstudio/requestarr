"""Where Radarr, Sonarr, Lidarr, Bindarr, Arcadarr and Audiobookshelf are
and how requests are added to them. The API key is stored but never sent back to the browser: pages
only learn whether one is set.

There can be several Radarr, Sonarr and Lidarr servers (the arr_servers
table), some Radarr and Sonarr ones for 4K. Requests go to the default one of their service, or the
default 4K one; ``get_config(db, "radarr")`` is the default one that isn't
4K. They also need a folder and quality profile (Lidarr a metadata
profile too). Bindarr and
Arcadarr choose those themselves (per format and per platform), so they only
need an address and key, and there's one of each (the settings table).
Audiobookshelf (podcasts) needs its podcast library and folder picked, and
keeps each requested podcast's newest ``keep_episodes`` episodes (0: all)."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_MOVIE, KIND_MUSIC, KIND_TV, ArrServer, MediaRequest, Setting
from ..saving import put_setting
from .arr import Arcadarr, ArrError, Audiobookshelf, Bazarr, Bindarr, Lidarr, Radarr, Sonarr
from .words import say, tr

SERVICES = ("radarr", "sonarr", "lidarr", "bindarr", "arcadarr", "audiobookshelf", "bazarr")
# The apps that can send a webhook to start a check (Audiobookshelf and
# Bazarr can't).
HOOKED = ("radarr", "sonarr", "lidarr", "bindarr", "arcadarr")
# The apps the request check asks about what was sent to them. Bazarr's
# subtitle requests are followed by services/subtitles.py instead.
CHECKED = tuple(s for s in SERVICES if s != "bazarr")
# Episodes of each requested podcast Audiobookshelf keeps, until changed.
KEEP_EPISODES = 10
# The profile names are kept only to show on the Settings page.
FIELDS = (
    "url",
    "api_key",
    "root_folder",
    "quality_profile_id",
    "quality_profile_name",
    "minimum_availability",
    "tags",
    "tag_requester",
)
# Anime can have its own folder, profile and tags (all optional).
ANIME_FIELDS = (
    "anime_root_folder",
    "anime_quality_profile_id",
    "anime_quality_profile_name",
    "anime_tags",
)
SERVICE_FIELDS = {
    "radarr": FIELDS + ANIME_FIELDS,
    "sonarr": (
        "url",
        "api_key",
        "root_folder",
        "quality_profile_id",
        "quality_profile_name",
        *ANIME_FIELDS,
        "tags",
        "tag_requester",
    ),
    # Music: the metadata profile says which kinds of releases (albums,
    # EPs, singles, live) an artist's albums are.
    "lidarr": (
        "url",
        "api_key",
        "root_folder",
        "quality_profile_id",
        "quality_profile_name",
        "metadata_profile_id",
        "metadata_profile_name",
        "tags",
        "tag_requester",
    ),
    "bindarr": ("url", "api_key"),
    "arcadarr": ("url", "api_key"),
    # Subtitles of what its Radarr and Sonarr have (services/subtitles.py).
    "bazarr": ("url", "api_key"),
    # Podcasts: which library and folder they go to (the names are kept
    # only to show on the Settings page), and how many episodes are kept.
    "audiobookshelf": (
        "url",
        "api_key",
        "library_id",
        "library_name",
        "folder_id",
        "folder_path",
        "keep_episodes",
    ),
}
# Services that need a folder and quality profile picked. These can have
# several servers.
NEEDS_FOLDER = ("radarr", "sonarr", "lidarr")
SERVERS = NEEDS_FOLDER
# The ones routing rules and 4K servers are for.
ROUTED = ("radarr", "sonarr")
SERVICE_OF = {KIND_MOVIE: "radarr", KIND_TV: "sonarr", KIND_MUSIC: "lidarr"}
NAMES = {"radarr": "Radarr", "sonarr": "Sonarr", "lidarr": "Lidarr"}
AVAILABILITY = ("announced", "inCinemas", "released")
CLIENTS = {
    "radarr": Radarr,
    "sonarr": Sonarr,
    "lidarr": Lidarr,
    "bindarr": Bindarr,
    "arcadarr": Arcadarr,
    "audiobookshelf": Audiobookshelf,
    "bazarr": Bazarr,
}

# Tests swap in a fake Radarr/Sonarr here.
TRANSPORT: httpx.BaseTransport | None = None


def _key(service: str, field: str) -> str:
    return f"{service}_{field}"


def _blank(service: str) -> dict:
    out = dict.fromkeys(SERVICE_FIELDS[service])
    if service == "radarr":
        out["minimum_availability"] = "released"
    return out | {"id": None, "name": NAMES[service], "is_4k": False, "is_default": False}


def server_config(server: ArrServer) -> dict:
    """One server's settings, as get_config gives them (with its id, name
    and whether it's for 4K and the default)."""
    out = {field: getattr(server, field) for field in SERVICE_FIELDS[server.service]}
    for field, value in out.items():
        if value == "":
            out[field] = None
    if server.service == "radarr":
        out["minimum_availability"] = out["minimum_availability"] or "released"
    # Tags as a list of labels.
    out["tags"] = [t for t in (out.get("tags") or "").split(",") if t]
    if "anime_tags" in out:
        out["anime_tags"] = [t for t in (out.get("anime_tags") or "").split(",") if t]
    out["tag_requester"] = bool(out.get("tag_requester"))
    return out | {
        "id": server.id,
        "name": server.name,
        "is_4k": bool(server.is_4k),
        "is_default": bool(server.is_default),
        "service": server.service,
    }


def server_rows(db: Session, service: str, four_k: bool | None = None) -> list[ArrServer]:
    """A service's servers, the default ones first."""
    stmt = select(ArrServer).where(ArrServer.service == service)
    if four_k is not None:
        stmt = stmt.where(ArrServer.is_4k.is_(four_k))
    return list(db.scalars(stmt.order_by(ArrServer.is_4k, ArrServer.is_default.desc(), ArrServer.id)))


def servers(db: Session, service: str, four_k: bool | None = None, *, ready: bool = False) -> list[dict]:
    """Each server's settings (only the connected ones with ``ready``)."""
    out = [server_config(s) for s in server_rows(db, service, four_k)]
    return [c for c in out if is_ready(c)] if ready else out


def default_server(db: Session, service: str, four_k: bool = False) -> dict | None:
    """Where new requests go: the default server, or the first one."""
    rows = server_rows(db, service, four_k)
    return server_config(rows[0]) if rows else None


def server_by_id(db: Session, server_id: int | None) -> dict | None:
    server = db.get(ArrServer, server_id) if server_id else None
    return server_config(server) if server else None


def fix_defaults(db: Session, service: str) -> None:
    """Exactly one default among a service's 4K servers, and one among the
    others (when there are any): the first one if none is."""
    for four_k in (False, True):
        rows = server_rows(db, service, four_k)
        defaults = [s for s in rows if s.is_default]
        keep = defaults[0] if defaults else (rows[0] if rows else None)
        for s in rows:
            s.is_default = s is keep
    db.commit()


def make_default(db: Session, server: ArrServer) -> None:
    for s in server_rows(db, server.service, bool(server.is_4k)):
        s.is_default = s.id == server.id
    db.commit()


def has_4k(db: Session, service: str) -> bool:
    """A connected 4K server takes this service's 4K requests."""
    return bool(servers(db, service, True, ready=True))


def for_request(db: Session, req: MediaRequest) -> dict:
    """The Radarr, Sonarr or Lidarr a request went to, or goes to."""
    service = SERVICE_OF[req.kind]
    return server_by_id(db, req.server_id) or default_server(db, service, bool(req.is_4k)) or _blank(service)


def get_config(db: Session, service: str) -> dict:
    if service in SERVERS:
        return default_server(db, service) or _blank(service)
    out: dict = {}
    for field in SERVICE_FIELDS[service]:
        row = db.get(Setting, _key(service, field))
        out[field] = row.value if row and row.value != "" else None
    for field in ("quality_profile_id", "anime_quality_profile_id", "metadata_profile_id", "keep_episodes"):
        if out.get(field) is not None:
            try:
                out[field] = int(out[field])
            except ValueError:
                out[field] = None
    if service == "radarr":
        out["minimum_availability"] = out["minimum_availability"] or "released"
    return out


def public_config(db: Session, service: str) -> dict:
    return public_server(get_config(db, service))


def public_server(cfg: dict) -> dict:
    """A server's settings for the browser: everything but the key."""
    cfg = dict(cfg)
    key = cfg.pop("api_key")
    cfg["api_key_set"] = bool(key)
    cfg["ready"] = is_ready(cfg | {"api_key": key})
    return cfg


def is_ready(cfg: dict) -> bool:
    """Connected and, for Radarr, Sonarr and Lidarr, with a folder and
    profile picked (Lidarr: a metadata profile too; Audiobookshelf: its
    podcast library and folder)."""
    if not (cfg.get("url") and cfg.get("api_key")):
        return False
    if "library_id" in cfg:
        return bool(cfg.get("library_id") and cfg.get("folder_id"))
    if "metadata_profile_id" in cfg and not cfg.get("metadata_profile_id"):
        return False
    if "root_folder" in cfg:
        return bool(cfg.get("root_folder") and cfg.get("quality_profile_id"))
    return True


def clean_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(
            tr("The address starts with http:// or https://, for example http://192.168.1.10:7878.")
        )
    if parts.username or parts.password:
        raise ValueError(tr("Leave user names and passwords out of the address."))
    if parts.query or parts.fragment:
        raise ValueError(tr("The address can't have ? or # in it."))
    return url


def save_server(db: Session, service: str, values: dict, server_id: int | None = None) -> ArrServer:
    """Save the fields given to a Radarr or Sonarr server: the one with
    ``server_id``, or a new one (the first of its kind is the default).
    An empty or missing api_key keeps the stored one."""
    server = db.get(ArrServer, server_id) if server_id else None
    if server is None:
        four_k = bool(values.get("is_4k"))
        first = not server_rows(db, service, four_k)
        name = values.get("name") or (f"{NAMES[service]} 4K" if four_k else NAMES[service])
        server = ArrServer(service=service, name=name, is_4k=four_k, is_default=first)
        db.add(server)
    for field, value in values.items():
        if field in ("name", "is_4k"):
            if value is not None and value != "":
                setattr(server, field, value)
            continue
        if field not in SERVICE_FIELDS[service]:
            continue
        if field == "api_key" and not value:
            continue
        setattr(server, field, None if value == "" else value)
    db.commit()
    return server


def save_config(db: Session, service: str, values: dict) -> None:
    """Save the fields given. An empty or missing api_key keeps the stored
    one. Radarr and Sonarr: the default server that isn't 4K."""
    if service in SERVERS:
        default = default_server(db, service)
        save_server(db, service, values, default["id"] if default else None)
        return
    for field, value in values.items():
        if field not in SERVICE_FIELDS[service]:
            continue
        if field == "api_key" and not value:
            continue
        put_setting(db, _key(service, field), "" if value is None else str(value))
    db.commit()


def client(service: str, url: str | None, api_key: str | None):
    if not url or not api_key:
        raise ArrError(say("{name} isn't connected yet.", name=service.title()))
    return CLIENTS[service](url, api_key, transport=TRANSPORT)


def client_for(db: Session, service: str, cfg: dict | None = None):
    """A client for the service (Radarr and Sonarr: the default server, or
    the one ``cfg`` is for)."""
    cfg = cfg or get_config(db, service)
    return client(service, cfg["url"], cfg["api_key"])
