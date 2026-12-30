"""Signing in with Plex, Jellyfin or Emby (services/media.py).

- ``/auth/plex/start`` and ``/auth/plex/check``: the Plex PIN, for signing
  in, linking your own profile, or an admin connecting Plex.
- ``/auth/media/{jellyfin|emby}``: signing in with that server's user name
  and password, which go straight to the server and aren't kept.
- ``/account/media``: your own linked accounts.
- ``/settings/media``: the admin's side: connecting each server, sign-in
  switches, and importing the server's people.
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import sessions
from ..auth import (
    app_token,
    client_ip,
    current_user,
    need_fresh_sign_in,
    require_admin,
    require_profiles,
    require_signed_in_admin,
    set_session_cookie,
    user_from_request,
)
from ..db import get_session
from ..models import MEDIA_NAMES, MEDIA_PLEX, MediaLink, Role, User, utcnow
from ..services import config as service_config
from ..services import eventlog, library, media, people_sync, roles
from ..services.media import MediaError
from ..services.words import tr
from .auth import _everyone, _locked, _throttle
from .common import me_out, user_out

log = logging.getLogger(__name__)
router = APIRouter(tags=["media"])

Kind = Literal["plex", "jellyfin", "emby"]
ServerKind = Literal["jellyfin", "emby"]


def _fail(e: MediaError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=str(e))


def _signed_in(
    user: User,
    want_token: bool,
    request: Request,
    response: Response,
    db: Session,
    device: str | None = None,
) -> dict:
    if user.must_change_password:
        # An admin gave this profile a temporary password, but its owner
        # signed in with their media account instead: the temporary one goes.
        user.password_hash = ""
        user.must_change_password = False
        sessions.end_everywhere(db, user)
    user.last_login_at = utcnow()
    db.commit()
    if want_token:
        return {
            "user": me_out(db, user),
            "token": app_token(db, user, request, device),
            "kinds": roles.kinds_for(db, user),
            "kinds_4k": roles.kinds_4k_for(db, user),
        }
    set_session_cookie(response, request, db, user)
    return {"user": me_out(db, user)}


# --- Plex PINs ---------------------------------------------------------------------


class PlexStart(BaseModel):
    purpose: Literal["signin", "link", "connect"] = "signin"
    # TVs: a 4-letter code to type at plex.tv/link instead of plex.tv's page.
    short: bool = False


class PlexCheck(BaseModel):
    handle: str = Field(min_length=1, max_length=64)
    want_token: bool = False
    # The app's name for the phone or TV it's on, shown where you're signed in.
    device: str | None = Field(default=None, max_length=64)


@router.post("/auth/plex/start")
def plex_start(body: PlexStart, request: Request, db: Session = Depends(get_session)) -> dict:
    """Start a Plex sign-in: open ``url`` (or show ``code`` with plex.tv/link
    on a TV), then call /auth/plex/check with ``handle`` every 2 seconds."""
    user = user_from_request(request, db)
    cfg = media.get(db, MEDIA_PLEX)
    if body.purpose == "signin":
        if not (cfg["signin"] and media.ready(MEDIA_PLEX, cfg)):
            raise HTTPException(status_code=404, detail=tr("Signing in with Plex isn't turned on here."))
    elif body.purpose == "link":
        if user is None:
            raise HTTPException(status_code=401, detail=tr("Please sign in."))
        need_fresh_sign_in(request, db)
        if not media.ready(MEDIA_PLEX, cfg):
            raise HTTPException(status_code=404, detail=tr("Plex isn't set up on this Requestarr."))
    elif user is None or not user.is_admin or getattr(request.state, "by_key", False):
        raise HTTPException(status_code=403, detail=tr("Only admins can connect Plex."))
    book: media.PinBook = request.app.state.plex_pins
    address = client_ip(request)
    try:
        book.check_room(address)
        pin = media.plex_new_pin(db, short=body.short)
    except MediaError as e:
        raise _fail(e) from e
    owner = user.id if user is not None and body.purpose != "signin" else None
    handle = book.add(media.Pin(pin["id"], pin["code"], body.purpose, owner, address))
    out = {"handle": handle, "code": pin["code"], "url": media.plex_auth_url(db, pin["code"])}
    if body.short:
        out["link_url"] = media.PLEX_LINK
    return out


@router.post("/auth/plex/check")
def plex_check(
    body: PlexCheck, request: Request, response: Response, db: Session = Depends(get_session)
) -> dict:
    """``{"waiting": true}`` until the PIN is approved on plex.tv; then the
    sign-in (``user``, and ``token`` for the phone app), the link
    (``linked``) or the connection (``connected``)."""
    book: media.PinBook = request.app.state.plex_pins
    pin = book.get(body.handle)
    if pin is None:
        raise HTTPException(status_code=410, detail=tr("That Plex sign-in ran out of time. Start again."))
    user = user_from_request(request, db)
    if pin.user_id is not None and (user is None or user.id != pin.user_id):
        raise HTTPException(status_code=403, detail=tr("Someone else started that Plex sign-in."))
    try:
        token = media.plex_pin_token(db, pin.pin_id, pin.code)
    except MediaError as e:
        if e.status == 410:
            book.drop(body.handle)
        raise _fail(e) from e
    if token is None:
        return {"waiting": True}
    book.drop(body.handle)
    try:
        if pin.purpose == "connect":
            if user is None or not user.is_admin:
                raise HTTPException(status_code=403, detail=tr("Only admins can connect Plex."))
            return {"connected": media.connect_plex(db, user, token)}
        account = media.plex_account(db, token)
        if pin.purpose == "link":
            media.link(db, user, MEDIA_PLEX, account)
            db.commit()
            log.info("User %s linked their Plex account", user.id)
            return {"linked": media.links_out(db, user.id)}
        cfg = media.get(db, MEDIA_PLEX)
        if not (cfg["signin"] and media.ready(MEDIA_PLEX, cfg)):
            raise HTTPException(status_code=404, detail=tr("Signing in with Plex isn't turned on here."))
        if not media.plex_can_use(db, token, cfg["machine_id"]):
            raise HTTPException(
                status_code=403,
                detail=tr(
                    "Your Plex account can't use this Plex server. Ask its owner to share it with you."
                ),
            )
        found = media.profile_for(db, MEDIA_PLEX, account)
    except MediaError as e:
        raise _fail(e) from e
    log.info("User %s signed in with Plex from %s", found.id, client_ip(request))
    return _signed_in(found, body.want_token, request, response, db, body.device)


# --- Jellyfin and Emby sign-in -------------------------------------------------------


class ServerCredentials(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    # Jellyfin and Emby allow accounts without a password.
    password: str = Field(default="", max_length=256)


class ServerSignIn(ServerCredentials):
    want_token: bool = False
    # The app's name for the phone or TV it's on, shown where you're signed in.
    device: str | None = Field(default=None, max_length=64)


@router.post("/auth/media/{kind}")
def server_sign_in(
    kind: ServerKind,
    body: ServerSignIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
) -> dict:
    service = MEDIA_NAMES[kind]
    cfg = media.get(db, kind)
    if not (cfg["signin"] and media.ready(kind, cfg)):
        raise HTTPException(
            status_code=404, detail=tr("Signing in with {service} isn't turned on here.", service=service)
        )
    _locked(request)
    ip = client_ip(request)
    try:
        with media.MediaServer(kind, cfg["url"]) as server:
            account = server.sign_in(body.username, body.password)
        if account is None:
            _throttle(request).failed(ip, everyone=_everyone(request))
            # Reviewed: logs the service and the address only, never the name or password typed.
            # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
            log.warning("Wrong %s user name or password from %s", service, ip)
            raise HTTPException(
                status_code=401, detail=tr("Wrong {service} user name or password.", service=service)
            )
        _throttle(request).succeeded(ip)
        found = media.profile_for(db, kind, account)
    except MediaError as e:
        raise _fail(e) from e
    log.info("User %s signed in with %s from %s", found.id, service, ip)
    return _signed_in(found, body.want_token, request, response, db, body.device)


# --- your own links ------------------------------------------------------------------


def _mine(db: Session, user: User) -> dict:
    return {"links": media.links_out(db, user.id), "available": media.sign_in_kinds(db)}


@router.get("/account/media")
def my_links(user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    """Your linked accounts, and the media servers you can link one from."""
    return _mine(db, user)


@router.post("/account/media/{kind}")
def link_mine(
    kind: ServerKind,
    body: ServerCredentials,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> dict:
    """Link your Jellyfin or Emby account by signing in to it once. (Plex
    links through /auth/plex/start with purpose "link".)"""
    service = MEDIA_NAMES[kind]
    _locked(request, everyone=False)
    need_fresh_sign_in(request, db)
    ip = client_ip(request)
    try:
        with media.server_for(db, kind) as server:
            account = server.sign_in(body.username, body.password)
        if account is None:
            _throttle(request).failed(ip, everyone=False)
            raise HTTPException(
                status_code=400, detail=tr("Wrong {service} user name or password.", service=service)
            )
        media.link(db, user, kind, account)
        db.commit()
    except MediaError as e:
        raise _fail(e) from e
    log.info("User %s linked their %s account", user.id, service)
    return _mine(db, user)


def _unlink(db: Session, user: User, kind: str, *, own: bool) -> None:
    row = db.query(MediaLink).filter(MediaLink.user_id == user.id, MediaLink.kind == kind).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=404, detail=tr("No {service} account is linked.", service=MEDIA_NAMES[kind])
        )
    others = db.query(MediaLink).filter(MediaLink.user_id == user.id, MediaLink.kind != kind).count()
    if own and not user.password_hash and not others:
        raise HTTPException(
            status_code=409,
            detail=tr("Choose a Requestarr password first, or you won't have a way to sign in."),
        )
    db.delete(row)
    db.commit()


@router.delete("/account/media/{kind}")
def unlink_mine(kind: Kind, user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    _unlink(db, user, kind, own=True)
    log.info("User %s unlinked their %s account", user.id, MEDIA_NAMES[kind])
    return _mine(db, user)


@router.delete("/users/{user_id}/media/{kind}")
def unlink_profile(
    user_id: int, kind: Kind, admin: User = Depends(require_profiles), db: Session = Depends(get_session)
) -> dict:
    """An admin (or a role that manages profiles, for profiles that aren't
    admins) unlinks a profile's account. A profile left without a password
    or account can't sign in until its password is reset."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail=tr("No such user."))
    if not admin.is_admin and (user.is_admin or user.id == admin.id):
        raise HTTPException(status_code=403, detail=tr("Only admins can change an admin."))
    _unlink(db, user, kind, own=False)
    eventlog.write(db, "user.unlink", by=admin, target_user=user)
    log.info("User %s's %s account unlinked by user %s", user.id, MEDIA_NAMES[kind], admin.id)
    return user_out(user) | {"media": media.links_out(db, user.id)}


# --- the admin's side ----------------------------------------------------------------


class PlexSave(BaseModel):
    machine_id: str = Field(min_length=1, max_length=100)
    signin: bool = True
    new_profiles: bool = True
    # The server's address, for reading its library. Blank: found through
    # plex.tv. Left out: unchanged.
    url: str | None = Field(default=None, max_length=500)


class ServerTest(BaseModel):
    url: str = Field(max_length=500)
    # Blank uses the saved key, but only with the saved address.
    api_key: str | None = Field(default=None, max_length=200)


class ServerSave(ServerTest):
    signin: bool = True
    new_profiles: bool = True
    # The address people open in a browser, for "Play on Jellyfin" links,
    # when it isn't the one Requestarr uses. Blank: the same one.
    play_url: str | None = Field(default=None, max_length=500)


class ImportPick(BaseModel):
    ref: str = Field(min_length=1, max_length=64)
    # Link to this profile; left out makes a new profile.
    profile_id: int | None = Field(default=None, gt=0)


class ImportBody(BaseModel):
    accounts: list[ImportPick] = Field(max_length=2000)


class LeaveOut(BaseModel):
    ref: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=128)


class SyncSave(BaseModel):
    """Keeping people in step (services/people_sync.py)."""

    # Every day, make profiles for people new on the server.
    new: bool = False
    # The role new profiles get (also at a first sign-in); null: User.
    role_id: int | None = Field(default=None, gt=0)
    # Turn off profiles whose account lost access (back on when it returns).
    off: bool = False
    # Plex: copy emails from plex.tv.
    emails: bool = False
    skip: list[LeaveOut] = Field(default=[], max_length=2000)


def _all(db: Session) -> dict:
    """Each media server's settings, with its library's last read."""
    read = library.status()
    return {kind: media.public(db, kind) | {"library": read[kind]} for kind in media.MEDIA_KINDS}


def _optional_url(raw: str | None) -> str:
    """A typed address, cleaned, or "" for none."""
    if not (raw or "").strip():
        return ""
    try:
        return service_config.clean_url(raw)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.get("/settings/media")
def read_media(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    return _all(db)


@router.get("/settings/media/plex/servers")
def plex_servers(_: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """The Plex servers the connected account owns, to pick from."""
    token = media.get(db, MEDIA_PLEX)["token"]
    if not token:
        raise HTTPException(status_code=409, detail=tr("Connect Plex first."))
    try:
        return {"servers": [s for s in media.plex_servers(db, token) if s["owned"]]}
    except MediaError as e:
        raise _fail(e) from e


def _own_plex(db: Session, machine_id: str) -> tuple[str, dict]:
    """The connected account's token and the server it owns with this id."""
    token = media.get(db, MEDIA_PLEX)["token"]
    if not token:
        raise HTTPException(status_code=409, detail=tr("Connect Plex first."))
    try:
        owned = [s for s in media.plex_servers(db, token) if s["owned"]]
    except MediaError as e:
        raise _fail(e) from e
    server = next((s for s in owned if s["id"] == machine_id), None)
    if server is None:
        raise HTTPException(status_code=422, detail=tr("Pick one of your own Plex servers."))
    return token, server


def _plex_url(raw: str | None, server: dict) -> str:
    """A typed address, checked: Plex must answer there."""
    url = _optional_url(raw)
    # Asked without the token: it goes there only once it's the picked server.
    if url and not library.plex_answers(url, server["id"]):
        raise HTTPException(
            status_code=422,
            detail=tr("{name} didn't answer at {url}. Check the address.", name=server["name"], url=url),
        )
    return url


class PlexTry(BaseModel):
    machine_id: str = Field(min_length=1, max_length=100)
    url: str | None = Field(default=None, max_length=500)


@router.post("/settings/media/plex/test")
def test_plex(body: PlexTry, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """Check the server and address in the edit window before Save: the
    account owns the server, and Plex answers at the address. Nothing is kept."""
    _token, server = _own_plex(db, body.machine_id)
    url = _plex_url(body.url, server)
    return {"server_name": server["name"], "url": url or None}


@router.put("/settings/media/plex")
def save_plex(
    body: PlexSave, request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    _token, server = _own_plex(db, body.machine_id)
    url = _optional_url(body.url) if body.url is not None else None
    if url and url != media.get(db, MEDIA_PLEX)["url"] and getattr(request.state, "by_key", False):
        # The Plex sign-in goes to that address from now on, and anyone
        # can run a server that claims to be yours (its id isn't secret):
        # only an admin signed in to Requestarr picks a new one.
        raise HTTPException(
            status_code=403, detail=tr("An admin key can't do that. Sign in to Requestarr instead.")
        )
    values = {
        "machine_id": server["id"],
        "server_name": server["name"],
        "signin": body.signin,
        "new_profiles": body.new_profiles,
    }
    if body.url is not None:
        values["url"] = _plex_url(body.url, server)
    if media.get(db, MEDIA_PLEX)["machine_id"] != server["id"]:
        # Another server: its address is found again.
        values["found_url"] = ""
    media.save(db, MEDIA_PLEX, values)
    eventlog.write(db, "connection.save", by=admin, target="Plex")
    log.info("Plex sign-in saved by user %s (sign-in %s)", admin.id, "on" if body.signin else "off")
    return _all(db)


def _url_and_key(db: Session, kind: str, body: ServerTest) -> tuple[str, str]:
    try:
        url = service_config.clean_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    key = (body.api_key or "").strip()
    if not key:
        saved = media.get(db, kind)
        if not saved["api_key"]:
            raise HTTPException(
                status_code=422, detail=tr("Paste an API key from {service}.", service=MEDIA_NAMES[kind])
            )
        if saved["url"] != url:
            # The saved key only ever goes to the address it was saved with.
            raise HTTPException(
                status_code=422, detail=tr("The address changed, so paste the API key again.")
            )
        key = saved["api_key"]
    return url, key


def _check_server(kind: str, url: str, key: str) -> tuple[dict, list[dict]]:
    try:
        with media.MediaServer(kind, url, key) as server:
            return server.info(), server.users()
    except MediaError as e:
        raise _fail(e) from e


@router.post("/settings/media/{kind}/test")
def test_server(
    kind: ServerKind, body: ServerTest, _: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    url, key = _url_and_key(db, kind, body)
    info, users = _check_server(kind, url, key)
    return {"server_name": info["name"], "version": info["version"], "users": len(users)}


@router.put("/settings/media/{kind}")
def save_server(
    kind: ServerKind,
    body: ServerSave,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
) -> dict:
    url, key = _url_and_key(db, kind, body)
    play_url = _optional_url(body.play_url)
    info, _ = _check_server(kind, url, key)
    before = media.get(db, kind)["server_id"]
    removed = 0
    if before and before != info["id"]:
        # A different server: its people have other ids.
        removed = media.drop_links(db, kind)
    media.save(
        db,
        kind,
        {
            "url": url,
            "api_key": key,
            "server_id": info["id"],
            "server_name": info["name"],
            "signin": body.signin,
            "new_profiles": body.new_profiles,
            "play_url": "" if play_url == url else play_url,
        },
    )
    eventlog.write(db, "connection.save", by=admin, target=MEDIA_NAMES[kind])
    log.info("%s connection saved by user %s (%s)", MEDIA_NAMES[kind], admin.id, url)
    return _all(db) | {"links_removed": removed}


@router.delete("/settings/media/{kind}")
def disconnect(
    kind: Kind, admin: User = Depends(require_signed_in_admin), db: Session = Depends(get_session)
) -> dict:
    """Stop using this media server. Linked accounts are kept, so
    connecting the same server again brings them back."""
    media.forget(db, kind)
    library.forget(db, kind)
    eventlog.write(db, "connection.remove", by=admin, target=MEDIA_NAMES[kind])
    log.info("%s disconnected by user %s", MEDIA_NAMES[kind], admin.id)
    return _all(db)


@router.put("/settings/media/{kind}/sync")
def save_sync(
    kind: Kind, body: SyncSave, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    if body.role_id is not None and db.get(Role, body.role_id) is None:
        raise HTTPException(status_code=422, detail=tr("That role is gone. Reload the page."))
    values = body.model_dump()
    values["emails"] = body.emails and kind == MEDIA_PLEX
    # One entry per account.
    values["skip"] = list({s["ref"]: s for s in values["skip"]}.values())
    media.save_sync_settings(db, kind, values)
    eventlog.write(db, "settings.save", by=admin, target="people_sync")
    log.info("Keeping %s people in step saved by user %s", MEDIA_NAMES[kind], admin.id)
    return _all(db)


@router.post("/settings/media/{kind}/sync/run")
def run_sync(kind: Kind, admin: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """Keep this server's people in step now, as its settings say."""
    if not media.ready(kind, media.get(db, kind)):
        raise HTTPException(status_code=409, detail=tr("Connect {service} first.", service=MEDIA_NAMES[kind]))
    # Saved with what the run does, before the profiles it turns off or adds.
    eventlog.record(db, "user.sync", by=admin, target=MEDIA_NAMES[kind])
    try:
        result = people_sync.sync(db, kind)
    except MediaError as e:
        raise _fail(e) from e
    log.info("%s people kept in step by user %s: %s", MEDIA_NAMES[kind], admin.id, result)
    return _all(db) | {"result": result}


@router.get("/settings/media/{kind}/accounts")
def import_list(kind: Kind, _: User = Depends(require_admin), db: Session = Depends(get_session)) -> dict:
    """The media server's people, to import."""
    try:
        return {"accounts": media.import_list(db, kind)}
    except MediaError as e:
        raise _fail(e) from e


@router.post("/settings/media/{kind}/import")
def import_accounts(
    kind: Kind, body: ImportBody, admin: User = Depends(require_admin), db: Session = Depends(get_session)
) -> dict:
    try:
        result = media.import_accounts(db, kind, [p.model_dump() for p in body.accounts])
    except MediaError as e:
        raise _fail(e) from e
    eventlog.write(db, "import.media", by=admin, target=MEDIA_NAMES[kind])
    log.info("%s import by user %s: %s", MEDIA_NAMES[kind], admin.id, result)
    return result
