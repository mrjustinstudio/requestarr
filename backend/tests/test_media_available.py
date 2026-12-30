"""A movie or show Plex, Jellyfin or Emby has counts as on the server, even
when Radarr or Sonarr don't have it: title pages, search, Discover, person
pages, new requests and following requests (services/library.py,
discover.movies_available and shows_available). Everything is a fake."""

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import config, discover, library, media, titles, tracking

from .fake_tmdb import TMDB_KEY
from .test_discover import Fakes, connect, person, wait_for_reads
from .test_library import Libraries, _jellyfin, plex_link
from .test_media import OWNER, SERVER, _plex
from .test_titles import page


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


@pytest.fixture
def libs(monkeypatch):
    f = Libraries()
    monkeypatch.setattr(media, "TRANSPORT", httpx.MockTransport(f.handle))
    return f


def read_again() -> None:
    """Read the libraries, and forget what the pages kept."""
    library.scan_all()
    discover.clear_caches()
    titles.clear_caches()


@pytest.fixture
def on_plex(ready, libs):
    """Plex has The Matrix and seasons 1 and 2 of Breaking Bad; Radarr and
    Sonarr have neither."""
    r = _plex(ready, libs, OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    r = ready.put("/api/settings/media/plex", json={"machine_id": SERVER})
    assert r.status_code == 200, r.text
    read_again()
    return ready


def test_a_movie_only_plex_has_is_on_the_server(app, on_plex):
    kid = person(app, on_plex)
    m = page(kid, "movie", 603)
    assert m["state"] == "available" and m["on_media_only"] is True
    assert m["play"]["url"] == plex_link("101")
    # Radarr doesn't have it, so it can't be freed up here.
    assert m["free_up"]["can"] is False
    other = page(kid, "movie", 604)
    assert other["state"] == "none" and not other.get("on_media_only")

    card = next(
        c
        for c in kid.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
        if c["tmdb_id"] == 603
    )
    assert card["state"] == "available" and card["badge"]["on"] == "Plex"

    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 409 and r.json()["detail"] == "The Matrix is already on Plex."


def test_discover_leaves_out_what_plex_has(app, on_plex):
    kid = person(app, on_plex)
    rows = kid.get("/api/discover", params={"kind": "movie"}).json()["rows"]
    ids = {i["tmdb_id"] for row in rows for i in row["items"]}
    assert ids and 603 not in ids


def test_a_show_plex_has_some_seasons_of(app, on_plex):
    kid = person(app, on_plex)
    bb = page(kid, "tv", 1396)
    seasons = {s["number"]: s for s in bb["seasons"]}
    # TMDB lists 7 and 13 episodes: Plex has them all. Season 3 isn't there.
    assert seasons[1]["state"] == "available" and seasons[1]["media"] is True
    assert seasons[2]["state"] == "available"
    assert seasons[3]["state"] == "none" and seasons[3]["media"] is False
    assert bb["state"] == "partial" and bb["on_media_only"] is True
    assert seasons[1]["free_up"]["can"] is False

    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    assert r.status_code == 409 and "already on the server" in r.json()["detail"]
    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1, 3]})
    assert r.status_code == 201, r.text
    assert r.json()["seasons"] == [3], "only the season Plex doesn't have"


def test_part_of_a_season_can_still_be_asked_for(app, ready, libs):
    _jellyfin(ready)
    read_again()
    kid = person(app, ready)
    seasons = {s["number"]: s for s in page(kid, "tv", 1396)["seasons"]}
    # Jellyfin has 1 of season 2's 13 episodes: it can still be asked for.
    assert seasons[1]["state"] == "available"
    assert seasons[2]["state"] == "none" and seasons[2]["have"] == 1


def test_a_request_is_ready_once_plex_has_it(app, ready, fakes, libs):
    req = ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()
    assert req["status"] == "approved"
    tracking.check_now("radarr")
    with SessionLocal() as db:
        assert db.get(MediaRequest, req["id"]).status == "approved", "Radarr hasn't got it"
    # Plex gets it from somewhere else.
    libs.plex_movies.append(
        {"ratingKey": "104", "title": "The Matrix Reloaded", "Guid": [{"id": "tmdb://604"}]}
    )
    r = _plex(ready, libs, OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    ready.put("/api/settings/media/plex", json={"machine_id": SERVER})
    read_again()
    tracking.check_now("radarr")
    with SessionLocal() as db:
        assert db.get(MediaRequest, req["id"]).status == "available"
    assert ready.get(f"/api/requests/{req['id']}").json()["play"]["url"] == plex_link("104")


def test_4k_isnt_what_plex_has(app, ready, libs):
    """A 4K copy is only what a 4K Radarr has: Plex doesn't say."""
    r = _plex(ready, libs, OWNER, purpose="connect")
    assert r.status_code == 200
    ready.put("/api/settings/media/plex", json={"machine_id": SERVER})
    read_again()
    with SessionLocal() as db:
        assert 603 in discover.movies_available(db)
        assert 603 not in discover.movies_in_4k(db)
