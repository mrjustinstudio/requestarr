"""Music through Lidarr: connecting it, searching, artist and album pages
(from Lidarr, or MusicBrainz for artists it doesn't have), asking for one
album or a whole artist, sending to Lidarr and following albums to ready."""

import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import config, musicbrainz, progress, tracking

from .conftest import make_user, sign_in
from .fake_lidarr import LIDARR_KEY, LIDARR_URL, FakeLidarr, FakeMusicBrainz

KEEPERS = "a1000000-0000-4000-8000-000000000001"
MIRA = "a1000000-0000-4000-8000-000000000002"
SALT = "b2000000-0000-4000-8000-000000000001"  # Album, 2015, 10 tracks
BELL = "b2000000-0000-4000-8000-000000000002"  # Album, 2018, 12 tracks
HARBOR = "b2000000-0000-4000-8000-000000000003"  # EP, 2019, 4 tracks
PIER = "b2000000-0000-4000-8000-000000000004"  # Live, 2020, 14 tracks
GLASS = "b2000000-0000-4000-8000-000000000005"  # Mira Holt's
CONNECT = {
    "url": LIDARR_URL,
    "api_key": LIDARR_KEY,
    "root_folder": "/music",
    "quality_profile_id": 4,
    "metadata_profile_id": 1,
}


@pytest.fixture
def lidarr(monkeypatch):
    fake = FakeLidarr()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    return fake


@pytest.fixture
def mb(monkeypatch):
    fake = FakeMusicBrainz()
    monkeypatch.setattr(musicbrainz, "TRANSPORT", fake.transport())
    return fake


@pytest.fixture
def ready(admin_client, lidarr, mb):
    r = admin_client.put("/api/settings/services/lidarr", json=CONNECT)
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask(client, album, **extra):
    return client.post("/api/requests", json={"kind": "music", "foreign_id": album, **extra})


def ask_all(client, artist=KEEPERS, **extra):
    return client.post("/api/requests/music", json={"artist_id": artist, **extra})


def lidarr_album(lidarr, mbid):
    return next(a for a in lidarr.albums.values() if a["foreignAlbumId"] == mbid)


# --- connecting --------------------------------------------------------------------------


def test_connecting_lidarr_needs_a_folder_and_both_profiles(admin_client, lidarr):
    r = admin_client.post(
        "/api/settings/services/lidarr/test", json={"url": LIDARR_URL, "api_key": LIDARR_KEY}
    )
    assert r.status_code == 200, r.text
    found = r.json()
    assert found["version"] == "3.1.6"
    assert [f["path"] for f in found["root_folders"]] == ["/music"]
    assert [p["name"] for p in found["metadata_profiles"]] == ["Standard", "Everything"]
    assert 4 in {p["id"] for p in found["quality_profiles"]}
    no_kinds = {k: v for k, v in CONNECT.items() if k != "metadata_profile_id"}
    r = admin_client.put("/api/settings/services/lidarr", json=no_kinds)
    assert (r.status_code, r.json()["detail"]) == (422, "Pick a metadata profile.")
    r = admin_client.put("/api/settings/services/lidarr", json=CONNECT | {"metadata_profile_id": 9})
    assert (r.status_code, r.json()["detail"]) == (422, "Lidarr has no such metadata profile.")
    r = admin_client.put("/api/settings/services/lidarr", json=CONNECT)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["ready"] and saved["api_key_set"]
    assert (saved["metadata_profile_id"], saved["metadata_profile_name"]) == (1, "Standard")
    assert saved["quality_profile_name"] == "FLAC preferred, MP3 320 allowed"
    servers = admin_client.get("/api/settings/servers").json()
    assert [s["name"] for s in servers["lidarr"]] == ["Lidarr"]
    # A second Lidarr is fine; a 4K one isn't a thing.
    r = admin_client.post("/api/settings/servers/lidarr", json=CONNECT | {"name": "Lidarr 2"})
    assert r.status_code == 201, r.text
    r = admin_client.post("/api/settings/servers/lidarr", json=CONNECT | {"name": "Lidarr 4K", "is_4k": True})
    assert (r.status_code, r.json()["detail"]) == (422, "Only Radarr and Sonarr have 4K servers.")
    # Routing rules are for Radarr and Sonarr: Lidarrs aren't offered.
    rules = admin_client.get("/api/settings/routing").json()
    assert all(s["service"] != "lidarr" for s in rules["servers"])


def test_music_is_hidden_until_lidarr_is_connected(app, admin_client, lidarr, mb):
    kid = person(app, admin_client)
    status = kid.get("/api/auth/status").json()
    assert "music" not in status["kinds"]
    r = kid.get("/api/search", params={"kind": "music", "q": "lantern"})
    assert r.status_code == 503
    assert (
        r.json()["detail"] == "Music can't be requested yet: an admin connects Lidarr on the Settings page."
    )
    admin_client.put("/api/settings/services/lidarr", json=CONNECT)
    assert "music" in kid.get("/api/auth/status").json()["kinds"]


def test_a_role_without_music_cant_search_or_open_its_pages(app, ready):
    r = ready.post("/api/roles", json={"name": "Films", "kinds": ["movie"]})
    kid = person(app, ready, role_id=r.json()["id"])
    for url, params in (
        ("/api/search", {"kind": "music", "q": "lantern"}),
        (f"/api/music/artist/{KEEPERS}", None),
        (f"/api/music/album/{SALT}", None),
    ):
        r = kid.get(url, params=params)
        assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for music."), url
    r = ask(kid, SALT)
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for music.")


# --- searching and pages ------------------------------------------------------------------


def test_search_finds_artists_then_albums_with_whats_on_the_server(app, ready, lidarr):
    lidarr.have_album(BELL)
    lidarr.have_album(SALT, 4)
    found = ready.get("/api/search", params={"kind": "music", "q": "lantern"}).json()
    assert [(r["scope"], r["title"]) for r in found] == [
        ("artist", "The Lantern Keepers"),
        ("album", "Salt and Cinder"),
        ("album", "The Drowned Bell"),
        ("album", "Harbor Lights"),
        ("album", "Live at the Pier"),
    ]
    artist, salt, bell, harbor, pier = found
    assert artist["in_lidarr"] and artist["poster"] == "https://img.test/keepers.jpg"
    assert (bell["state"], bell["badge"]["stage"]) == ("available", "available")
    assert (salt["state"], salt["tracks_have"], salt["tracks_total"], salt["badge"]["stage"]) == (
        "partial",
        4,
        10,
        "partial",
    )
    assert (harbor["group"], harbor["year"], harbor["state"], harbor["badge"]) == ("ep", 2019, "none", None)
    assert (
        pier["group"] == "live" and pier["artist"] == "The Lantern Keepers" and pier["artist_id"] == KEEPERS
    )
    assert not any(r.get("mine") for r in found[1:])


def test_an_artist_lidarr_doesnt_have_gets_its_albums_from_musicbrainz(ready, mb):
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    assert (page["title"], page["in_lidarr"], page["note"]) == ("The Lantern Keepers", False, None)
    assert page["source"] == "musicbrainz"
    # The Standard metadata profile: albums and EPs, no singles, no live.
    assert [(g["type"], [a["title"] for a in g["albums"]]) for g in page["groups"]] == [
        ("album", ["The Drowned Bell", "Salt and Cinder"]),
        ("ep", ["Harbor Lights"]),
    ]
    assert (page["album_count"], page["missing"]) == (3, 3)
    bell = page["groups"][0]["albums"][0]
    assert bell["poster"] == f"https://coverartarchive.org/release-group/{BELL}/front-250"
    # Only the artist's MusicBrainz id is sent, and answers are kept.
    assert mb.calls == [("/release-group", {"artist": KEEPERS, "limit": "100", "offset": "0", "fmt": "json"})]
    ready.get(f"/api/music/artist/{KEEPERS}")
    assert len(mb.calls) == 1


def test_an_artist_lidarr_has_uses_lidarrs_albums(ready, lidarr, mb):
    lidarr.have_album(BELL)
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    assert page["in_lidarr"]
    groups = {g["type"]: [(a["title"], a["state"]) for a in g["albums"]] for g in page["groups"]}
    assert groups == {
        "album": [("The Drowned Bell", "available"), ("Salt and Cinder", "none")],
        "ep": [("Harbor Lights", "none")],
        "live": [("Live at the Pier", "none")],
    }
    assert page["missing"] == 3 and mb.calls == []
    assert page["source"] == "lidarr"


def test_an_albums_page_lists_its_tracks(ready, lidarr, mb):
    page = ready.get(f"/api/music/album/{SALT}").json()
    assert (page["title"], page["artist"], page["state"], page["tracks_total"]) == (
        "Salt and Cinder",
        "The Lantern Keepers",
        "none",
        10,
    )
    # From MusicBrainz's official release, not the bootleg.
    assert [t["title"] for t in page["tracks"]][:2] == ["Song 1", "Song 2"] and len(page["tracks"]) == 10
    assert page["tracks"][0] == {"disc": 1, "number": 1, "title": "Song 1", "length": 180, "here": False}
    assert page["source"] == "musicbrainz"
    lidarr.have_album(SALT, 4)
    page = ready.get(f"/api/music/album/{SALT}").json()
    assert (page["state"], page["tracks_have"], page["source"]) == ("partial", 4, "lidarr")
    assert [t["here"] for t in page["tracks"]] == [True] * 4 + [False] * 6
    assert page["tracks"][0]["title"] == "Track 1" and page["tracks"][0]["length"] == 200


def test_musicbrainz_being_down_doesnt_break_the_pages(ready, mb):
    mb.down = True
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    assert page["groups"] == [] and "MusicBrainz didn't answer" in page["note"]
    album = ready.get(f"/api/music/album/{SALT}").json()
    assert album["tracks"] == [] and album["note"]
    r = ask_all(ready)
    assert r.status_code == 502 and "MusicBrainz didn't answer" in r.json()["detail"]
    # It rests for a while instead of being asked on every page.
    mb.down = False
    assert ready.get(f"/api/music/artist/{KEEPERS}").json()["groups"] == []


@pytest.mark.parametrize("page", [True, 403])
def test_a_musicbrainz_browser_check_rests_instead_of_asking_again(ready, mb, page):
    # A web page instead of JSON (its browser check, also with a 403): no quick
    # retries, it rests.
    mb.page = page
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    assert page["groups"] == [] and page["note"]
    asked = len(mb.calls)
    assert asked >= 1
    ready.get(f"/api/music/album/{SALT}")
    assert len(mb.calls) == asked, "resting: not asked again"


def test_a_bad_id_is_refused(ready):
    assert ready.get("/api/music/artist/not-an-id").status_code == 422
    r = ask(ready, "not-an-id")
    assert (r.status_code, r.json()["detail"]) == (422, "That isn't a MusicBrainz id.")


# --- asking and sending -------------------------------------------------------------------


def test_asking_for_one_album_adds_the_artist_watching_only_that_album(app, ready, lidarr):
    kid = person(app, ready)
    r = ask(kid, SALT)
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["kind"], req["title"], req["status"], req["year"]) == (
        "music",
        "Salt and Cinder",
        "pending",
        2015,
    )
    assert lidarr.posts("/artist") == []
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    [body] = lidarr.posts("/artist")
    assert body["foreignArtistId"] == KEEPERS
    assert (body["qualityProfileId"], body["metadataProfileId"], body["rootFolderPath"]) == (4, 1, "/music")
    assert (body["monitored"], body["monitorNewItems"]) == (True, "none")
    assert body["addOptions"] == {
        "monitor": "none",
        "albumsToMonitor": [SALT],
        "monitored": True,
        "searchForMissingAlbums": True,
    }
    assert lidarr_album(lidarr, SALT)["monitored"] and not lidarr_album(lidarr, BELL)["monitored"]
    with SessionLocal() as db:
        saved = db.get(MediaRequest, req["id"])
        assert (saved.provider, saved.foreign_id, saved.author, saved.arr_id) == (
            "musicbrainz",
            SALT,
            "The Lantern Keepers",
            1,
        )
        assert saved.server_id == config.default_server(db, "lidarr")["id"]
    # Asking again: it's yours already. Someone else joins it.
    r = ask(kid, SALT)
    assert (r.status_code, r.json()["detail"]) == (
        409,
        "Salt and Cinder is already requested. It's on your My requests.",
    )
    other = person(app, ready, "pal")
    r = ask(other, SALT)
    assert r.status_code in (200, 201) and r.json()["id"] == req["id"]
    found = other.get("/api/search", params={"kind": "music", "q": "salt"}).json()
    salt = next(a for a in found if a["foreign_id"] == SALT)
    assert salt["mine"] and salt["badge"]["stage"] in ("approved", "searching")


def test_an_artist_lidarr_has_gets_the_album_watched_and_searched(ready, lidarr):
    lidarr.have_album(BELL)
    r = ask(ready, SALT)
    assert r.json()["status"] == "approved", r.text
    assert lidarr.posts("/artist") == []
    salt = lidarr_album(lidarr, SALT)
    assert salt["monitored"]
    assert lidarr.commands == [{"name": "AlbumSearch", "albumIds": [salt["id"]]}]


def test_new_albums_too_keeps_an_admins_own_setting(ready, lidarr):
    lidarr.have_album(BELL)
    artist = next(iter(lidarr.artists.values()))
    artist["monitorNewItems"] = "all"
    assert ask_all(ready, albums=[SALT], new_albums=True).status_code == 201
    assert artist["monitorNewItems"] == "all"
    artist["monitorNewItems"] = "none"
    assert ask_all(ready, albums=[HARBOR], new_albums=True).status_code == 201
    assert artist["monitorNewItems"] == "new"


def test_an_album_its_metadata_profile_leaves_out_is_added_by_hand(ready, lidarr):
    # Lidarr leaves the live album out when it reads the artist.
    lidarr.left_out = {PIER}
    req = ask(ready, PIER).json()
    assert req["status"] == "approved"
    assert lidarr.posts("/album") == []
    tracking.check_now("lidarr")
    [body] = lidarr.posts("/album")
    assert body["foreignAlbumId"] == PIER and body["addOptions"]["addType"] == "manual"
    pier = lidarr_album(lidarr, PIER)
    assert pier["monitored"] and {"name": "AlbumSearch", "albumIds": [pier["id"]]} in lidarr.commands
    assert progress.get(req["id"])["stage"] == "searching"
    # Only once.
    lidarr.albums.pop(pier["id"])
    tracking.check_now("lidarr")
    assert len(lidarr.posts("/album")) == 1


def test_a_second_album_while_lidarr_is_still_adding_the_artist(ready, lidarr):
    lidarr.slow = True
    first = ask(ready, SALT).json()
    second = ask(ready, BELL).json()
    assert (first["status"], second["status"]) == ("approved", "approved")
    # Nothing is added by hand while Lidarr is still reading the artist.
    assert len(lidarr.posts("/artist")) == 1 and lidarr.posts("/album") == [] and lidarr.commands == []
    tracking.check_now("lidarr")
    assert lidarr.posts("/album") == [] and lidarr.commands == []
    # Done: Lidarr watches only the first album asked for.
    lidarr.finish_adding()
    bell = lidarr_album(lidarr, BELL)
    assert not bell["monitored"] and lidarr_album(lidarr, SALT)["monitored"]
    tracking.check_now("lidarr")
    assert bell["monitored"]
    assert lidarr.commands == [{"name": "AlbumSearch", "albumIds": [bell["id"]]}]
    assert ready.get(f"/api/requests/{second['id']}").json()["status"] == "approved"
    # An admin who unwatches it again in Lidarr is left alone after the second time.
    for _ in range(3):
        bell["monitored"] = False
        tracking.check_now("lidarr")
    assert len(lidarr.commands) == 2


def test_too_many_albums_at_once_are_refused(ready, monkeypatch):
    from requestarr.services import music

    monkeypatch.setattr(music, "MAX_AT_ONCE", 2)
    r = ask_all(ready)
    assert (r.status_code, r.json()["detail"]) == (422, "That's 3 albums. Pick up to 2 at a time.")


def test_music_searches_are_kept(app, ready, lidarr):
    kid = person(app, ready)
    r = kid.post("/api/searches", json={"kind": "music", "q": "lantern", "found": 5})
    assert r.status_code == 204
    assert kid.get("/api/searches").json()[0]["kind"] == "music"


def test_an_album_on_the_server_cant_be_asked_for(ready, lidarr):
    lidarr.have_album(BELL)
    r = ask(ready, BELL)
    assert (r.status_code, r.json()["detail"]) == (409, "The Drowned Bell is already on the server.")


def test_a_whole_artist_is_one_batch_counted_per_album(app, ready, lidarr):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"music": 2}})
    kid = person(app, ready)
    r = ask_all(kid)
    assert r.status_code == 429
    assert r.json()["detail"] == "That's 3 albums, but you have 2 of your 2 albums for the last 7 days left."
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"music": 3}})
    r = ask_all(kid, new_albums=True)
    assert r.status_code == 201, r.text
    out = r.json()
    assert sorted(q["title"] for q in out["requests"]) == [
        "Harbor Lights",
        "Salt and Cinder",
        "The Drowned Bell",
    ]
    assert len({q["batch"] for q in out["requests"]}) == 1 and out["requests"][0]["batch"]
    assert {q["batch_label"] for q in out["requests"]} == {"3 albums by The Lantern Keepers"}
    assert (out["joined"], out["skipped"]) == (0, [])
    # Approving the batch: one call to Lidarr for the artist.
    r = ready.post(f"/api/requests/batch/{out['requests'][0]['batch']}/approve")
    assert r.status_code == 200, r.text
    [body] = lidarr.posts("/artist")
    assert sorted(body["addOptions"]["albumsToMonitor"]) == sorted([SALT, BELL, HARBOR])
    # "new": only albums that come out from now on, not old ones found later.
    assert body["monitorNewItems"] == "new"
    assert ask(kid, GLASS).status_code == 429


def test_a_whole_artist_skips_whats_here_and_joins_what_others_asked_for(app, ready, lidarr):
    lidarr.have_album(BELL)
    pal = person(app, ready, "pal")
    assert ask(pal, HARBOR).status_code == 201
    kid = person(app, ready)
    out = ask_all(kid).json()
    assert sorted(q["title"] for q in out["requests"]) == ["Live at the Pier", "Salt and Cinder"]
    assert (out["joined"], out["skipped"]) == (1, ["The Drowned Bell"])
    # Only the ones picked.
    r = ask_all(pal, albums=[PIER, SALT])
    assert r.status_code == 201 and r.json()["joined"] == 2 and r.json()["requests"] == []
    r = ask_all(pal, albums=[GLASS])
    assert (r.status_code, r.json()["detail"]) == (422, "Those albums aren't by The Lantern Keepers.")
    r = ask_all(kid)
    assert (r.status_code, r.json()["detail"]) == (409, "Those are already on the server or requested.")


def test_albums_lidarr_is_already_getting_are_left_out(app, ready, lidarr):
    # Watched in Lidarr with nothing on disk yet: the page says Requested
    # with no button, so asking leaves them out too.
    lidarr.have_album(SALT, 0)
    kid = person(app, ready)
    r = ask(kid, SALT)
    assert (r.status_code, r.json()["detail"]) == (409, "Lidarr is already getting Salt and Cinder.")
    out = ask_all(kid).json()
    assert "Salt and Cinder" in out["skipped"]
    assert "Salt and Cinder" not in [q["title"] for q in out["requests"]]


def test_asking_for_someone_else_and_picking_the_profile(app, ready, lidarr):
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    where = ready.get("/api/requests/where", params={"kind": "music"}).json()
    assert [s["name"] for s in where["servers"]] == ["Lidarr"] and where["default_quality_profile_id"] == 4
    r = ask_all(ready, albums=[SALT], for_user_id=kid_id, quality_profile_id=1)
    assert r.status_code == 201, r.text
    [req] = r.json()["requests"]
    assert req["status"] == "approved"
    [body] = lidarr.posts("/artist")
    assert body["qualityProfileId"] == 1
    assert [q["title"] for q in kid.get("/api/requests").json()] == ["Salt and Cinder"]
    r = ask(ready, BELL, quality_profile_id=99)
    assert (r.status_code, r.json()["detail"]) == (422, "Lidarr has no such quality profile.")
    r = ready.get("/api/requests/where", params={"kind": "music", "four_k": True})
    assert r.status_code == 422


# --- following -------------------------------------------------------------------------


def test_albums_are_followed_through_lidarr_to_ready(ready, lidarr):
    req = ask(ready, SALT).json()
    salt = lidarr_album(lidarr, SALT)
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "approved"
    assert progress.get(req["id"])["stage"] == "searching"
    lidarr.queue = [{
        "albumId": salt["id"], "size": 100.0, "sizeleft": 50.0, "timeleft": "00:01:00",
        "status": "downloading", "trackedDownloadState": "downloading",
    }]  # fmt: skip
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "downloading"
    assert progress.get(req["id"])["stage"] == "downloading"
    # The live timer reads the queue by album.
    lidarr.queue[0]["sizeleft"] = 25.0
    assert progress.tick() == 1
    assert round(progress.get(req["id"])["percent"]) == 75
    lidarr.queue = []
    lidarr.files[SALT] = 4
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "downloading"
    assert progress.get(req["id"])["note"] == "4 of 10 tracks in"
    lidarr.files[SALT] = 10
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"


def test_an_artist_taken_out_of_lidarr_marks_its_albums_removed(ready, lidarr):
    req = ask(ready, SALT).json()
    lidarr.artists.clear()
    lidarr.albums.clear()
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "removed"


def test_lidarrs_webhook_starts_a_check(ready, lidarr):
    req = ask(ready, SALT).json()
    lidarr.files[SALT] = 10
    hook = ready.get("/api/settings/tracking").json()["hooks"]["lidarr"]
    r = ready.post(hook, json={"eventType": "Download"})
    assert r.status_code == 202
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"


def test_an_admin_can_turn_musicbrainz_off(app, ready, lidarr, mb):
    assert ready.get("/api/settings/musicbrainz").json() == {"on": True}
    kid = person(app, ready)
    assert kid.put("/api/settings/musicbrainz", json={"on": False}).status_code == 403
    assert ready.put("/api/settings/musicbrainz", json={"on": False}).json() == {"on": False}
    # The artist's page lists what Lidarr's album search finds, still by the metadata profile.
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    assert [(g["type"], [a["title"] for a in g["albums"]]) for g in page["groups"]] == [
        ("album", ["The Drowned Bell", "Salt and Cinder"]),
        ("ep", ["Harbor Lights"]),
    ]
    assert page["source"] == "lidarr"
    album = ready.get(f"/api/music/album/{SALT}").json()
    assert (album["tracks"], album["tracks_total"], album["source"]) == ([], 10, "lidarr")
    assert album["note"] == "The track list shows once Lidarr has this album."
    # Asking for an album or the whole artist still works.
    out = ask_all(kid).json()
    assert sorted(q["title"] for q in out["requests"]) == [
        "Harbor Lights",
        "Salt and Cinder",
        "The Drowned Bell",
    ]
    assert mb.calls == []
    assert ready.put("/api/settings/musicbrainz", json={"on": True}).json() == {"on": True}
    assert ready.get(f"/api/music/album/{SALT}").json()["tracks"][0]["title"] == "Song 1"
    assert len(mb.calls) == 1
