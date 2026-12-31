from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text

from requestarr import limits
from requestarr.db import Base, SessionLocal, engine, init_db
from requestarr.models import ROLE_ADMIN, STATUS_DECLINED, MediaRequest, User

from .conftest import make_user, sign_in

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


def _user(db, name="kid", role="user", **own) -> User:
    u = User(username=name, username_key=name, password_hash="x", role=role)
    for kind, value in own.items():
        u.set_own_limit(kind, value)
    db.add(u)
    db.commit()
    return u


def _req(db, user, kind="movie", *, ago=timedelta(hours=1), units=1, status="pending"):
    db.add(
        MediaRequest(user_id=user.id, kind=kind, title="x", units=units, status=status, created_at=NOW - ago)
    )
    db.commit()


# --- the rules ---------------------------------------------------------------


def test_no_limit_until_one_is_set(db):
    u = _user(db)
    for _ in range(50):
        _req(db, u)
    limits.check(db, u, "movie", now=NOW)
    st = limits.status_for(db, u, "movie", now=NOW)
    assert st["limit"] is None and st["remaining"] is None and st["used"] == 50


def test_server_default_applies_and_a_profile_can_have_its_own(db):
    limits.set_policy(db, 7, {"movie": 2, "game": 5})
    kid = _user(db, "kid")
    teen = _user(db, "teen", movie=4)
    _req(db, kid)
    _req(db, kid)
    _req(db, teen)
    _req(db, teen)
    with pytest.raises(limits.LimitReached):
        limits.check(db, kid, "movie", now=NOW)
    limits.check(db, teen, "movie", now=NOW)
    assert limits.status_for(db, teen, "movie", now=NOW)["remaining"] == 2
    assert limits.status_for(db, kid, "game", now=NOW)["limit"] == 5
    assert limits.status_for(db, kid, "tv", now=NOW)["limit"] is None


def test_zero_means_that_kind_cant_be_requested(db):
    u = _user(db, game=0)
    with pytest.raises(limits.LimitReached, match="isn't set up to request games"):
        limits.check(db, u, "game", now=NOW)
    limits.check(db, u, "movie", now=NOW)


def test_admins_have_no_limit(db):
    limits.set_policy(db, 7, {"movie": 0})
    boss = _user(db, "boss", role=ROLE_ADMIN, movie=0)
    limits.check(db, boss, "movie", now=NOW)
    assert limits.status_for(db, boss, "movie", now=NOW)["limit"] is None


def test_only_the_window_counts_and_declined_requests_dont(db):
    limits.set_policy(db, 7, {"movie": 2})
    u = _user(db)
    _req(db, u, ago=timedelta(days=8))  # too old
    _req(db, u, status=STATUS_DECLINED)  # declined
    _req(db, u, ago=timedelta(days=2))
    assert limits.status_for(db, u, "movie", now=NOW)["used"] == 1
    limits.check(db, u, "movie", now=NOW)


def test_tv_counts_seasons(db):
    limits.set_policy(db, 7, {"tv": 3})
    u = _user(db)
    _req(db, u, "tv", units=2)
    limits.check(db, u, "tv", 1, now=NOW)
    with pytest.raises(limits.LimitReached, match="That's 2 TV seasons, but you have 1 of your 3"):
        limits.check(db, u, "tv", 2, now=NOW)


def test_says_when_the_next_request_frees_up(db):
    limits.set_policy(db, 7, {"book": 1})
    u = _user(db)
    _req(db, u, "book", ago=timedelta(days=3))
    st = limits.status_for(db, u, "book", now=NOW)
    assert st["remaining"] == 0
    assert datetime.fromisoformat(st["next_free_at"]) == NOW - timedelta(days=3) + timedelta(days=7)
    with pytest.raises(
        limits.LimitReached, match=r"used your 1 book for the last 7 days\. The next one frees up"
    ):
        limits.check(db, u, "book", now=NOW)


def test_window_defaults_to_a_week_and_unknown_kinds_are_refused(db):
    assert limits.get_policy(db) == {
        "days": 7,
        "defaults": {
            "movie": None,
            "tv": None,
            "book": None,
            "game": None,
            "comic": None,
            "music": None,
            "manga": None,
            "magazine": None,
            "podcast": None,
            "youtube": None,
            "subtitles": None,
        },
        "better_per_day": 3,
    }
    with pytest.raises(ValueError):
        limits.check(db, _user(db), "radio", now=NOW)


# --- the API -----------------------------------------------------------------


def test_admin_sets_server_defaults(admin_client):
    r = admin_client.put("/api/settings/limits", json={"days": 14, "defaults": {"movie": 10, "tv": 5}})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "days": 14,
        "defaults": {
            "movie": 10,
            "tv": 5,
            "book": None,
            "game": None,
            "comic": None,
            "music": None,
            "manga": None,
            "magazine": None,
            "podcast": None,
            "youtube": None,
            "subtitles": None,
        },
        "better_per_day": 3,
    }
    # Kinds left out keep their value; null clears one.
    r = admin_client.put("/api/settings/limits", json={"days": 7, "defaults": {"tv": None}})
    assert r.json()["defaults"] == {
        "movie": 10,
        "tv": None,
        "book": None,
        "game": None,
        "comic": None,
        "music": None,
        "manga": None,
        "magazine": None,
        "podcast": None,
        "youtube": None,
        "subtitles": None,
    }
    assert admin_client.get("/api/settings/limits").json()["days"] == 7


@pytest.mark.parametrize(
    "body",
    [
        {"days": 0},
        {"days": 400},
        {"days": 7, "defaults": {"movie": -1}},
        {"days": 7, "defaults": {"radio": 1}},
    ],
)
def test_server_defaults_are_checked(admin_client, body):
    assert admin_client.put("/api/settings/limits", json=body).status_code == 422


def test_only_admins_see_or_change_server_limits(app, admin_client):
    make_user(admin_client, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/limits").status_code == 403
    assert kid.put("/api/settings/limits", json={"days": 7}).status_code == 403


def test_profile_limits_are_set_changed_and_cleared(admin_client):
    u = make_user(admin_client, "kid", "kid password 1", limits={"movie": 3, "game": 0})
    assert u["limits"] == {
        "movie": 3,
        "tv": None,
        "book": None,
        "game": 0,
        "comic": None,
        "music": None,
        "manga": None,
        "magazine": None,
        "podcast": None,
        "youtube": None,
        "subtitles": None,
    }
    r = admin_client.patch(f"/api/users/{u['id']}", json={"limits": {"movie": None, "book": 2}})
    assert r.status_code == 200, r.text
    assert r.json()["limits"] == {
        "movie": None,
        "tv": None,
        "book": 2,
        "game": 0,
        "comic": None,
        "music": None,
        "manga": None,
        "magazine": None,
        "podcast": None,
        "youtube": None,
        "subtitles": None,
    }
    assert admin_client.patch(f"/api/users/{u['id']}", json={"limits": {"tv": -2}}).status_code == 422


def test_people_see_what_they_have_left(app, admin_client):
    admin_client.put("/api/settings/limits", json={"days": 7, "defaults": {"movie": 10}})
    u = make_user(admin_client, "kid", "kid password 1", must_change_password=False, limits={"game": 0})
    kid = sign_in(app, "kid", "kid password 1")
    mine = {row["kind"]: row for row in kid.get("/api/requests/limits").json()}
    assert mine["movie"]["limit"] == 10 and mine["movie"]["remaining"] == 10
    assert mine["game"]["limit"] == 0
    assert mine["tv"]["limit"] is None
    seen_by_admin = {row["kind"]: row for row in admin_client.get(f"/api/users/{u['id']}/limits").json()}
    assert seen_by_admin == mine
    assert kid.get(f"/api/users/{u['id']}/limits").status_code == 403
    # Admins have no limit.
    assert all(row["limit"] is None for row in admin_client.get("/api/requests/limits").json())


def test_removing_a_profile_keeps_its_requests(app, admin_client):
    u = make_user(admin_client, "kid", "kid password 1")
    with SessionLocal() as s:
        s.add(MediaRequest(user_id=u["id"], kind="movie", title="Up"))
        s.commit()
    assert admin_client.delete(f"/api/users/{u['id']}").status_code == 204
    with SessionLocal() as s:
        req = s.query(MediaRequest).one()
        assert req.user_id is None and req.title == "Up"


# --- older installs ------------------------------------------------------------


def test_an_older_database_gets_the_limit_columns():
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, username_key VARCHAR(64) UNIQUE, "
                "username VARCHAR(64), display_name VARCHAR(128), password_hash VARCHAR(255), "
                "role VARCHAR(16), is_active BOOLEAN, must_change_password BOOLEAN, auto_approve BOOLEAN, "
                "session_epoch INTEGER, created_at DATETIME, last_login_at DATETIME, password_changed_at DATETIME)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, username_key, username, password_hash, role) VALUES (1, 'a', 'a', 'x', 'user')"
            )
        )
        # From before schema versions were kept.
        conn.exec_driver_sql("PRAGMA user_version = 0")
    init_db()
    cols = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"limit_movie", "limit_tv", "limit_book", "limit_game"} <= cols
    assert inspect(engine).has_table("requests")
    with SessionLocal() as s:
        assert s.get(User, 1).own_limit("movie") is None
