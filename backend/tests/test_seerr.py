"""Gap 12: copying users and open requests from Overseerr, Jellyseerr or
Seerr, through Seerr's API."""

import httpx
import pytest
from sqlalchemy import select

from requestarr.db import SessionLocal
from requestarr.models import MediaLink, MediaRequest, User
from requestarr.services import config, ombi, seerr

from .conftest import make_user
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr
from .fake_tmdb import FakeTmdb

SEERR_URL = "http://seerr.test:5055"
SEERR_KEY = "eeeeeeeeeeeeeeeeeeeeeeee"
RADARR_4K_URL = "http://radarr4k.test:7878"


class FakeSeerr:
    """Seerr's API, as much as Requestarr reads: lists a page at a time."""

    def __init__(self, *, users=(), requests=(), titles=None, issues=0):
        self.users, self.requests, self.issues = list(users), list(requests), issues
        self.titles = titles or {}
        self.seen: list[tuple[str, dict]] = []
        self.not_seerr = False

    def page(self, rows, q):
        take, skip = int(q.get("take", 10)), int(q.get("skip", 0))
        return {
            "pageInfo": {"pages": -(-len(rows) // take), "pageSize": take, "results": len(rows), "page": 1},
            "results": rows[skip : skip + take],
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        path = request.url.path
        self.seen.append((path, q))
        if self.not_seerr:
            return httpx.Response(200, text="<html>Synology DSM</html>")
        if path == "/api/v1/status":
            return httpx.Response(200, json={"version": "2.7.3", "commitTag": "local"})
        if request.headers.get("X-Api-Key") != SEERR_KEY:
            return httpx.Response(403, json={"message": "You do not have permission"})
        if path == "/api/v1/user":
            return httpx.Response(200, json=self.page(self.users, q))
        if path == "/api/v1/request":
            return httpx.Response(200, json=self.page(self.requests, q))
        if path == "/api/v1/issue":
            return httpx.Response(200, json=self.page([{"id": n} for n in range(self.issues)], q))
        kind, _, number = path.removeprefix("/api/v1/").partition("/")
        if kind in ("movie", "tv") and number.isdigit() and (kind, int(number)) in self.titles:
            return httpx.Response(200, json=self.titles[(kind, int(number))])
        return httpx.Response(404, json={"message": "Not found"})


class Fakes:
    def __init__(self):
        self.arr = FakeArr()
        self.uhd = FakeArr()
        self.tmdb = FakeTmdb()
        self.seerr = FakeSeerr()

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "api.themoviedb.org":
            return self.tmdb.handle(request)
        if host == "seerr.test":
            return self.seerr.handle(request)
        if host in ("radarr4k.test", "sonarr4k.test"):
            request.url = request.url.copy_with(host=host.replace("4k", ""))
            return self.uhd.handle(request)
        return self.arr.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(seerr, "SYNC", True)
    monkeypatch.setattr(seerr, "_job", None)
    monkeypatch.setattr(seerr, "PAGE", 2)  # several pages even with a few rows
    return f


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
    r = admin_client.put("/api/settings/seerr", json={"url": SEERR_URL + "/", "api_key": SEERR_KEY})
    assert r.status_code == 200, r.text
    assert r.json() == {"url": SEERR_URL, "api_key_set": True, "users": 0}
    return admin_client


def user(n, name=None, *, permissions=32, plex=None, jellyfin=None, kind=1, email=None, **extra):
    return {
        "id": n,
        "email": email or f"user{n}@example.test",
        "username": name,
        "plexUsername": f"plex{n}" if plex else None,
        "plexId": plex,
        "jellyfinUsername": f"jelly{n}" if jellyfin else None,
        "jellyfinUserId": jellyfin,
        "userType": kind,
        "displayName": name or (f"plex{n}" if plex else f"jelly{n}" if jellyfin else f"user{n}@example.test"),
        "permissions": permissions,
        "movieQuotaLimit": extra.get("quota"),
        "tvQuotaLimit": None,
        "createdAt": "2025-01-01T00:00:00.000Z",
    }


def ask(n, who, tmdb, *, status=1, kind="movie", media_status=1, four_k=False, seasons=(), tvdb=None):
    return {
        "id": n,
        "status": status,
        "type": kind,
        "is4k": four_k,
        "createdAt": "2026-11-02T18:22:05.000Z",
        "requestedBy": {"id": who, "displayName": "someone"},
        "media": {
            "id": 100 + n,
            "mediaType": kind,
            "tmdbId": tmdb,
            "tvdbId": tvdb,
            "status": 1 if four_k else media_status,
            "status4k": media_status if four_k else 1,
        },
        "seasons": [{"id": s, "seasonNumber": s, "status": st} for s, st in seasons],
    }


MOVIE_TITLES = {
    603: ("The Matrix", "1999-03-31"),
    604: ("The Matrix Reloaded", "2003-05-15"),
    605: ("The Matrix Revolutions", "2003-11-05"),
    550: ("Fight Club", "1999-10-15"),
    551: ("Declined one", "2000-01-01"),
    552: ("Already watched", "2000-01-01"),
    553: ("On the server", "2000-01-01"),
    554: ("Big screen", "2010-07-16"),
    555: ("Orphan", "2001-01-01"),
}


def titles():
    out = {
        ("movie", n): {"id": n, "title": t, "releaseDate": d, "posterPath": f"/p{n}.jpg", "externalIds": {}}
        for n, (t, d) in MOVIE_TITLES.items()
    }
    out[("tv", 1396)] = {
        "id": 1396,
        "name": "Breaking Bad",
        "firstAirDate": "2008-01-20",
        "posterPath": "/bb.jpg",
        "externalIds": {"tvdbId": 81189, "imdbId": "tt0903747"},
    }
    return out


FAMILY = dict(
    users=[
        user(1, "seerradmin", permissions=2, plex=1001),
        user(2, plex=2002, permissions=32 | 1024),
        user(3, "mom", permissions=32 | 128, email="mom@example.test"),
        user(4, jellyfin="abc123def", kind=3, permissions=16),
        user(5, "Boss", plex=5005),  # same name as the admin here
    ],
    requests=[
        ask(1, 2, 603),  # waiting
        ask(2, 3, 604, status=2),  # approved, and Radarr has it
        ask(3, 2, 605, status=4),  # approved, but sending it failed
        ask(4, 2, 551, status=3),  # declined: left out
        ask(5, 2, 552, status=5),  # finished: left out
        ask(6, 2, 553, status=2, media_status=5),  # on the server: left out
        ask(7, 2, 554, four_k=True),  # 4K
        ask(8, 9, 555),  # the user is gone
        ask(9, 4, 9999),  # Seerr can't say what this is
        ask(10, 4, 1396, kind="tv", seasons=((1, 1), (2, 3), (3, 2))),  # season 2 declined
        ask(11, 3, 550),
    ],
    issues=3,
)


def family(fakes):
    fakes.seerr.users = FAMILY["users"]
    fakes.seerr.requests = FAMILY["requests"]
    fakes.seerr.issues = FAMILY["issues"]
    fakes.seerr.titles = titles()
    fakes.arr.have_movie(604, has_file=False)


def imported(client, dry_run: bool) -> dict:
    r = client.post("/api/settings/seerr/import", json={"dry_run": dry_run})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] == "done", job
    assert client.get("/api/settings/seerr/import").json() == job
    return job["result"]


def names():
    users, reqs, links = rows()
    return sorted(users), sorted(reqs), sorted(links)


def rows():
    with SessionLocal() as db:
        users = {u.username: u for u in db.scalars(select(User))}
        reqs = {r.title: r for r in db.scalars(select(MediaRequest))}
        links = {(link.kind, link.ref): link.user_id for link in db.scalars(select(MediaLink))}
        return users, reqs, links


# --- connecting ---------------------------------------------------------------------


def test_connect_checks_the_address_and_key(admin_client, fakes):
    r = admin_client.put("/api/settings/seerr", json={"url": SEERR_URL, "api_key": "wrong"})
    assert r.status_code == 502
    assert "turned down the API key" in r.json()["detail"]
    fakes.seerr.not_seerr = True
    r = admin_client.put("/api/settings/seerr", json={"url": SEERR_URL, "api_key": SEERR_KEY})
    assert r.status_code == 502 and "not like Seerr" in r.json()["detail"]
    fakes.seerr.not_seerr = False
    fakes.seerr.users = [user(n) for n in range(1, 6)]
    r = admin_client.put("/api/settings/seerr", json={"url": SEERR_URL, "api_key": SEERR_KEY})
    assert r.status_code == 200 and r.json()["users"] == 5
    # The key is never sent back.
    assert SEERR_KEY not in admin_client.get("/api/settings/seerr").text
    r = admin_client.put("/api/settings/seerr", json={"url": "http://other.test:5055"})
    assert r.status_code == 422 and "again" in r.json()["detail"]
    assert admin_client.delete("/api/settings/seerr").json() == {"url": None, "api_key_set": False}


def test_only_admins(app, ready):
    make_user(ready, "kid", "kid password 1", must_change_password=False)
    from .conftest import sign_in

    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/seerr").status_code == 403
    assert kid.post("/api/settings/seerr/import", json={"dry_run": True}).status_code == 403


# --- the copy -----------------------------------------------------------------------


def test_trial_run_saves_nothing(ready, fakes):
    family(fakes)
    before = names()
    out = imported(ready, True)
    assert out["dry_run"] is True and out["new_profiles"] == 4
    assert names() == before
    lines = out["lines"]
    assert lines[0] == "Trial run: nothing was saved."
    assert "  TMDB 9999: Seerr couldn't say what it is" in lines
    assert "  Orphan: the Seerr user who asked is gone" in lines
    assert "  Big screen: asked for in 4K, and no 4K Radarr is set up here" in lines
    assert "Not copied: 3 open issue reports (Requestarr doesn't take them)." in lines
    assert any(line.startswith("Note: Could ask for 4K in Seerr: ") for line in lines)
    # Seerr was asked a page at a time.
    pages = [q["skip"] for path, q in fakes.seerr.seen if path == "/api/v1/request"]
    assert pages == ["0", "2", "4", "6", "8", "10"]


def test_copy(ready, fakes):
    family(fakes)
    out = imported(ready, False)
    assert out["lines"][0] == "Copied from Seerr."
    users, reqs, links = rows()
    # People: admin, auto-approve, request manager; names from Plex or
    # Jellyfin when Seerr has no user name.
    assert users["seerradmin"].role == "admin"
    assert users["plex2"].role == "user" and not users["plex2"].auto_approve
    assert users["mom"].auto_kinds == ["movie", "tv"] and users["mom"].email == "mom@example.test"
    assert users["jelly4"].role_ref.key == "manager"
    assert all(not u.password_hash for name, u in users.items() if name != "Boss")
    # Seerr's "Boss" is matched to the admin here by name only, so it gets
    # no Plex link: a name proves nothing.
    assert ("plex", "5005") not in links
    assert any("Boss (Seerr) → Boss (same name)" in line for line in out["lines"])
    # New profiles sign in with their Plex or Jellyfin account.
    assert links[("plex", "1001")] == users["seerradmin"].id
    assert links[("plex", "2002")] == users["plex2"].id
    assert links[("jellyfin", "abc123def")] == users["jelly4"].id
    assert "Can sign in with their media server account:" in out["lines"]
    # Requests.
    assert set(reqs) == {
        "The Matrix",
        "The Matrix Reloaded",
        "The Matrix Revolutions",
        "Breaking Bad",
        "Fight Club",
    }
    assert reqs["The Matrix"].status == "pending" and reqs["The Matrix"].user_id == users["plex2"].id
    assert reqs["The Matrix"].year == 1999 and reqs["The Matrix"].poster.endswith("/p603.jpg")
    assert reqs["The Matrix Reloaded"].status == "approved" and reqs["The Matrix Reloaded"].arr_id
    assert reqs["The Matrix Revolutions"].status == "pending"  # failed in Seerr: waits again
    bb = reqs["Breaking Bad"]
    assert (bb.tvdb_id, bb.tmdb_id, bb.season_list, bb.imdb_id) == (81189, 1396, [1, 3], "tt0903747")
    assert reqs["The Matrix"].ombi_ref == "movie:seerr:1"
    # Nothing is copied twice.
    again = imported(ready, False)
    assert again["movies"] == 0 and again["shows"] == 0 and again["new_profiles"] == 0
    assert len(rows()[1]) == 5


def test_4k_requests_go_to_the_4k_radarr(ready, fakes):
    family(fakes)
    r = ready.post(
        "/api/settings/servers/radarr",
        json={
            "url": RADARR_4K_URL,
            "api_key": RADARR_KEY,
            "root_folder": "/movies",
            "quality_profile_id": 7,
            "name": "Radarr 4K",
            "is_4k": True,
        },
    )
    assert r.status_code == 201, r.text
    imported(ready, False)
    big = rows()[1]["Big screen"]
    assert big.is_4k and big.status == "pending"


def test_profile_with_the_same_plex_account_is_the_same_person(ready, fakes):
    family(fakes)
    made = make_user(ready, "kiddo", "kid password 1")
    with SessionLocal() as db:
        db.add(MediaLink(user_id=made["id"], kind="plex", ref="2002", name="plex2"))
        db.commit()
    out = imported(ready, False)
    users, reqs, _ = rows()
    assert "plex2" not in users
    assert reqs["The Matrix"].user_id == made["id"]
    assert any("plex2 (Seerr) → kiddo (same Plex account)" in line for line in out["lines"])


def test_an_admin_picks_who_is_who(ready, fakes):
    family(fakes)
    made = make_user(ready, "grandma", "gran password 1")
    r = ready.put("/api/settings/seerr/matches", json={"matches": {"seerr:3": made["id"]}})
    assert r.status_code == 200 and r.json()["matches"] == {"seerr:3": made["id"]}
    assert ready.put("/api/settings/seerr/matches", json={"matches": {"u-ombi": 1}}).status_code == 422
    imported(ready, False)
    users, reqs, _ = rows()
    assert "mom" not in users and reqs["Fight Club"].user_id == made["id"]


def test_one_copy_at_a_time(ready, fakes):
    family(fakes)
    assert ombi.RUNNING.acquire(blocking=False)
    try:
        r = ready.post("/api/settings/seerr/import", json={"dry_run": True})
        assert r.status_code == 502 and "already running" in r.json()["detail"]
    finally:
        ombi.RUNNING.release()
