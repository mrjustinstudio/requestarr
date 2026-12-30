"""Signing in with Plex, Jellyfin and Emby, linking accounts, and importing
a media server's people (services/media.py, api/media.py). plex.tv and the
servers are fakes."""

import json

import httpx
import pytest

from requestarr.services import media

from .conftest import ADMIN, HOME, client_for, make_user, sign_in

OWNER = "tok-owner"
FRIEND = "tok-friend"
STRANGER = "tok-stranger"
SERVER = "srv-home"

SHARED = f"""<?xml version="1.0" encoding="UTF-8"?>
<MediaContainer size="3">
  <User id="22" title="Friend" username="Friend" email="f@example.com">
    <Server id="1" machineIdentifier="{SERVER}" name="Home" owned="1"/>
  </User>
  <User id="33" title="Cousin Ray" username="">
    <Server id="2" machineIdentifier="{SERVER}" name="Home" owned="1"/>
  </User>
  <User id="44" title="Elsewhere" username="Elsewhere">
    <Server id="3" machineIdentifier="another-server" name="Theirs" owned="1"/>
  </User>
</MediaContainer>"""


class Fake:
    """plex.tv, a Jellyfin server at jelly.test and an Emby server at
    emby.test."""

    def __init__(self):
        self.pins: dict[int, dict] = {}
        self.accounts = {
            OWNER: {"id": 11, "uuid": "u11", "username": "BossPlex", "title": "BossPlex"},
            FRIEND: {"id": 22, "uuid": "u22", "username": "Friend", "title": "Friend"},
            STRANGER: {"id": 99, "uuid": "u99", "username": "Stranger", "title": "Stranger"},
        }
        home = {"name": "Home", "clientIdentifier": SERVER, "provides": "server", "accessToken": "x"}
        self.resources = {
            OWNER: [
                home | {"owned": True},
                {
                    "name": "Phone",
                    "clientIdentifier": "phone-1",
                    "provides": "player,controller",
                    "owned": True,
                },
            ],
            FRIEND: [home | {"owned": False}],
            STRANGER: [
                {"name": "Theirs", "clientIdentifier": "another-server", "provides": "server", "owned": True}
            ],
        }
        self.jellyfin = {
            ("ann", "ann pw"): {"Id": "jf-ann", "Name": "Ann", "Policy": {"IsAdministrator": False}},
            ("off", "off pw"): {"Id": "jf-off", "Name": "Off", "Policy": {"IsDisabled": True}},
            ("nopass", ""): {"Id": "jf-nopass", "Name": "Nopass", "Policy": {}},
        }
        self.jellyfin_id = "jf-server"
        self.emby = {("ben", "ben pw"): {"Id": "em-ben", "Name": "Ben", "Policy": {}}}
        self.logouts: list[tuple[str, str]] = []
        self.calls: list[str] = []

    def approve(self, pin_id: int, token: str) -> None:
        self.pins[pin_id]["token"] = token

    def last_pin(self) -> int:
        return max(self.pins)

    def handle(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.calls.append(f"{request.method} {host}{path}")
        if host == "plex.tv":
            return self._plex(request, path)
        if host == "jelly.test":
            return self._jellyfin(request, path)
        if host == "emby.test":
            return self._emby(request, path)
        return httpx.Response(404)

    def _plex(self, request, path):
        assert request.headers.get("x-plex-client-identifier")
        assert request.headers.get("x-plex-product") == "Requestarr"
        token = request.headers.get("x-plex-token")
        if request.method == "POST" and path == "/api/v2/pins":
            pin_id = 1000 + len(self.pins)
            strong = request.url.params.get("strong") == "true"
            code = f"longcode{pin_id}" if strong else f"AB{pin_id % 100:02d}"
            self.pins[pin_id] = {"code": code, "token": None}
            return httpx.Response(201, json={"id": pin_id, "code": code, "authToken": None})
        if request.method == "GET" and path.startswith("/api/v2/pins/"):
            pin = self.pins.get(int(path.rsplit("/", 1)[1]))
            if pin is None:
                return httpx.Response(404, json={"errors": []})
            return httpx.Response(200, json={"id": 1, "code": pin["code"], "authToken": pin["token"]})
        if path == "/api/v2/user":
            account = self.accounts.get(token)
            return httpx.Response(200, json=account) if account else httpx.Response(401)
        if path == "/api/v2/resources":
            if token not in self.resources:
                return httpx.Response(401)
            return httpx.Response(200, json=self.resources[token])
        if path == "/api/users":
            if token != OWNER:
                return httpx.Response(401)
            assert request.headers["accept"] == "application/xml"
            return httpx.Response(200, content=SHARED.encode(), headers={"content-type": "application/xml"})
        return httpx.Response(404)

    def _jellyfin(self, request, path):
        if path.removeprefix("/emby") == "/System/Info/Public":
            # Answers whoever asks (also when set up as Emby by mistake).
            return httpx.Response(
                200,
                json={
                    "Id": self.jellyfin_id,
                    "ServerName": "Jelly",
                    "Version": "10.10.7",
                    "ProductName": "Jellyfin Server",
                },
            )
        auth = request.headers.get("authorization", "")
        assert auth.startswith("MediaBrowser "), auth
        assert 'Client="Requestarr"' in auth and "DeviceId=" in auth
        assert "x-emby-token" not in request.headers
        if path == "/Users/AuthenticateByName":
            body = json.loads(request.content)
            user = self.jellyfin.get((body["Username"].lower(), body["Pw"]))
            if user is None:
                return httpx.Response(401)
            return httpx.Response(
                200, json={"User": user, "AccessToken": f"session-{user['Id']}", "ServerId": "s"}
            )
        if path == "/Sessions/Logout":
            self.logouts.append(("jellyfin", auth.split('Token="', 1)[1].rstrip('"')))
            return httpx.Response(204)
        if path == "/Users":
            if 'Token="jf-key"' not in auth:
                return httpx.Response(401)
            return httpx.Response(200, json=list(self.jellyfin.values()))
        return httpx.Response(404)

    def _emby(self, request, path):
        if path.removeprefix("/emby") == "/System/Info/Public":
            return httpx.Response(
                200, json={"Id": "emby-server", "ServerName": "Emby Home", "Version": "4.8.10"}
            )
        assert path.startswith("/emby/"), path
        path = path[len("/emby") :]
        assert request.headers.get("x-emby-authorization", "").startswith("Emby ")
        token = request.headers.get("x-emby-token")
        if path == "/Users/AuthenticateByName":
            body = json.loads(request.content)
            user = self.emby.get((body["Username"].lower(), body["Pw"]))
            if user is None:
                return httpx.Response(401)
            return httpx.Response(200, json={"User": user, "AccessToken": f"session-{user['Id']}"})
        if path == "/Sessions/Logout":
            self.logouts.append(("emby", token))
            return httpx.Response(204)
        if path == "/Users":
            # Newer Emby: people are listed at /Users/Query.
            return httpx.Response(404)
        if path == "/Users/Query":
            if token != "emby-key":
                return httpx.Response(401)
            return httpx.Response(200, json={"Items": list(self.emby.values()), "TotalRecordCount": 1})
        return httpx.Response(404)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(media, "TRANSPORT", httpx.MockTransport(f.handle))
    return f


def _plex(client, fake, token, purpose="signin", **extra):
    """Start a Plex sign-in, approve it on "plex.tv" and finish it."""
    r = client.post("/api/auth/plex/start", json={"purpose": purpose})
    assert r.status_code == 200, r.text
    handle = r.json()["handle"]
    waiting = client.post("/api/auth/plex/check", json={"handle": handle})
    assert waiting.json() == {"waiting": True}
    fake.approve(fake.last_pin(), token)
    return client.post("/api/auth/plex/check", json={"handle": handle, **extra})


@pytest.fixture
def plex_ready(admin_client, fake):
    r = _plex(admin_client, fake, OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    r = admin_client.put("/api/settings/media/plex", json={"machine_id": SERVER})
    assert r.status_code == 200, r.text
    return admin_client


def _jellyfin(admin, **extra):
    r = admin.put(
        "/api/settings/media/jellyfin", json={"url": "http://jelly.test:8096", "api_key": "jf-key", **extra}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _profiles(admin) -> dict:
    return {u["username"]: u for u in admin.get("/api/users").json()}


# --- Plex ----------------------------------------------------------------------------


def test_connecting_plex_links_the_admin_and_lists_owned_servers(admin_client, fake):
    r = admin_client.post("/api/auth/plex/start", json={"purpose": "connect"})
    assert r.status_code == 200
    start = r.json()
    assert start["url"].startswith("https://app.plex.tv/auth#?clientID=")
    assert f"code={start['code']}" in start["url"]
    assert "context%5Bdevice%5D%5Bproduct%5D=Requestarr" in start["url"]
    fake.approve(fake.last_pin(), OWNER)
    r = admin_client.post("/api/auth/plex/check", json={"handle": start["handle"]})
    assert r.status_code == 200, r.text
    connected = r.json()["connected"]
    assert connected["account"] == "BossPlex" and connected["linked"] is True
    assert connected["servers"] == [{"id": SERVER, "name": "Home", "owned": True}]
    settings = admin_client.get("/api/settings/media").json()["plex"]
    assert settings["connected"] is True and settings["ready"] is False
    assert "token" not in settings and OWNER not in json.dumps(settings)
    assert admin_client.get("/api/settings/media/plex/servers").json()["servers"][0]["id"] == SERVER
    # The handle is used up.
    assert admin_client.post("/api/auth/plex/check", json={"handle": start["handle"]}).status_code == 410
    assert _profiles(admin_client)["Boss"]["media"] == [
        {"kind": "plex", "service": "Plex", "name": "BossPlex"}
    ]


def test_picking_a_server_turns_plex_sign_in_on(admin_client, fake, app):
    _plex(admin_client, fake, OWNER, purpose="connect")
    assert admin_client.put("/api/settings/media/plex", json={"machine_id": "phone-1"}).status_code == 422
    assert (
        admin_client.put("/api/settings/media/plex", json={"machine_id": "another-server"}).status_code == 422
    )
    r = admin_client.put("/api/settings/media/plex", json={"machine_id": SERVER})
    assert r.json()["plex"] | {} == r.json()["plex"]
    assert r.json()["plex"]["ready"] is True and r.json()["plex"]["server_name"] == "Home"
    visitor = client_for(app)
    assert visitor.get("/api/auth/status").json()["media_sign_in"] == [{"kind": "plex", "name": "Plex"}]


def test_plex_sign_in_is_off_until_set_up(client, fake):
    assert client.get("/api/auth/status").json()["media_sign_in"] == []
    r = client.post("/api/auth/plex/start", json={})
    assert r.status_code == 404


def test_someone_the_server_is_shared_with_gets_a_profile(plex_ready, fake, app):
    friend = client_for(app)
    r = _plex(friend, fake, FRIEND)
    assert r.status_code == 200, r.text
    me = r.json()["user"]
    assert me["username"] == "Friend" and me["role"] == "user" and me["has_password"] is False
    status = friend.get("/api/auth/status").json()
    assert status["user"]["id"] == me["id"]
    # Signing in again finds the same profile.
    again = client_for(app)
    assert _plex(again, fake, FRIEND).json()["user"]["id"] == me["id"]
    assert len(_profiles(plex_ready)) == 2


def test_the_phone_app_gets_a_token(plex_ready, fake, app):
    phone = client_for(app)
    r = _plex(phone, fake, FRIEND, want_token=True)
    token = r.json()["token"]
    assert "set-cookie" not in r.headers
    fresh = client_for(app)
    me = fresh.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["user"]["username"] == "Friend"


def test_the_owner_signs_in_to_the_admin_profile(plex_ready, fake, app):
    r = _plex(client_for(app), fake, OWNER)
    assert r.json()["user"]["username"] == "Boss"


def test_plex_accounts_without_the_server_are_turned_away(plex_ready, fake, app):
    r = _plex(client_for(app), fake, STRANGER)
    assert r.status_code == 403
    assert "share it with you" in r.json()["detail"]
    assert len(_profiles(plex_ready)) == 1


def test_no_new_profiles_when_turned_off(plex_ready, fake, app):
    plex_ready.put("/api/settings/media/plex", json={"machine_id": SERVER, "new_profiles": False})
    r = _plex(client_for(app), fake, FRIEND)
    assert r.status_code == 403
    assert "Ask an admin to add you" in r.json()["detail"]


def test_plex_sign_in_can_be_turned_off(plex_ready, fake, app):
    plex_ready.put("/api/settings/media/plex", json={"machine_id": SERVER, "signin": False})
    assert client_for(app).post("/api/auth/plex/start", json={}).status_code == 404


def test_a_turned_off_profile_cannot_sign_in_with_plex(plex_ready, fake, app):
    friend_id = _plex(client_for(app), fake, FRIEND).json()["user"]["id"]
    plex_ready.patch(f"/api/users/{friend_id}", json={"is_active": False})
    r = _plex(client_for(app), fake, FRIEND)
    assert r.status_code == 403


def test_an_expired_plex_pin_says_so(plex_ready, fake, app):
    visitor = client_for(app)
    handle = visitor.post("/api/auth/plex/start", json={}).json()["handle"]
    fake.pins.clear()
    r = visitor.post("/api/auth/plex/check", json={"handle": handle})
    assert r.status_code == 410
    assert visitor.post("/api/auth/plex/check", json={"handle": handle}).status_code == 410
    assert visitor.post("/api/auth/plex/check", json={"handle": "made-up"}).status_code == 410


def test_tvs_get_a_short_code(plex_ready, fake, app):
    r = client_for(app).post("/api/auth/plex/start", json={"short": True})
    assert r.json()["link_url"] == "https://plex.tv/link"
    assert len(r.json()["code"]) == 4


def test_plex_pins_are_limited_per_address(plex_ready, fake, app):
    visitor = client_for(app, "203.0.113.9")
    for _ in range(media.MAX_PINS_PER_ADDRESS):
        assert visitor.post("/api/auth/plex/start", json={}).status_code == 200
    r = visitor.post("/api/auth/plex/start", json={})
    assert r.status_code == 429
    # Others aren't held up.
    assert client_for(app, "203.0.113.10").post("/api/auth/plex/start", json={}).status_code == 200


def test_only_admins_connect_plex(plex_ready, fake, app):
    make_user(plex_ready)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "kid's own pw 22"}
    )
    assert kid.post("/api/auth/plex/start", json={"purpose": "connect"}).status_code == 403
    assert client_for(app).post("/api/auth/plex/start", json={"purpose": "connect"}).status_code == 403
    assert kid.get("/api/settings/media").status_code == 403


def test_someone_else_cannot_finish_a_link(plex_ready, fake, app):
    make_user(plex_ready)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "kid's own pw 22"}
    )
    handle = kid.post("/api/auth/plex/start", json={"purpose": "link"}).json()["handle"]
    fake.approve(fake.last_pin(), FRIEND)
    assert client_for(app).post("/api/auth/plex/check", json={"handle": handle}).status_code == 403
    assert plex_ready.post("/api/auth/plex/check", json={"handle": handle}).status_code == 403
    r = kid.post("/api/auth/plex/check", json={"handle": handle})
    assert r.json()["linked"] == [{"kind": "plex", "service": "Plex", "name": "Friend"}]
    # Now Friend's Plex account signs in to kid's profile.
    assert _plex(client_for(app), fake, FRIEND).json()["user"]["username"] == "kid"


def test_an_account_links_to_one_profile_only(plex_ready, fake, app):
    _plex(client_for(app), fake, FRIEND)
    make_user(plex_ready)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "kid's own pw 22"}
    )
    r = _plex(kid, fake, FRIEND, purpose="link")
    assert r.status_code == 409
    assert "another user" in r.json()["detail"]


def test_importing_plex_people(plex_ready, fake, app):
    make_user(plex_ready, username="friend")
    rows = plex_ready.get("/api/settings/media/plex/accounts").json()["accounts"]
    by_ref = {r["ref"]: r for r in rows}
    assert set(by_ref) == {"11", "22", "33"}
    assert by_ref["11"]["owner"] is True and by_ref["11"]["linked_to"]["username"] == "Boss"
    assert by_ref["22"]["match"]["username"] == "friend" and by_ref["22"]["linked_to"] is None
    assert by_ref["33"]["name"] == "Cousin Ray" and by_ref["33"]["match"] is None
    friend_id = by_ref["22"]["match"]["id"]
    r = plex_ready.post(
        "/api/settings/media/plex/import",
        json={
            "accounts": [{"ref": "22", "profile_id": friend_id}, {"ref": "33"}, {"ref": "11"}, {"ref": "44"}]
        },
    )
    assert r.json() == {"made": 1, "linked": 1, "skipped": 2}
    profiles = _profiles(plex_ready)
    assert set(profiles) == {"Boss", "friend", "Cousin Ray"}
    assert profiles["Cousin Ray"]["has_password"] is False
    assert profiles["friend"]["media"][0]["name"] == "Friend"
    # Friend's Plex sign-in now lands on the existing profile.
    assert _plex(client_for(app), fake, FRIEND).json()["user"]["id"] == friend_id
    again = plex_ready.get("/api/settings/media/plex/accounts").json()["accounts"]
    assert all(r["linked_to"] for r in again)


def test_disconnecting_plex_keeps_links(plex_ready, fake, app):
    _plex(client_for(app), fake, FRIEND)
    r = plex_ready.delete("/api/settings/media/plex")
    assert r.json()["plex"]["connected"] is False and r.json()["plex"]["linked"] == 2
    assert client_for(app).post("/api/auth/plex/start", json={}).status_code == 404


# --- Jellyfin and Emby ---------------------------------------------------------------


def test_testing_and_saving_jellyfin(admin_client, fake):
    r = admin_client.post(
        "/api/settings/media/jellyfin/test", json={"url": "http://jelly.test:8096/", "api_key": "jf-key"}
    )
    assert r.json() == {"server_name": "Jelly", "version": "10.10.7", "users": 3}
    bad = admin_client.post(
        "/api/settings/media/jellyfin/test", json={"url": "http://jelly.test:8096", "api_key": "nope"}
    )
    assert bad.status_code == 422
    # An Emby server isn't Jellyfin.
    wrong = admin_client.post(
        "/api/settings/media/jellyfin/test", json={"url": "http://emby.test", "api_key": "x"}
    )
    assert wrong.status_code == 422 and "Emby" in wrong.json()["detail"]
    saved = _jellyfin(admin_client)["jellyfin"]
    assert saved["ready"] is True and saved["signin"] is True and saved["server_name"] == "Jelly"
    assert saved["api_key_set"] is True and "jf-key" not in json.dumps(saved)
    # The saved key only goes to the saved address.
    moved = admin_client.post("/api/settings/media/jellyfin/test", json={"url": "http://other.test"})
    assert moved.status_code == 422
    same = admin_client.post("/api/settings/media/jellyfin/test", json={"url": "http://jelly.test:8096"})
    assert same.status_code == 200
    assert admin_client.get("/api/auth/status").json()["media_sign_in"] == [
        {"kind": "jellyfin", "name": "Jellyfin"}
    ]


def test_jellyfin_sign_in(admin_client, fake, app):
    _jellyfin(admin_client)
    visitor = client_for(app)
    r = visitor.post("/api/auth/media/jellyfin", json={"username": "Ann", "password": "wrong"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong Jellyfin user name or password."
    r = visitor.post("/api/auth/media/jellyfin", json={"username": "Ann", "password": "ann pw"})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "Ann"
    assert visitor.get("/api/auth/status").json()["user"]["username"] == "Ann"
    # Requestarr signed its own Jellyfin session straight out again.
    assert fake.logouts == [("jellyfin", "session-jf-ann")]
    phone = client_for(app)
    r = phone.post(
        "/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw", "want_token": True}
    )
    assert r.json()["token"] and r.json()["user"]["username"] == "Ann"
    # Accounts without a password work if Jellyfin allows them.
    assert client_for(app).post("/api/auth/media/jellyfin", json={"username": "nopass"}).status_code == 200


def test_wrong_jellyfin_passwords_count_toward_the_lock(admin_client, fake, app):
    _jellyfin(admin_client)
    visitor = client_for(app, "203.0.113.20")
    codes = [
        visitor.post("/api/auth/media/jellyfin", json={"username": "ann", "password": f"no {i}"}).status_code
        for i in range(12)
    ]
    assert codes[0] == 401 and codes[-1] == 429


def test_turned_off_jellyfin_accounts_are_refused(admin_client, fake, app):
    _jellyfin(admin_client)
    r = client_for(app).post("/api/auth/media/jellyfin", json={"username": "off", "password": "off pw"})
    assert r.status_code == 401


def test_a_media_account_never_takes_over_a_profile_by_name(admin_client, fake, app):
    make_user(admin_client, username="Ann")
    _jellyfin(admin_client)
    r = client_for(app).post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    assert r.json()["user"]["username"] == "Ann 2"
    assert _profiles(admin_client)["Ann"]["media"] == []


def test_emby_sign_in_and_import(admin_client, fake, app):
    r = admin_client.put(
        "/api/settings/media/emby", json={"url": "http://emby.test:8096", "api_key": "emby-key"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["emby"]["server_name"] == "Emby Home"
    rows = admin_client.get("/api/settings/media/emby/accounts").json()["accounts"]
    assert [row["name"] for row in rows] == ["Ben"]
    r = client_for(app).post("/api/auth/media/emby", json={"username": "Ben", "password": "ben pw"})
    assert r.json()["user"]["username"] == "Ben"
    assert fake.logouts == [("emby", "session-em-ben")]
    # A Jellyfin server isn't Emby.
    wrong = admin_client.post(
        "/api/settings/media/emby/test", json={"url": "http://jelly.test", "api_key": "jf-key"}
    )
    assert wrong.status_code == 422


def test_importing_jellyfin_people(admin_client, fake):
    _jellyfin(admin_client)
    rows = admin_client.get("/api/settings/media/jellyfin/accounts").json()["accounts"]
    off = next(r for r in rows if r["ref"] == "jf-off")
    assert off["disabled"] is True
    r = admin_client.post(
        "/api/settings/media/jellyfin/import", json={"accounts": [{"ref": r["ref"]} for r in rows]}
    )
    assert r.json() == {"made": 2, "linked": 0, "skipped": 1}
    assert {"Ann", "Nopass"} <= set(_profiles(admin_client))


def test_linking_your_own_jellyfin_account(admin_client, fake, app):
    _jellyfin(admin_client)
    make_user(admin_client)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "kid's own pw 22"}
    )
    mine = kid.get("/api/account/media").json()
    assert mine == {"links": [], "available": [{"kind": "jellyfin", "name": "Jellyfin"}]}
    bad = kid.post("/api/account/media/jellyfin", json={"username": "ann", "password": "nope"})
    assert bad.status_code == 400
    r = kid.post("/api/account/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    assert r.json()["links"] == [{"kind": "jellyfin", "service": "Jellyfin", "name": "Ann"}]
    assert (
        client_for(app)
        .post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
        .json()["user"]["username"]
        == "kid"
    )
    # kid has a password, so unlinking is fine.
    assert kid.delete("/api/account/media/jellyfin").json()["links"] == []
    assert kid.delete("/api/account/media/jellyfin").status_code == 404


def test_a_profile_without_a_password_keeps_a_way_in(admin_client, fake, app):
    _jellyfin(admin_client)
    ann = client_for(app)
    ann.post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    r = ann.delete("/api/account/media/jellyfin")
    assert r.status_code == 409 and "password" in r.json()["detail"]
    # It chooses a password without a current one.
    r = ann.post("/api/auth/password", json={"new_password": "ann's own pass 1"})
    assert r.status_code == 200 and r.json()["user"]["has_password"] is True
    assert ann.delete("/api/account/media/jellyfin").status_code == 200
    assert sign_in(app, "Ann", "ann's own pass 1")
    # With a password, the current one is needed again.
    assert ann.post("/api/auth/password", json={"new_password": "another pass 22"}).status_code == 400


def test_a_profile_without_a_password_can_delete_itself(admin_client, fake, app):
    _jellyfin(admin_client)
    ann = client_for(app)
    ann.post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    assert ann.post("/api/account/delete", json={}).status_code == 200
    assert "Ann" not in _profiles(admin_client)
    # Its link went with it: signing in again makes a new profile.
    again = client_for(app).post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    assert again.json()["user"]["username"] == "Ann"


def test_admins_unlink_accounts(admin_client, fake, app):
    _jellyfin(admin_client)
    ann_id = (
        client_for(app)
        .post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
        .json()["user"]["id"]
    )
    assert _profiles(admin_client)["Ann"]["media"][0]["kind"] == "jellyfin"
    r = admin_client.delete(f"/api/users/{ann_id}/media/jellyfin")
    assert r.status_code == 200 and r.json()["media"] == []
    assert admin_client.get(f"/api/users/{ann_id}").json()["media"] == []


def test_a_temporary_password_goes_when_signing_in_with_a_media_server(admin_client, fake, app):
    _jellyfin(admin_client)
    ann_id = (
        client_for(app)
        .post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
        .json()["user"]["id"]
    )
    temp = admin_client.post(f"/api/users/{ann_id}/password", json={"password": "temporary pw 1"})
    assert temp.status_code == 200, temp.text
    r = client_for(app).post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    me = r.json()["user"]
    assert me["must_change_password"] is False and me["has_password"] is False
    bad = client_for(app).post("/api/auth/login", json={"username": "Ann", "password": "temporary pw 1"})
    assert bad.status_code == 401


def test_a_new_jellyfin_server_drops_old_links(admin_client, fake, app):
    _jellyfin(admin_client)
    client_for(app).post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    assert _jellyfin(admin_client)["links_removed"] == 0
    fake.jellyfin_id = "jf-other-server"
    assert _jellyfin(admin_client)["links_removed"] == 1
    assert _profiles(admin_client)["Ann"]["media"] == []


def test_media_settings_are_for_admins(admin_client, fake, app):
    make_user(admin_client)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "kid's own pw 22"}
    )
    assert kid.get("/api/settings/media").status_code == 403
    assert (
        kid.put(
            "/api/settings/media/jellyfin", json={"url": "http://jelly.test", "api_key": "jf-key"}
        ).status_code
        == 403
    )
    assert kid.get("/api/settings/media/jellyfin/accounts").status_code == 403
    assert (
        client_for(app)
        .post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
        .status_code
        == 404
    )


def test_other_apps_can_act_for_media_profiles(admin_client, fake, app):
    """Profiles that sign in with a media server count as set up."""
    from requestarr.db import SessionLocal
    from requestarr.models import User

    _jellyfin(admin_client)
    client_for(app).post("/api/auth/media/jellyfin", json={"username": "ann", "password": "ann pw"})
    with SessionLocal() as db:
        ann = db.query(User).filter(User.username == "Ann").one()
        assert media.can_sign_in(db, ann) is True
        ann.password_hash = ""
        db.query(media.MediaLink).delete()
        db.commit()
        assert media.can_sign_in(db, ann) is False


def test_admin_login_still_works(admin_client, fake, app):
    assert sign_in(app, ADMIN["username"], ADMIN["password"], HOME)
