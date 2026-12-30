"""Asking for someone else (admins and request managers), and picking the
server, quality profile and folder when asking (admins, request managers
and roles that can pick; services/requesting.py pick_where)."""

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest

from . import test_servers
from .conftest import make_user, sign_in
from .test_routing import approve, rule, second, servers
from .test_servers import ask, person

# The server tests' fixtures: fake Radarr, Sonarr and TMDB, all connected.
fakes = test_servers.fakes
ready = test_servers.ready


def manager(app, admin, name="mia"):
    make_user(admin, name, f"{name} password 1", must_change_password=False, role="manager")
    return sign_in(app, name, f"{name} password 1")


def user_id(client) -> int:
    return client.get("/api/auth/status").json()["user"]["id"]


def new_role(admin, **body) -> int:
    r = admin.post("/api/roles", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# --- asking for someone else ------------------------------------------------------------


def test_a_request_manager_asks_for_someone_else(app, ready, fakes):
    mia = manager(app, ready)
    kid = person(app, ready)
    dad = person(app, ready, "dad")
    kid_id = user_id(kid)
    listed = {p["name"]: p for p in mia.get("/api/requests/people").json()["people"]}
    assert {"kid", "dad", "mia"} <= set(listed)
    assert listed["kid"]["kinds"][:2] == ["movie", "tv"] and listed["kid"]["four_k"] is False
    assert kid.get("/api/requests/people").status_code == 403

    got = ask(mia, kind="movie", tmdb_id=603, for_user_id=kid_id)
    # It's the kid's, approved by the manager at once, and sent.
    assert (got["user"], got["made_by"], got["decided_by"], got["status"]) == (
        "kid",
        "mia",
        "mia",
        "approved",
    )
    assert [m["tmdbId"] for m in fakes.arr.posts("radarr", "/movie")] == [603]
    mine = kid.get("/api/requests/mine").json()["requests"]
    assert [(r["title"], r["made_by"]) for r in mine] == [("The Matrix", "mia")]
    with SessionLocal() as db:
        saved = db.get(MediaRequest, got["id"])
        assert (saved.user_id, saved.made_by_id) == (kid_id, user_id(mia))

    # Already theirs: named in the answer.
    r = mia.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "for_user_id": kid_id})
    assert r.status_code == 409 and "kid has that already" in r.json()["detail"]
    # Someone else asked first: the kid joins their request.
    waiting = ask(dad, kind="movie", tmdb_id=604)
    joined = ask(mia, kind="movie", tmdb_id=604, for_user_id=kid_id)
    assert joined["id"] == waiting["id"] and joined["joined"] is True
    assert joined["status"] == "pending", "joining approves nothing"

    # Only managers, and only real profiles.
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 605, "for_user_id": user_id(dad)})
    assert r.status_code == 403
    r = mia.post("/api/requests", json={"kind": "movie", "tmdb_id": 605, "for_user_id": 9999})
    assert r.status_code == 404
    # Asking "for" yourself is just asking.
    own = ask(kid, kind="movie", tmdb_id=605, for_user_id=kid_id)
    assert (own["user"], own["made_by"], own["status"]) == ("kid", None, "pending")


def test_their_role_must_allow_it_and_their_limit_doesnt_stop_it(app, ready, fakes):
    mia = manager(app, ready)
    readers = new_role(ready, name="Readers", kinds=["book"])
    reader = person(app, ready, "reader", role_id=readers)
    r = mia.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "for_user_id": user_id(reader)})
    assert r.status_code == 403 and "reader's role can't ask for that" in r.json()["detail"]

    kid = person(app, ready)
    kid_id = user_id(kid)
    r = ready.patch(f"/api/users/{kid_id}", json={"limits": {"movie": 1}})
    assert r.status_code == 200, r.text
    ask(kid, kind="movie", tmdb_id=603)
    # The manager's request goes through, and counts.
    assert ask(mia, kind="movie", tmdb_id=604, for_user_id=kid_id)["status"] == "approved"
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 605})
    assert r.status_code == 429


# --- picking the server, profile and folder ---------------------------------------------


def test_an_admin_picks_the_server_profile_and_folder(app, ready, fakes):
    other = second(ready)
    default = servers(ready)["radarr"][0]
    # A rule would send it to the default server: a pick wins.
    rule(ready, server_id=default["id"], genres=[878], quality_profile_id=7)
    where = ready.get("/api/requests/where", params={"kind": "movie"}).json()
    assert [(s["name"], s["default"]) for s in where["servers"]] == [
        ("Radarr", True),
        ("Radarr anime", False),
    ]
    assert where["server_id"] == default["id"] and where["root_folders"] == ["/movies"]
    assert [p["id"] for p in where["quality_profiles"]] == [4, 7]
    assert (where["default_quality_profile_id"], where["default_root_folder"]) == (7, "/movies")
    picked = ready.get("/api/requests/where", params={"kind": "movie", "server_id": other["id"]}).json()
    assert picked["server_id"] == other["id"]

    got = ask(
        ready, kind="movie", tmdb_id=603, server_id=other["id"], quality_profile_id=4, root_folder="/movies"
    )
    assert got["status"] == "approved"
    (sent,) = fakes.uhd.posts("radarr", "/movie")
    assert (sent["tmdbId"], sent["qualityProfileId"], sent["rootFolderPath"]) == (603, 4, "/movies")
    assert fakes.arr.posts("radarr", "/movie") == []
    with SessionLocal() as db:
        saved = db.get(MediaRequest, got["id"])
        assert (saved.server_id, saved.server_picked) == (other["id"], True)

    # Checked against that server.
    for bad, words in (
        ({"quality_profile_id": 99}, "no such quality profile"),
        ({"root_folder": "/nope"}, "no folder /nope"),
        ({"server_id": servers(ready)["sonarr"][0]["id"]}, "isn't connected"),
    ):
        r = ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 604, **bad})
        assert r.status_code == 422 and words in r.json()["detail"], (bad, r.text)
    r = ready.post(
        "/api/requests", json={"kind": "book", "provider": "hardcover", "foreign_id": "1", "server_id": 1}
    )
    assert r.status_code == 422
    assert ready.get("/api/requests/where", params={"kind": "book"}).status_code == 422


def test_a_role_that_can_pick(app, ready, fakes):
    trusted = new_role(ready, name="Trusted", advanced=True)
    roles = {r["name"]: r for r in ready.get("/api/roles").json()["roles"]}
    assert roles["Trusted"]["advanced"] is True and roles["User"]["advanced"] is False
    fan = person(app, ready, "fan", role_id=trusted)
    assert fan.get("/api/auth/status").json()["user"]["rights"]["advanced"] is True
    assert fan.get("/api/requests/where", params={"kind": "tv"}).status_code == 200
    got = ask(fan, kind="tv", tvdb_id=81189, seasons=[1], root_folder="/anime")
    assert got["status"] == "pending", "picking doesn't approve"
    approve(ready, got["id"])
    (sent,) = fakes.arr.posts("sonarr", "/series")
    assert (sent["tvdbId"], sent["rootFolderPath"]) == (81189, "/anime")

    kid = person(app, ready)
    assert kid.get("/api/requests/where", params={"kind": "movie"}).status_code == 403
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "quality_profile_id": 4})
    assert r.status_code == 403 and "can't pick where requests go" in r.json()["detail"]
    # Asking for someone else stays with managers.
    r = fan.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "for_user_id": user_id(kid)})
    assert r.status_code == 403


def test_the_change_box_picks_the_server(app, ready, fakes):
    other = second(ready)
    default = servers(ready)["radarr"][0]
    rule(ready, name="Sci-fi", server_id=other["id"], genres=[878])
    req = ask(person(app, ready), kind="movie", tmdb_id=603)
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert [s["name"] for s in choices["servers"]] == ["Radarr", "Radarr anime"]
    assert (choices["server_id"], choices["rule"]) == (None, "Sci-fi")
    r = ready.patch(f"/api/requests/{req['id']}", json={"server_id": default["id"], "quality_profile_id": 4})
    assert r.status_code == 200, r.text
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert (choices["server_id"], choices["server"], choices["rule"]) == (default["id"], "Radarr", None)
    assert choices["quality_profile_id"] == 4
    # Back to the rules: the picks go too.
    r = ready.patch(f"/api/requests/{req['id']}", json={"server_id": None})
    assert r.status_code == 200, r.text
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert (choices["server_id"], choices["rule"], choices["quality_profile_id"]) == (None, "Sci-fi", None)
    r = ready.patch(f"/api/requests/{req['id']}", json={"server_id": servers(ready)["sonarr"][0]["id"]})
    assert r.status_code == 422
    r = ready.patch(f"/api/requests/{req['id']}", json={"server_id": default["id"]})
    assert r.status_code == 200
    approve(ready, req["id"])
    assert [m["tmdbId"] for m in fakes.arr.posts("radarr", "/movie")] == [603]
    assert fakes.uhd.posts("radarr", "/movie") == []
