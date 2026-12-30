"""Signing in with a media server's account: Plex, Jellyfin or Emby.

- Plex: the person signs in on plex.tv's own page. Requestarr asks plex.tv
  for a PIN and opens plex.tv's sign-in page with it (a TV shows a short
  code to type at plex.tv/link instead), then asks plex.tv every couple of
  seconds whether the PIN was approved. Once it is, Requestarr gets that
  person's Plex token, reads who they are and whether they can use the
  admin's Plex server, and forgets the token. Requestarr never sees a Plex
  password.
- Jellyfin and Emby: the person types their user name and password for the
  media server on Requestarr's sign-in page. Requestarr hands them to that
  server's own sign-in, signs that session straight out again, and keeps
  neither. Jellyfin started as a copy of Emby and their sign-in still works
  the same way apart from header names and paths, so one class talks to
  both.

What's kept, in the settings table like the other connections:

- Plex: the admin's Plex token (to list the server's users for importing;
  never sent back to a page), the account it belongs to, and the server
  picked.
- Jellyfin and Emby: the address and an API key made on the server (to list
  its users; never sent back), and the server's id and name.
- For each: whether sign-in is on, and whether someone signing in who isn't
  linked yet gets a new profile.

Who is linked to whom: the media_links table (models.MediaLink).
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import __version__
from ..models import (
    MEDIA_EMBY,
    MEDIA_JELLYFIN,
    MEDIA_KINDS,
    MEDIA_NAMES,
    MEDIA_PLEX,
    ROLE_USER,
    MediaLink,
    Role,
    Setting,
    User,
)
from . import eventlog
from .ombi import _clean_name, _free_name, _key
from .words import Words, now, say

log = logging.getLogger(__name__)

TIMEOUT = 15.0
PRODUCT = "Requestarr"
PLEX_TV = "https://plex.tv"
PLEX_AUTH_PAGE = "https://app.plex.tv/auth#?"
# Where a TV's short code is typed.
PLEX_LINK = "https://plex.tv/link"
SERVER_KINDS = (MEDIA_JELLYFIN, MEDIA_EMBY)

# Tests swap in a fake plex.tv, Jellyfin and Emby here.
TRANSPORT: httpx.BaseTransport | None = None

# Plex's ``url`` is the server's address when the admin typed one, and
# ``found_url`` the one found through plex.tv (services/library.py).
# Jellyfin's and Emby's ``play_url`` is the address people open, when it
# isn't the one Requestarr uses.
FIELDS = {
    MEDIA_PLEX: (
        "token",
        "account",
        "account_ref",
        "machine_id",
        "server_name",
        "signin",
        "new_profiles",
        "url",
        "found_url",
    ),
    MEDIA_JELLYFIN: ("url", "api_key", "server_id", "server_name", "signin", "new_profiles", "play_url"),
    MEDIA_EMBY: ("url", "api_key", "server_id", "server_name", "signin", "new_profiles", "play_url"),
}
SECRET = {MEDIA_PLEX: "token", MEDIA_JELLYFIN: "api_key", MEDIA_EMBY: "api_key"}
CLIENT_ID_KEY = "media_plex_client_id"


class MediaError(Exception):
    """Something went wrong talking to plex.tv or a media server, or the
    sign-in can't go ahead. The message is safe to show: never a token, key
    or password. ``status`` is what Requestarr's API answers with."""

    def __init__(self, message: Words | str, status: int = 502):
        super().__init__(now(message))
        self.words = message  # kept for whoever reads it later (System > Tasks)
        self.status = status

    def __str__(self) -> str:
        return now(self.words)


# --- settings ----------------------------------------------------------------------


def _setting_key(kind: str, name: str) -> str:
    return f"media_{kind}_{name}"


def get(db: Session, kind: str) -> dict:
    out: dict = {}
    for name in FIELDS[kind]:
        row = db.get(Setting, _setting_key(kind, name))
        out[name] = row.value if row and row.value != "" else None
    out["signin"] = out["signin"] == "1"
    # On unless an admin turned it off.
    out["new_profiles"] = out["new_profiles"] != "0"
    return out


def save(db: Session, kind: str, values: dict) -> None:
    for name, value in values.items():
        if name not in FIELDS[kind]:
            raise KeyError(name)
        if isinstance(value, bool):
            text = "1" if value else "0"
        else:
            text = "" if value is None else str(value)
        row = db.get(Setting, _setting_key(kind, name))
        if row is None:
            db.add(Setting(key=_setting_key(kind, name), value=text))
        else:
            row.value = text
    db.commit()


def forget(db: Session, kind: str) -> None:
    """Disconnect: the token or key and the server go. Links stay, so
    connecting the same server again brings them back."""
    db.execute(delete(Setting).where(Setting.key.in_([_setting_key(kind, n) for n in FIELDS[kind]])))
    db.commit()


# Keeping people in step (services/people_sync.py), one JSON setting per
# server, kept when the server is disconnected: make profiles for new
# people, the role they get (also at a first sign-in), turn off profiles of
# people who lost access, copy Plex emails, the accounts to leave out
# ({ref, name}), and how the last run went.
SYNC_DEFAULTS = {"new": False, "role_id": None, "off": False, "emails": False, "skip": [], "last": None}


def sync_settings(db: Session, kind: str) -> dict:
    row = db.get(Setting, _setting_key(kind, "sync"))
    try:
        saved = json.loads(row.value) if row and row.value else {}
    except ValueError:
        saved = {}
    out = dict(SYNC_DEFAULTS)
    out.update({k: v for k, v in saved.items() if k in SYNC_DEFAULTS} if isinstance(saved, dict) else {})
    if kind != MEDIA_PLEX:
        out["emails"] = False
    return out


def save_sync_settings(db: Session, kind: str, values: dict) -> dict:
    out = sync_settings(db, kind) | {k: v for k, v in values.items() if k in SYNC_DEFAULTS}
    text = json.dumps(out)
    row = db.get(Setting, _setting_key(kind, "sync"))
    if row is None:
        db.add(Setting(key=_setting_key(kind, "sync"), value=text))
    else:
        row.value = text
    db.commit()
    return out


def new_profile_role(db: Session, kind: str) -> int | None:
    """The role new profiles from this server get (None: the starting User
    role, also when the picked one was removed)."""
    role_id = sync_settings(db, kind)["role_id"]
    return role_id if role_id and db.get(Role, role_id) is not None else None


def ready(kind: str, cfg: dict) -> bool:
    if kind == MEDIA_PLEX:
        return bool(cfg.get("token") and cfg.get("machine_id"))
    return bool(cfg.get("url") and cfg.get("api_key") and cfg.get("server_id"))


def public(db: Session, kind: str) -> dict:
    cfg = get(db, kind)
    secret = cfg.pop(SECRET[kind])
    cfg["ready"] = ready(kind, cfg | {SECRET[kind]: secret})
    cfg["connected" if kind == MEDIA_PLEX else "api_key_set"] = bool(secret)
    cfg["linked"] = len(db.scalars(select(MediaLink.id).where(MediaLink.kind == kind)).all())
    cfg.pop("account_ref", None)
    cfg["sync"] = sync_settings(db, kind)
    return cfg


def sign_in_kinds(db: Session) -> list[dict]:
    """The media servers people can sign in with, for the sign-in page."""
    out = []
    for kind in MEDIA_KINDS:
        cfg = get(db, kind)
        if cfg["signin"] and ready(kind, cfg):
            out.append({"kind": kind, "name": MEDIA_NAMES[kind]})
    return out


def _http(base_url: str = "", headers: dict | None = None) -> httpx.Client:
    return httpx.Client(
        base_url=base_url, headers=headers or {}, timeout=TIMEOUT, transport=TRANSPORT, follow_redirects=False
    )


# --- Plex ----------------------------------------------------------------------------


def plex_client_id(db: Session) -> str:
    """This Requestarr's own name at plex.tv: made once, kept for good (it
    stays when Plex is disconnected)."""
    row = db.get(Setting, CLIENT_ID_KEY)
    if row is None or not row.value:
        value = secrets.token_hex(16)
        if row is None:
            db.add(Setting(key=CLIENT_ID_KEY, value=value))
        else:
            row.value = value
        db.commit()
        return value
    return row.value


def _plex(db: Session, method: str, path: str, *, token: str | None = None, params=None, xml: bool = False):
    headers = {
        "Accept": "application/xml" if xml else "application/json",
        "X-Plex-Product": PRODUCT,
        "X-Plex-Version": __version__,
        "X-Plex-Client-Identifier": plex_client_id(db),
        "X-Plex-Device-Name": PRODUCT,
    }
    if token:
        headers["X-Plex-Token"] = token
    try:
        with _http(PLEX_TV, headers) as http:
            r = http.request(method, path, params=params)
    except httpx.HTTPError as e:
        raise MediaError(say("Couldn't reach plex.tv. Try again in a minute.")) from e
    if r.status_code == 429:
        raise MediaError(say("plex.tv is busy. Try again in a minute."), 503)
    return r


def _json(r: httpx.Response, where: str):
    try:
        return r.json()
    except ValueError as e:
        raise MediaError(say("{name} sent back something unexpected.", name=where)) from e


def plex_new_pin(db: Session, *, short: bool = False) -> dict:
    """A PIN to approve on plex.tv. ``short``: a 4-letter code to type at
    plex.tv/link (TVs); otherwise a long one for plex.tv's sign-in page."""
    r = _plex(db, "POST", "/api/v2/pins", params=None if short else {"strong": "true"})
    if r.status_code not in (200, 201):
        raise MediaError(say("plex.tv said no ({status}). Try again in a minute.", status=r.status_code))
    data = _json(r, "plex.tv")
    if not isinstance(data, dict) or not data.get("id") or not data.get("code"):
        raise MediaError(say("plex.tv sent back something unexpected."))
    return {"id": int(data["id"]), "code": str(data["code"])}


def plex_auth_url(db: Session, code: str) -> str:
    return PLEX_AUTH_PAGE + urlencode(
        {"clientID": plex_client_id(db), "code": code, "context[device][product]": PRODUCT}
    )


def plex_pin_token(db: Session, pin_id: int, code: str) -> str | None:
    """The Plex token once the PIN is approved; None while it's waiting."""
    r = _plex(db, "GET", f"/api/v2/pins/{int(pin_id)}")
    if r.status_code == 404:
        raise MediaError(say("That Plex sign-in ran out of time. Start again."), 410)
    if r.status_code != 200:
        raise MediaError(say("plex.tv said no ({status}). Try again in a minute.", status=r.status_code))
    data = _json(r, "plex.tv")
    if not isinstance(data, dict) or str(data.get("code")) != code:
        raise MediaError(say("That Plex sign-in doesn't match. Start again."), 410)
    return data.get("authToken") or None


def plex_account(db: Session, token: str) -> dict:
    r = _plex(db, "GET", "/api/v2/user", token=token)
    if r.status_code == 401:
        raise MediaError(say("Plex didn't accept that sign-in. Try again."), 401)
    if r.status_code != 200:
        raise MediaError(say("plex.tv said no ({status}). Try again in a minute.", status=r.status_code))
    data = _json(r, "plex.tv")
    if not isinstance(data, dict) or data.get("id") is None:
        raise MediaError(say("plex.tv sent back something unexpected."))
    ref = str(data["id"])
    name = str(data.get("username") or data.get("title") or f"Plex user {ref}")[:128]
    return {"ref": ref, "name": name, "email": _email(data.get("email"))}


def _email(raw) -> str | None:
    text = str(raw or "").strip()
    return text[:255] if "@" in text else None


def plex_servers(db: Session, token: str) -> list[dict]:
    """The Plex servers this account can use."""
    r = _plex(db, "GET", "/api/v2/resources", token=token, params={"includeHttps": 1})
    if r.status_code == 401:
        raise MediaError(say("Plex didn't accept that sign-in. Try again."), 401)
    if r.status_code != 200:
        raise MediaError(say("plex.tv said no ({status}). Try again in a minute.", status=r.status_code))
    data = _json(r, "plex.tv")
    out = []
    for d in data if isinstance(data, list) else []:
        if not isinstance(d, dict) or "server" not in str(d.get("provides") or "").split(","):
            continue
        if not d.get("clientIdentifier"):
            continue
        out.append(
            {
                "id": str(d["clientIdentifier"]),
                "name": str(d.get("name") or "Plex server")[:128],
                "owned": bool(d.get("owned")),
            }
        )
    return out


def plex_can_use(db: Session, token: str, machine_id: str | None) -> bool:
    return bool(machine_id) and any(s["id"] == machine_id for s in plex_servers(db, token))


def _plex_saved(db: Session) -> tuple[str, str]:
    cfg = get(db, MEDIA_PLEX)
    if not cfg["token"] or not cfg["machine_id"]:
        raise MediaError(say("Connect Plex and pick its server first."), 409)
    return cfg["token"], cfg["machine_id"]


def plex_users(db: Session) -> list[dict]:
    """Everyone who can use the saved Plex server: its owner (the account
    Plex was connected with) and the people it's shared with."""
    token, machine = _plex_saved(db)
    try:
        owner = plex_account(db, token)
    except MediaError as e:
        if e.status == 401:
            raise MediaError(say("Plex no longer accepts the saved sign-in. Connect Plex again."), 409) from e
        raise
    out = [{"ref": owner["ref"], "name": owner["name"], "owner": True, "email": owner.get("email")}]
    r = _plex(db, "GET", "/api/users", token=token, xml=True)
    if r.status_code == 401:
        raise MediaError(say("Plex no longer accepts the saved sign-in. Connect Plex again."), 409)
    if r.status_code != 200:
        raise MediaError(say("plex.tv said no ({status}). Try again in a minute.", status=r.status_code))
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError as e:
        raise MediaError(say("plex.tv sent back something unexpected.")) from e
    for user in root.iter("User"):
        if not any(s.get("machineIdentifier") == machine for s in user.iter("Server")):
            continue
        ref = user.get("id")
        if not ref or ref == owner["ref"]:
            continue
        name = str(user.get("username") or user.get("title") or f"Plex user {ref}")[:128]
        out.append({"ref": ref, "name": name, "owner": False, "email": _email(user.get("email"))})
    return out


def connect_plex(db: Session, admin: User, token: str) -> dict:
    """Save the admin's Plex sign-in and link their own profile to it (when
    neither is linked yet). A saved server this account doesn't own is
    forgotten, so sign-in waits until one is picked."""
    account = plex_account(db, token)
    owned = [s for s in plex_servers(db, token) if s["owned"]]
    values: dict = {"token": token, "account": account["name"], "account_ref": account["ref"]}
    cfg = get(db, MEDIA_PLEX)
    if cfg["machine_id"] and cfg["machine_id"] not in {s["id"] for s in owned}:
        values |= {"machine_id": None, "server_name": None}
    save(db, MEDIA_PLEX, values)
    linked = False
    if link_for(db, MEDIA_PLEX, account["ref"]) is None and _profile_link(db, admin.id, MEDIA_PLEX) is None:
        db.add(MediaLink(user_id=admin.id, kind=MEDIA_PLEX, ref=account["ref"], name=account["name"]))
        db.commit()
        linked = True
    log.info("Plex connected by user %s", admin.id)
    return {"account": account["name"], "servers": owned, "linked": linked}


# --- PINs waiting to be approved -----------------------------------------------------

PIN_SECONDS = 15 * 60
MAX_PINS = 200
MAX_PINS_PER_ADDRESS = 10


@dataclass
class Pin:
    pin_id: int
    code: str
    # "signin", "link" (a signed-in profile linking its Plex account) or
    # "connect" (an admin connecting Plex).
    purpose: str
    # Who started a link or connect: only they can finish it.
    user_id: int | None
    address: str
    made: float = field(default_factory=time.monotonic)


class PinBook:
    """Plex PINs started here and not yet finished, by a random handle the
    page holds on to. Kept in memory for 15 minutes; at most 10 waiting per
    address, so nobody can make plex.tv tired of this Requestarr."""

    def __init__(self):
        self._pins: dict[str, Pin] = {}
        self._lock = threading.Lock()

    def _sweep(self) -> None:
        now = time.monotonic()
        for handle, pin in list(self._pins.items()):
            if now - pin.made > PIN_SECONDS:
                del self._pins[handle]

    def check_room(self, address: str) -> None:
        with self._lock:
            self._sweep()
            if sum(1 for p in self._pins.values() if p.address == address) >= MAX_PINS_PER_ADDRESS:
                raise MediaError(
                    say("Too many Plex sign-ins were started from here. Wait a few minutes."), 429
                )

    def add(self, pin: Pin) -> str:
        with self._lock:
            self._sweep()
            while len(self._pins) >= MAX_PINS:
                self._pins.pop(next(iter(self._pins)))
            handle = secrets.token_urlsafe(24)
            self._pins[handle] = pin
            return handle

    def get(self, handle: str) -> Pin | None:
        with self._lock:
            self._sweep()
            return self._pins.get(handle)

    def drop(self, handle: str) -> None:
        with self._lock:
            self._pins.pop(handle, None)


# --- Jellyfin and Emby ---------------------------------------------------------------


class MediaServer:
    """A Jellyfin or Emby server. They differ only in how a call says who
    it's from: Jellyfin reads "Authorization: MediaBrowser ..." (its older
    X-Emby headers can be turned off), Emby reads "Emby ..." in either
    Authorization or X-Emby-Authorization and the token in X-Emby-Token,
    and Emby's API lives under /emby."""

    def __init__(self, kind: str, url: str, api_key: str | None = None):
        if kind not in SERVER_KINDS:
            raise ValueError(kind)
        self.kind = kind
        self.name = MEDIA_NAMES[kind]
        self.url = url.rstrip("/")
        base = self.url
        if kind == MEDIA_EMBY and not base.lower().endswith("/emby"):
            base += "/emby"
        self.api_key = api_key
        # A new device each time: the session is signed out straight away,
        # and nobody's other sign-ins on the server are touched.
        self.device_id = f"requestarr-{secrets.token_hex(8)}"
        self._http = _http(base, {"Accept": "application/json"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _who(self, token: str | None) -> dict:
        about = (
            f'Client="{PRODUCT}", Device="{PRODUCT}", DeviceId="{self.device_id}", Version="{__version__}"'
        )
        if self.kind == MEDIA_JELLYFIN:
            return {"Authorization": f"MediaBrowser {about}" + (f', Token="{token}"' if token else "")}
        value = f"Emby {about}"
        headers = {"Authorization": value, "X-Emby-Authorization": value}
        if token:
            headers["X-Emby-Token"] = token
        return headers

    def _call(self, method: str, path: str, *, token: str | None = None, json=None) -> httpx.Response:
        try:
            return self._http.request(method, path, headers=self._who(token), json=json)
        except httpx.TimeoutException as e:
            raise MediaError(
                say("{name} at {url} didn't answer in time.", name=self.name, url=self.url)
            ) from e
        except httpx.HTTPError as e:
            raise MediaError(
                say("Couldn't reach {name} at {url}. Check the address.", name=self.name, url=self.url)
            ) from e

    def info(self) -> dict:
        r = self._call("GET", "/System/Info/Public")
        problem = say(
            "{url} didn't answer like {name} does. Check the address.", url=self.url, name=self.name
        )
        if r.status_code != 200:
            raise MediaError(problem, 502)
        try:
            data = r.json()
        except ValueError as e:
            raise MediaError(problem) from e
        if not isinstance(data, dict) or not data.get("Id"):
            raise MediaError(problem)
        is_jellyfin = "jellyfin" in str(data.get("ProductName") or "").lower()
        if self.kind == MEDIA_JELLYFIN and not is_jellyfin:
            raise MediaError(say("That isn't a Jellyfin server. Is it Emby?"), 422)
        if self.kind == MEDIA_EMBY and is_jellyfin:
            raise MediaError(say("That's a Jellyfin server. Set it up under Jellyfin."), 422)
        return {
            "id": str(data["Id"]),
            "name": str(data.get("ServerName") or self.name)[:128],
            "version": str(data.get("Version") or "")[:40],
        }

    def sign_in(self, username: str, password: str) -> dict | None:
        """The account, or None when the user name or password is wrong (or
        the account is turned off)."""
        r = self._call("POST", "/Users/AuthenticateByName", json={"Username": username, "Pw": password})
        if r.status_code in (400, 401, 403):
            return None
        if r.status_code != 200:
            raise MediaError(
                say(
                    "{name} had a problem signing you in ({status}). Try again later.",
                    name=self.name,
                    status=r.status_code,
                )
            )
        try:
            data = r.json()
        except ValueError as e:
            raise MediaError(say("{name} sent back something unexpected.", name=self.name)) from e
        user = data.get("User") if isinstance(data, dict) else None
        if not isinstance(user, dict) or not user.get("Id"):
            raise MediaError(say("{name} sent back something unexpected.", name=self.name))
        if data.get("AccessToken"):
            self._sign_out(str(data["AccessToken"]))
        if (user.get("Policy") or {}).get("IsDisabled"):
            return None
        return {"ref": str(user["Id"]), "name": str(user.get("Name") or user["Id"])[:128]}

    def _sign_out(self, token: str) -> None:
        try:
            self._call("POST", "/Sessions/Logout", token=token)
        except MediaError:
            log.info("Couldn't sign Requestarr's %s session out again", self.name)

    def users(self) -> list[dict]:
        if not self.api_key:
            raise MediaError(say("Paste an API key from {name}.", name=self.name), 422)
        r = self._call("GET", "/Users", token=self.api_key)
        if r.status_code == 404:
            # Newer Emby lists people here.
            r = self._call("GET", "/Users/Query", token=self.api_key)
        if r.status_code in (401, 403):
            raise MediaError(say("{name} didn't accept that API key.", name=self.name), 422)
        if r.status_code != 200:
            raise MediaError(
                say(
                    "{name} said no ({status}) when asked for its users.",
                    name=self.name,
                    status=r.status_code,
                )
            )
        try:
            data = r.json()
        except ValueError as e:
            raise MediaError(say("{name} sent back something unexpected.", name=self.name)) from e
        items = data.get("Items") if isinstance(data, dict) else data
        out = []
        for u in items if isinstance(items, list) else []:
            if not isinstance(u, dict) or not u.get("Id"):
                continue
            policy = u.get("Policy") or {}
            out.append(
                {
                    "ref": str(u["Id"]),
                    "name": str(u.get("Name") or u["Id"])[:128],
                    "disabled": bool(policy.get("IsDisabled")),
                    "admin": bool(policy.get("IsAdministrator")),
                }
            )
        return out


def server_for(db: Session, kind: str) -> MediaServer:
    cfg = get(db, kind)
    if not ready(kind, cfg):
        raise MediaError(say("{name} isn't set up on this Requestarr.", name=MEDIA_NAMES[kind]), 404)
    return MediaServer(kind, cfg["url"], cfg["api_key"])


# --- links and profiles --------------------------------------------------------------


def link_for(db: Session, kind: str, ref: str) -> MediaLink | None:
    return db.scalar(select(MediaLink).where(MediaLink.kind == kind, MediaLink.ref == ref))


def _profile_link(db: Session, user_id: int, kind: str) -> MediaLink | None:
    return db.scalar(select(MediaLink).where(MediaLink.user_id == user_id, MediaLink.kind == kind))


def links_out(db: Session, user_id: int) -> list[dict]:
    # A sign-in proxy's name isn't a media account, so isn't listed.
    rows = db.scalars(
        select(MediaLink).where(MediaLink.user_id == user_id, MediaLink.kind.in_(MEDIA_KINDS))
    ).all()
    order = {k: i for i, k in enumerate(MEDIA_KINDS)}
    return [
        {"kind": r.kind, "service": MEDIA_NAMES.get(r.kind, r.kind), "name": r.name}
        for r in sorted(rows, key=lambda r: order.get(r.kind, 99))
    ]


def links_by_profile(db: Session) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for r in db.scalars(
        select(MediaLink).where(MediaLink.kind.in_(MEDIA_KINDS)).order_by(MediaLink.kind)
    ).all():
        out.setdefault(r.user_id, []).append(
            {"kind": r.kind, "service": MEDIA_NAMES.get(r.kind, r.kind), "name": r.name}
        )
    return out


def can_sign_in(db: Session, user: User) -> bool:
    """Has a password, or a linked account to sign in with."""
    return (
        bool(user.password_hash)
        or db.scalar(select(MediaLink.id).where(MediaLink.user_id == user.id).limit(1)) is not None
    )


def link(db: Session, user: User, kind: str, account: dict) -> MediaLink:
    service = MEDIA_NAMES[kind]
    found = link_for(db, kind, account["ref"])
    if found is not None:
        if found.user_id == user.id:
            found.name = account["name"]
            return found
        raise MediaError(
            say("That {service} account is already linked to another user.", service=service), 409
        )
    mine = _profile_link(db, user.id, kind)
    if mine is not None:
        raise MediaError(
            say(
                "Your account is already linked to the {service} account {name}. Unlink that first.",
                service=service,
                name=mine.name,
            ),
            409,
        )
    row = MediaLink(user_id=user.id, kind=kind, ref=account["ref"], name=account["name"])
    db.add(row)
    return row


def make_profile(db: Session, kind: str, account: dict) -> User:
    """A new profile for a media-server account, linked to it. It has no
    Requestarr password: its owner signs in with the account (and can add a
    password on their Account page). It gets the role picked for this
    server's new profiles, and with Plex emails copied, the account's
    email."""
    sync = sync_settings(db, kind)
    email = account.get("email") if sync["emails"] else None
    taken = {k: True for k in db.scalars(select(User.username_key)).all()}
    wanted = _clean_name(account["name"])
    if len(wanted) < 2:
        wanted = f"{MEDIA_NAMES[kind]} user"
    name = _free_name(wanted, taken)
    user = User(
        username=name,
        username_key=_key(name),
        display_name=account["name"] if account["name"] != name else None,
        password_hash="",
        role=ROLE_USER,
        role_id=new_profile_role(db, kind),
        email=email,
    )
    db.add(user)
    db.flush()
    db.add(
        MediaLink(
            user_id=user.id, kind=kind, ref=account["ref"], name=account["name"], email=account.get("email")
        )
    )
    db.flush()
    return user


def profile_for(db: Session, kind: str, account: dict) -> User:
    """The profile a media-server account signs in to. Someone not linked
    yet gets a new profile, unless an admin turned that off. A profile is
    never matched by name here: anyone can make an account called "admin"
    on a media server."""
    service = MEDIA_NAMES[kind]
    found = link_for(db, kind, account["ref"])
    if found is not None:
        user = db.get(User, found.user_id)
        if user is not None and not user.is_active and found.lost_at is not None:
            # Turned off for lost access, and the server lets them in again.
            user.is_active, found.lost_at = True, None
            eventlog.record(db, "user.access_back", target_user=user)
            log.info("User %s turned back on: their %s account has access again", user.id, service)
        if user is None or not user.is_active:
            raise MediaError(say("This account is turned off. Ask an admin."), 403)
        found.name = account["name"]
        return user
    if not get(db, kind)["new_profiles"]:
        raise MediaError(
            say(
                "Your {service} account isn't linked to a Requestarr account yet. Ask an admin to add you.",
                service=service,
            ),
            403,
        )
    user = make_profile(db, kind, account)
    eventlog.record(db, "user.joined", target_user=user)
    log.info("User %s made at their first %s sign-in", user.id, service)
    return user


def accounts(db: Session, kind: str) -> list[dict]:
    """Everyone on the media server."""
    if kind == MEDIA_PLEX:
        return plex_users(db)
    with server_for(db, kind) as server:
        return server.users()


def import_list(db: Session, kind: str) -> list[dict]:
    """The media server's people, each with the profile it's linked to, or
    a profile with the same user name to link it to instead of making a new
    one (only a suggestion: an admin picks)."""
    rows = accounts(db, kind)
    links = {r.ref: r for r in db.scalars(select(MediaLink).where(MediaLink.kind == kind)).all()}
    linked_profiles = {r.user_id for r in links.values()}
    users = db.scalars(select(User)).all()
    by_id = {u.id: u for u in users}
    by_key = {u.username_key: u for u in users}
    out = []
    for a in rows:
        entry = a | {"linked_to": None, "match": None}
        found = links.get(a["ref"])
        if found is not None and found.user_id in by_id:
            u = by_id[found.user_id]
            entry["linked_to"] = {"id": u.id, "username": u.username}
        else:
            same = by_key.get(_key(a["name"])) or by_key.get(_key(_clean_name(a["name"])))
            if same is not None and same.id not in linked_profiles:
                entry["match"] = {"id": same.id, "username": same.username}
        out.append(entry)
    return out


def import_accounts(db: Session, kind: str, picks: list[dict]) -> dict:
    """Link each picked account to the profile given, or make it a new
    profile. Accounts the server no longer has, turned-off ones and ones
    already linked are skipped, as is linking a profile that already has an
    account of this kind."""
    available = {a["ref"]: a for a in accounts(db, kind)}
    made = linked = skipped = 0
    for pick in picks:
        account = available.get(pick["ref"])
        if account is None or account.get("disabled") or link_for(db, kind, account["ref"]) is not None:
            skipped += 1
            continue
        profile_id = pick.get("profile_id")
        if profile_id:
            user = db.get(User, profile_id)
            if user is None or _profile_link(db, user.id, kind) is not None:
                skipped += 1
                continue
            db.add(MediaLink(user_id=user.id, kind=kind, ref=account["ref"], name=account["name"]))
            db.flush()
            linked += 1
        else:
            make_profile(db, kind, account)
            made += 1
    db.commit()
    return {"made": made, "linked": linked, "skipped": skipped}


def drop_links(db: Session, kind: str) -> int:
    """Every link of this kind (the server they belong to changed)."""
    count = db.execute(delete(MediaLink).where(MediaLink.kind == kind)).rowcount or 0
    db.commit()
    return count
