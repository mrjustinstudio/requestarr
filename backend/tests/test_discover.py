"""Step 6: Discover's Trending and Popular rows from TMDB, minus what's on
the server, and the TMDB key in Settings."""

import threading
import time

import httpx
import pytest

from requestarr.services import config, discover

from .conftest import make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr
from .fake_tmdb import TMDB_KEY, TMDB_TOKEN, FakeTmdb


class Fakes:
    def __init__(self):
        self.arr = FakeArr()
        self.tmdb = FakeTmdb()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.themoviedb.org":
            return self.tmdb.handle(request)
        return self.arr.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(discover, "SYNC", True)
    discover.clear_caches()
    yield f
    wait_for_reads()
    discover.clear_caches()


def wait_for_reads() -> None:
    """Until no library read is under way in the background."""
    deadline = time.monotonic() + 10
    while discover._loading and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not discover._loading, "a library read never ended"


def hold_sonarrs_list(monkeypatch, fakes) -> threading.Event:
    """Sonarr's whole-library read waits until the returned event is set,
    like a busy Sonarr that takes minutes."""
    gate = threading.Event()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "sonarr.test" and request.url.path.endswith("/series"):
            assert gate.wait(10), "the test never let Sonarr answer"
        return fakes.handle(request)

    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(handle))
    return gate


def series_reads(fakes) -> int:
    return len([c for c in fakes.arr.calls if c[:3] == ("sonarr", "GET", "/series")])


def connect(admin, service):
    url, key, folder = (
        (RADARR_URL, RADARR_KEY, "/movies") if service == "radarr" else (SONARR_URL, SONARR_KEY, "/tv")
    )
    r = admin.put(
        f"/api/settings/services/{service}",
        json={"url": url, "api_key": key, "root_folder": folder, "quality_profile_id": 7},
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def ready(admin_client, fakes):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid"):
    make_user(admin, name, f"{name} password 1", must_change_password=False)
    return sign_in(app, name, f"{name} password 1")


def rows(client) -> dict:
    r = client.get("/api/discover")
    assert r.status_code == 200, r.text
    return {row["id"]: row for row in r.json()["rows"]}


def titles(row) -> list[str]:
    return [i["title"] for i in row["items"]]


# --- the key -------------------------------------------------------------------------


def test_discover_waits_for_a_tmdb_key(app, admin_client, fakes):
    connect(admin_client, "radarr")
    kid = person(app, admin_client)
    assert kid.get("/api/discover").json() == {"ready": False, "rows": []}
    assert admin_client.get("/api/settings/tmdb").json()["key_set"] is False


def test_the_key_is_checked_kept_and_never_shown(app, admin_client, fakes):
    r = admin_client.put("/api/settings/tmdb", json={"key": "wwwwwwwwwwwwwwww"})
    assert r.status_code == 502 and "turned down the key" in r.json()["detail"]
    assert admin_client.get("/api/settings/tmdb").json()["key_set"] is False

    r = admin_client.put("/api/settings/tmdb", json={"key": f"  {TMDB_KEY}  "})
    assert r.json()["key_set"] is True
    assert TMDB_KEY not in admin_client.get("/api/settings/tmdb").text

    # The longer read access token works too.
    assert admin_client.put("/api/settings/tmdb", json={"key": TMDB_TOKEN}).json()["key_set"] is True
    assert admin_client.delete("/api/settings/tmdb").json()["key_set"] is False

    kid = person(app, admin_client)
    assert kid.get("/api/settings/tmdb").status_code == 403
    assert kid.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 403


def test_test_checks_the_typed_tmdb_key_and_keeps_nothing(app, admin_client, fakes):
    r = admin_client.post("/api/settings/tmdb/test", json={})
    assert r.status_code == 422 and "Paste the TMDB key" in r.json()["detail"]
    r = admin_client.post("/api/settings/tmdb/test", json={"key": "wwwwwwwwwwwwwwww"})
    assert r.status_code == 502 and "turned down the key" in r.json()["detail"]
    assert admin_client.post("/api/settings/tmdb/test", json={"key": f" {TMDB_KEY} "}).json()["ok"] is True
    assert admin_client.get("/api/settings/tmdb").json()["key_set"] is False
    # Blank tests the saved one.
    admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert admin_client.post("/api/settings/tmdb/test", json={"key": ""}).json()["ok"] is True
    kid = person(app, admin_client)
    assert kid.post("/api/settings/tmdb/test", json={"key": TMDB_KEY}).status_code == 403


# --- the rows -----------------------------------------------------------------------


def test_rows_leave_out_whats_on_the_server(app, ready, fakes):
    fakes.arr.have_movie(603)  # on the server
    fakes.arr.have_movie(605, has_file=False)  # Radarr is looking for it
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})  # every season there
    kid = person(app, ready)

    got = rows(kid)
    assert list(got) == ["trending-movie", "popular-movie", "trending-tv", "popular-tv"]
    trending = got["trending-movie"]
    assert titles(trending) == ["The Matrix Reloaded", "The Matrix Revolutions"]
    assert [i["state"] for i in trending["items"]] == ["none", "requested"]
    assert trending["items"][0] | {"overview": ""} == {
        "kind": "movie",
        "tmdb_id": 604,
        "title": "The Matrix Reloaded",
        "year": 2003,
        "poster": None,
        "overview": "",
        "state": "none",
        "mine": False,
        "joinable": False,
        # Nothing asked for it: no status badge.
        "badge": None,
        "request_ids": [],
        # Not on the server: nothing to play.
        "play": None,
    }
    # In Radarr and wanted, not through a request here.
    assert trending["items"][1]["badge"]["stage"] == "searching"
    assert titles(got["popular-movie"]) == ["The Matrix Revolutions", "The Matrix Reloaded"]

    tv = got["trending-tv"]["items"]
    assert [(i["title"], i["tvdb_id"], i["state"]) for i in tv] == [("Game of Thrones", 121361, "none")]


def test_partly_there_shows_stay_and_requests_count(app, ready, fakes):
    fakes.arr.have_show(81189, {1: True})
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201
    got = rows(kid)
    reloaded = next(i for i in got["trending-movie"]["items"] if i["tmdb_id"] == 604)
    assert reloaded["state"] == "requested"
    bb = next(i for i in got["popular-tv"]["items"] if i["tvdb_id"] == 81189)
    assert (bb["in_library"], bb["state"]) == (True, "none")
    assert bb["poster"] == "https://image.tmdb.org/t/p/w342/bb.jpg"


def test_tmdb_is_asked_once_an_hour(app, ready, fakes):
    kid = person(app, ready)
    rows(kid)
    rows(kid)
    assert fakes.tmdb.calls.count("/trending/movie/week") == 2, "two pages, once"
    assert fakes.tmdb.calls.count("/tv/1396/external_ids") == 1
    radarr_lists = [c for c in fakes.arr.calls if c[:3] == ("radarr", "GET", "/movie")]
    assert len(radarr_lists) == 1


def test_one_row_at_a_time(app, ready, fakes):
    kid = person(app, ready)
    got = kid.get("/api/discover?kind=movie&row=trending").json()
    assert [r["id"] for r in got["rows"]] == ["trending-movie"]
    got = kid.get("/api/discover?kind=tv&row=popular").json()
    assert [r["id"] for r in got["rows"]] == ["popular-tv"]
    assert kid.get("/api/discover?kind=tv&row=newest").status_code == 422


def test_a_row_that_cant_load_says_why(app, ready, fakes):
    discover.clear_caches()
    fakes.tmdb.down = True
    got = rows(person(app, ready))
    assert {row["error"] for row in got.values()} == {"Can't reach TMDB."}
    assert all(row["items"] == [] for row in got.values())


def test_rows_need_their_app_connected(app, admin_client, fakes):
    connect(admin_client, "radarr")
    admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert list(rows(admin_client)) == ["trending-movie", "popular-movie"]


def test_one_show_with_its_seasons(app, ready, fakes):
    fakes.arr.have_show(81189, {1: True})
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    show = kid.get("/api/search/tv/81189").json()
    assert show["title"] == "Breaking Bad"
    assert [(s["number"], s["state"]) for s in show["seasons"]] == [
        (1, "available"),
        (2, "requested"),
        (3, "none"),
    ]
    fresh = kid.get("/api/search/tv/121361").json()
    assert [s["state"] for s in fresh["seasons"]] == ["none", "none"]
    assert kid.get("/api/search/tv/0").status_code == 422


# --- a slow Sonarr --------------------------------------------------------------


def tvdb_ids(row) -> list[int]:
    return [i["tvdb_id"] for i in row["items"]]


def test_an_old_library_is_shown_while_a_new_one_is_read(app, ready, fakes, monkeypatch):
    monkeypatch.setattr(discover, "SYNC", False)
    kid = person(app, ready)
    assert 81189 in tvdb_ids(rows(kid)["trending-tv"])

    # Five minutes on, Sonarr has the whole show but is slow to say so.
    for key, (saved, data) in list(discover._library.items()):
        discover._library[key] = (saved - discover.LIBRARY_TTL - 1, data)
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})
    gate = hold_sonarrs_list(monkeypatch, fakes)

    # The page doesn't wait: it shows the last copy while the new one is read.
    began = time.monotonic()
    got = rows(kid)
    assert time.monotonic() - began < 5
    assert got["trending-tv"]["error"] is None
    assert 81189 in tvdb_ids(got["trending-tv"])
    assert ("sonarr", SONARR_URL) in discover._loading

    gate.set()
    wait_for_reads()
    assert 81189 not in tvdb_ids(rows(kid)["trending-tv"])


def test_a_slow_first_read_says_so_and_finishes_in_the_background(app, ready, fakes, monkeypatch):
    monkeypatch.setattr(discover, "SYNC", False)
    monkeypatch.setattr(discover, "COLD_WAIT", 0.2)
    gate = hold_sonarrs_list(monkeypatch, fakes)
    kid = person(app, ready)

    got = rows(kid)
    assert got["trending-movie"]["items"] and got["trending-movie"]["error"] is None
    for row in ("trending-tv", "popular-tv"):
        assert got[row]["items"] == []
        assert got[row]["error"] == (
            "Still reading Sonarr's library: it's slow to answer right now. Try again in a minute."
        )

    gate.set()
    wait_for_reads()
    got = rows(kid)
    assert got["trending-tv"]["error"] is None and got["trending-tv"]["items"]
    assert series_reads(fakes) == 1, "both TV rows shared one read"


def test_a_failed_read_says_why(app, ready, fakes):
    kid = person(app, ready)
    fakes.arr.down = True
    got = rows(kid)
    assert got["trending-movie"]["error"] == "Can't reach Radarr."
    assert got["trending-tv"]["error"] == "Can't reach Sonarr."

    fakes.arr.down = False
    assert rows(kid)["trending-tv"]["error"] is None, "the next visit tries again"


# --- saved lists ------------------------------------------------------------------


def forget_memory() -> None:
    """What a restart does: everything kept in memory is gone; the
    database stays."""
    with discover._lock:
        discover._rows.clear()
        discover._library.clear()
        discover._books.clear()
        discover._tvdb.clear()
        discover._tvdb_loaded = False


def tmdb_lists(fakes) -> int:
    return len([c for c in fakes.tmdb.calls if c.startswith(("/trending/", "/movie/popular", "/tv/popular"))])


def test_saved_lists_survive_a_restart(app, ready, fakes):
    fakes.arr.have_movie(603)
    kid = person(app, ready)
    before = rows(kid)
    calls = (tmdb_lists(fakes), len(fakes.arr.calls), len(fakes.tmdb.calls))

    forget_memory()
    fakes.tmdb.down = True
    after = rows(kid)
    assert after == before, "the same rows, from the database"
    assert (tmdb_lists(fakes), len(fakes.arr.calls), len(fakes.tmdb.calls)) == calls, "nothing asked again"


def test_a_page_uses_an_old_list_while_tmdb_is_down(app, ready, fakes):
    kid = person(app, ready)
    assert titles(rows(kid)["trending-movie"])
    for key, (saved, items) in list(discover._rows.items()):
        discover._rows[key] = (saved - discover.ROW_TTL[key[1]] * discover.PAGE_SLACK - 1, items)
    fakes.tmdb.down = True
    got = rows(kid)["trending-movie"]
    assert got["error"] is None and titles(got)


def test_the_refresh_renews_only_what_is_due(app, ready, fakes):
    kid = person(app, ready)
    rows(kid)
    lists, series = tmdb_lists(fakes), series_reads(fakes)

    # Fresh lists aren't fetched again; the libraries are read every time.
    discover.refresh()
    assert tmdb_lists(fakes) == lists
    assert series_reads(fakes) == series + 1

    # Trending is due after 6 hours, Popular after a day.
    for key, (saved, items) in list(discover._rows.items()):
        discover._rows[key] = (saved - discover.ROW_TTL["trending"] - 1, items)
    discover.refresh()
    assert fakes.tmdb.calls.count("/trending/movie/week") == 4, "two pages, again"
    assert fakes.tmdb.calls.count("/movie/popular") == 2, "two pages, once"


def test_the_refresh_fills_the_lists_before_anyone_visits(app, ready, fakes):
    discover.refresh()
    lists, reads = tmdb_lists(fakes), len(fakes.arr.calls)
    assert lists and reads
    kid = person(app, ready)
    assert rows(kid)["trending-tv"]["items"]
    assert (tmdb_lists(fakes), len(fakes.arr.calls)) == (lists, reads), "the page waited on nothing"


def test_a_webhook_reads_the_library_again(app, ready, fakes):
    kid = person(app, ready)
    assert 81189 in tvdb_ids(rows(kid)["trending-tv"])
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})
    assert 81189 in tvdb_ids(rows(kid)["trending-tv"]), "the saved copy, until told"

    hooks = ready.get("/api/settings/tracking").json()["hooks"]
    assert kid.post(hooks["sonarr"], json={"eventType": "Download"}).status_code == 202
    assert 81189 not in tvdb_ids(rows(kid)["trending-tv"])


def test_a_webhook_during_a_read_reads_once_more(app, ready, fakes, monkeypatch):
    monkeypatch.setattr(discover, "SYNC", False)
    kid = person(app, ready)
    rows(kid)
    wait_for_reads()
    reads = series_reads(fakes)

    gate = hold_sonarrs_list(monkeypatch, fakes)
    discover.refresh()  # a read starts and waits on Sonarr
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})
    discover.library_changed("sonarr")  # Sonarr says something arrived meanwhile
    gate.set()
    wait_for_reads()
    assert series_reads(fakes) == reads + 2
    assert 81189 not in tvdb_ids(rows(kid)["trending-tv"])


def test_a_webhook_before_any_visit_reads_nothing(app, ready, fakes):
    hooks = ready.get("/api/settings/tracking").json()["hooks"]
    before = series_reads(fakes)
    assert ready.post(hooks["sonarr"], json={}).status_code == 202
    assert series_reads(fakes) == before


def test_a_new_tmdb_key_keeps_the_libraries(app, ready, fakes):
    kid = person(app, ready)
    rows(kid)
    reads, lists = len(fakes.arr.calls), tmdb_lists(fakes)
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_TOKEN}).status_code == 200
    rows(kid)
    assert tmdb_lists(fakes) > lists, "TMDB's lists are fetched with the new key"
    radarr_lists = [c for c in fakes.arr.calls[reads:] if c[:3] == ("radarr", "GET", "/movie")]
    assert radarr_lists == [], "the libraries didn't need reading again"
