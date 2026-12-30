"""Search as you type on the server: each source's answer is kept for a few
minutes, the same search running twice asks the source once, a source that
says 429 gets a rest, every profile has a pace, and settled words can be
kept in recent searches."""

import threading
import time

import pytest

from requestarr.services import config, search_cache

from .fake_arr import FakeArr
from .test_requests import connect
from .test_searches import look, recent


@pytest.fixture
def arr(monkeypatch):
    fake = FakeArr()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    return fake


@pytest.fixture
def ready(admin_client, arr):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    return admin_client


def lookups(arr, app="radarr"):
    return [p for a, m, p, b in arr.calls if a == app and m == "GET" and p.endswith("/lookup")]


def test_the_same_words_ask_radarr_once_but_states_are_fresh(ready, arr):
    first = look(ready, "Matrix", keep="false")
    again = look(ready, "  matrix ", keep="false")
    assert len(lookups(arr)) == 1
    assert [r["title"] for r in first] == [r["title"] for r in again]
    # A request made meanwhile shows at once: only the outside answer is kept.
    target = first[0]
    r = ready.post("/api/requests", json={"kind": "movie", "tmdb_id": target["tmdb_id"]})
    assert r.status_code in (200, 201), r.text
    after = look(ready, "Matrix", keep="false")
    assert len(lookups(arr)) == 1
    assert next(x for x in after if x["tmdb_id"] == target["tmdb_id"])["state"] != "none"


def test_answers_go_stale(ready, arr, monkeypatch):
    look(ready, "Matrix", keep="false")
    monkeypatch.setattr(search_cache, "TTL", 0)
    look(ready, "Matrix", keep="false")
    assert len(lookups(arr)) == 2


def test_one_source_at_a_time_for_the_same_search():
    asked = []
    gate = threading.Event()

    def slow():
        asked.append(1)
        gate.wait(2)
        return [{"title": "Dune"}]

    out = []
    threads = [
        threading.Thread(target=lambda: out.append(search_cache.fetch("movie", ("dune",), slow)))
        for _ in range(3)
    ]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(3)
    assert asked == [1]
    assert out == [[{"title": "Dune"}]] * 3
    # Each gets its own copy, so changing one changes no other.
    out[0][0]["title"] = "changed"
    assert search_cache.fetch("movie", ("dune",), slow) == [{"title": "Dune"}]


class SlowDown(Exception):
    status = 429


def test_a_source_that_says_429_rests(monkeypatch):
    calls = []

    def busy():
        calls.append(1)
        raise SlowDown("TMDB asked to slow down.")

    with pytest.raises(SlowDown):
        search_cache.fetch("person", ("ann",), busy)
    with pytest.raises(SlowDown):
        search_cache.fetch("person", ("bob",), lambda: [{"id": 1}])
    assert calls == [1]
    # Other sources go on as usual.
    assert search_cache.fetch("movie", ("bob",), lambda: [1]) == [1]
    monkeypatch.setattr(search_cache, "BACKOFF", 0)
    search_cache.clear()
    assert search_cache.fetch("person", ("bob",), lambda: [{"id": 1}]) == [{"id": 1}]


def test_errors_are_not_kept():
    def broken():
        raise RuntimeError("no answer")

    with pytest.raises(RuntimeError):
        search_cache.fetch("book", ("emma",), broken)
    assert search_cache.fetch("book", ("emma",), lambda: ["Emma"]) == ["Emma"]


def test_each_profile_has_a_pace(ready, arr):
    ready.app.state.search_pace = search_cache.SearchPace(burst=3, rate=0.001)
    for _ in range(3):
        look(ready, "Matrix", keep="false")
    r = ready.get("/api/search", params={"kind": "movie", "q": "Matrix", "keep": "false"})
    assert r.status_code == 429
    assert "Wait a moment" in r.json()["detail"]


def test_the_pace_refills():
    pace = search_cache.SearchPace(burst=2, rate=1000)
    assert pace.allow(1) and pace.allow(1)
    time.sleep(0.01)
    assert pace.allow(1)
    slow = search_cache.SearchPace(burst=1, rate=0.0001)
    assert slow.allow(1) and not slow.allow(1)
    assert slow.allow(2)  # another profile has its own


def test_settled_words_go_into_recent_searches(ready, arr):
    look(ready, "Du", keep="false")
    look(ready, "Matrix", keep="false")
    assert recent(ready) == []
    r = ready.post("/api/searches", json={"kind": "all", "q": " Dune ", "found": 12})
    assert r.status_code == 204, r.text
    r = ready.post("/api/searches", json={"kind": "game", "q": "Zelda", "platform": "snes", "found": 3})
    assert r.status_code == 204, r.text
    rows = recent(ready)
    assert [(x["kind"], x["words"], x["found"]) for x in rows] == [("game", "Zelda", 3), ("all", "Dune", 12)]
    assert ready.post("/api/searches", json={"kind": "everything", "q": "x", "found": 0}).status_code == 422
    assert ready.post("/api/searches", json={"kind": "all", "q": "", "found": 0}).status_code == 422
