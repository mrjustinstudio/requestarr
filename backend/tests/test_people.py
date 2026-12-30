"""P2: people pages and searching for people. Everything a person was in
or made, grouped and newest first, each title marked from the saved
libraries; kept for a day like title pages."""

import time

import httpx
import pytest

from requestarr.services import config, discover, people, titles

from .conftest import client_for
from .fake_tmdb import TMDB_KEY
from .test_discover import Fakes, connect, person, wait_for_reads


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(discover, "SYNC", True)
    discover.clear_caches()
    titles.clear_caches()
    yield f
    wait_for_reads()
    discover.clear_caches()
    titles.clear_caches()


@pytest.fixture
def ready(admin_client, fakes):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def page(client, person_id, status=200):
    r = client.get(f"/api/person/{person_id}")
    assert r.status_code == status, r.text
    return r.json()


def groups(p) -> dict:
    return {g["id"]: g for g in p["credits"]}


def rows(group) -> list[tuple]:
    return [(i["kind"], i["tmdb_id"], i["title"], i["year"], i["role"]) for i in group["items"]]


# --- the page ----------------------------------------------------------------------------


def test_a_person_page(app, ready, fakes):
    kid = person(app, ready)
    p = page(kid, 6384)
    assert (p["id"], p["name"], p["bio"], p["born"], p["died"], p["place"]) == (
        6384,
        "Keanu Reeves",
        "A Canadian actor.",
        "1964-09-02",
        None,
        "Beirut, Lebanon",
    )
    assert (p["known_for"], p["imdb_id"]) == ("Acting", "nm0000206")
    assert p["photo"] == "https://image.tmdb.org/t/p/h632/k.jpg"
    g = groups(p)
    assert [x["id"] for x in p["credits"]] == ["acting", "directing", "writing", "crew"]
    # Newest first, no date at the top; one entry a title with every role;
    # talk shows and adult titles left out.
    assert rows(g["acting"]) == [
        ("movie", 8888, "Untitled Project", None, "Lead"),
        ("tv", 7777, "No TVDB number", 2020, "Narrator"),
        ("tv", 1399, "Game of Thrones", 2011, "Himself"),
        ("tv", 1396, "Breaking Bad", 2008, "A guest"),
        ("movie", 605, "The Matrix Revolutions", 2003, "Neo"),
        ("movie", 604, "The Matrix Reloaded", 2003, "Neo / Neo (voice)"),
        ("movie", 603, "The Matrix", 1999, "Neo"),
    ]
    assert g["acting"]["count"] == 7
    assert [i["episodes"] for i in g["acting"]["items"] if i["kind"] == "tv"] == [10, 1, 2]
    assert g["acting"]["items"][-1]["poster"] == "https://image.tmdb.org/t/p/w185/m603.jpg"
    assert rows(g["directing"]) == [("movie", 605, "The Matrix Revolutions", 2003, "Director")]
    assert rows(g["writing"]) == [
        ("tv", 7777, "No TVDB number", 2020, "Creator"),
        ("movie", 604, "The Matrix Reloaded", 2003, "Story"),
    ]
    # "Thanks" isn't work.
    assert rows(g["crew"]) == [("movie", 603, "The Matrix", 1999, "Producer / Executive Producer")]
    assert p["server_note"] is None


def test_where_each_title_stands(app, ready, fakes):
    fakes.arr.have_movie(603)
    fakes.arr.have_movie(604, has_file=False, monitored=True)
    fakes.arr.have_show(81189, {1: True})
    kid = person(app, ready)
    g = groups(page(kid, 6384))
    got = {(i["kind"], i["tmdb_id"]): i["state"] for i in g["acting"]["items"]}
    assert got == {
        ("movie", 8888): "none",
        ("tv", 7777): "none",  # no TVDB number: Sonarr can't take it
        ("tv", 1399): "none",
        ("tv", 1396): "partial",
        ("movie", 605): "none",
        ("movie", 604): "requested",
        ("movie", 603): "available",
    }
    shows = {i["tmdb_id"]: i["tvdb_id"] for i in g["acting"]["items"] if i["kind"] == "tv"}
    assert shows == {7777: None, 1399: 121361, 1396: 81189}
    # The same title is marked the same in every group.
    assert g["crew"]["items"][0]["state"] == "available"


def test_requests_count_and_say_whose(app, ready, fakes):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 605}).status_code == 201
    assert (
        kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 121361, "seasons": [1]}).status_code == 201
    )
    mine = {i["tmdb_id"]: i for i in groups(page(kid, 6384))["acting"]["items"]}
    assert (mine[605]["state"], mine[605]["mine"], mine[605]["joinable"]) == ("requested", True, False)
    assert mine[1399]["state"] == "requested"
    # Movies and shows both carry their status badge and the requests behind it.
    assert mine[605]["badge"]["stage"] == mine[1399]["badge"]["stage"] == "pending"
    assert mine[1399]["request_ids"] and mine[1396]["badge"] is None
    theirs = {i["tmdb_id"]: i for i in groups(page(teen, 6384))["acting"]["items"]}
    assert (theirs[605]["mine"], theirs[605]["joinable"]) == (False, True)
    assert (theirs[603]["mine"], theirs[603]["joinable"]) == (False, False)


def test_show_numbers_are_looked_up_a_few_at_a_time(app, ready, fakes, monkeypatch):
    monkeypatch.setattr(people, "TVDB_LOOKUPS", 1)
    states = {
        i["tmdb_id"]: i["state"] for i in groups(page(ready, 6384))["acting"]["items"] if i["kind"] == "tv"
    }
    assert states == {7777: "none", 1399: "unknown", 1396: "unknown"}
    states = {
        i["tmdb_id"]: i["state"] for i in groups(page(ready, 6384))["acting"]["items"] if i["kind"] == "tv"
    }
    assert states == {7777: "none", 1399: "none", 1396: "unknown"}
    assert fakes.tmdb.calls.count("/tv/1399/external_ids") == 1


def test_unknown_and_adult_people_are_not_found(app, ready, fakes):
    assert "doesn't know" in page(ready, 4242, 404)["detail"]
    page(ready, 9999, 404)
    assert ready.get("/api/person/0").status_code == 422


def test_people_pages_need_a_key_and_a_profile(app, admin_client, fakes):
    assert "TMDB key" in page(admin_client, 6384, 409)["detail"]
    assert client_for(app).get("/api/person/6384").status_code == 401


def test_without_radarr_or_sonarr_the_page_still_shows(app, admin_client, fakes):
    # Who they are, but none of their movies or shows: nothing here can ask
    # for them (tests/test_kinds.py has one kind connected).
    assert admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    p = page(admin_client, 6384)
    assert p["name"] == "Keanu Reeves"
    assert p["credits"] == []
    assert not p["server_note"]


# --- kept for a day ----------------------------------------------------------------------


def test_tmdb_is_asked_once_a_day(app, ready, fakes, monkeypatch):
    page(ready, 6384)
    page(ready, 6384)
    assert fakes.tmdb.calls.count("/person/6384") == 1
    later = time.time() + titles.TITLE_TTL + 60
    monkeypatch.setattr(titles.time, "time", lambda: later)
    page(ready, 6384)
    assert fakes.tmdb.calls.count("/person/6384") == 2
    # TMDB down: the saved copy.
    fakes.tmdb.down = True
    monkeypatch.setattr(titles.time, "time", lambda: later + titles.TITLE_TTL * 3)
    assert page(ready, 6384)["name"] == "Keanu Reeves"


def test_a_new_key_and_the_monthly_tidy_forget_people(app, ready, fakes, monkeypatch):
    page(ready, 6384)
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    page(ready, 6384)
    assert fakes.tmdb.calls.count("/person/6384") == 2
    later = titles.utcnow() + titles.timedelta(days=titles.SAVED_DAYS + 1)
    monkeypatch.setattr(titles, "utcnow", lambda: later)
    titles.prune()
    with titles._lock:
        titles._titles.clear()
    page(ready, 6384)
    assert fakes.tmdb.calls.count("/person/6384") == 3


# --- search ---------------------------------------------------------------------------


def test_searching_for_people(app, ready, fakes):
    kid = person(app, ready)
    r = kid.get("/api/search", params={"kind": "person", "q": "keanu"})
    assert r.status_code == 200, r.text
    assert r.json() == [
        {
            "kind": "person",
            "id": 6384,
            "name": "Keanu Reeves",
            "photo": "https://image.tmdb.org/t/p/w185/k.jpg",
            "known_for": "Acting",
            "known_titles": ["The Matrix", "John Wick", "Swedish Dicks"],
        },
        {
            "kind": "person",
            "id": 1234,
            "name": "Keanu Nobody",
            "photo": None,
            "known_for": None,
            "known_titles": [],
        },
    ]
    assert kid.get("/api/search", params={"kind": "person", "q": "nobody at all"}).json() == []


def test_searching_for_people_needs_the_key(app, admin_client, fakes):
    r = admin_client.get("/api/search", params={"kind": "person", "q": "keanu"})
    assert r.status_code == 409 and "TMDB key" in r.json()["detail"]
