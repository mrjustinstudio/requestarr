"""Timing harness for the Ombi import (not part of the test suite: run it by
name, `pytest tests/bench_ombi.py -s`). A large fake Ombi, and each app
answering about as fast as real ones on a home server."""

import time
from collections import defaultdict

import httpx

from requestarr.services import config, ombi

from . import fake_tmdb
from .fake_tmdb import TMDB_KEY
from .test_ombi import FakeOmbi, connect_ombi, fakes, ready  # noqa: F401

# Seconds per call, by host.
DELAY = {"ombi.test": 1.5, "api.themoviedb.org": 0.3, "radarr.test": 0.035, "sonarr.test": 0.04}
# Measured on a home server (7,167 movies, 1,043 shows): a whole library, and
# Sonarr's /series?tvdbId= (21.2 s the first time, then 1.6 s).
WHOLE = {("radarr", "/movie"): 8.0, ("sonarr", "/series"): 9.2}
FILTERED_SERIES = [21.2]


def big_ombi() -> FakeOmbi:
    users = [{"id": f"u{n}", "name": f"person{n}"} for n in range(30)]
    movies = [
        {"id": n, "title": f"Movie {n}", "tmdb": 10000 + n, "user": f"u{n % 30}", "available": n % 5 != 0}
        for n in range(2000)
    ]
    shows = []
    for n in range(600):
        shows.append(
            {
                "id": n,
                "parent": n,
                "title": f"Show {n}",
                "user": f"u{n % 30}",
                "seasons": [1, 2],
                "available": n % 3 != 0,
                "tvdb": 0 if n % 5 < 3 else 500000 + n,
                "tmdb": 90000 + n,
            }
        )
    return FakeOmbi(users=users, movies=movies, shows=shows)


def test_how_long_a_big_import_takes(ready, fakes, monkeypatch):  # noqa: F811
    fakes.ombi = big_ombi()
    monkeypatch.setattr(fake_tmdb, "TVDB", {90000 + n: 500000 + n for n in range(600)})
    assert ready.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    spent: dict[str, float] = defaultdict(float)
    calls: dict[str, int] = defaultdict(int)

    def slow(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        app = host.split(".")[0]
        path = request.url.path.removeprefix("/api/v3")
        for name, delay in DELAY.items():
            if host.endswith(name.split(".")[0] + ".test") or host == name:
                if request.method == "GET" and (app, path) in WHOLE:
                    if request.url.params:
                        delay = FILTERED_SERIES[0] if app == "sonarr" else delay
                        if app == "sonarr":
                            FILTERED_SERIES[0] = 1.6
                    else:
                        delay = WHOLE[(app, path)]
                time.sleep(delay)
                spent[name] += delay
                calls[name] += 1
        return fakes.handle(request)

    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(slow))
    monkeypatch.setattr(ombi, "SYNC", True)
    start = time.monotonic()
    r = ready.post("/api/settings/ombi/import", json={"dry_run": True})
    took = time.monotonic() - start
    print(f"\nstatus {r.status_code}, total {took:.1f} s")
    for name in DELAY:
        print(f"  {name}: {calls[name]} calls, {spent[name]:.1f} s waiting")
    job = r.json()
    print(
        "  state:",
        job.get("state"),
        "result:",
        {k: (job.get("result") or {}).get(k) for k in ("new_profiles", "movies", "shows")},
    )
    print("  phases:", {k: round(v, 1) for k, v in ombi.current().progress.phases.items()})
