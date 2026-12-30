"""Step 8: copying Ombi's users and open requests through Ombi's API."""

import logging
import time
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, User
from requestarr.services import config, ombi
from requestarr.services.words import say

from . import fake_tmdb
from .conftest import client_for, make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr
from .fake_tmdb import TMDB_KEY, FakeTmdb

OMBI_URL = "http://ombi.test:3579"
OMBI_KEY = "oooooooooooooooooooooooo"
ROLES = ("Admin", "AutoApproveMovie", "AutoApproveTv", "Disabled", "RequestMovie", "RequestTv", "PowerUser")


def _pascal(value):
    if isinstance(value, dict):
        return {k[:1].upper() + k[1:]: _pascal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_pascal(v) for v in value]
    return value


class FakeOmbi:
    """Ombi 4's API, as much as Requestarr reads. Answers in camelCase, or
    PascalCase when asked."""

    def __init__(self, *, users=(), roles=(), movies=(), shows=(), albums=0, pascal=False):
        self.users, self.roles, self.movies, self.shows = users, roles, movies, shows
        self.albums, self.pascal = albums, pascal
        self.methods: set[str] = set()
        self.down = False
        self.not_ombi = False

    def user_json(self, u):
        mine = {role for uid, role in self.roles if uid == u["id"]}
        return {
            "id": u["id"],
            "userName": u["name"],
            "alias": u.get("alias"),
            "emailAddress": u.get("email"),
            "claims": [{"value": r, "enabled": r in mine} for r in ROLES],
            "password": None,
            "hasLoggedIn": True,
            "userType": 1,
            "movieRequestLimit": u.get("limit", 0),
            "episodeRequestLimit": 0,
        }

    def movie_json(self, m):
        return {
            "id": m["id"],
            "title": m["title"],
            "approved": bool(m.get("approved")),
            "available": bool(m.get("available")),
            "denied": m.get("denied"),
            "requestedDate": m.get("at", "2026-11-02T18:22:05.1234567Z"),
            "requestedUserId": m["user"],
            # Ombi sends the whole user with each request; it must be dropped.
            "requestedUser": {"userName": "someone", "passwordHash": "ombi-hash"},
            "theMovieDbId": m["tmdb"],
            "imdbId": m.get("imdb"),
            "posterPath": m.get("poster"),
            "releaseDate": m.get("released", "1999-03-31T00:00:00Z"),
            "has4KRequest": bool(m.get("four_k")),
            "is4kRequest": bool(m.get("four_k")),
        }

    def tv_json(self):
        parents: dict = {}
        for s in self.shows:
            parent = parents.setdefault(
                s["parent"],
                {
                    "id": s["parent"],
                    "tvDbId": s.get("tvdb", 0),
                    "externalProviderId": s.get("tmdb", 0),
                    "imdbId": s.get("imdb"),
                    "title": s["title"],
                    "posterPath": s.get("poster"),
                    "releaseDate": s.get("released", "2008-01-20T00:00:00Z"),
                    "totalSeasons": 5,
                    "childRequests": [],
                },
            )
            parent["childRequests"].append(
                {
                    "id": s["id"],
                    "title": s["title"],
                    "approved": bool(s.get("approved")),
                    "available": bool(s.get("available")),
                    "denied": bool(s.get("denied")),
                    "requestedDate": "2026-10-01T10:00:00Z",
                    "requestedUserId": s["user"],
                    "requestedUser": {"userName": "someone"},
                    "parentRequestId": s["parent"],
                    "seasonRequests": [
                        {"seasonNumber": n, "episodes": [{"episodeNumber": 1}], "childRequestId": s["id"]}
                        for n in s["seasons"]
                    ],
                }
            )
        return list(parents.values())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.methods.add(request.method)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if self.not_ombi:
            return httpx.Response(200, text="<html>Synology DSM</html>")
        if request.headers.get("ApiKey") != OMBI_KEY:
            return httpx.Response(401, text="Invalid API Key")
        path = request.url.path.lower()
        if path == "/api/v1/status":
            body = 200
        elif path == "/api/v1/identity/users":
            body = [self.user_json(u) for u in self.users]
        elif path == "/api/v1/request/movie":
            body = [self.movie_json(m) for m in self.movies]
        elif path == "/api/v1/request/tv":
            body = self.tv_json()
        elif path == "/api/v1/request/music":
            body = [{"id": n, "title": f"Album {n}"} for n in range(self.albums)]
        else:
            return httpx.Response(404)
        return httpx.Response(200, json=_pascal(body) if self.pascal else body)


class Fakes:
    def __init__(self):
        self.arr = FakeArr()
        self.tmdb = FakeTmdb()
        self.ombi = FakeOmbi()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.themoviedb.org":
            return self.tmdb.handle(request)
        if request.url.host == "ombi.test":
            return self.ombi.handle(request)
        return self.arr.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    return f


@pytest.fixture(autouse=True)
def jobs_right_away(monkeypatch):
    """Runs happen on a thread in real use; here they finish before the
    page's request returns (one test turns this off)."""
    monkeypatch.setattr(ombi, "SYNC", True)
    monkeypatch.setattr(ombi, "_job", None)


def imported(client, dry_run: bool) -> dict:
    r = client.post("/api/settings/ombi/import", json={"dry_run": dry_run})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] == "done", job
    assert client.get("/api/settings/ombi/import").json() == job
    return job["result"]


def connect_ombi(admin) -> dict:
    r = admin.put("/api/settings/ombi", json={"url": OMBI_URL + "/", "api_key": OMBI_KEY})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def ready(admin_client, fakes):
    for service, url, key, folder in (
        ("radarr", RADARR_URL, RADARR_KEY, "/movies"),
        ("sonarr", SONARR_URL, SONARR_KEY, "/tv"),
    ):
        r = admin_client.put(
            f"/api/settings/services/{service}",
            json={"url": url, "api_key": key, "root_folder": folder, "quality_profile_id": 7},
        )
        assert r.status_code == 200, r.text
    connect_ombi(admin_client)
    return admin_client


FAMILY = dict(
    users=[
        {"id": "u-boss", "name": "boss", "alias": "Dad"},
        {"id": "u-kid", "name": "kiddo", "alias": "Kid", "email": "kid@example.test", "limit": 5},
        {"id": "u-mom", "name": "mom@example.test", "email": "mom@example.test"},
        {"id": "u-old", "name": "olduser"},
    ],
    roles=[
        ("u-boss", "Admin"),
        ("u-mom", "AutoApproveMovie"),
        ("u-mom", "AutoApproveTv"),
        ("u-old", "Disabled"),
        ("u-kid", "RequestMovie"),
    ],
    movies=[
        {
            "id": 1,
            "title": "The Matrix",
            "tmdb": 603,
            "user": "u-kid",
            "poster": "/matrix.jpg",
            "imdb": "tt0133093",
        },
        {"id": 2, "title": "The Matrix Reloaded", "tmdb": 604, "user": "u-mom", "approved": 1},
        {"id": 3, "title": "The Matrix Revolutions", "tmdb": 605, "user": "u-kid", "approved": 1},
        {"id": 4, "title": "Old one", "tmdb": 999, "user": "u-kid", "available": 1},
        {"id": 5, "title": "Said no", "tmdb": 998, "user": "u-kid", "denied": True},
        {"id": 6, "title": "Orphan", "tmdb": 997, "user": "u-gone"},
        {
            "id": 7,
            "title": "Only in 4K",
            "tmdb": 996,
            "user": "u-kid",
            "four_k": 1,
            "at": "0001-01-01T00:00:00",
        },
    ],
    shows=[
        {
            "id": 10,
            "parent": 1,
            "title": "Breaking Bad",
            "tvdb": 81189,
            "user": "u-kid",
            "seasons": [1, 2, 3],
        },
        {
            "id": 11,
            "parent": 2,
            "title": "Game of Thrones",
            "tvdb": 121361,
            "user": "u-mom",
            "seasons": [1, 2],
            "approved": 1,
        },
        {"id": 12, "parent": 3, "title": "No ids", "user": "u-kid", "seasons": [1]},
    ],
    albums=2,
)


def run(dry_run=False):
    with SessionLocal() as db:
        return ombi.run(db, dry_run=dry_run)


def everything():
    with SessionLocal() as db:
        users = {u.username: u for u in db.scalars(select(User))}
        reqs = {r.title: r for r in db.scalars(select(MediaRequest))}
        for x in [*users.values(), *reqs.values()]:
            db.expunge(x)
    return users, reqs


# --- where Ombi is -------------------------------------------------------------------


def test_connecting_checks_ombi_and_hides_the_key(app, admin_client, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    assert admin_client.get("/api/settings/ombi").json() == {"url": None, "api_key_set": False}
    out = connect_ombi(admin_client)
    assert out == {"url": OMBI_URL, "api_key_set": True, "users": 4}
    assert OMBI_KEY not in admin_client.get("/api/settings/ombi").text
    # Saving the address again keeps the key.
    r = admin_client.put("/api/settings/ombi", json={"url": OMBI_URL})
    assert r.status_code == 200 and r.json()["api_key_set"] is True
    # A new address needs the key typed again: the saved one only goes to Ombi.
    r = admin_client.put("/api/settings/ombi", json={"url": "http://elsewhere.test:3579"})
    assert r.status_code == 422 and "again" in r.json()["detail"]
    assert admin_client.get("/api/settings/ombi").json()["url"] == OMBI_URL
    make_user(admin_client, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/ombi").status_code == 403
    assert kid.post("/api/settings/ombi/import", json={}).status_code == 403
    assert admin_client.delete("/api/settings/ombi").json() == {"url": None, "api_key_set": False}


def test_test_checks_what_is_typed_for_ombi_and_keeps_nothing(admin_client, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    r = admin_client.post("/api/settings/ombi/test", json={"url": OMBI_URL, "api_key": OMBI_KEY})
    assert r.json() == {"users": 4}
    assert admin_client.get("/api/settings/ombi").json() == {"url": None, "api_key_set": False}
    r = admin_client.post("/api/settings/ombi/test", json={"url": OMBI_URL, "api_key": "wrong-key"})
    assert r.status_code == 502 and "turned down the API key" in r.json()["detail"]
    # Blank tests with the saved key, at the saved address only.
    connect_ombi(admin_client)
    assert admin_client.post("/api/settings/ombi/test", json={"url": OMBI_URL}).json() == {"users": 4}
    r = admin_client.post("/api/settings/ombi/test", json={"url": "http://elsewhere.test:3579"})
    assert r.status_code == 422 and "again" in r.json()["detail"]


@pytest.mark.parametrize(
    ("setup", "body", "status", "words"),
    [
        ("ok", {"url": "ombi.test:3579", "api_key": OMBI_KEY}, 422, "starts with http"),
        ("ok", {"url": OMBI_URL}, 422, "Paste Ombi's API key"),
        ("ok", {"url": OMBI_URL, "api_key": "wrong-key"}, 502, "Ombi turned down the API key"),
        ("down", {"url": OMBI_URL, "api_key": OMBI_KEY}, 502, "Can't reach Ombi at http://ombi.test:3579"),
        ("not ombi", {"url": OMBI_URL, "api_key": OMBI_KEY}, 502, "not like Ombi does"),
    ],
)
def test_plain_words_when_ombi_cant_be_reached(admin_client, fakes, setup, body, status, words):
    fakes.ombi.down = setup == "down"
    fakes.ombi.not_ombi = setup == "not ombi"
    r = admin_client.put("/api/settings/ombi", json=body)
    assert r.status_code == status and words in r.json()["detail"]
    assert admin_client.get("/api/settings/ombi").json()["api_key_set"] is False


def test_copying_needs_ombi_first(admin_client, fakes):
    r = admin_client.post("/api/settings/ombi/import", json={"dry_run": True})
    assert r.status_code == 502 and r.json()["detail"] == "Enter Ombi's address and API key first."


# --- copying -------------------------------------------------------------------------


def test_a_trial_run_saves_nothing(ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    out = imported(ready, True)
    assert out["dry_run"] is True and out["lines"][0] == "Trial run: nothing was saved."
    assert (out["new_profiles"], out["movies"], out["shows"]) == (3, 3, 2)
    assert "New users: 3 (kiddo, mom, olduser)" in out["lines"]
    assert "kid@example.test" not in str(out)
    users, reqs = everything()
    assert set(users) == {"Boss"} and reqs == {}
    # Requestarr only ever reads from Ombi.
    assert fakes.ombi.methods == {"GET"}


def test_users_and_open_requests_are_copied(ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    fakes.arr.have_movie(604, has_file=False)  # Ombi approved it and Radarr has it
    fakes.arr.have_show(121361, {1: True})  # season 1 is already there
    out = imported(ready, False)
    assert out["lines"][0] == "Copied from Ombi."
    users, reqs = everything()

    # Profiles: no password yet, roles kept, email kept with alerts off.
    assert set(users) == {"Boss", "kiddo", "mom", "olduser"}
    kid, mom, old = users["kiddo"], users["mom"], users["olduser"]
    assert kid.display_name == "Kid" and kid.email == "kid@example.test" and not kid.email_alerts
    assert kid.password_hash == "" and kid.must_change_password and kid.role == "user"
    assert not kid.auto_approve
    assert mom.auto_approve and mom.is_active and mom.display_name is None
    assert not old.is_active
    lines = out["lines"]
    assert "Going to users already here:" in lines and "  boss (Ombi) → Boss (same name)" in lines
    assert "  'mom@example.test' became 'mom' (user names are letters, numbers, spaces, . _ -)" in lines
    assert "  Turned off, as in Ombi: olduser" in lines

    # Requests: open ones only, with their dates.
    assert set(reqs) == {
        "The Matrix",
        "The Matrix Reloaded",
        "The Matrix Revolutions",
        "Breaking Bad",
        "Game of Thrones",
    }
    matrix = reqs["The Matrix"]
    assert (matrix.status, matrix.user_id, matrix.year) == ("pending", kid.id, 1999)
    assert matrix.poster == "https://image.tmdb.org/t/p/w342/matrix.jpg" and matrix.imdb_id == "tt0133093"
    assert matrix.created_at.replace(tzinfo=UTC) == datetime(2026, 11, 2, 18, 22, 5, tzinfo=UTC)
    reloaded = reqs["The Matrix Reloaded"]
    assert (reloaded.status, reloaded.arr_id) == ("approved", 1)
    assert reqs["The Matrix Revolutions"].status == "pending"  # approved in Ombi, not in Radarr
    assert (reqs["Breaking Bad"].seasons, reqs["Breaking Bad"].units) == ("1,2,3", 3)
    got = reqs["Game of Thrones"]
    assert (got.status, got.seasons, got.arr_id) == ("approved", "2", 1)
    assert "  Approved in Ombi but not in Radarr or Sonarr: 1. They wait for your approval." in lines
    assert "  Orphan: the Ombi user who asked is gone" in lines
    assert "  Only in 4K: asked for in 4K only (4K requests aren't copied)" in lines
    assert "  No ids: needs the TMDB key: add it in Settings and run again" in lines
    assert "Not copied: 2 music requests (Requestarr doesn't take them)." in lines
    assert lines[-1].startswith("Copied users have no password yet: set a first password")

    # Running again copies nothing new.
    again = run()
    assert again.new_users == [] and again.movies == 0 and again.shows == 0
    assert len(everything()[1]) == 5


def test_ombi_in_pascal_case_reads_the_same(ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY, pascal=True)
    report = run(dry_run=True)
    assert report.new_users == ["kiddo", "mom", "olduser"] and report.new_admins == []
    assert (report.movies, report.shows) == (3, 2)
    assert report.matched == [("boss", "Boss", "same name")] and report.turned_off == ["olduser"]


def test_copied_profiles_need_a_password_from_an_admin(app, ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    run()
    kid = next(u for u in ready.get("/api/users").json() if u["username"] == "kiddo")
    assert kid["has_password"] is False
    stranger = client_for(app)
    assert stranger.post("/api/auth/login", json={"username": "kiddo", "password": ""}).status_code in (
        401,
        422,
    )
    r = ready.post(f"/api/users/{kid['id']}/password", json={"password": "first password 1"})
    assert r.status_code == 200, r.text
    signed_in = sign_in(app, "kiddo", "first password 1")
    me = signed_in.get("/api/auth/status").json()["user"]
    assert me["must_change_password"] is True and me["has_password"] is True
    r = signed_in.post(
        "/api/auth/password",
        json={"current_password": "first password 1", "new_password": "my own password 2"},
    )
    assert r.status_code == 200, r.text
    mine = signed_in.get("/api/requests", params={"mine": "true"}).json()
    assert {q["title"] for q in mine} == {"The Matrix", "The Matrix Revolutions", "Breaking Bad"}


def test_shows_without_a_tvdb_id_use_tmdb(ready, fakes):
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    fakes.ombi = FakeOmbi(
        users=[{"id": "u-kid", "name": "kiddo"}],
        shows=[
            {"id": 1, "parent": 1, "title": "Breaking Bad", "tmdb": 1396, "user": "u-kid", "seasons": [2]}
        ],
    )
    report = run()
    assert report.shows == 1
    assert everything()[1]["Breaking Bad"].tvdb_id == 81189


def test_whats_on_the_server_or_requested_is_left_out(ready, fakes):
    fakes.arr.have_movie(603)
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})
    ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 604})
    fakes.ombi = FakeOmbi(
        users=[{"id": "u-kid", "name": "kiddo"}],
        movies=[
            {"id": 1, "title": "The Matrix", "tmdb": 603, "user": "u-kid"},
            {"id": 2, "title": "The Matrix Reloaded", "tmdb": 604, "user": "u-kid"},
        ],
        shows=[
            {"id": 1, "parent": 1, "title": "Breaking Bad", "tvdb": 81189, "user": "u-kid", "seasons": [1, 2]}
        ],
    )
    report = run()
    assert report.skipped == [
        ("The Matrix", "already on the server"),
        ("The Matrix Reloaded", "already requested in Requestarr"),
        ("Breaking Bad", "already on the server"),
    ]


def test_approved_requests_warn_when_radarr_isnt_connected(admin_client, fakes):
    connect_ombi(admin_client)
    fakes.ombi = FakeOmbi(
        users=[{"id": "u-kid", "name": "kiddo"}],
        movies=[{"id": 1, "title": "The Matrix", "tmdb": 603, "user": "u-kid", "approved": 1}],
    )
    report = run(dry_run=True)
    assert report.waiting_again == 1
    assert any("Radarr isn't connected" in w for w in report.warnings)


def test_one_copy_at_a_time(ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    assert ombi.RUNNING.acquire(blocking=False)
    try:
        r = ready.post("/api/settings/ombi/import", json={"dry_run": True})
        assert r.status_code == 502 and "already running" in r.json()["detail"]
    finally:
        ombi.RUNNING.release()


# --- in the background ----------------------------------------------------------------


def test_a_run_goes_on_in_the_background_and_says_how_it_went(ready, fakes, monkeypatch, caplog):
    monkeypatch.setattr(ombi, "SYNC", False)
    fakes.ombi = FakeOmbi(**FAMILY)
    assert ready.get("/api/settings/ombi/import").json() is None
    caplog.set_level(logging.INFO, logger="requestarr.services.ombi")
    r = ready.post("/api/settings/ombi/import", json={"dry_run": True})
    assert r.status_code == 202 and r.json()["dry_run"] is True
    job = r.json()
    deadline = time.monotonic() + 20
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = ready.get("/api/settings/ombi/import").json()
    assert job["state"] == "done", job
    assert (job["result"]["new_profiles"], job["result"]["movies"], job["result"]["shows"]) == (3, 3, 2)
    assert job["step"] == "Finishing" and job["seconds"] >= 0 and job["error"] is None
    assert not ombi.RUNNING.locked()
    said = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("Ombi trial run started by user") for m in said)
    done = next(m for m in said if m.startswith("Ombi trial run finished in"))
    assert "3 new users, 3 movies, 2 shows" in done and "Radarr" in done and "Sonarr" in done
    assert not any(OMBI_KEY in m or "kid@example.test" in m for m in said)
    users, reqs = everything()
    assert set(users) == {"Boss"} and reqs == {}


def test_the_report_comes_in_the_readers_language(ready, fakes):
    fakes.ombi = FakeOmbi(**FAMILY)
    de = {"Accept-Language": "de-DE,de;q=0.9"}
    r = ready.post("/api/settings/ombi/import", json={"dry_run": True}, headers=de)
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] == "done" and job["step"] == "Wird abgeschlossen"
    lines = job["result"]["lines"]
    assert lines[0] == "Probelauf: Nichts wurde gespeichert."
    assert "Neue Benutzer: 3 (kiddo, mom, olduser)" in lines
    assert "  boss (Ombi) → Boss (gleicher Name)" in lines
    assert "Anfragen: 3 Filme, 2 Serien" in lines
    assert "  Orphan: die Person in Ombi, die angefragt hat, gibt es nicht mehr" in lines
    # The same run, read by someone in English: the words follow the reader.
    again = ready.get("/api/settings/ombi/import").json()
    assert again["step"] == "Finishing" and again["result"]["lines"][0] == "Trial run: nothing was saved."
    assert "Requests: 3 movies, 2 shows" in again["result"]["lines"]
    assert again["result"]["users"] == job["result"]["users"]  # codes ("same name") stay codes


def test_a_background_runs_error_reads_in_each_readers_language(ready, fakes, monkeypatch, caplog):
    monkeypatch.setattr(ombi, "SYNC", False)
    fakes.ombi = FakeOmbi(**FAMILY)
    fakes.ombi.down = True
    caplog.set_level(logging.INFO, logger="requestarr.services.ombi")
    de = {"Accept-Language": "de"}
    r = ready.post("/api/settings/ombi/import", json={"dry_run": True}, headers=de)
    assert r.status_code == 202
    job = r.json()
    deadline = time.monotonic() + 20
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = ready.get("/api/settings/ombi/import", headers=de).json()
    assert job["state"] == "failed", job
    english = "Can't reach Ombi at "
    german = say("Can't reach Ombi at {url}. Check the address and port.", url="\0").text("de").split("\0")[0]
    assert german != english and job["error"].startswith(german), job["error"]
    assert ready.get("/api/settings/ombi/import").json()["error"].startswith(english)
    # The server's log stays English, whoever started the run.
    stopped = next(r.getMessage() for r in caplog.records if "stopped after" in r.getMessage())
    assert english in stopped and german not in stopped
    assert not ombi.RUNNING.locked()


def test_a_run_that_breaks_partway_says_why(ready, fakes, caplog):
    fakes.ombi = FakeOmbi(**FAMILY)
    fakes.arr.down = True
    caplog.set_level(logging.INFO, logger="requestarr.services.ombi")
    r = ready.post("/api/settings/ombi/import", json={"dry_run": False})
    assert r.status_code == 202
    job = r.json()
    assert job["state"] == "failed" and job["result"] is None
    assert job["error"].startswith("Radarr: Can't reach Radarr")
    assert any("Ombi copy stopped after" in r.getMessage() for r in caplog.records)
    assert not ombi.RUNNING.locked()
    users, reqs = everything()
    assert set(users) == {"Boss"} and reqs == {}  # nothing half-copied
    # And it can be run again.
    fakes.arr.down = False
    assert imported(ready, False)["lines"][0] == "Copied from Ombi."


def test_radarr_and_sonarr_libraries_are_read_once(ready, fakes):
    users = [{"id": "u1", "name": "person"}]
    movies = [{"id": n, "title": f"Movie {n}", "tmdb": 5000 + n, "user": "u1"} for n in range(40)]
    shows = [
        {"id": n, "parent": n, "title": f"Show {n}", "user": "u1", "seasons": [1], "tvdb": tvdb}
        for n, tvdb in enumerate((81189, 121361))
    ]
    fakes.ombi = FakeOmbi(users=users, movies=movies, shows=shows)
    progress = ombi.Progress()
    with SessionLocal() as db:
        api = ombi.connect(db)
        try:
            report = ombi.copy(db, api, dry_run=True, progress=progress)
        finally:
            api.close()
    assert report.movies == 40 and report.shows == 2
    assert set(progress.phases) >= {"ombi", "radarr", "sonarr", "save"}
    asked = [(app, path, q) for app, path, q in fakes.arr.queries if path in ("/movie", "/series")]
    # One whole list each: never a question per movie or show.
    assert asked == [("radarr", "/movie", {}), ("sonarr", "/series", {})]


def test_tmdb_lookups_go_a_few_at_a_time_and_count_up(ready, fakes, monkeypatch):
    monkeypatch.setattr(fake_tmdb, "TVDB", {90000 + n: 81189 for n in range(30)})
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    users = [{"id": "u1", "name": "person"}]
    shows = [
        {
            "id": n,
            "parent": n,
            "title": f"Show {n}",
            "user": "u1",
            "seasons": [1],
            "tvdb": 0,
            "tmdb": 90000 + n,
        }
        for n in range(30)
    ]
    fakes.ombi = FakeOmbi(users=users, shows=shows)
    seen = []

    class Watch(ombi.Progress):
        def tick(self):
            super().tick()
            seen.append((self.step, self.done, self.total))

    progress = Watch()
    with SessionLocal() as db:
        api = ombi.connect(db)
        try:
            ombi.copy(db, api, dry_run=True, progress=progress)
        finally:
            api.close()
    assert "tmdb" in progress.phases
    assert len(seen) == 30 and seen[-1] == ("Finding TV shows' TVDB numbers", 30, 30)


# --- who's who ------------------------------------------------------------------------


def profile_id(admin, name: str) -> int:
    profiles = admin.get("/api/settings/ombi/matches").json()["profiles"]
    return next(p["id"] for p in profiles if p["username"] == name)


TWO_ACCOUNTS = dict(
    users=[
        {"id": "u-morgan", "name": "Morgan"},
        {"id": "u-boss", "name": "boss"},
        {"id": "u-kid", "name": "kiddo"},
    ],
    roles=[("u-morgan", "Admin"), ("u-boss", "Admin")],
    movies=[
        {"id": 1, "title": "The Matrix", "tmdb": 603, "user": "u-morgan"},
        {"id": 2, "title": "The Matrix Reloaded", "tmdb": 604, "user": "u-boss"},
        {"id": 3, "title": "The Matrix Revolutions", "tmdb": 605, "user": "u-kid"},
    ],
)


def test_an_ombi_user_can_go_to_a_profile_already_here(ready, fakes):
    fakes.ombi = FakeOmbi(**TWO_ACCOUNTS)
    first = imported(ready, True)
    who = {u["ombi_name"]: u for u in first["users"]}
    assert (who["Morgan"]["how"], who["Morgan"]["profile_id"], who["Morgan"]["admin"]) == ("new", None, True)
    assert (who["boss"]["how"], who["boss"]["profile_name"]) == ("same name", "Boss")
    assert first["new_profiles"] == 2 and "  Admins: Morgan" in first["lines"]

    # Morgan in Ombi is the person who has Boss here.
    boss = profile_id(ready, "Boss")
    r = ready.put("/api/settings/ombi/matches", json={"matches": {"u-morgan": boss}})
    assert r.status_code == 200 and r.json()["matches"] == {"u-morgan": boss}
    again = imported(ready, True)
    assert "  Morgan (Ombi) → Boss (your choice)" in again["lines"]
    assert "  boss (Ombi) → Boss (same name)" in again["lines"]
    assert again["new_profiles"] == 1 and not any(line.startswith("  Admins:") for line in again["lines"])
    assert {u["ombi_name"]: u["how"] for u in again["users"]}["Morgan"] == "your choice"

    imported(ready, False)
    users, reqs = everything()
    assert set(users) == {"Boss", "kiddo"}
    assert reqs["The Matrix"].user_id == reqs["The Matrix Reloaded"].user_id == users["Boss"].id
    assert reqs["The Matrix Revolutions"].user_id == users["kiddo"].id


def test_someone_else_with_the_same_name_can_get_a_new_profile(ready, fakes):
    fakes.ombi = FakeOmbi(**TWO_ACCOUNTS)
    assert ready.put("/api/settings/ombi/matches", json={"matches": {"u-boss": 0}}).status_code == 200
    out = imported(ready, False)
    assert "  'boss' became 'boss 2' (that name is taken here)" in out["lines"]
    users, reqs = everything()
    assert set(users) == {"Boss", "boss 2", "Morgan", "kiddo"}
    assert reqs["The Matrix Reloaded"].user_id == users["boss 2"].id


def test_choices_are_for_admins_and_must_be_real_profiles(app, ready, fakes):
    make_user(ready, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/ombi/matches").status_code == 403
    assert kid.put("/api/settings/ombi/matches", json={"matches": {}}).status_code == 403
    assert ready.put("/api/settings/ombi/matches", json={"matches": {"u-x": 99999}}).status_code == 422
    assert ready.put("/api/settings/ombi/matches", json={"matches": {"u-x": -1}}).status_code == 422
    assert ready.put("/api/settings/ombi/matches", json={"matches": {"": 0}}).status_code == 422
    boss = profile_id(ready, "Boss")
    saved = ready.put(
        "/api/settings/ombi/matches", json={"matches": {"u-x": boss, "u-y": 0, "u-z": None}}
    ).json()
    assert saved["matches"] == {"u-x": boss, "u-y": 0}
    assert {p["username"] for p in saved["profiles"]} == {"Boss", "kid"}
    # Forgetting Ombi forgets the choices too.
    assert ready.delete("/api/settings/ombi").status_code == 200
    assert ready.get("/api/settings/ombi/matches").json()["matches"] == {}


def test_shows_say_why_they_have_no_tvdb_number(ready, fakes):
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    kid = {"user": "u-kid", "seasons": [1]}
    fakes.ombi = FakeOmbi(
        users=[{"id": "u-kid", "name": "kiddo"}],
        shows=[
            {"id": 1, "parent": 1, "title": "Gone from TMDB", "tmdb": 424242, **kid},
            {"id": 2, "parent": 2, "title": "No TVDB on TMDB", "tmdb": 7777, **kid},
            # TMDB doesn't know Ombi's number, but knows its IMDb id.
            {"id": 3, "parent": 3, "title": "Game of Thrones", "tmdb": 424243, "imdb": "tt0944947", **kid},
            # No numbers at all: Sonarr by title and year.
            {"id": 4, "parent": 4, "title": "Breaking Bad", **kid},
            {"id": 5, "parent": 5, "title": "Attack on Titan", "released": "2015-01-01T00:00:00Z", **kid},
        ],
    )
    out = imported(ready, True)
    lines = out["lines"]
    assert out["shows"] == 2
    # TMDB's own words in the notes come in the reader's language too.
    de = ready.get("/api/settings/ombi/import", headers={"Accept-Language": "de"}).json()["result"]["lines"]
    gone = next(line for line in de if line.startswith("  Gone from TMDB (TMDB 424242): "))
    assert say("TMDB answered 404.").text("de").rstrip(".") + ";" in gone, gone
    assert "TMDB answered" not in gone and "Ombi has no IMDb number" not in gone
    assert (
        "  Gone from TMDB (TMDB 424242): no TVDB number (TMDB answered 404; Ombi has no IMDb number; "
        "Sonarr has no show called 'Gone from TMDB' from 2008)"
    ) in lines
    assert (
        "  No TVDB on TMDB (TMDB 7777): no TVDB number (TMDB has no TVDB number for TMDB id 7777; "
        "Ombi has no IMDb number; Sonarr has no show called 'No TVDB on TMDB' from 2008)"
    ) in lines
    assert (
        "  Attack on Titan: no TVDB number (Ombi has no TMDB number; Ombi has no IMDb number; "
        "Sonarr has no show called 'Attack on Titan' from 2015)"
    ) in lines
    assert TMDB_KEY not in str(lines) and "http" not in str(lines)
    imported(ready, False)
    reqs = everything()[1]
    assert reqs["Game of Thrones"].tvdb_id == 121361 and reqs["Breaking Bad"].tvdb_id == 81189


def test_only_admins_see_how_a_run_is_going(app, ready, fakes):
    make_user(ready, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/ombi/import").status_code == 403
