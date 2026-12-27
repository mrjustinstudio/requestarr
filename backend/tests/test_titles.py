"""P1: title pages. One movie or show from TMDB with its cast, crew and
trailer, kept for a day, and where it stands on the server."""

import time

import httpx
import pytest

from requestarr.services import config, discover, titles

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


def page(client, kind, tmdb_id, status=200):
    r = client.get(f"/api/title/{kind}/{tmdb_id}")
    assert r.status_code == status, r.text
    return r.json()


# --- what TMDB says -------------------------------------------------------------------


def test_a_movie_page(app, ready, fakes):
    kid = person(app, ready)
    m = page(kid, "movie", 603)
    assert (m["kind"], m["tmdb_id"], m["title"], m["year"], m["runtime"]) == (
        "movie",
        603,
        "The Matrix",
        1999,
        136,
    )
    assert m["original_title"] is None, "same as the title"
    assert m["tagline"] == "Welcome to the Real World."
    assert m["genres"] == ["Action", "Science Fiction"]
    assert (m["rating"], m["votes"], m["certification"]) == (8.2, 26000, "R")
    assert m["imdb_id"] == "tt0133093"
    assert m["poster"] == "https://image.tmdb.org/t/p/w342/m603.jpg"
    assert m["backdrop"] == "https://image.tmdb.org/t/p/w780/b603.jpg"
    # The official YouTube trailer wins over the teaser, a fan trailer and Vimeo.
    assert m["trailer"] == "https://www.youtube.com/watch?v=vKQi3bBA1y8"
    # Cast in billing order, with who they play and a photo when TMDB has one.
    assert [(c["name"], c["character"]) for c in m["cast"]] == [
        ("Keanu Reeves", "Neo"),
        ("Laurence Fishburne", "Morpheus"),
        ("Carrie-Anne Moss", "Trinity"),
    ]
    assert m["cast"][0]["photo"] == "https://image.tmdb.org/t/p/w185/k.jpg"
    assert m["cast"][1]["photo"] is None
    # Directors, then writers; one entry a person; producers left out.
    assert [(c["name"], c["jobs"]) for c in m["crew"]] == [
        ("Lilly Wachowski", ["Director", "Writer"]),
        ("Lana Wachowski", ["Director", "Writer"]),
    ]
    assert m["state"] == "none" and m["mine"] is False and m["joinable"] is False


def test_a_movie_with_little_on_tmdb(app, ready, fakes):
    m = page(ready, "movie", 604)
    assert (m["title"], m["year"], m["rating"], m["trailer"], m["certification"]) == (
        "The Matrix Reloaded",
        2003,
        None,
        None,
        None,
    )
    assert m["cast"] == [] and m["crew"] == [] and m["genres"] == []


def test_a_show_page(app, ready, fakes):
    kid = person(app, ready)
    s = page(kid, "tv", 1396)
    assert (s["title"], s["year"], s["last_year"], s["tvdb_id"], s["imdb_id"]) == (
        "Breaking Bad",
        2008,
        2013,
        81189,
        "tt0903747",
    )
    assert (s["runtime"], s["season_count"], s["episode_count"], s["certification"]) == (47, 3, 33, "TV-MA")
    assert s["tmdb_status"] == "Ended" and s["trailer"] is None
    assert [(c["name"], c["character"], c["episodes"]) for c in s["cast"]] == [
        ("Bryan Cranston", "Walter White", 33),
        ("Aaron Paul", "Jesse Pinkman", 33),
    ]
    assert [(c["name"], c["jobs"]) for c in s["crew"]] == [("Vince Gilligan", ["Creator"])]
    # Specials aren't listed; a season without a name gets one.
    assert [(x["number"], x["name"], x["episodes"], x["year"]) for x in s["seasons"]] == [
        (1, "Season 1", 7, 2008),
        (2, "Season 2", 13, 2009),
        (3, "Season 3", 13, 2010),
    ]
    assert s["state"] == "none" and s["requestable"] is True


def test_unknown_and_adult_titles_are_not_found(app, ready, fakes):
    assert "doesn't know" in page(ready, "movie", 4242, 404)["detail"]
    page(ready, "movie", 999, 404)
    page(ready, "tv", 4242, 404)
    assert ready.get("/api/title/book/1").status_code == 422
    assert ready.get("/api/title/movie/0").status_code == 422


def test_title_pages_need_a_key_and_a_profile(app, admin_client, fakes):
    assert "TMDB key" in page(admin_client, "movie", 603, 409)["detail"]
    assert client_for(app).get("/api/title/movie/603").status_code == 401


# --- kept for a day ----------------------------------------------------------------------


def test_tmdb_is_asked_once_a_day(app, ready, fakes, monkeypatch):
    page(ready, "movie", 603)
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 1
    # A restart: memory is empty, the database copy is used.
    with titles._lock:
        titles._titles.clear()
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 1
    # A day later it's asked again.
    later = time.time() + titles.TITLE_TTL + 60
    monkeypatch.setattr(titles.time, "time", lambda: later)
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 2


def test_the_saved_copy_is_used_when_tmdb_is_down(app, ready, fakes, monkeypatch):
    page(ready, "tv", 1396)
    later = time.time() + titles.TITLE_TTL * 5
    monkeypatch.setattr(titles.time, "time", lambda: later)
    fakes.tmdb.down = True
    assert page(ready, "tv", 1396)["title"] == "Breaking Bad"
    assert "reach TMDB" in page(ready, "movie", 603, 502)["detail"]


def test_a_new_key_forgets_kept_titles(app, ready, fakes):
    page(ready, "movie", 603)
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 2


def test_old_saved_titles_are_dropped(app, ready, fakes, monkeypatch):
    page(ready, "movie", 603)
    titles.prune()
    with titles._lock:
        titles._titles.clear()
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 1, "a fresh copy stays"
    later = titles.utcnow() + titles.timedelta(days=titles.SAVED_DAYS + 1)
    monkeypatch.setattr(titles, "utcnow", lambda: later)
    titles.prune()
    with titles._lock:
        titles._titles.clear()
    page(ready, "movie", 603)
    assert fakes.tmdb.calls.count("/movie/603") == 2


# --- where it stands ------------------------------------------------------------------


def test_a_movie_on_the_server_wanted_or_asked_for(app, ready, fakes):
    fakes.arr.have_movie(603)
    fakes.arr.have_movie(604, has_file=False, monitored=True)
    kid = person(app, ready)
    assert page(kid, "movie", 603)["state"] == "available"
    assert page(kid, "movie", 604)["state"] == "requested"


def test_mine_and_joinable_on_a_movie(app, ready, fakes):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201
    mine = page(kid, "movie", 604)
    assert (mine["state"], mine["mine"], mine["joinable"]) == ("requested", True, False)
    theirs = page(teen, "movie", 604)
    assert (theirs["state"], theirs["mine"], theirs["joinable"]) == ("requested", False, True)
    assert "user" not in theirs and "requested_by" not in theirs, "never says who asked"


def test_a_show_season_by_season(app, ready, fakes):
    fakes.arr.have_show(81189, {1: True})
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]}).status_code == 201
    s = page(kid, "tv", 1396)
    got = [(x["number"], x["complete"], x["requested"], x["mine"], x["state"]) for x in s["seasons"]]
    assert got == [
        (1, True, False, False, "available"),
        (2, False, True, True, "requested"),
        (3, False, False, False, "none"),
    ]
    assert (s["state"], s["mine"]) == ("partial", True)

    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})
    discover.clear_caches()
    titles.clear_caches()
    assert page(kid, "tv", 1396)["state"] == "available"


def test_a_show_without_a_tvdb_number_cant_be_requested(app, ready, fakes):
    s = page(ready, "tv", 7777)
    assert (s["tvdb_id"], s["requestable"], s["state"]) == (None, False, "none")


def test_without_radarr_or_sonarr_the_page_still_shows(app, admin_client, fakes):
    assert admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    m = page(admin_client, "movie", 603)
    assert (m["title"], m["state"], m["requestable"]) == ("The Matrix", "none", False)
    assert "Radarr isn't connected" in m["server_note"]
    s = page(admin_client, "tv", 1396)
    assert (s["state"], s["requestable"]) == ("none", False)
    assert "Sonarr isn't connected" in s["server_note"]


def test_a_library_that_cant_be_read_says_why(app, ready, fakes):
    fakes.arr.down = True
    m = page(ready, "movie", 603)
    assert m["title"] == "The Matrix" and m["requestable"] is True
    assert m["server_note"]


def test_a_show_page_by_its_tvdb_number(app, ready, fakes):
    """Requests keep a show's TVDB number; its page opens from that too."""
    kid = person(app, ready)
    s = page(kid, "tvdb", 81189)
    assert (s["tmdb_id"], s["title"], s["tvdb_id"]) == (1396, "Breaking Bad", 81189)
    assert fakes.tmdb.calls.count("/find/81189") == 1
    # Kept with Discover's numbers, so TMDB isn't asked again.
    page(kid, "tvdb", 81189)
    assert fakes.tmdb.calls.count("/find/81189") == 1
    assert "doesn't know" in page(kid, "tvdb", 4242, 404)["detail"]
