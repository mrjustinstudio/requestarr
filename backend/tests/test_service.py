"""Other apps (The Vault) asking for games through an app key."""

import logging

import pytest

from requestarr.services import catalog, config, tracking

from .conftest import ADMIN, make_user, sign_in
from .fake_apps import ARCADARR_KEY, ARCADARR_URL, FakeApps

ZELDA = {"kind": "game", "platform": "n64", "title": "The Legend of Zelda: Ocarina of Time"}


@pytest.fixture
def apps(monkeypatch):
    fake = FakeApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    catalog.clear_caches()
    return fake


@pytest.fixture
def ready(admin_client, apps):
    r = admin_client.put(
        "/api/settings/services/arcadarr", json={"url": ARCADARR_URL, "api_key": ARCADARR_KEY}
    )
    assert r.status_code == 200, r.text
    return admin_client


@pytest.fixture
def key(ready):
    r = ready.post("/api/settings/apps", json={"name": "The Vault"})
    assert r.status_code == 201, r.text
    return r.json()["key"]


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def vault(client, key, user="kid"):
    headers = {"X-Api-Key": key}
    if user:
        headers["X-Requestarr-User"] = user
    return headers


def test_admins_make_app_keys_shown_once(app, ready, apps):
    r = ready.post("/api/settings/apps", json={"name": "  The   Vault "})
    made = r.json()
    assert made["name"] == "The Vault" and made["key"].startswith("rqa_") and len(made["key"]) > 40
    assert made["prefix"] == made["key"][:8]
    listed = ready.get("/api/settings/apps").json()
    assert [k["name"] for k in listed] == ["The Vault"] and "key" not in listed[0]
    assert made["key"] not in ready.get("/api/settings/apps").text
    kid = person(app, ready)
    assert kid.get("/api/settings/apps").status_code == 403
    assert kid.post("/api/settings/apps", json={"name": "Mine"}).status_code == 403
    assert ready.get("/api/service/ping", headers={"X-Api-Key": made["key"]}).status_code == 200
    assert ready.delete(f"/api/settings/apps/{made['id']}").status_code == 204
    assert ready.get("/api/service/ping", headers={"X-Api-Key": made["key"]}).status_code == 401


def test_ping_checks_the_key_and_the_profile(app, ready, key):
    person(app, ready)
    assert ready.get("/api/service/ping").status_code == 401
    assert ready.get("/api/service/ping", headers={"X-Api-Key": "rqa_wrong"}).status_code == 401
    out = ready.get("/api/service/ping", headers={"X-Api-Key": key}).json()
    assert (out["ok"], out["app"], out["user"]) == (True, "The Vault", None)
    first = ready.get("/api/service/ping", headers=vault(ready, key, "KID")).json()
    assert first["user"] == "kid" and len(first["user_ref"]) == 16
    assert (
        ready.get("/api/service/ping", headers=vault(ready, key, "kid")).json()["user_ref"]
        == first["user_ref"]
    )
    nobody = ready.get("/api/service/ping", headers=vault(ready, key, "nobody")).json()
    assert (nobody["user"], nobody["user_ref"]) == (None, None)
    # Removed and made again under the same name (and the same id): a new ref.
    kid_id = next(u["id"] for u in ready.get("/api/users").json() if u["username"] == "kid")
    assert ready.delete(f"/api/users/{kid_id}").status_code == 204
    person(app, ready)
    again = ready.get("/api/service/ping", headers=vault(ready, key, "kid")).json()
    assert again["user"] == "kid" and again["user_ref"] != first["user_ref"]


def test_a_key_opens_nothing_else(app, ready, key):
    c = app and ready
    c.cookies.clear()
    assert c.get("/api/requests", headers=vault(c, key)).status_code == 401
    assert c.get("/api/settings/apps", headers=vault(c, key)).status_code == 401


def test_whose_request(app, ready, key):
    assert ready.post("/api/service/requests", json=ZELDA, headers=vault(ready, key, None)).status_code == 422
    r = ready.post("/api/service/requests", json=ZELDA, headers=vault(ready, key, "Nobody"))
    assert r.status_code == 404 and r.json()["detail"] == "No Requestarr profile named Nobody."
    u = make_user(ready, "gone", "gone password 1", must_change_password=False)
    ready.patch(f"/api/users/{u['id']}", json={"is_active": False})
    assert (
        ready.post("/api/service/requests", json=ZELDA, headers=vault(ready, key, "gone")).status_code == 404
    )


def test_a_vault_request_waits_then_goes_to_arcadarr(app, ready, apps, key):
    kid = person(app, ready)
    body = ZELDA | {"key": "ignored", "link": "https://vault.example.test/games/oot"}
    r = kid.post("/api/service/requests", json=body, headers=vault(kid, key))
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["title"], req["platform"], req["platform_name"]) == (
        "Legend of Zelda, The - Ocarina of Time",
        "n64",
        "Nintendo 64",
    )
    assert req["status"] == "pending"
    # Other apps get a short form: no profile ids, no provider details.
    assert not {"user_id", "user", "provider", "foreign_id", "decided_by"} & set(req)
    web = ready.get("/api/requests").json()[0]
    assert (web["provider"], web["foreign_id"]) == ("dat", "legendofzeldaocarinaoftime")
    assert (req["source"], req["link"], req["mine"]) == (
        "The Vault",
        "https://vault.example.test/games/oot",
        True,
    )
    ((_, params),) = apps.sent("arcadarr", "GET", "/platforms/n64/completeness")
    assert "unlicensed" in params["include"]
    # It waits for an admin like any other request, and shows on the web too.
    assert ready.get("/api/alerts").json()["alerts"][0]["title"].startswith("New request: Legend of Zelda")
    assert kid.get("/api/requests").json()[0]["source"] == "The Vault"

    done = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert done["status"] == "approved", done
    ((want, _),) = apps.sent("arcadarr", "POST", "/platforms/n64/completeness/want")
    assert want == {"titles": ["Legend of Zelda, The - Ocarina of Time"]}
    mine = kid.get("/api/service/requests?kind=game", headers=vault(kid, key)).json()
    assert [(m["id"], m["status"]) for m in mine] == [(req["id"], "approved")]

    game = next(iter(apps.games.values()))
    game["status"] = "owned"
    tracking.check_now("arcadarr")
    assert kid.get("/api/service/requests", headers=vault(kid, key)).json()[0]["status"] == "available"


def test_other_names_match_too(app, ready, apps, key):
    kid = person(app, ready)
    body = {"kind": "game", "platform": "n64", "title": "Zelda no Densetsu: Toki no Ocarina"}
    r = kid.post("/api/service/requests", json=body, headers=vault(kid, key))
    assert r.status_code == 201, r.text
    assert r.json()["title"] == "Legend of Zelda, The - Ocarina of Time"


def test_already_there_wanted_or_asked(app, ready, apps, key):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    apps.have_game("1074", "n64", status="owned")
    r = kid.post("/api/service/requests", json=ZELDA | {"title": "Super Mario 64"}, headers=vault(kid, key))
    assert r.status_code == 409
    assert r.json() == {"detail": "Super Mario 64 (Nintendo 64) is already on the server.", "request": None}

    first = kid.post("/api/service/requests", json=ZELDA, headers=vault(kid, key)).json()
    r = kid.post("/api/service/requests", json=ZELDA, headers=vault(kid, key))
    assert r.status_code == 409 and r.json()["request"]["id"] == first["id"]
    r = sam.post("/api/service/requests", json=ZELDA, headers=vault(sam, key, "sam"))
    assert r.status_code == 409
    # Someone else's request: what and where only.
    assert r.json()["request"] == {
        "kind": "game",
        "title": "Legend of Zelda, The - Ocarina of Time",
        "platform": "n64",
        "platform_name": "Nintendo 64",
        "status": "pending",
        "mine": False,
    }

    ready.post(f"/api/requests/{first['id']}/approve")
    kid.delete("/api/requests/0")  # nothing
    apps.games[max(apps.games)]["status"] = "wanted"
    ready.delete(f"/api/requests/{first['id']}")
    r = sam.post("/api/service/requests", json=ZELDA, headers=vault(sam, key, "sam"))
    assert r.status_code == 409 and r.json()["detail"].endswith("is already wanted in Arcadarr.")


def test_a_web_request_for_the_same_game_counts(app, ready, apps, key):
    kid = person(app, ready)
    r = kid.post(
        "/api/requests", json={"kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"}
    )
    assert r.status_code == 201, r.text
    r = kid.post("/api/service/requests", json=ZELDA | {"title": "Super Mario 64"}, headers=vault(kid, key))
    assert r.status_code == 409 and r.json()["request"]["id"] is not None


@pytest.mark.parametrize(
    ("body", "words"),
    [
        (ZELDA | {"platform": "gb"}, "Arcadarr doesn't have that platform."),
        (ZELDA | {"platform": "switch"}, "Arcadarr doesn't have that platform."),
        (ZELDA | {"title": "Banjo-Kazooie"}, "Banjo-Kazooie isn't in Arcadarr's list of Nintendo 64 games."),
    ],
)
def test_unknown_games(app, ready, key, body, words):
    kid = person(app, ready)
    r = kid.post("/api/service/requests", json=body, headers=vault(kid, key))
    assert r.status_code == 422 and r.json()["detail"] == words


def test_limits_and_auto_approval_follow_the_person(app, ready, apps, key):
    kid = person(app, ready)
    ready.patch(
        f"/api/users/{kid.get('/api/auth/status').json()['user']['id']}", json={"limits": {"game": 1}}
    )
    assert kid.post("/api/service/requests", json=ZELDA, headers=vault(kid, key)).status_code == 201
    r = kid.post("/api/service/requests", json=ZELDA | {"title": "Mario Kart 64"}, headers=vault(kid, key))
    assert r.status_code == 429
    # Through an app key even an admin's request waits: whoever holds the key
    # can name any profile.
    r = ready.post(
        "/api/service/requests",
        json=ZELDA | {"title": "Mario Kart 64"},
        headers=vault(ready, key, ADMIN["username"]),
    )
    assert r.status_code == 201 and r.json()["status"] == "pending"


def test_profiles_not_set_up_yet_cant_be_named(app, ready, apps, key):
    make_user(ready, "newbie", "temporary password 1")  # must change it at first sign-in
    r = ready.post("/api/service/requests", json=ZELDA, headers=vault(ready, key, "newbie"))
    assert r.status_code == 403
    assert "sign in" in r.json()["detail"]


def test_taking_back(app, ready, apps, key):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    mine = kid.post("/api/service/requests", json=ZELDA, headers=vault(kid, key)).json()
    other = sam.post(
        "/api/service/requests", json=ZELDA | {"title": "Mario Kart 64"}, headers=vault(sam, key, "sam")
    ).json()
    assert kid.delete(f"/api/service/requests/{other['id']}", headers=vault(kid, key)).status_code == 404
    ready.post(f"/api/requests/{other['id']}/approve")
    assert (
        sam.delete(f"/api/service/requests/{other['id']}", headers=vault(sam, key, "sam")).status_code == 409
    )
    assert kid.delete(f"/api/service/requests/{mine['id']}", headers=vault(kid, key)).status_code == 204
    assert kid.get("/api/service/requests", headers=vault(kid, key)).json() == []


def test_only_web_links_are_kept(app, ready, apps, key):
    kid = person(app, ready)
    body = ZELDA | {"link": "javascript:alert(1)"}
    assert kid.post("/api/service/requests", json=body, headers=vault(kid, key)).json()["link"] is None


def test_arcadarr_not_connected(app, admin_client, apps):
    k = admin_client.post("/api/settings/apps", json={"name": "The Vault"}).json()["key"]
    person(app, admin_client)
    r = admin_client.post("/api/service/requests", json=ZELDA, headers=vault(admin_client, k))
    assert r.status_code == 503


def test_keys_stay_out_of_the_log(app, ready, apps, key, caplog):
    caplog.set_level(logging.DEBUG)
    kid = person(app, ready)
    kid.post("/api/service/requests", json=ZELDA, headers=vault(kid, key))
    ready.get("/api/settings/apps")
    assert key not in caplog.text
