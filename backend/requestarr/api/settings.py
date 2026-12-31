"""Server settings, for admins: request limits, and the Radarr, Sonarr,
Bindarr and Arcadarr connections. API keys go in but never come back out."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import require_admin, require_settings, require_signed_in_admin
from ..config import settings as app_settings
from ..db import get_session
from ..limits import MAX_BETTER, MAX_DAYS, MAX_LIMIT, get_policy, set_policy
from ..models import ArrServer, User
from ..services import (
    alerts,
    along,
    config,
    discover,
    eventlog,
    jobs,
    library,
    listenbrainz,
    mail_providers,
    musicbrainz,
    photos,
    proxy_sign_in,
    reach,
    regional,
    routing,
    subtitles,
    titles,
    tmdb,
    tracking,
    watching,
    youtube,
)
from ..services.arr import ArrError
from ..services.words import tr

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings", tags=["settings"])

Kind = Literal[
    "movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast", "youtube", "subtitles"
]
Service = Literal["radarr", "sonarr", "lidarr", "bindarr", "arcadarr", "audiobookshelf", "bazarr"]
# An Audiobookshelf id: a library or a folder.
AbsId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Availability = Literal["announced", "inCinemas", "released"]


class LimitPolicy(BaseModel):
    days: int = Field(ge=1, le=MAX_DAYS)
    # Per kind: a number, or null for no limit. Kinds left out don't change.
    defaults: dict[Kind, Annotated[int, Field(ge=0, le=MAX_LIMIT)] | None] = {}
    # Better copies a profile can ask for a day (0 turns them off). Left out
    # doesn't change it.
    better_per_day: int | None = Field(default=None, ge=0, le=MAX_BETTER)


class ServiceTest(BaseModel):
    url: str = Field(max_length=500)
    # Blank uses the saved key, but only with the saved address.
    api_key: str | None = Field(default=None, max_length=200)
    # Radarr and Sonarr: whose saved key a blank one means (left out: the
    # default server's).
    server_id: int | None = Field(default=None, gt=0)


class ServiceSave(ServiceTest):
    # Radarr, Sonarr and Lidarr only: Bindarr and Arcadarr pick their own.
    root_folder: str | None = Field(default=None, min_length=1, max_length=500)
    quality_profile_id: int | None = Field(default=None, gt=0)
    # Lidarr only: which kinds of releases count (albums, EPs, singles...).
    metadata_profile_id: int | None = Field(default=None, gt=0)
    minimum_availability: Availability = "released"
    # Radarr and Sonarr: anime's own folder and profile, or both left out,
    # and tags anime gets too (left out: kept as they are).
    anime_root_folder: str | None = Field(default=None, max_length=500)
    anime_quality_profile_id: int | None = Field(default=None, gt=0)
    anime_tags: list[str] | None = Field(default=None, max_length=10)
    # Radarr, Sonarr and Lidarr: tags for everything sent there, and whether the
    # person who asked gets one (left out: kept as they are).
    tags: list[str] | None = Field(default=None, max_length=10)
    tag_requester: bool | None = None
    # Audiobookshelf only: the podcast library and folder new podcasts go
    # to, and how many episodes of each it keeps (0: every one; left out:
    # kept as it is, or 10 at first).
    library_id: AbsId | None = None
    folder_id: AbsId | None = None
    keep_episodes: int | None = Field(default=None, ge=0, le=1000)


@router.get("/limits")
def read_limits(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return get_policy(db)


@router.put("/limits")
def write_limits(
    body: LimitPolicy, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    policy = set_policy(db, body.days, dict(body.defaults), body.better_per_day)
    eventlog.write(db, "settings.save", by=admin, target="limits")
    log.info("Request limits changed by user %s: %s", admin.id, policy)
    return policy


@router.get("/services")
def read_services(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Each app's connection (Radarr and Sonarr: the default server that
    isn't 4K), and under ``servers`` every Radarr and Sonarr."""
    return {s: config.public_config(db, s) for s in config.SERVICES} | {"servers": _servers(db)}


@router.get("/reach")
def read_reach(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Whether each set-up app answered lately, for the Connected pill
    (DESIGN-RULES A3.6): {"servers": {id: state}, "bindarr": state,
    "arcadarr": state}, each {"state": "ok" | "down" | "unknown", "since",
    "why"}. The ones without a fresh answer are asked first, all at once."""
    found = reach.apps(db)
    # Nothing more to read: the database isn't held while the apps answer.
    db.close()
    reach.check(found)
    return reach.listing(found)


class OnOff(BaseModel):
    on: bool


@router.get("/listenbrainz")
def read_listenbrainz(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Whether Discover's Popular albums row may ask ListenBrainz for the
    week's most-played albums, once a day. On unless turned off."""
    return listenbrainz.state(db)


@router.put("/listenbrainz")
def write_listenbrainz(
    body: OnOff, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Off: ListenBrainz is never asked, and Discover has no Popular albums row."""
    listenbrainz.set_on(db, body.on)
    eventlog.write(db, "settings.save", by=admin, target="listenbrainz")
    log.info("ListenBrainz's popular albums turned %s by user %s", "on" if body.on else "off", admin.id)
    return listenbrainz.state(db)


@router.get("/musicbrainz")
def read_musicbrainz(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Whether music pages may ask MusicBrainz (and the Cover Art Archive)
    about artists and albums Lidarr doesn't have yet. On unless turned off."""
    return {"on": musicbrainz.is_on(db)}


@router.put("/musicbrainz")
def write_musicbrainz(
    body: OnOff, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Off: artist pages list only what Lidarr's own album search finds,
    and album pages show tracks once Lidarr has the album."""
    musicbrainz.set_on(db, body.on)
    eventlog.write(db, "settings.save", by=admin, target="musicbrainz")
    log.info("MusicBrainz lookups turned %s by user %s", "on" if body.on else "off", admin.id)
    return {"on": musicbrainz.is_on(db)}


def _saved(db: Session, service: str, server_id: int | None) -> dict:
    if service in config.SERVERS and server_id:
        saved = config.server_by_id(db, server_id)
        if not saved or saved["service"] != service:
            raise HTTPException(
                status_code=404, detail=tr("There's no such {service} server.", service=service.title())
            )
        return saved
    return config.get_config(db, service)


def _url_and_key(db: Session, service: str, body: ServiceTest) -> tuple[str, str]:
    try:
        url = config.clean_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    key = (body.api_key or "").strip()
    if not key:
        saved = _saved(db, service, body.server_id)
        if not saved["api_key"]:
            raise HTTPException(
                status_code=422, detail=tr("Paste {service}'s API key.", service=service.title())
            )
        if saved["url"] != url:
            # The saved key only ever goes to the address it was saved with.
            raise HTTPException(
                status_code=422, detail=tr("The address changed, so paste the API key again.")
            )
        key = saved["api_key"]
    return url, key


@router.post("/services/{service}/test")
def test_service(
    service: Service,
    body: ServiceTest,
    _: User = Depends(require_settings),
    db: Session = Depends(get_session),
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
    admin: User = Depends(require_settings),
    db: Session = Depends(get_session),
) -> dict:
    """Radarr and Sonarr: the default server that isn't 4K."""
    if service in config.SERVERS and body.server_id is None:
        default = config.default_server(db, service)
        body = body.model_copy(update={"server_id": default["id"] if default else None})
    values = _service_values(db, service, body)
    if service in config.SERVERS:
        saved = config.save_server(db, service, values, body.server_id)
        eventlog.write(db, "connection.save", by=admin, target=saved.name)
    else:
        config.save_config(db, service, values)
        eventlog.write(db, "connection.save", by=admin, target=service.title())
    if service == "arcadarr":
        # "Open in Arcadarr" links use this address unless another is typed.
        library.settings_changed()
    if service == "lidarr":
        discover.servers_changed(service)
    if service == "bazarr":
        # A new address or key: what the old one said isn't kept.
        subtitles.forget()
    log.info("%s connection saved by user %s (%s)", service.title(), admin.id, values["url"])
    return config.public_config(db, service)


def _service_values(db: Session, service: str, body: ServiceSave) -> dict:
    """Check the connection and what was picked; the values to save."""
    url, key = _url_and_key(db, service, body)
    try:
        with config.client(service, url, key) as arr:
            options = arr.options()
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    values: dict = {"url": url, "api_key": key}
    if service in config.NEEDS_FOLDER:
        if not body.root_folder or not body.quality_profile_id:
            raise HTTPException(status_code=422, detail=tr("Pick a folder and a quality profile."))
        if body.root_folder not in {f["path"] for f in options["root_folders"]}:
            raise HTTPException(
                status_code=422,
                detail=tr(
                    "{service} has no root folder {folder}.", service=service.title(), folder=body.root_folder
                ),
            )
        if body.quality_profile_id not in {p["id"] for p in options["quality_profiles"]}:
            raise HTTPException(
                status_code=422, detail=tr("{service} has no such quality profile.", service=service.title())
            )
        names = {p["id"]: p.get("name") for p in options["quality_profiles"]}
        values |= {
            "root_folder": body.root_folder,
            "quality_profile_id": body.quality_profile_id,
            "quality_profile_name": names.get(body.quality_profile_id),
            "minimum_availability": body.minimum_availability,
        }
    if service == "lidarr":
        if not body.metadata_profile_id:
            raise HTTPException(status_code=422, detail=tr("Pick a metadata profile."))
        kinds = {p["id"]: p.get("name") for p in options.get("metadata_profiles") or []}
        if body.metadata_profile_id not in kinds:
            raise HTTPException(status_code=422, detail=tr("Lidarr has no such metadata profile."))
        values |= {
            "metadata_profile_id": body.metadata_profile_id,
            "metadata_profile_name": kinds[body.metadata_profile_id],
        }
    if service == "audiobookshelf":
        libraries = {lib["id"]: lib for lib in options.get("libraries") or []}
        if not body.library_id or not body.folder_id:
            raise HTTPException(status_code=422, detail=tr("Pick a podcast library and its folder."))
        library = libraries.get(body.library_id)
        if library is None:
            raise HTTPException(status_code=422, detail=tr("Audiobookshelf has no such podcast library."))
        folders = {f["id"]: f["path"] for f in library["folders"]}
        if body.folder_id not in folders:
            raise HTTPException(status_code=422, detail=tr("That folder isn't in the podcast library."))
        keep = body.keep_episodes
        if keep is None:
            saved = config.get_config(db, service).get("keep_episodes")
            keep = config.KEEP_EPISODES if saved is None else saved
        values |= {
            "library_id": body.library_id,
            "library_name": library["name"],
            "folder_id": body.folder_id,
            "folder_path": folders[body.folder_id],
            "keep_episodes": keep,
        }
    if service in config.ROUTED and {"anime_root_folder", "anime_quality_profile_id"} & body.model_fields_set:
        # Left out (an older page, a script): the saved anime folder stays.
        anime_folder = body.anime_root_folder or None
        anime_profile = body.anime_quality_profile_id
        if bool(anime_folder) != bool(anime_profile):
            raise HTTPException(
                status_code=422, detail=tr("For anime, pick both a folder and a quality profile, or neither.")
            )
        if anime_folder and anime_folder not in {f["path"] for f in options["root_folders"]}:
            raise HTTPException(
                status_code=422,
                detail=tr(
                    "{service} has no root folder {folder}.", service=service.title(), folder=anime_folder
                ),
            )
        if anime_profile and anime_profile not in {p["id"] for p in options["quality_profiles"]}:
            raise HTTPException(
                status_code=422,
                detail=tr("{service} has no such quality profile for anime.", service=service.title()),
            )
        values |= {
            "anime_root_folder": anime_folder,
            "anime_quality_profile_id": anime_profile,
            "anime_quality_profile_name": names.get(anime_profile) if anime_profile else None,
        }
    if service in config.ROUTED:
        if body.anime_tags is not None:
            try:
                values["anime_tags"] = ",".join(routing.clean_tags(body.anime_tags)) or None
            except routing.RoutingError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
    if service in config.SERVERS:
        if body.tags is not None:
            try:
                values["tags"] = ",".join(routing.clean_tags(body.tags)) or None
            except routing.RoutingError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
        if body.tag_requester is not None:
            values["tag_requester"] = body.tag_requester
    return values


# --- several Radarr and Sonarr servers ------------------------------------------------

ServerService = Literal["radarr", "sonarr", "lidarr"]


class ServerSave(ServiceSave):
    name: str | None = Field(default=None, max_length=40)
    # Takes 4K requests (and only those). Radarr and Sonarr only.
    is_4k: bool | None = None


def _no_4k(service: str, body: ServerSave) -> None:
    if body.is_4k and service not in config.ROUTED:
        raise HTTPException(status_code=422, detail=tr("Only Radarr and Sonarr have 4K servers."))


def _servers(db: Session) -> dict:
    return {s: [config.public_server(c) for c in config.servers(db, s)] for s in config.SERVERS}


def _server_row(db: Session, server_id: int) -> ArrServer:
    server = db.get(ArrServer, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail=tr("There's no such server."))
    return server


def _server_name(db: Session, service: str, name: str | None, server_id: int | None) -> str | None:
    if name is None:
        return None
    name = " ".join(name.split())
    if not name:
        raise HTTPException(status_code=422, detail=tr("Give the server a name, like Radarr 4K."))
    for other in config.server_rows(db, service):
        if other.id != server_id and other.name.lower() == name.lower():
            raise HTTPException(
                status_code=409, detail=tr("There's already a server called {name}.", name=other.name)
            )
    return name


def _servers_changed(db: Session, service: str) -> None:
    config.fix_defaults(db, service)
    # Searches and Discover read the libraries of the servers there are now.
    discover.servers_changed(service)


@router.get("/servers")
def read_servers(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Every Radarr, Sonarr and Lidarr, the default ones first, without their keys."""
    return _servers(db)


@router.post("/servers/{service}", status_code=201)
def add_server(
    service: ServerService,
    body: ServerSave,
    admin: User = Depends(require_settings),
    db: Session = Depends(get_session),
) -> dict:
    """Another Radarr, Sonarr or Lidarr (4K or not, for Radarr and Sonarr).
    The first of its kind becomes the default."""
    _no_4k(service, body)
    if body.server_id is not None:
        raise HTTPException(status_code=422, detail=tr("A new server has no server_id."))
    name = _server_name(db, service, body.name, None)
    values = _service_values(db, service, body) | {"name": name, "is_4k": bool(body.is_4k)}
    server = config.save_server(db, service, values)
    eventlog.write(db, "connection.save", by=admin, target=server.name)
    _servers_changed(db, service)
    log.info("%s server %s (%r) added by user %s", service.title(), server.id, server.name, admin.id)
    return _servers(db)


@router.put("/servers/{server_id}")
def save_server(
    server_id: int,
    body: ServerSave,
    admin: User = Depends(require_settings),
    db: Session = Depends(get_session),
) -> dict:
    server = _server_row(db, server_id)
    _no_4k(server.service, body)
    body = body.model_copy(update={"server_id": server.id})
    name = _server_name(db, server.service, body.name, server.id)
    values = _service_values(db, server.service, body) | {"name": name}
    if body.is_4k is not None and bool(body.is_4k) != bool(server.is_4k):
        # It moves to the other group, and isn't that group's default
        # unless it's the only one there.
        server.is_4k = bool(body.is_4k)
        server.is_default = False
    config.save_server(db, server.service, values, server.id)
    eventlog.write(db, "connection.save", by=admin, target=server.name)
    _servers_changed(db, server.service)
    log.info("%s server %s saved by user %s", server.service.title(), server.id, admin.id)
    return _servers(db)


@router.post("/servers/{server_id}/default")
def default_server(
    server_id: int, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """New requests (new 4K ones, for a 4K server) go to this one."""
    server = _server_row(db, server_id)
    config.make_default(db, server)
    eventlog.write(db, "connection.default", by=admin, target=server.name)
    _servers_changed(db, server.service)
    log.info("%s server %s made the default by user %s", server.service.title(), server.id, admin.id)
    return _servers(db)


@router.delete("/servers/{server_id}")
def remove_server(
    server_id: int, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Requests sent to it are followed on the default server from now on.
    Nothing in Radarr, Sonarr or Lidarr changes."""
    server = _server_row(db, server_id)
    service = server.service
    eventlog.record(db, "connection.remove", by=admin, target=server.name)
    db.delete(server)
    db.commit()
    _servers_changed(db, service)
    log.info("%s server %s removed by user %s", service.title(), server_id, admin.id)
    return _servers(db)


# --- links: where books and games open -------------------------------------------------


class Links(BaseModel):
    # The addresses people open in a browser. Blank: Bookend has no link,
    # and Arcadarr uses the address under Services.
    arcadarr: str | None = Field(default=None, max_length=500)
    bookend: str | None = Field(default=None, max_length=500)


def _links(db: Session) -> dict:
    typed = library.typed_links(db)
    return {
        "arcadarr": typed["arcadarr"] or "",
        "bookend": typed["bookend"] or "",
        # What "Open in Arcadarr" uses when nothing is typed.
        "arcadarr_default": config.get_config(db, "arcadarr")["url"],
    }


@router.get("/links")
def read_links(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return _links(db)


@router.put("/links")
def save_links(
    body: Links, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Where "Open in Arcadarr" and "Read in Bookend" go."""
    values = {}
    for app in ("arcadarr", "bookend"):
        raw = (getattr(body, app) or "").strip()
        try:
            values[app] = config.clean_url(raw) if raw else ""
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    library.save_links(db, values)
    eventlog.write(db, "settings.save", by=admin, target="links")
    log.info("App links saved by user %s", admin.id)
    return _links(db)


# --- YouTube channels: asked for here, added by hand -------------------------------


class YouTubeSettings(BaseModel):
    # Off unless turned on. Pinchflat's address is optional: it only gives
    # approved requests an "Open Pinchflat" link. Left out: kept as it is;
    # blank: no link.
    on: bool
    pinchflat: str | None = Field(default=None, max_length=500)


@router.get("/youtube")
def read_youtube(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return youtube.settings(db)


@router.put("/youtube")
def save_youtube(
    body: YouTubeSettings, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Whether YouTube channels can be asked for, and Pinchflat's address.
    Turning it off keeps the requests already made."""
    if body.pinchflat is None:
        raw = youtube.pinchflat(db) or ""
    else:
        raw = body.pinchflat.strip()
    try:
        address = config.clean_url(raw) if raw else ""
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    out = youtube.save_settings(db, body.on, address)
    eventlog.write(db, "settings.save", by=admin, target="youtube")
    log.info("YouTube channel requests turned %s by user %s", "on" if body.on else "off", admin.id)
    return out


# --- tracking: the regular check and the webhooks -------------------------------------


def _tracking(db: Session) -> dict:
    token = tracking.hook_token(db)
    return {
        "minutes": app_settings.check_minutes,
        # The web page puts its own address in front of these.
        "hooks": {s: f"/api/hooks/{s}?token={token}" for s in config.HOOKED},
        # Every app that's checked (Audiobookshelf has no webhook).
        "apps": list(config.CHECKED),
        "last": tracking.last_checks(),
    }


@router.get("/tracking")
def read_tracking(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """How often requests are checked, the last check of each service, and
    the webhook addresses to paste into Radarr, Sonarr, Bindarr and Arcadarr."""
    return _tracking(db)


@router.post("/tracking/new-token")
def new_hook_token(admin: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """New webhook addresses; the old ones stop working."""
    tracking.new_hook_token(db)
    eventlog.write(db, "settings.save", by=admin, target="webhooks")
    log.info("Webhook addresses changed by user %s", admin.id)
    return _tracking(db)


@router.post("/tracking/check")
def check_now(admin: User = Depends(require_settings)) -> dict:
    """Check every approved request now instead of waiting."""
    log.info("Request check started by user %s", admin.id)
    return tracking.check_now()


# --- TMDB key, for Discover's Trending and Popular rows ----------------------------


class TmdbKey(BaseModel):
    key: str = Field(min_length=10, max_length=500)


def _tmdb_out(db: Session) -> dict:
    place = regional.server_place(db)
    return {
        "key_set": tmdb.get_key(db) is not None,
        # Everyone's language and country unless they pick their own.
        "language": place.language,
        "region": place.region,
        **regional.choices(),
    }


@router.get("/tmdb")
def read_tmdb(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return _tmdb_out(db)


class TmdbPlace(BaseModel):
    language: str | None = Field(default=None, max_length=16)
    region: str | None = Field(default=None, max_length=2)


@router.put("/tmdb/place")
def save_tmdb_place(
    body: TmdbPlace, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """The language TMDB's titles come in and the country Discover and
    Where to watch follow, for everyone who hasn't picked their own."""
    try:
        regional.save_server_place(db, body.language, body.region)
    except regional.PlaceProblem as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    eventlog.write(db, "settings.save", by=admin, target="place")
    log.info("Language and country changed by user %s", admin.id)
    return _tmdb_out(db)


@router.put("/tmdb")
def save_tmdb(
    body: TmdbKey, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Check the key with TMDB, then keep it. It's never shown again."""
    key = body.key.strip()
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            tm.check()
    except tmdb.TmdbError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    tmdb.set_key(db, key)
    eventlog.write(db, "connection.save", by=admin, target="TMDB")
    discover.clear_caches(tmdb_rows_only=True)
    titles.clear_caches()
    log.info("TMDB key saved by user %s", admin.id)
    return _tmdb_out(db)


class TmdbTry(BaseModel):
    # Blank: test the saved key.
    key: str | None = Field(default=None, max_length=500)


@router.post("/tmdb/test")
def test_tmdb(body: TmdbTry, _: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    """Check the key typed in the edit window (or the saved one) with TMDB.
    Nothing is kept: Save does that."""
    key = (body.key or "").strip() or tmdb.get_key(db)
    if not key:
        raise HTTPException(status_code=422, detail=tr("Paste the TMDB key first."))
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            tm.check()
    except tmdb.TmdbError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return {"ok": True, "detail": tr("TMDB took the key.")}


@router.delete("/tmdb")
def remove_tmdb(admin: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    tmdb.set_key(db, None)
    eventlog.write(db, "connection.remove", by=admin, target="TMDB")
    discover.clear_caches(tmdb_rows_only=True)
    titles.clear_caches()
    log.info("TMDB key removed by user %s", admin.id)
    return _tmdb_out(db)


# --- cast photos: where each one came from ------------------------------------------


class PhotoSettings(BaseModel):
    badges: bool


@router.get("/photos")
def read_photos(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return {"badges": photos.badges_on(db)}


@router.put("/photos")
def save_photos(
    body: PhotoSettings, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Whether cast photos show a small badge saying where they came from."""
    photos.set_badges(db, body.badges)
    eventlog.write(db, "settings.save", by=admin, target="photos")
    log.info("Photo badges turned %s by user %s", "on" if body.badges else "off", admin.id)
    return {"badges": body.badges}


# --- watch history: what each profile watched on Plex -------------------------------


class WatchSettings(BaseModel):
    on: bool


@router.get("/watching")
def read_watching(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return watching.status(db)


@router.put("/watching")
def save_watching(
    body: WatchSettings, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """Whether Plex's play history is read. Off forgets what was kept; on
    reads it at once."""
    watching.set_on(db, body.on)
    eventlog.write(db, "settings.save", by=admin, target="watching")
    log.info("Watch history turned %s by user %s", "on" if body.on else "off", admin.id)
    if body.on:
        jobs.run_now("watched")
    return watching.status(db)


# --- Watch as you go ------------------------------------------------------------------


class AlongSettings(BaseModel):
    ahead: int = Field(ge=1, le=3)
    pause_weeks: int = Field(ge=1, le=52)
    auto_free: bool = False


@router.get("/along")
def read_along(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return along.settings(db)


@router.put("/along")
def save_along(
    body: AlongSettings, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """How many seasons ahead, when it pauses, and whether finished seasons
    are freed up without asking."""
    out = along.save_settings(db, ahead=body.ahead, pause_weeks=body.pause_weeks, auto_free=body.auto_free)
    eventlog.write(db, "settings.save", by=admin, target="along")
    log.info("Watch as you go settings changed by user %s: %s", admin.id, out)
    return out


# --- sign-in from a reverse proxy's header -----------------------------------------


class ProxySignInSettings(BaseModel):
    on: bool = False
    header: str = Field(default="Remote-User", max_length=64)
    email_header: str | None = Field(default=None, max_length=64)
    new_profiles: bool = False
    sign_out_url: str | None = Field(default=None, max_length=500)


def _proxy_out(db: Session, request: Request) -> dict:
    return proxy_sign_in.get(db) | {
        "trusted_proxies": app_settings.trusted_proxies,
        "seen": proxy_sign_in.seen(db, request),
    }


@router.get("/proxy-sign-in")
def read_proxy_sign_in(
    request: Request, _: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    """The settings, the trusted proxies, and what this very request
    brought: whether it came through a trusted proxy, and the name in the
    header, so an admin can see it works before turning it on."""
    return _proxy_out(db, request)


@router.put("/proxy-sign-in")
def save_proxy_sign_in(
    body: ProxySignInSettings,
    request: Request,
    admin: User = Depends(require_signed_in_admin),
    db: Session = Depends(get_session),
) -> dict:
    try:
        proxy_sign_in.save(db, body.model_dump())
    except proxy_sign_in.ProxySignInError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    eventlog.write(db, "settings.save", by=admin, target="proxy")
    log.info("Sign-in from a proxy header turned %s by user %s", "on" if body.on else "off", admin.id)
    return _proxy_out(db, request)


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
def read_email_settings(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return alerts.public_settings(db)


def _email_values(body: EmailSettings, saved: dict) -> dict:
    """The settings to keep from what was typed, or a 422 saying what's
    missing. ``saved`` is what's kept now (its password stays unless typed)."""
    provider = mail_providers.get(body.smtp_provider)
    if provider is None:
        raise HTTPException(status_code=422, detail=tr("Pick a mail provider from the list."))
    if not mail_providers.works(provider):
        raise HTTPException(status_code=422, detail=tr(provider["help"]))
    sender = _clean(body.smtp_from)
    if not sender:
        raise HTTPException(status_code=422, detail=tr("Add the address emails are sent from."))
    if not alerts.email_ok(sender):
        raise HTTPException(
            status_code=422, detail=tr("The sending address doesn't look like an email address.")
        )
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
            raise HTTPException(
                status_code=422, detail=tr("Add the mail server's name, like smtp.example.com.")
            )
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
            raise HTTPException(
                status_code=422, detail=tr("Add the SMTP login {name} shows you.", name=provider["name"])
            )
        values |= {
            "smtp_host": provider["host"],
            "smtp_port": provider["port"],
            "smtp_security": provider["security"],
            "smtp_username": username,
        }
    keeps_password = body.smtp_password is None and bool(saved.get("smtp_password"))
    if keeps_password and any(
        values[k] != saved.get(k) for k in ("smtp_host", "smtp_port", "smtp_security", "smtp_username")
    ):
        raise HTTPException(
            status_code=422,
            detail=tr(
                "Type the password again: the mail server or login changed, and the saved password only goes to the server it was typed for."
            ),
        )
    if values["smtp_security"] == "none" and (keeps_password or body.smtp_password):
        raise HTTPException(
            status_code=422,
            detail=tr("Pick STARTTLS or SSL when there's a password, so it isn't sent in the clear."),
        )
    return values


@router.put("/alerts")
def save_email_settings(
    body: EmailSettings, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    values = _email_values(body, alerts.get_settings(db))
    provider = mail_providers.get(body.smtp_provider)
    alerts.save_settings(db, values)
    eventlog.write(db, "connection.save", by=admin, target="email")
    log.info("Email settings changed by user %s (%s)", admin.id, provider["id"])
    return alerts.public_settings(db)


@router.delete("/alerts")
def forget_email_settings(
    admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Stop sending email: forget the mail account (and its password)."""
    alerts.save_settings(db, {name: "" for name in alerts.SETTINGS if name != "public_url"})
    eventlog.write(db, "connection.remove", by=admin, target="email")
    log.info("Email settings removed by user %s", admin.id)
    return alerts.public_settings(db)


class TestEmail(BaseModel):
    # Leave out to send to your own address (My account).
    to: str | None = Field(default=None, max_length=255)
    # What the edit window holds, to test before saving; left out: the saved
    # settings. Nothing is kept either way.
    settings: EmailSettings | None = None


@router.post("/alerts/test")
def send_test_email(
    body: TestEmail, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """Send a test email now. Answers in plain words when it fails."""
    to = _clean(body.to) or admin.email
    if not to:
        raise HTTPException(status_code=422, detail=tr("Type the address to send the test to."))
    if not alerts.email_ok(to):
        raise HTTPException(status_code=422, detail=tr("That doesn't look like an email address."))
    s = alerts.get_settings(db)
    if body.settings is not None:
        typed = _email_values(body.settings, s)
        password = typed["smtp_password"]
        s = {**s, **typed, "smtp_password": s.get("smtp_password") if password is None else password or None}
    note = alerts.Note(
        "test", "Test email", "If you can read this, Requestarr's email alerts work.", "/alerts"
    )
    try:
        alerts.send_email(s, to, "Requestarr: test email", alerts.alert_text(note, None))
    except alerts.AlertError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    log.info("Test email sent by user %s", admin.id)
    return {"sent": True}
