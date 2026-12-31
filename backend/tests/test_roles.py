"""Roles an admin can change and add to (services/roles.py, api/roles.py):
which kinds a role sees, what approves itself, its limits, and the
switches for approving, seeing everyone's requests, problem reports,
better copies, No longer needed and Watch as you go."""

from pathlib import Path

import pytest
from sqlalchemy import text

from requestarr import migrations
from requestarr.db import SessionLocal
from requestarr.models import User
from requestarr.services import along, backups

from . import test_migrations, test_tracking
from .conftest import make_user, sign_in

fakes = test_tracking.fakes
ready = test_tracking.ready


def roles_of(admin) -> dict[str, dict]:
    r = admin.get("/api/roles")
    assert r.status_code == 200, r.text
    return {role["name"]: role for role in r.json()["roles"]}


def make_role(admin, name="Kids", **changes) -> dict:
    r = admin.post("/api/roles", json={"name": name, **changes})
    assert r.status_code == 201, r.text
    return r.json()


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def me(client) -> dict:
    return client.get("/api/auth/status").json()


# --- the starting roles ------------------------------------------------------------------


def test_every_server_starts_with_two_roles(app, ready, fakes):
    got = roles_of(ready)
    assert list(got) == ["Request manager", "User"]
    manager, user = got["Request manager"], got["User"]
    assert manager["starter"] and user["starter"]
    assert (manager["approve"], manager["see_others"]) == (True, True)
    assert (user["approve"], user["see_others"]) == (False, False)
    for role in (manager, user):
        assert role["kinds"] == [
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
        assert all(role[k] for k in ("report", "better", "free", "along"))
        assert not any(role[k] for k in ("problems", "users", "settings"))
        assert role["limits"] == dict.fromkeys(
            [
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
            ],
            None,
        )
    # The editor offers only the kinds that are set up.
    assert ready.get("/api/roles").json()["kinds"] == me(ready)["kinds"]
    kid = person(app, ready)
    assert kid.get("/api/roles").status_code == 403
    assert roles_of(ready)["User"]["profiles"] == 1


def test_new_profiles_get_a_role(app, ready, fakes):
    kid = make_user(ready, "kid", "kid password 1")
    assert (kid["role"], kid["role_name"], kid["can_manage"]) == ("user", "User", False)
    mia = make_user(ready, "mia", "mia password 1", role="manager")
    assert (mia["role"], mia["role_name"], mia["can_manage"]) == ("manager", "Request manager", True)
    kids = make_role(ready)
    sam = make_user(ready, "sam", "sam password 1", role_id=kids["id"])
    assert (sam["role_id"], sam["role_name"], sam["role"]) == (kids["id"], "Kids", "user")
    boss = make_user(ready, "boss2", "boss password 1", role="admin")
    assert (boss["role"], boss["role_id"], boss["role_name"]) == ("admin", None, "Admin")
    r = ready.post("/api/users", json={"username": "xavier", "password": "xavier password 1", "role_id": 999})
    assert r.status_code == 404


def test_changing_a_profiles_role(app, ready, fakes):
    kid = make_user(ready, "kid", "kid password 1")
    kids = make_role(ready)
    r = ready.patch(f"/api/users/{kid['id']}", json={"role_id": kids["id"]})
    assert r.json()["role_name"] == "Kids"
    r = ready.patch(f"/api/users/{kid['id']}", json={"role": "manager"})
    assert (r.json()["role_name"], r.json()["can_manage"]) == ("Request manager", True)
    r = ready.patch(f"/api/users/{kid['id']}", json={"role": "admin"})
    assert r.json()["is_admin"] is True
    r = ready.patch(f"/api/users/{kid['id']}", json={"role_id": kids["id"]})
    assert r.json()["role_name"] == "Kids"
    # The last admin can't be given a role.
    r = ready.patch("/api/users/1", json={"role_id": kids["id"]})
    assert (r.status_code, r.json()["detail"]) == (409, "There has to be at least one admin.")


# --- what a role allows ---------------------------------------------------------------------


def test_kinds_a_role_cant_ask_for_are_hidden_and_refused(app, ready, fakes):
    kids = make_role(ready, kinds=["movie"], report=False)
    kid = person(app, ready, role_id=kids["id"])
    status = me(kid)
    assert status["kinds"] == ["movie"]
    assert status["user"]["role_kinds"] == ["movie"] and status["user"]["rights"]["report"] is False
    assert kid.get("/api/search", params={"kind": "tv", "q": "breaking"}).status_code == 403
    assert kid.get("/api/search", params={"kind": "movie", "q": "matrix"}).status_code == 200
    assert kid.get("/api/search", params={"kind": "person", "q": "keanu"}).status_code != 403
    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for TV shows.")
    r = kid.post("/api/problems", json={"type": "other", "kind": "movie", "tmdb_id": 603, "note": "Bad"})
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't report problems. Ask an admin.")
    # The other kinds are kept as they were for when their app is set up.
    ready.patch(f"/api/roles/{kids['id']}", json={"kinds": ["movie", "tv"]})
    assert me(kid)["kinds"] == ["movie", "tv"]


def test_discover_leaves_out_what_a_role_cant_ask_for(app, ready, fakes, monkeypatch):
    rows = {"rows": [{"id": "trending-movie", "kind": "movie", "items": []},
                     {"id": "trending-tv", "kind": "tv", "items": []}]}  # fmt: skip
    from requestarr.api import requests as requests_api

    monkeypatch.setattr(
        requests_api, "discover_rows", lambda db, kind, row, place=None: {**rows, "rows": list(rows["rows"])}
    )
    kids = make_role(ready, kinds=["tv"])
    kid = person(app, ready, role_id=kids["id"])
    assert [r["id"] for r in kid.get("/api/discover").json()["rows"]] == ["trending-tv"]
    assert [r["id"] for r in ready.get("/api/discover").json()["rows"]] == ["trending-movie", "trending-tv"]


def test_a_roles_auto_approve_and_a_profiles_own(app, ready, fakes):
    family = make_role(ready, "Family", auto_kinds=["movie"])
    kid = person(app, ready, role_id=family["id"])
    assert test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 603})["status"] == "approved"
    assert test_tracking.ask(kid, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})["status"] == "pending"
    # The profile's own pick wins, even an empty one; null goes back to the role's.
    r = ready.patch("/api/users/2", json={"auto_approve_kinds": []})
    assert (r.json()["auto_approve_kinds"], r.json()["auto_approve_own"]) == ([], True)
    assert test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 604})["status"] == "pending"
    r = ready.patch("/api/users/2", json={"auto_approve_kinds": None})
    assert (r.json()["auto_approve_kinds"], r.json()["auto_approve_own"]) == (["movie"], False)


def test_a_roles_limits_then_a_profiles_own(app, ready, fakes):
    kids = make_role(ready, limits={"movie": 1})
    kid = person(app, ready, role_id=kids["id"])
    assert kid.get("/api/auth/status").json()["user"]["role_limits"]["movie"] == 1
    test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 603})
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604})
    assert r.status_code == 429
    ready.patch("/api/users/2", json={"limits": {"movie": 3}})
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201


def test_a_role_that_approves(app, ready, fakes):
    helpers = make_role(ready, "Helpers", approve=True)
    kid = person(app, ready)
    sam = person(app, ready, "sam", role_id=helpers["id"])
    req = test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 603})
    assert me(sam)["user"]["can_manage"] is True and me(sam)["user"]["role"] == "manager"
    assert sam.post(f"/api/requests/{req['id']}/approve").status_code == 200
    # Request managers get the new-request alert; so does this role.
    test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 604})
    assert any(a["event"] == "request_new" for a in sam.get("/api/alerts").json()["alerts"])


def test_seeing_everyones_requests(app, ready, fakes):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    test_tracking.ask(kid, {"kind": "movie", "tmdb_id": 603})
    r = sam.get("/api/requests/mine", params={"whose": "everyone"})
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can see only its own requests.")
    assert sam.get("/api/requests").json() == []
    friends = make_role(ready, "Friends", see_others=True)
    ready.patch("/api/users/3", json={"role_id": friends["id"]})
    page = sam.get("/api/requests/mine", params={"whose": "everyone"}).json()
    assert (page["total"], page["requests"][0]["user"]) == (1, "kid")
    assert [r["user"] for r in sam.get("/api/requests").json()] == ["kid"]
    assert sam.get("/api/requests/mine").json()["total"] == 0
    # Seeing isn't deciding.
    assert sam.post(f"/api/requests/{page['requests'][0]['id']}/approve").status_code == 403


def test_better_copies_no_longer_needed_and_watch_as_you_go_can_be_off(app, ready, fakes, monkeypatch):
    plain = make_role(ready, "Plain", better=False, free=False, along=False)
    kid = person(app, ready, role_id=plain["id"])
    fakes.arr.have_movie(603, has_file=True)
    r = kid.post("/api/requests/better", json={"kind": "movie", "tmdb_id": 603, "reason": "quality"})
    assert (r.status_code, r.json()["detail"]) == (
        403,
        "Your account can't ask for better copies. Ask an admin.",
    )
    r = kid.post("/api/free-ups", json={"kind": "movie", "tmdb_id": 603})
    assert (r.status_code, r.json()["detail"]) == (
        403,
        "Your account can't say what's no longer needed. Ask an admin.",
    )
    monkeypatch.setattr(along.media, "ready", lambda kind, cfg: True)
    with SessionLocal() as db:
        user = db.get(User, 2)
        assert along.available(db, user) is False
    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 72368, "seasons": [], "along": True})
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't use Watch as you go.")


# --- changing the roles -------------------------------------------------------------------


def test_names_and_removing(app, ready, fakes):
    kids = make_role(ready)
    assert ready.post("/api/roles", json={"name": " kids "}).status_code == 409
    assert ready.post("/api/roles", json={"name": "admin"}).status_code == 409
    assert ready.post("/api/roles", json={"name": "  "}).status_code == 422
    assert (
        ready.patch(f"/api/roles/{kids['id']}", json={"name": "Little ones"}).json()["name"] == "Little ones"
    )
    starters = roles_of(ready)
    r = ready.delete(f"/api/roles/{starters['User']['id']}")
    assert (r.status_code, r.json()["detail"]) == (
        409,
        "User is a starting role: change it, but it can't be removed.",
    )
    make_user(ready, "kid", "kid password 1", role_id=kids["id"])
    r = ready.delete(f"/api/roles/{kids['id']}")
    assert (r.status_code, r.json()["detail"]) == (
        409, "1 user has the Little ones role. Give them another role first.",
    )  # fmt: skip
    ready.patch("/api/users/2", json={"role": "user"})
    assert ready.delete(f"/api/roles/{kids['id']}").status_code == 204
    assert list(roles_of(ready)) == ["Request manager", "User"]


def test_the_starting_user_role_can_change(app, ready, fakes):
    kid = person(app, ready)
    user_role = roles_of(ready)["User"]
    ready.patch(f"/api/roles/{user_role['id']}", json={"kinds": ["movie"], "report": False})
    assert me(kid)["kinds"] == ["movie"] and me(kid)["user"]["rights"]["report"] is False


# --- upgrading ---------------------------------------------------------------------------


def _at(engine, version: int) -> None:
    with engine.connect() as conn:
        start = migrations.current_version(conn)
    for number in range(start + 1, version + 1):
        with engine.begin() as conn:
            migrations.STEPS[number - 1](conn)
            migrations._set_version(conn, number)


def test_old_roles_become_the_starting_ones(tmp_path):
    eng = test_migrations._engine(test_migrations._from_090(tmp_path))
    _at(eng, 10)
    with eng.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, username_key, username, password_hash, role, is_active, must_change_password,"
            " auto_approve, session_epoch, created_at, limit_tv) VALUES"
            " (3, 'mia', 'Mia', 'x', 'manager', 1, 0, 0, 7, '2026-12-20 18:30:00', 2)"
        ))  # fmt: skip
    assert migrations.needs_upgrade(eng)
    migrations.upgrade(eng)
    assert not migrations.needs_upgrade(eng)
    with eng.connect() as conn:
        ids = dict(conn.execute(text("SELECT key, id FROM roles")).all())
        got = {name: tuple(row) for name, *row in conn.execute(text(
            "SELECT username_key, role, role_id, auto_approve_kinds, limit_movie, limit_tv FROM users"
        ))}  # fmt: skip
    assert got["boss"][:2] == ("admin", None)
    # The kid keeps their own auto-approve (every kind, so music too) and movie limit, ahead of the role's.
    assert got["kid"] == (
        "user",
        ids["user"],
        "movie,tv,book,game,comic,music,manga,magazine,podcast,youtube",
        5,
        None,
    )
    assert got["mia"] == ("user", ids["manager"], None, None, 2)


def test_upgrading_backs_up_first(tmp_path, monkeypatch):
    path: Path = test_migrations._from_090(tmp_path)
    eng = test_migrations._engine(path)
    made = []
    monkeypatch.setattr(backups, "make", lambda kind: made.append(kind) or {"name": "x.zip"})
    from requestarr import db as db_module

    monkeypatch.setattr(db_module, "engine", eng)
    db_module.init_db()
    assert made == ["before-upgrade"]
    db_module.init_db()
    assert made == ["before-upgrade"]  # nothing to upgrade the second time


def test_a_failed_backup_stops_the_upgrade(tmp_path, monkeypatch):
    eng = test_migrations._engine(test_migrations._from_090(tmp_path))

    def broken(kind):
        raise OSError("disk full")

    monkeypatch.setattr(backups, "make", broken)
    from requestarr import db as db_module

    monkeypatch.setattr(db_module, "engine", eng)
    with pytest.raises(OSError):
        db_module.init_db()
    with eng.connect() as conn:
        assert migrations.current_version(conn) == 0


# --- parts of an admin's work ------------------------------------------------------------


def test_a_role_that_handles_problem_reports(app, ready, fakes):
    fakes.arr.have_movie(603)
    fixers = make_role(ready, "Fixers", problems=True)
    fixer = person(app, ready, "fixer", role_id=fixers["id"])
    kid = person(app, ready)
    assert me(fixer)["user"]["rights"]["problems"] is True
    assert "problem_new" in {c["event"] for c in fixer.get("/api/account/alerts").json()["choices"]}
    p = kid.post("/api/problems", json={"type": "subtitles", "kind": "movie", "tmdb_id": 603}).json()
    # They hear about it, see everyone's reports and move them on; the reporter can't.
    assert fixer.get("/api/alerts").json()["alerts"][0]["title"] == "Problem: The Matrix"
    assert [x["id"] for x in fixer.get("/api/problems").json()] == [p["id"]]
    r = fixer.post(f"/api/problems/{p['id']}/status", json={"status": "working", "note": "On it"})
    assert r.status_code == 200, r.text
    assert kid.post(f"/api/problems/{p['id']}/status", json={"status": "fixed"}).status_code == 403
    # Still no Settings or Profiles.
    assert fixer.get("/api/settings/limits").status_code == 403
    assert fixer.get("/api/users").status_code == 403


def test_a_role_that_manages_profiles(app, ready, fakes):
    helpers = make_role(ready, "Helpers", users=True, approve=True, see_others=True)
    kids = make_role(ready, "Kids")
    bosses = make_role(ready, "Bosses", users=True, settings=True)
    helper = person(app, ready, "helper", role_id=helpers["id"])
    other_admin = make_user(ready, "boss2", "boss password 1", role="admin")
    # It sees every role, and which ones it may give.
    got = {r["name"]: r["givable"] for r in helper.get("/api/roles").json()["roles"]}
    assert got == {"Request manager": True, "User": True, "Bosses": False, "Helpers": True, "Kids": True}
    made = helper.post(
        "/api/users", json={"username": "newkid", "password": "newkid password 1", "role_id": kids["id"]}
    )
    assert made.status_code == 201, made.text
    kid_id = made.json()["id"]
    assert helper.patch(f"/api/users/{kid_id}", json={"limits": {"movie": 2}}).status_code == 200
    assert (
        helper.post(f"/api/users/{kid_id}/password", json={"password": "another password 9"}).status_code
        == 200
    )
    # Never more than its own, never an admin, never an admin's profile, never its own.
    r = helper.patch(f"/api/users/{kid_id}", json={"role_id": bosses["id"]})
    assert (r.status_code, r.json()["detail"]) == (
        403,
        "You can't give the Bosses role: it can do more than yours.",
    )
    r = helper.patch(f"/api/users/{kid_id}", json={"role": "admin"})
    assert (r.status_code, r.json()["detail"]) == (403, "Only admins can make admins.")
    r = helper.post(
        "/api/users", json={"username": "sneaky", "password": "sneaky password 1", "role": "admin"}
    )
    assert r.status_code == 403
    assert helper.patch(f"/api/users/{other_admin['id']}", json={"is_active": False}).status_code == 403
    assert (
        helper.post(
            f"/api/users/{other_admin['id']}/password", json={"password": "taken over 123"}
        ).status_code
        == 403
    )
    assert helper.delete(f"/api/users/{other_admin['id']}").status_code == 403
    helper_id = me(helper)["user"]["id"]
    assert helper.patch(f"/api/users/{helper_id}", json={"limits": {"movie": 99}}).status_code == 403
    # Roles themselves stay with admins.
    assert helper.patch(f"/api/roles/{kids['id']}", json={"report": False}).status_code == 403
    assert helper.post("/api/roles", json={"name": "Mine"}).status_code == 403
    assert helper.delete(f"/api/users/{kid_id}").status_code == 204


def test_a_role_that_changes_settings(app, ready, fakes):
    tinkerers = make_role(ready, "Tinkerers", settings=True)
    tinkerer = person(app, ready, "tink", role_id=tinkerers["id"])
    assert tinkerer.get("/api/settings/limits").status_code == 200
    assert tinkerer.get("/api/settings/services").status_code == 200
    assert tinkerer.get("/api/settings/webhooks").status_code == 200
    r = tinkerer.put("/api/settings/limits", json={"days": 7, "defaults": {"movie": 3}})
    assert r.status_code == 200, r.text
    # Not the parts that make keys, hold every key, or hand out roles.
    for path in (
        "/api/settings/apps",
        "/api/settings/backups",
        "/api/roles",
        "/api/settings/media",
        "/api/users",
    ):
        assert tinkerer.get(path).status_code == 403, path
