"""Several Radarr and Sonarr servers, some for 4K (services/config.py,
api/settings.py): adding them, the default one, and 4K requests for roles
that can ask for 4K (services/requesting.py, services/titles.py)."""

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import config, discover, titles, tracking

from .conftest import make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr
from .fake_tmdb import TMDB_KEY, FakeTmdb
from .test_discover import wait_for_reads

RADARR_4K_URL = "http://radarr4k.test:7878"
SONARR_4K_URL = "http://sonarr4k.test:8989"


class Fakes:
    """An HD Radarr and Sonarr, a 4K pair (their own libraries), and TMDB."""

    def __init__(self):
        self.arr = FakeArr()
        self.uhd = FakeArr()
        self.tmdb = FakeTmdb()

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "api.themoviedb.org":
            return self.tmdb.handle(request)
        if host in ("radarr4k.test", "sonarr4k.test"):
            request.url = request.url.copy_with(host=host.replace("4k", ""))
            return self.uhd.handle(request)
        return self.arr.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(discover, "SYNC", True)
    discover.clear_caches()
    titles.clear_caches()
    tracking._last.clear()
    yield f
    wait_for_reads()
    discover.clear_caches()
    titles.clear_caches()


def server_body(service, four_k=False, **extra) -> dict:
    url = {
        ("radarr", False): RADARR_URL,
        ("radarr", True): RADARR_4K_URL,
        ("sonarr", False): SONARR_URL,
        ("sonarr", True): SONARR_4K_URL,
    }[(service, four_k)]
    return {
        "url": url,
        "api_key": RADARR_KEY if service == "radarr" else SONARR_KEY,
        "root_folder": "/movies" if service == "radarr" else "/tv",
        "quality_profile_id": 7,
        **extra,
    }


@pytest.fixture
def ready(admin_client, fakes):
    for service in ("radarr", "sonarr"):
        r = admin_client.put(f"/api/settings/services/{service}", json=server_body(service))
        assert r.status_code == 200, r.text
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def add_server(admin, service, name, four_k=True, status=201, **extra):
    r = admin.post(
        f"/api/settings/servers/{service}",
        json=server_body(service, four_k, name=name, is_4k=four_k, **extra),
    )
    assert r.status_code == status, r.text
    return r.json()


def by_name(listing: dict, service: str) -> dict[str, dict]:
    return {s["name"]: s for s in listing[service]}


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def role_with_4k(admin, **changes) -> int:
    r = admin.post("/api/roles", json={"name": "Film fans", "four_k": True, **changes})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ask(client, status=201, **body):
    r = client.post("/api/requests", json=body)
    assert r.status_code == status, r.text
    return r.json()


# --- the servers ------------------------------------------------------------------------


def test_the_first_server_is_the_default_and_more_can_be_added(app, ready, fakes):
    listing = ready.get("/api/settings/servers").json()
    assert [(s["name"], s["is_4k"], s["is_default"]) for s in listing["radarr"]] == [("Radarr", False, True)]
    assert "api_key" not in listing["radarr"][0] and listing["radarr"][0]["api_key_set"]
    listing = add_server(ready, "radarr", "Radarr 4K")
    got = by_name(listing, "radarr")
    assert (got["Radarr 4K"]["is_4k"], got["Radarr 4K"]["is_default"]) == (True, True)
    assert got["Radarr"]["is_default"], "the HD one stays the default for HD"
    # A second HD one isn't the default until it's made it.
    listing = add_server(ready, "radarr", "Radarr anime", four_k=False)
    got = by_name(listing, "radarr")
    assert not got["Radarr anime"]["is_default"]
    listing = ready.post(f"/api/settings/servers/{got['Radarr anime']['id']}/default").json()
    got = by_name(listing, "radarr")
    assert (got["Radarr anime"]["is_default"], got["Radarr"]["is_default"]) == (True, False)
    # The old single-server route now means the default HD server.
    assert ready.get("/api/settings/services").json()["radarr"]["name"] == "Radarr anime"


def test_server_names_and_keys(app, ready, fakes):
    add_server(ready, "radarr", "Radarr 4K")
    r = ready.post(
        "/api/settings/servers/radarr", json=server_body("radarr", True, name="radarr 4k", is_4k=True)
    )
    assert r.status_code == 409 and "already a server called Radarr 4K" in r.json()["detail"]
    r = ready.post("/api/settings/servers/radarr", json=server_body("radarr", True, name="  ", is_4k=True))
    assert r.status_code == 422
    uhd = by_name(ready.get("/api/settings/servers").json(), "radarr")["Radarr 4K"]
    # A blank key means that server's own saved key, only at its address.
    body = server_body("radarr", True, api_key=None, name="Radarr UHD")
    r = ready.put(f"/api/settings/servers/{uhd['id']}", json=body)
    assert r.status_code == 200, r.text
    assert "Radarr UHD" in by_name(r.json(), "radarr")
    r = ready.post("/api/settings/services/radarr/test", json={"url": RADARR_4K_URL, "server_id": uhd["id"]})
    assert r.status_code == 200, r.text
    r = ready.post("/api/settings/services/radarr/test", json={"url": RADARR_URL, "server_id": uhd["id"]})
    assert r.status_code == 422 and "paste the API key again" in r.json()["detail"]
    r = ready.post("/api/settings/services/sonarr/test", json={"url": SONARR_URL, "server_id": uhd["id"]})
    assert r.status_code == 404


def test_removing_a_server(app, ready, fakes):
    listing = add_server(ready, "radarr", "Radarr 4K")
    uhd = by_name(listing, "radarr")["Radarr 4K"]
    with SessionLocal() as db:
        db.add(MediaRequest(kind="movie", title="Dune", tmdb_id=438631, status="approved", is_4k=True,
                            server_id=uhd["id"], arr_id=5))  # fmt: skip
        db.commit()
    r = ready.delete(f"/api/settings/servers/{uhd['id']}")
    assert r.status_code == 200, r.text
    assert [s["name"] for s in r.json()["radarr"]] == ["Radarr"]
    with SessionLocal() as db:
        req = db.query(MediaRequest).one()
        assert req.server_id is None, "followed on the default 4K server from now on"
    # The only HD server can go too; the next one added is the default.
    hd = r.json()["radarr"][0]
    assert ready.delete(f"/api/settings/servers/{hd['id']}").status_code == 200
    listing = add_server(ready, "radarr", "New Radarr", four_k=False)
    assert by_name(listing, "radarr")["New Radarr"]["is_default"]


def test_settings_roles_can_change_servers(app, ready, fakes):
    r = ready.post("/api/roles", json={"name": "Helpers", "settings": True})
    helper = person(app, ready, "helper", role_id=r.json()["id"])
    add_server(helper, "radarr", "Radarr 4K")
    kid = person(app, ready)
    assert kid.get("/api/settings/servers").status_code == 403


# --- 4K requests ------------------------------------------------------------------------


def test_4k_needs_the_right_and_a_4k_server(app, ready, fakes):
    kid = person(app, ready)
    assert kid.get("/api/auth/status").json()["kinds_4k"] == []
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "four_k": True})
    assert r.status_code == 403 and "can't ask for 4K" in r.json()["detail"]
    fan = person(app, ready, "fan", role_id=role_with_4k(ready))
    r = fan.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "four_k": True})
    assert r.status_code == 409 and "no 4K Radarr" in r.json()["detail"]
    add_server(ready, "radarr", "Radarr 4K")
    assert fan.get("/api/auth/status").json()["kinds_4k"] == ["movie"]
    r = fan.post("/api/requests", json={"kind": "book", "provider": "x", "foreign_id": "1", "four_k": True})
    assert r.status_code == 422


def test_a_4k_request_goes_to_the_4k_server(app, ready, fakes):
    add_server(ready, "radarr", "Radarr 4K", root_folder="/movies", quality_profile_id=4)
    fan = person(app, ready, "fan", role_id=role_with_4k(ready))
    hd = ask(fan, kind="movie", tmdb_id=603)
    uhd = ask(fan, kind="movie", tmdb_id=603, four_k=True)
    assert uhd["id"] != hd["id"], "4K isn't the same request as HD"
    assert (uhd["is_4k"], uhd["status"], hd["is_4k"]) == (True, "pending", False)
    # Asking again in 4K points at the 4K request.
    r = fan.post("/api/requests", json={"kind": "movie", "tmdb_id": 603, "four_k": True})
    assert r.status_code == 409 and "in 4K" in r.json()["detail"]
    r = ready.post(f"/api/requests/{uhd['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    sent = fakes.uhd.posts("radarr", "/movie")
    assert [(m["tmdbId"], m["qualityProfileId"]) for m in sent] == [(603, 4)]
    assert fakes.arr.posts("radarr", "/movie") == [], "nothing went to the HD Radarr"
    with SessionLocal() as db:
        req = db.get(MediaRequest, uhd["id"])
        four_k_id = by_name(ready.get("/api/settings/servers").json(), "radarr")["Radarr 4K"]["id"]
        assert req.server_id == four_k_id
    # Followed on the 4K server: it's there once that one has the file.
    for movie in fakes.uhd.radarr_library.values():
        movie["hasFile"] = True
    tracking.check_now("radarr")
    assert ready.get(f"/api/requests/{uhd['id']}").json()["status"] == "available"
    assert ready.get(f"/api/requests/{hd['id']}").json()["status"] == "pending"


def test_4k_auto_approve_is_the_roles(app, ready, fakes):
    add_server(ready, "radarr", "Radarr 4K")
    add_server(ready, "sonarr", "Sonarr 4K")
    fan = person(app, ready, "fan", role_id=role_with_4k(ready, auto_kinds=["movie"], auto_4k_kinds=["tv"]))
    movie = ask(fan, kind="movie", tmdb_id=603, four_k=True)
    assert movie["status"] == "pending", "HD movies approve themselves, 4K ones don't"
    show = ask(fan, kind="tv", tvdb_id=81189, seasons=[1], four_k=True)
    assert show["status"] == "approved"
    assert [s["tvdbId"] for s in fakes.uhd.posts("sonarr", "/series")] == [81189]
    roles = {x["name"]: x for x in ready.get("/api/roles").json()["roles"]}
    assert (roles["Film fans"]["four_k"], roles["Film fans"]["auto_4k_kinds"]) == (True, ["tv"])
    # Admins approve their own 4K requests.
    mine = ask(ready, kind="movie", tmdb_id=604, four_k=True)
    assert mine["status"] == "approved"


def test_4k_seasons_and_episodes(app, ready, fakes):
    add_server(ready, "sonarr", "Sonarr 4K")
    fan = person(app, ready, "fan", role_id=role_with_4k(ready))
    r = fan.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "missing": 1, "four_k": True})
    assert r.status_code == 422 and "whole seasons" in r.json()["detail"]
    fakes.uhd.have_show(81189, {1: True, 2: False})
    picker = fan.get("/api/search/tv/81189?four_k=true").json()
    assert {s["number"]: s["state"] for s in picker["seasons"]}[1] == "available"
    r = fan.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1], "four_k": True})
    assert r.status_code == 409 and "in 4K" in r.json()["detail"]
    kid = person(app, ready)
    assert kid.get("/api/search/tv/81189?four_k=true").status_code == 403


def test_a_title_page_says_where_it_stands_in_4k(app, ready, fakes):
    add_server(ready, "radarr", "Radarr 4K")
    fan = person(app, ready, "fan", role_id=role_with_4k(ready))
    kid = person(app, ready)
    assert "four_k" not in kid.get("/api/title/movie/603").json()
    page = fan.get("/api/title/movie/603").json()
    assert page["four_k"] == {"state": "none", "mine": False}
    ask(fan, kind="movie", tmdb_id=603, four_k=True)
    page = fan.get("/api/title/movie/603").json()
    assert page["four_k"] == {"state": "requested", "mine": True}
    assert page["state"] == "none", "the HD copy isn't requested"
    fakes.uhd.have_movie(603)
    discover.clear_caches()
    assert fan.get("/api/title/movie/603").json()["four_k"]["state"] == "available"


# --- several HD servers -------------------------------------------------------------------


def test_a_title_on_another_hd_server_counts_as_on_the_server(app, ready, fakes):
    add_server(ready, "radarr", "Radarr anime", four_k=False, url=RADARR_4K_URL)
    fakes.uhd.have_movie(603)
    kid = person(app, ready)
    assert kid.get("/api/title/movie/603").json()["state"] == "available"
    with SessionLocal() as db:
        other = config.server_rows(db, "radarr")[1]
        assert discover.server_with(db, "radarr", 603)["id"] == other.id
        assert discover.server_with(db, "radarr", 604)["is_default"]
