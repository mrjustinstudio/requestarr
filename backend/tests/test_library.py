"""Reading the Plex, Jellyfin and Emby libraries, and the links that open
what's there ("Play on Plex", "Read in Bookend", "Open in Arcadarr";
services/library.py). plex.tv, the media servers and the apps are fakes."""

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import jobs, library, media

from .conftest import client_for
from .fake_apps import ARCADARR_URL
from .test_media import OWNER, SERVER, Fake, _jellyfin, _plex
from .test_tracking import arr_id, ask, check, fakes, ready  # noqa: F401

# Plex's library: The Matrix (new agent), Breaking Bad (old TV agent) and a
# home video with no numbers.
PLEX_MOVIES = [
    {
        "ratingKey": "101",
        "title": "The Matrix",
        "guid": "plex://movie/5d776",
        "Guid": [{"id": "imdb://tt0133093"}, {"id": "tmdb://603"}],
    },
    {"ratingKey": "102", "title": "Birthday 2019", "guid": "local://102"},
]
PLEX_SHOWS = [
    {"ratingKey": "201", "title": "Breaking Bad", "guid": "com.plexapp.agents.thetvdb://81189?lang=en"}
]
JELLY_ITEMS = [
    {"Id": "jf-matrix", "Type": "Movie", "ProviderIds": {"Tmdb": "603", "Imdb": "tt0133093"}},
    {"Id": "jf-dune", "Type": "Movie", "ProviderIds": {"Tmdb": "438631"}},
    {"Id": "jf-bb", "Type": "Series", "ProviderIds": {"Tvdb": "81189"}},
    {"Id": "jf-episode", "Type": "Episode", "ProviderIds": {"Tvdb": "349232"}},
]
EMBY_ITEMS = [{"Id": "em-arrival", "Type": "Movie", "ProviderIds": {"Imdb": "tt2543164"}}]
# Plex's music section, in the shapes a real Plex sends (Dec 29): a matched
# artist and album (Cold War Kids' "Acoustic at the District", checked on
# MusicBrainz: Plex's album id is a release, whose release group is
# CWK_GROUP), and an album Plex didn't match (local://, no Guid list).
CWK_ARTIST = "0741b30d-e15b-4a8c-b2e5-8834a03d6116"
CWK_RELEASE = "2b466789-ed3d-4c70-a25e-4df854fa9439"
CWK_GROUP = "0035f324-c2f1-3467-acf2-936d236bcdb7"
PLEX_ARTISTS = [
    {
        "ratingKey": "401",
        "type": "artist",
        "title": "Cold War Kids",
        "guid": "plex://artist/5d07bbfd403c6402904a6480",
        "Guid": [{"id": f"mbid://{CWK_ARTIST}"}],
    },
    {"ratingKey": "402", "type": "artist", "title": "Home Recordings", "guid": "local://402"},
]
PLEX_ALBUMS = [
    {
        "ratingKey": "501",
        "type": "album",
        "title": "Acoustic at the District",
        "parentTitle": "Cold War Kids",
        "parentRatingKey": "401",
        "guid": "plex://album/5d07c259403c6402908c94e3",
        "Guid": [{"id": f"mbid://{CWK_RELEASE}"}],
        "leafCount": 5,
    },
    {
        "ratingKey": "502",
        "type": "album",
        "title": "Kitchen Tapes",
        "parentTitle": "Home Recordings",
        "parentRatingKey": "402",
        "guid": "local://502",
        "leafCount": 3,
    },
]
# Breaking Bad's seasons on Plex (type 3), with the episodes it has of each.
PLEX_SEASONS = {
    "2": [
        {"ratingKey": "301", "type": "season", "parentRatingKey": "201", "index": 1, "leafCount": 7},
        {"ratingKey": "302", "type": "season", "parentRatingKey": "201", "index": 2, "leafCount": 13},
        {"ratingKey": "300", "type": "season", "parentRatingKey": "201", "index": 0, "leafCount": 2},
    ]
}
# Jellyfin's episodes of Breaking Bad: season 1 whole, one of season 2, and
# a missing one it only lists.
JELLY_EPISODES = [
    *({"Id": f"jf-e1-{n}", "Type": "Episode", "SeriesId": "jf-bb", "ParentIndexNumber": 1} for n in range(7)),
    {"Id": "jf-e2-1", "Type": "Episode", "SeriesId": "jf-bb", "ParentIndexNumber": 2},
    {
        "Id": "jf-e2-2",
        "Type": "Episode",
        "SeriesId": "jf-bb",
        "ParentIndexNumber": 2,
        "LocationType": "Virtual",
    },
]


class Libraries(Fake):
    """test_media's plex.tv, Jellyfin and Emby, plus the Plex server itself
    (at plex-home.test, or plex-typed.test when typed in) and the servers'
    libraries."""

    def __init__(self):
        super().__init__()
        self.plex_hosts = {"plex-home.test", "plex-typed.test"}
        # Someone else's Plex server, and the Plex tokens it was sent.
        self.other_tokens = []
        self.plex_movies = list(PLEX_MOVIES)
        self.plex_shows = list(PLEX_SHOWS)
        self.jelly_items = list(JELLY_ITEMS)
        self.emby_items = list(EMBY_ITEMS)
        self.plex_seasons = {k: [dict(s) for s in v] for k, v in PLEX_SEASONS.items()}
        self.plex_artists = [dict(a) for a in PLEX_ARTISTS]
        self.plex_albums = [dict(a) for a in PLEX_ALBUMS]
        self.jelly_episodes = list(JELLY_EPISODES)
        self.broken = False
        self.plex_music_broken = False
        home = self.resources[OWNER][0]
        home["accessToken"] = "server-token"
        home["connections"] = [
            {"uri": "https://relay.plex.direct:8443", "local": False, "relay": True, "protocol": "https"},
            {"uri": "https://far.plex.direct:32400", "local": False, "relay": False, "protocol": "https"},
            {"uri": "http://plex-gone.test:32400", "local": True, "relay": False, "protocol": "http"},
            {"uri": "http://plex-home.test:32400", "local": True, "relay": False, "protocol": "http"},
        ]

    def handle(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host in self.plex_hosts:
            self.calls.append(f"{request.method} {host}{path}")
            return self._plex_server(request, path)
        if host in ("plex-other.test", "plex-moved.test"):
            self.calls.append(f"{request.method} {host}{path}")
            self.other_tokens.append(request.headers.get("x-plex-token"))
            if host == "plex-moved.test":  # sends you on to somewhere else
                return httpx.Response(302, headers={"Location": "http://plex-home.test:32400/identity"})
            if path == "/identity":
                return httpx.Response(200, json={"MediaContainer": {"machineIdentifier": "someone-elses"}})
            return httpx.Response(200, json={"MediaContainer": {}})
        if host.endswith(".plex.direct") or host == "plex-gone.test":
            self.calls.append(f"{request.method} {host}{path}")
            raise httpx.ConnectError("no route", request=request)
        if host == "jelly.test" and path == "/Items":
            return self._items(
                request,
                self.jelly_items,
                'Token="jf-key"' in request.headers.get("authorization", ""),
                self.jelly_episodes,
            )
        if host == "emby.test" and path == "/emby/Items":
            return self._items(
                request, self.emby_items, request.headers.get("x-emby-token") == "emby-key", []
            )
        return super().handle(request)

    def _items(self, request, items, allowed, episodes):
        if self.broken:
            return httpx.Response(500)
        if not allowed:
            return httpx.Response(401)
        params = request.url.params
        assert params["Recursive"] == "true"
        if params["IncludeItemTypes"] == "Episode":
            assert params["IsMissing"] == "false"
            items = episodes
        else:
            assert "ProviderIds" in params["Fields"]
        start, size = int(params["StartIndex"]), int(params["Limit"])
        return httpx.Response(
            200, json={"Items": items[start : start + size], "TotalRecordCount": len(items)}
        )

    def _plex_server(self, request, path):
        # Like a real Plex server, /identity answers anyone; Requestarr asks
        # it without the token.
        if path == "/identity":
            assert "x-plex-token" not in request.headers
            if self.broken:
                return httpx.Response(500)
            return httpx.Response(200, json={"MediaContainer": {"machineIdentifier": SERVER}})
        if request.headers.get("x-plex-token") not in ("server-token", OWNER):
            return httpx.Response(401)
        if self.broken:
            return httpx.Response(500)
        if path == "/library/sections":
            return httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Directory": [
                            {"key": "1", "type": "movie", "title": "Movies"},
                            {"key": "2", "type": "show", "title": "TV"},
                            {"key": "3", "type": "artist", "title": "Music"},
                        ]
                    }
                },
            )
        items = {"/library/sections/1/all": self.plex_movies, "/library/sections/2/all": self.plex_shows}.get(
            path
        )
        if path == "/library/sections/3/all":
            if self.plex_music_broken:
                return httpx.Response(500)
            # Music: artists (type 8) or albums (type 9), always asked by type.
            items = {"8": self.plex_artists, "9": self.plex_albums}[request.url.params["type"]]
        if items is None:
            return httpx.Response(404)
        if request.url.params.get("type") == "3":
            items = self.plex_seasons.get(path.split("/")[3], [])
        else:
            assert request.url.params["includeGuids"] == "1"
        start = int(request.url.params["X-Plex-Container-Start"])
        size = int(request.url.params["X-Plex-Container-Size"])
        return httpx.Response(200, json={"MediaContainer": {"Metadata": items[start : start + size]}})


@pytest.fixture
def libs(monkeypatch):
    f = Libraries()
    monkeypatch.setattr(media, "TRANSPORT", httpx.MockTransport(f.handle))
    return f


@pytest.fixture
def plex_on(admin_client, libs):
    r = _plex(admin_client, libs, OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    r = admin_client.put("/api/settings/media/plex", json={"machine_id": SERVER})
    assert r.status_code == 200, r.text
    return admin_client


def _emby(admin):
    r = admin.put("/api/settings/media/emby", json={"url": "http://emby.test:8096", "api_key": "emby-key"})
    assert r.status_code == 200, r.text


def plex_link(key: str) -> str:
    return f"https://app.plex.tv/desktop/#!/server/{SERVER}/details?key=%2Flibrary%2Fmetadata%2F{key}"


# --- reading -------------------------------------------------------------------------


def test_plex_numbers_new_and_old():
    assert library.plex_ids(["plex://movie/5d776", "imdb://tt0133093", "tmdb://603"]) == {
        "imdb": "tt0133093",
        "tmdb": "603",
    }
    assert library.plex_ids(["com.plexapp.agents.thetvdb://81189?lang=en"]) == {"tvdb": "81189"}
    assert library.plex_ids(["com.plexapp.agents.themoviedb://603/1?lang=en", None, ""]) == {"tmdb": "603"}
    assert library.plex_ids(["local://5", "com.plexapp.agents.none://x"]) == {}
    assert library.provider_ids({"Tmdb": "603", "Imdb": "", "MusicBrainz": "x"}) == {"tmdb": "603"}


def test_plex_is_found_through_plex_tv_and_read(plex_on, libs):
    assert library.scan_all() == 1
    # The relay and far-away addresses come last; the gone one was tried.
    tried = [c for c in libs.calls if c.endswith("/identity")]
    assert tried == ["GET plex-gone.test/identity", "GET plex-home.test/identity"]
    with SessionLocal() as db:
        assert media.get(db, "plex")["found_url"] == "http://plex-home.test:32400"

    assert library.find("movie", tmdb_id=603) == {
        "on": "plex",
        "name": "Plex",
        "verb": "play",
        "url": plex_link("101"),
    }
    assert library.find("movie", imdb_id="tt0133093")["url"] == plex_link("101")
    assert library.find("tv", tvdb_id=81189)["url"] == plex_link("201")
    assert library.find("movie", tmdb_id=81189) is None, "a show's number isn't a movie's"
    assert library.find("movie", tmdb_id=999) is None

    # The next read goes straight to the address that worked.
    libs.calls.clear()
    library.scan_all()
    assert not [c for c in libs.calls if "plex.tv" in c or "plex-gone" in c]

    status = plex_on.get("/api/settings/media").json()["plex"]["library"]
    # Only what has a TMDB, TVDB or IMDb number counts (not the home video).
    assert (status["movies"], status["shows"], status["error"]) == (1, 1, None)
    assert status["read_at"]


def test_a_typed_plex_address_is_checked_and_used(plex_on, libs):
    r = plex_on.put(
        "/api/settings/media/plex", json={"machine_id": SERVER, "url": "http://nowhere.test:32400"}
    )
    assert r.status_code == 422 and "didn't answer" in r.json()["detail"]
    r = plex_on.put(
        "/api/settings/media/plex", json={"machine_id": SERVER, "url": "http://plex-typed.test:32400/"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["plex"]["url"] == "http://plex-typed.test:32400"
    libs.calls.clear()
    library.scan_all()
    assert not [c for c in libs.calls if "plex.tv" in c]
    assert {c.split()[1].split("/")[0] for c in libs.calls} == {"plex-typed.test"}
    # Left out keeps it; blank goes back to finding it.
    r = plex_on.put("/api/settings/media/plex", json={"machine_id": SERVER})
    assert r.json()["plex"]["url"] == "http://plex-typed.test:32400"
    r = plex_on.put("/api/settings/media/plex", json={"machine_id": SERVER, "url": ""})
    assert r.json()["plex"]["url"] is None


def test_someone_elses_plex_server_never_gets_the_token(plex_on, libs):
    # Typed in: turned down without the token going there.
    for route in ("/api/settings/media/plex/test", "/api/settings/media/plex"):
        call = plex_on.post if route.endswith("/test") else plex_on.put
        r = call(route, json={"machine_id": SERVER, "url": "http://plex-other.test:32400"})
        assert r.status_code == 422 and "didn't answer" in r.json()["detail"]
    # A found address that's now someone else's server: passed over, and
    # the picked one is found again through plex.tv.
    with SessionLocal() as db:
        media.save(db, "plex", {"found_url": "http://plex-other.test:32400"})
    assert library.scan_all() == 1
    with SessionLocal() as db:
        assert media.get(db, "plex")["found_url"] == "http://plex-home.test:32400"
    assert libs.other_tokens and set(libs.other_tokens) == {None}
    assert [c for c in libs.calls if "plex-other.test" in c] == ["GET plex-other.test/identity"] * 3


def test_a_saved_address_that_is_now_another_server_never_gets_the_token(plex_on, libs):
    with SessionLocal() as db:
        media.save(db, "plex", {"url": "http://plex-other.test:32400"})
    with SessionLocal() as db, pytest.raises(media.MediaError) as e:
        library.plex_server(db)
    assert "didn't answer" in str(e.value)
    assert set(libs.other_tokens) == {None}


def test_a_plex_address_that_redirects_is_turned_down_without_the_token(plex_on, libs):
    r = plex_on.put(
        "/api/settings/media/plex", json={"machine_id": SERVER, "url": "http://plex-moved.test:32400"}
    )
    assert r.status_code == 422
    assert libs.other_tokens == [None]
    assert not [c for c in libs.calls if c.startswith("GET plex-home.test")], "never followed"


def test_an_address_plex_tv_lists_for_another_server_is_passed_over(plex_on, libs):
    home = libs.resources[OWNER][0]
    home["connections"].insert(
        0, {"uri": "http://plex-other.test:32400", "local": True, "relay": False, "protocol": "http"}
    )
    assert library.scan_all() == 1
    with SessionLocal() as db:
        assert media.get(db, "plex")["found_url"] == "http://plex-home.test:32400"
    assert libs.other_tokens == [None]


def test_an_admin_key_cant_point_plex_at_a_new_address(app, plex_on, libs):
    key = plex_on.post("/api/settings/apps", json={"name": "Script", "scope": "admin"}).json()["key"]
    script = client_for(app)
    headers = {"X-Api-Key": key}
    typed = {"machine_id": SERVER, "url": "http://plex-typed.test:32400"}
    r = script.put("/api/settings/media/plex", json=typed, headers=headers)
    assert r.status_code == 403 and "admin key" in r.json()["detail"]
    # Checking it sends no token, so that's allowed; and the rest saves.
    assert script.post("/api/settings/media/plex/test", json=typed, headers=headers).status_code == 200
    assert (
        script.put("/api/settings/media/plex", json={"machine_id": SERVER}, headers=headers).status_code
        == 200
    )
    # Signed in, it saves; then the key may save it unchanged.
    assert plex_on.put("/api/settings/media/plex", json=typed).status_code == 200
    assert script.put("/api/settings/media/plex", json=typed, headers=headers).status_code == 200
    assert (
        script.put("/api/settings/media/plex", json={**typed, "url": ""}, headers=headers).status_code == 200
    )


def test_test_checks_the_typed_plex_address_and_keeps_nothing(plex_on, libs):
    r = plex_on.post(
        "/api/settings/media/plex/test", json={"machine_id": SERVER, "url": "http://nowhere.test:32400"}
    )
    assert r.status_code == 422 and "didn't answer" in r.json()["detail"]
    r = plex_on.post(
        "/api/settings/media/plex/test", json={"machine_id": SERVER, "url": "http://plex-typed.test:32400/"}
    )
    assert r.json()["url"] == "http://plex-typed.test:32400" and r.json()["server_name"]
    assert plex_on.get("/api/settings/media").json()["plex"]["url"] is None
    assert plex_on.post("/api/settings/media/plex/test", json={"machine_id": SERVER}).json()["url"] is None
    r = plex_on.post("/api/settings/media/plex/test", json={"machine_id": "phone-1"})
    assert r.status_code == 422 and "your own Plex servers" in r.json()["detail"]


def test_jellyfin_and_emby_are_read_with_their_keys(admin_client, libs, monkeypatch):
    monkeypatch.setattr(library, "PAGE", 2)
    _jellyfin(admin_client, play_url="https://watch.example.org/")
    _emby(admin_client)
    assert library.scan_all() == 2
    got = library.find("movie", tmdb_id=438631)
    assert got["on"] == "jellyfin" and got["verb"] == "play"
    assert got["url"] == "https://watch.example.org/web/#/details?id=jf-dune&serverId=jf-server"
    assert library.find("tv", tvdb_id=81189)["url"].endswith("id=jf-bb&serverId=jf-server")
    assert library.find("tv", tvdb_id=349232) is None, "episodes aren't shows"
    emby = library.find("movie", imdb_id="tt2543164")
    assert emby["name"] == "Emby"
    assert emby["url"] == "http://emby.test:8096/web/index.html#!/item?id=em-arrival&serverId=emby-server"
    status = admin_client.get("/api/settings/media").json()
    assert status["jellyfin"]["library"]["movies"] == 2 and status["jellyfin"]["library"]["shows"] == 1
    assert status["jellyfin"]["play_url"] == "https://watch.example.org"
    assert "jf-key" not in str(status)


def test_plex_comes_first_when_both_have_it(plex_on, libs):
    _jellyfin(plex_on)
    library.scan_all()
    assert library.find("movie", tmdb_id=603)["on"] == "plex"
    assert library.find("movie", tmdb_id=438631)["on"] == "jellyfin"


def test_a_server_that_fails_keeps_the_last_copy(admin_client, libs):
    _jellyfin(admin_client)
    library.scan_all()
    libs.broken = True
    with pytest.raises(media.MediaError, match="Jellyfin"):
        library.scan_all()
    assert library.find("movie", tmdb_id=603)["on"] == "jellyfin"
    assert "500" in admin_client.get("/api/settings/media").json()["jellyfin"]["library"]["error"]


def test_the_copy_outlives_a_restart(admin_client, libs):
    _jellyfin(admin_client)
    library.scan_all()
    library.clear()  # what a restart forgets
    libs.broken = True
    assert library.find("movie", tmdb_id=603)["on"] == "jellyfin"


def test_disconnecting_forgets_the_library(admin_client, libs):
    _jellyfin(admin_client)
    _emby(admin_client)
    library.scan_all()
    assert admin_client.delete("/api/settings/media/jellyfin").status_code == 200
    assert library.find("movie", tmdb_id=438631) is None
    library.clear()
    assert library.find("movie", tmdb_id=438631) is None, "the saved copy went too"
    assert library.find("movie", imdb_id="tt2543164")["on"] == "emby"


def test_reading_the_libraries_is_a_timer(app, admin_client, libs):
    assert "library" in [j["key"] for j in admin_client.get("/api/system/info").json()["jobs"]]
    job = jobs.JOBS["library"]
    _jellyfin(admin_client)
    assert jobs.run_job(job) and job.last_ok
    assert library.find("movie", tmdb_id=603)


# --- links ---------------------------------------------------------------------------


def _available(req_id: int) -> None:
    with SessionLocal() as db:
        db.get(MediaRequest, req_id).status = "available"
        db.commit()


def test_available_requests_say_where_to_play(ready, fakes, libs):
    _plex(ready, libs, OWNER, purpose="connect")
    ready.put("/api/settings/media/plex", json={"machine_id": SERVER})
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    assert ready.get(f"/api/requests/{req['id']}").json()["play"] is None
    library.scan_all()
    assert ready.get(f"/api/requests/{req['id']}").json()["play"] is None, "not there yet"

    fakes.arr.radarr_library[arr_id(req["id"])]["hasFile"] = True
    check(ready)
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert out["status"] == "available"
    assert out["play"] == {"on": "plex", "name": "Plex", "verb": "play", "url": plex_link("101")}
    # The badge names the media server, so it reads On Plex, not Available.
    assert out["badge"]["stage"] == "available" and out["badge"]["on"] == "Plex"
    mine = ready.get("/api/requests/mine").json()["requests"]
    assert mine[0]["play"]["url"] == plex_link("101")
    assert mine[0]["badge"]["on"] == "Plex"
    live = ready.get("/api/live", params={"ids": str(req["id"]), "wait": 0}).json()
    assert live["requests"][str(req["id"])]["play"]["on"] == "plex"
    assert live["requests"][str(req["id"])]["badge"]["on"] == "Plex"
    card = next(
        m
        for m in ready.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
        if m["tmdb_id"] == 603
    )
    assert card["state"] == "available" and card["play"]["url"] == plex_link("101")
    assert card["badge"]["on"] == "Plex"


def test_available_but_not_in_a_library_has_no_link(ready, fakes, libs):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    _available(req["id"])
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert out["play"] is None
    assert "on" not in out["badge"], "no media server has it: the badge says Available"


def test_books_and_games_open_in_their_apps(ready, fakes):
    book = ask(
        ready, {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["audiobook"]}
    )
    game = ask(ready, {"kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"})
    _available(book["id"])
    _available(game["id"])

    out = ready.get(f"/api/requests/{book['id']}").json()
    assert out["play"] is None, "no Bookend address yet"
    played = ready.get(f"/api/requests/{game['id']}").json()["play"]
    assert played["on"] == "arcadarr" and played["verb"] == "open"
    assert played["url"].startswith(f"{ARCADARR_URL}/games?platform=n64&q=")

    r = ready.put(
        "/api/settings/links",
        json={"bookend": "https://read.example.org/", "arcadarr": "https://games.example.org"},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "arcadarr": "https://games.example.org",
        "bookend": "https://read.example.org",
        "arcadarr_default": ARCADARR_URL,
    }
    listen = ready.get(f"/api/requests/{book['id']}").json()
    assert listen["play"]["verb"] == "listen" and listen["play"]["name"] == "Bookend"
    assert listen["play"]["url"].startswith("https://read.example.org/search?q=")
    assert (
        ready.get(f"/api/requests/{game['id']}")
        .json()["play"]["url"]
        .startswith("https://games.example.org/games?")
    )


def test_ebooks_and_comics_are_read():
    assert library.book_verb(["audiobook"]) == "listen"
    assert library.book_verb(["ebook", "audiobook"]) == "read"
    assert library.book_verb([]) == "read"


def test_link_addresses_are_checked_and_for_admins(app, ready):
    bad = ready.put("/api/settings/links", json={"bookend": "read.example.org"})
    assert bad.status_code == 422 and "http" in bad.json()["detail"]
    ready.post(
        "/api/users", json={"username": "kid", "password": "kid password 1", "must_change_password": False}
    )
    kid = client_for(app)
    kid.post("/api/auth/login", json={"username": "kid", "password": "kid password 1"})
    assert kid.get("/api/settings/links").status_code == 403
    assert kid.put("/api/settings/links", json={"bookend": "https://x.example.org"}).status_code == 403


# --- seasons, and libraries with both kinds -------------------------------------------


def test_each_shows_seasons_are_kept(plex_on, libs):
    library.scan_all()
    # Specials (season 0) aren't asked for, so they aren't kept.
    assert library.show_seasons(tvdb_id=81189) == {1: 7, 2: 13}
    assert library.shows_on_media() == {81189: {1: 7, 2: 13}}
    assert library.movies_on_media() == {603: "plex"}
    assert library.have_movie(imdb_id="tt0133093") == "plex"
    assert library.have_movie(tmdb_id=604) is None
    library.clear()  # the saved copy keeps them
    assert library.show_seasons(tvdb_id=81189) == {1: 7, 2: 13}


def test_jellyfin_counts_only_episodes_it_has(admin_client, libs):
    _jellyfin(admin_client)
    library.scan_all()
    # The episode it only lists (missing, "Virtual") doesn't count.
    assert library.show_seasons(tvdb_id=81189) == {1: 7, 2: 1}


def test_the_most_episodes_of_each_season_win(plex_on, libs):
    _jellyfin(plex_on)
    libs.plex_seasons["2"][0]["leafCount"] = 3
    library.scan_all()
    assert library.show_seasons(tvdb_id=81189) == {1: 7, 2: 13}


def test_a_library_with_movies_and_shows(plex_on, libs):
    # Plex's Movies library also holds a show: each title's own type decides.
    libs.plex_movies.append(
        {"ratingKey": "250", "type": "show", "title": "Severance", "Guid": [{"id": "tvdb://371980"}]}
    )
    libs.plex_seasons["1"] = [
        {"ratingKey": "251", "type": "season", "parentRatingKey": "250", "index": 1, "leafCount": 9}
    ]
    library.scan_all()
    assert library.find("tv", tvdb_id=371980)["url"] == plex_link("250")
    assert library.find("movie", tvdb_id=371980) is None
    assert library.show_seasons(tvdb_id=371980) == {1: 9}
    assert library.find("movie", tmdb_id=603)["url"] == plex_link("101")


def test_sonarrs_seasons_with_the_librarys():
    sonarr = [
        {"number": 1, "have": 10, "episodes": 10, "complete": True, "monitored": True},
        {"number": 2, "have": 0, "episodes": 8, "complete": False, "monitored": False},
        {"number": 3, "have": 2, "episodes": 8, "complete": False, "monitored": True},
        {"number": 4, "have": 0, "episodes": None, "complete": False, "monitored": False},
    ]
    out = library.add_media_seasons(sonarr, {1: 3, 2: 8, 3: 5, 4: 1, 9: 4})
    by = {s["number"]: s for s in out}
    assert by[1] == sonarr[0], "Sonarr's whole season stays as it is"
    assert by[2]["complete"] and by[2]["media"] and by[2]["have"] == 8
    assert not by[3]["complete"] and by[3]["have"] == 5, "5 of 8 isn't the whole season"
    assert by[4]["complete"], "Sonarr doesn't count it: any episode does"
    assert 9 not in by, "only Sonarr's seasons, unless asked"
    assert sonarr[1]["have"] == 0, "the seasons given aren't changed"
    added = library.add_media_seasons([], {2: 4}, add_new=True)
    assert added == [
        {"number": 2, "monitored": False, "episodes": None, "have": 4, "complete": True, "media": True}
    ]
