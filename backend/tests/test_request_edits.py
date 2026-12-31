"""Changing a request while it waits, request managers, and auto-approve
per kind."""

import pytest

from .conftest import make_user, sign_in
from .test_requests import arr, connect, person, ready  # noqa: F401  (fixtures)


def users(admin) -> dict[str, dict]:
    return {u["username"]: u for u in admin.get("/api/users").json()}


# --- changing seasons, profile and folder ------------------------------------------------


def test_the_person_who_asked_changes_the_seasons_while_it_waits(app, ready, arr):
    arr.have_show(81189, {1: True})
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]}).json()
    assert req["editable"] is True
    choices = kid.get(f"/api/requests/{req['id']}/edit").json()
    assert [(s["number"], s["chosen"], s["free"]) for s in choices["seasons"]] == [
        (1, False, False),
        (2, True, True),
        (3, False, True),
    ]
    # Profiles and folders are for admins and request managers.
    assert "quality_profiles" not in choices and choices["quality_profile_id"] is None
    r = kid.patch(f"/api/requests/{req['id']}", json={"seasons": [2, 3]})
    assert r.status_code == 200, r.text
    assert r.json()["seasons"] == [2, 3]
    assert kid.get("/api/requests/limits").json()[1]["used"] == 2
    assert kid.patch(f"/api/requests/{req['id']}", json={"seasons": [1]}).status_code == 409
    assert kid.patch(f"/api/requests/{req['id']}", json={"seasons": [9]}).status_code == 422
    assert kid.patch(f"/api/requests/{req['id']}", json={"seasons": []}).status_code == 422
    r = kid.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 4})
    assert r.status_code == 403


def test_seasons_someone_else_asked_for_cant_be_taken(app, ready, arr):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    mine = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    sam.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    r = kid.patch(f"/api/requests/{mine['id']}", json={"seasons": [1, 2]})
    assert r.status_code == 409
    assert "someone else asked for it" in r.json()["detail"]


def test_more_seasons_count_against_the_limit(app, ready, arr):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"tv": 2}})
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    assert kid.patch(f"/api/requests/{req['id']}", json={"seasons": [1, 2]}).status_code == 200
    r = kid.patch(f"/api/requests/{req['id']}", json={"seasons": [1, 2, 3]})
    assert r.status_code == 429
    # An admin can go past it: their call.
    assert ready.patch(f"/api/requests/{req['id']}", json={"seasons": [1, 2, 3]}).status_code == 200


def test_only_waiting_requests_of_your_own_can_change(app, ready, arr):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    req = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    movie = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    # Someone else's: as if it weren't there.
    assert sam.patch(f"/api/requests/{req['id']}", json={"seasons": [1, 2]}).status_code == 404
    assert sam.get(f"/api/requests/{req['id']}/edit").status_code == 404
    # A movie has nothing for its asker to change.
    assert movie["editable"] is False
    assert kid.get(f"/api/requests/{movie['id']}/edit").status_code == 409
    ready.post(f"/api/requests/{req['id']}/approve")
    r = kid.patch(f"/api/requests/{req['id']}", json={"seasons": [1, 2]})
    assert r.status_code == 409


def test_an_admin_picks_the_profile_and_folder_for_one_request(app, ready, arr):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 121361, "seasons": [2]}).json()
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert choices["quality_profiles"] == [{"id": 4, "name": "HD-1080p"}, {"id": 7, "name": "Space saver"}]
    assert choices["root_folders"] == ["/tv", "/anime"]
    assert (choices["default_quality_profile_id"], choices["default_root_folder"]) == (7, "/tv")
    assert ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 99}).status_code == 422
    assert ready.patch(f"/api/requests/{req['id']}", json={"root_folder": "/nope"}).status_code == 422
    r = ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 4, "root_folder": "/anime"})
    assert (r.json()["quality_profile_id"], r.json()["root_folder"]) == (4, "/anime")
    # The person who asked doesn't see them.
    assert kid.get(f"/api/requests/{req['id']}").json()["root_folder"] is None
    ready.post(f"/api/requests/{req['id']}/approve")
    [added] = arr.posts("sonarr", "/series")
    assert added["rootFolderPath"] == "/anime" and added["qualityProfileId"] == 4


def test_back_to_the_settings_profile(app, ready, arr):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 4})
    r = ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": None})
    assert r.json()["quality_profile_id"] is None
    ready.post(f"/api/requests/{req['id']}/approve")
    [added] = arr.posts("radarr", "/movie")
    assert added["qualityProfileId"] == 7 and added["rootFolderPath"] == "/movies"


def test_a_failed_request_can_change_before_sending_again(app, ready, arr):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    arr.down = True
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "failed"
    arr.down = False
    assert ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 4}).status_code == 200
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    assert arr.posts("radarr", "/movie")[-1]["qualityProfileId"] == 4


# --- request managers -------------------------------------------------------------------


@pytest.fixture
def manager(app, ready):
    make_user(ready, "mia", "mia password 1", must_change_password=False, role="manager")
    return sign_in(app, "mia", "mia password 1")


def test_a_request_manager_approves_declines_and_changes_requests(app, ready, arr, manager):
    me = manager.get("/api/auth/status").json()["user"]
    assert (me["role"], me["is_admin"], me["can_manage"]) == ("manager", False, True)
    kid = person(app, ready)
    one = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    two = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    listed = manager.get("/api/requests", params={"status": "pending"}).json()
    assert {r["id"] for r in listed} == {one["id"], two["id"]}
    assert listed[0]["user"] == "kid"
    assert (
        manager.patch(
            f"/api/requests/{two['id']}", json={"seasons": [1, 2], "root_folder": "/anime"}
        ).status_code
        == 200
    )
    assert manager.post(f"/api/requests/{one['id']}/approve").json()["status"] == "approved"
    r = manager.post(f"/api/requests/{two['id']}/decline", json={"reason": "Later"})
    assert r.json()["status"] == "declined"
    # Told like any decision.
    titles = [a["title"] for a in kid.get("/api/alerts").json()["alerts"]]
    assert "Approved: The Matrix (1999)" in titles


def test_a_request_manager_isnt_an_admin(app, ready, arr, manager):
    for path in (
        "/api/users",
        "/api/settings/services",
        "/api/settings/backups",
        "/api/system/info",
        "/api/settings/webhooks",
        "/api/problems/files",
    ):
        assert manager.get(path).status_code in (403, 404, 405), path
    assert manager.post("/api/settings/apps", json={"name": "x"}).status_code == 403


def test_request_managers_hear_about_new_requests(app, ready, arr, manager):
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert [a["title"] for a in manager.get("/api/alerts").json()["alerts"]] == [
        "New request: The Matrix (1999)"
    ]
    events = {c["event"] for c in manager.get("/api/account/alerts").json()["choices"]}
    assert {"request_new", "request_failed"} <= events and "problem_new" not in events


def test_a_request_managers_own_requests_approve_themselves(app, ready, arr, manager):
    r = manager.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.json()["status"] == "approved"


# --- auto-approve per kind ----------------------------------------------------------------


def test_auto_approve_for_some_kinds_only(app, ready, arr):
    make_user(ready, "kid", "kid password 1", must_change_password=False, auto_approve_kinds=["tv"])
    kid = sign_in(app, "kid", "kid password 1")
    assert users(ready)["kid"]["auto_approve_kinds"] == ["tv"]
    assert users(ready)["kid"]["auto_approve"] is False
    tv = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    movie = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert (tv["status"], movie["status"]) == ("approved", "pending")


def test_changing_auto_approve_kinds(app, ready, arr):
    make_user(ready, "kid", "kid password 1", must_change_password=False)
    kid_id = users(ready)["kid"]["id"]
    r = ready.patch(f"/api/users/{kid_id}", json={"auto_approve_kinds": ["movie", "book", "nope"]})
    assert r.status_code == 422
    r = ready.patch(f"/api/users/{kid_id}", json={"auto_approve_kinds": ["book", "movie"]})
    assert r.json()["auto_approve_kinds"] == ["movie", "book"]
    # The old switch still means every kind or none.
    r = ready.patch(f"/api/users/{kid_id}", json={"auto_approve": True})
    assert r.json()["auto_approve_kinds"] == [
        "movie",
        "tv",
        "book",
        "game",
        "comic",
        "music",
        "manga",
        "magazine",
        "podcast",
        "youtube",
        "subtitles",
    ]
    assert r.json()["auto_approve"] is True
    r = ready.patch(f"/api/users/{kid_id}", json={"auto_approve": False})
    assert r.json()["auto_approve_kinds"] == []


def test_the_role_can_be_manager(app, ready, arr):
    make_user(ready, "kid", "kid password 1", must_change_password=False)
    kid_id = users(ready)["kid"]["id"]
    r = ready.patch(f"/api/users/{kid_id}", json={"role": "manager"})
    assert r.json()["role"] == "manager" and r.json()["can_manage"] is True
    assert ready.patch(f"/api/users/{kid_id}", json={"role": "boss"}).status_code == 422
