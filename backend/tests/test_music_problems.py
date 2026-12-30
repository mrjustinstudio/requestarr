"""Problem reports about albums: reporting one (from a request or from
what Lidarr has), and fixing it in Lidarr with Search again or a picked
replacement, which closes the report once new tracks come in."""

import httpx

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import config, tracking

from .fake_lidarr import FakeLidarr
from .test_music import (  # noqa: F401
    BELL,
    CONNECT,
    GLASS,
    HARBOR,
    SALT,
    ask,
    lidarr,
    mb,
    person,
    ready,
)

LATER = "2099-01-01T00:00:00Z"


def report(client, **body):
    return client.post("/api/problems", json=body)


def on_server(lidarr, mbid, tracks=None):
    """Lidarr has the album, with the grab and import that brought it in."""
    album = lidarr.have_album(mbid, tracks)
    lidarr.history += [
        {"id": 70, "eventType": "grabbed", "downloadId": "dl-old", "sourceTitle": "Old.Rip-MP3",
         "artistId": album["artistId"], "albumId": album["id"], "date": "2026-01-01T00:00:00Z"},
        {"id": 71, "eventType": "trackFileImported", "downloadId": "dl-old", "sourceTitle": "Old.Rip-MP3",
         "artistId": album["artistId"], "albumId": album["id"], "date": "2026-01-01T01:00:00Z"},
    ]  # fmt: skip
    return album


def test_an_album_on_the_server_can_be_reported_with_its_artist(app, ready, lidarr):
    kid = person(app, ready)
    on_server(lidarr, SALT)
    reasons = {t["type"]: t for t in kid.get("/api/problems/types").json()}
    music = {k for k, t in reasons.items() if "music" in t["kinds"]}
    assert music == {"play", "wrong", "tracks", "quality", "other"}
    assert reasons["wrong"]["labels"]["music"] == "Wrong album"
    r = report(kid, type="tracks", kind="music", provider="musicbrainz", foreign_id=SALT)
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["title"], p["author"], p["kind"], p["type_label"]) == (
        "Salt and Cinder", "The Lantern Keepers", "music", "Missing tracks",
    )  # fmt: skip
    assert p["can_fix"] == {"replace": True, "search": True, "why": None}


def test_reasons_and_times_that_dont_fit_an_album_are_refused(app, ready, lidarr):
    kid = person(app, ready)
    on_server(lidarr, SALT)
    where = {"kind": "music", "provider": "musicbrainz", "foreign_id": SALT}
    r = report(kid, type="subtitles", **where)
    assert (r.status_code, r.json()["detail"]) == (422, "“Missing or wrong subtitles” doesn't fit an album.")
    r = report(kid, type="play", at="1:20", **where)
    assert (r.status_code, r.json()["detail"]) == (422, "A time only fits a movie or an episode.")


def test_an_album_lidarr_has_no_tracks_of_cant_be_reported(app, ready, lidarr):
    kid = person(app, ready)
    lidarr.have_album(BELL, 0)
    r = report(kid, type="wrong", kind="music", provider="musicbrainz", foreign_id=BELL)
    assert (r.status_code, r.json()["detail"]) == (404, "That isn't on the server.")
    r = report(kid, type="wrong", kind="music", provider="hardcover", foreign_id=BELL)
    assert (r.status_code, r.json()["detail"]) == (422, "Which album?")


def test_a_music_request_can_be_reported(app, ready, lidarr):
    kid = person(app, ready)
    req = ask(kid, BELL).json()
    with SessionLocal() as db:
        db.get(MediaRequest, req["id"]).status = "available"
        db.commit()
    r = report(kid, type="other", note="Skips on track 3", request_id=req["id"])
    assert r.status_code == 201, r.text
    assert (r.json()["title"], r.json()["author"]) == ("The Drowned Bell", "The Lantern Keepers")


def test_search_again_blocks_the_old_rip_deletes_its_tracks_and_closes_when_new_ones_come(app, ready, lidarr):
    kid = person(app, ready)
    album = on_server(lidarr, SALT)
    p = report(kid, type="quality", kind="music", provider="musicbrainz", foreign_id=SALT).json()
    files = ready.get(f"/api/problems/{p['id']}/files").json()
    assert files["missing_only"] is False
    assert len(files["files"]) == 10 and files["files"][0] == "01 - Track 1.flac"
    r = ready.post(f"/api/problems/{p['id']}/search")
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "working"
    assert done["fix_detail"] == "Blocked Old.Rip-MP3. Deleted 10 tracks. Searching for a new copy"
    assert lidarr.failed == [70]
    assert lidarr.files[SALT] == 0
    assert lidarr.commands[-1] == {"name": "AlbumSearch", "albumIds": [album["id"]]}
    # Nothing new yet: it stays open.
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "working"
    lidarr.files[SALT], lidarr.file_dates[SALT] = 10, LATER
    tracking.check_now("lidarr")
    mine = kid.get("/api/problems").json()[0]
    assert (mine["status"], mine["answer"]) == ("resolved", "A new copy is on the server.")


def test_missing_tracks_only_search_and_wait_for_the_whole_album(app, ready, lidarr):
    kid = person(app, ready)
    album = on_server(lidarr, SALT, 7)
    p = report(kid, type="tracks", kind="music", provider="musicbrainz", foreign_id=SALT).json()
    files = ready.get(f"/api/problems/{p['id']}/files").json()
    assert files == {"files": [], "missing_only": True, "choices": []}
    done = ready.post(f"/api/problems/{p['id']}/search").json()
    assert done["fix_detail"] == "Searching for a new copy"
    assert lidarr.failed == [] and lidarr.files[SALT] == 7
    assert lidarr.commands[-1] == {"name": "AlbumSearch", "albumIds": [album["id"]]}
    # Two more tracks came, but it's still missing one.
    lidarr.files[SALT], lidarr.file_dates[SALT] = 9, LATER
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "working"
    lidarr.files[SALT] = 10
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "resolved"


def test_a_replacement_can_be_picked_from_lidarrs_releases(app, ready, lidarr):
    kid = person(app, ready)
    album = on_server(lidarr, HARBOR)
    lidarr.releases = [
        {"guid": "g-flac", "indexerId": 3, "indexer": "Tracker", "title": "Harbor.Lights.EP.FLAC",
         "quality": {"quality": {"name": "FLAC"}}, "size": 200_000_000, "albumId": album["id"],
         "protocol": "torrent", "seeders": 12, "age": 4, "rejected": False},
    ]  # fmt: skip
    p = report(kid, type="play", kind="music", provider="musicbrainz", foreign_id=HARBOR).json()
    shown = ready.get(f"/api/problems/{p['id']}/releases").json()
    assert [(r["title"], r["quality"]) for r in shown] == [("Harbor.Lights.EP.FLAC", "FLAC")]
    r = ready.post(f"/api/problems/{p['id']}/replace", json={"guid": "g-flac", "indexer_id": 3})
    assert r.status_code == 200, r.text
    assert (
        r.json()["fix_detail"] == "Downloading Harbor.Lights.EP.FLAC. Blocked Old.Rip-MP3. Deleted 4 tracks"
    )
    assert lidarr.grabbed == [{"guid": "g-flac", "indexerId": 3}]


def test_a_report_about_an_album_lidarr_dropped_says_so(app, ready, lidarr):
    kid = person(app, ready)
    album = on_server(lidarr, SALT)
    p = report(kid, type="wrong", kind="music", provider="musicbrainz", foreign_id=SALT).json()
    del lidarr.albums[album["id"]]
    r = ready.post(f"/api/problems/{p['id']}/search")
    assert (r.status_code, r.json()["detail"]) == (404, "Lidarr doesn't have that album.")


def test_missing_tracks_of_an_unmonitored_album_wait_for_all_of_them(app, ready, lidarr):
    kid = person(app, ready)
    on_server(lidarr, SALT, 7)
    lidarr_album = next(a for a in lidarr.albums.values() if a["foreignAlbumId"] == SALT)
    lidarr_album["monitored"] = False
    p = report(kid, type="tracks", kind="music", provider="musicbrainz", foreign_id=SALT).json()
    ready.post(f"/api/problems/{p['id']}/search")
    lidarr.files[SALT], lidarr.file_dates[SALT] = 9, LATER
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "working"
    lidarr.files[SALT] = 10
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "resolved"


def test_the_artist_is_found_when_lidarr_leaves_it_out(app, ready, lidarr):
    kid = person(app, ready)
    on_server(lidarr, SALT)
    lidarr.nest_artist = False
    p = report(kid, type="wrong", kind="music", provider="musicbrainz", foreign_id=SALT).json()
    assert p["author"] == "The Lantern Keepers"


def test_two_albums_with_the_same_title_are_two_reports(app, ready, lidarr):
    kid = person(app, ready)
    on_server(lidarr, SALT)
    glass = lidarr.have_album(GLASS)
    glass["title"] = "Salt and Cinder"
    first = report(kid, type="quality", kind="music", provider="musicbrainz", foreign_id=SALT)
    assert first.status_code == 201, first.text
    again = report(kid, type="quality", kind="music", provider="musicbrainz", foreign_id=SALT)
    assert (again.status_code, again.json()["detail"]) == (
        409,
        "You've already reported that. An admin will answer it.",
    )
    other = report(kid, type="quality", kind="music", provider="musicbrainz", foreign_id=GLASS)
    assert other.status_code == 201, other.text
    assert other.json()["author"] == "Mira Holt"


def test_search_again_blocks_each_download_behind_the_tracks(app, ready, lidarr):
    kid = person(app, ready)
    album = lidarr.have_album(HARBOR)  # 4 tracks: 1-3 from one download, 4 from a later one
    for i in range(1, 5):
        download = "dl-a" if i < 4 else "dl-b"
        lidarr.history.append(
            {"id": 90 + i, "eventType": "trackFileImported", "downloadId": download, "trackId": album["id"] * 100 + i,
             "artistId": album["artistId"], "albumId": album["id"], "date": f"2026-01-0{i}T01:00:00Z"}
        )  # fmt: skip
    lidarr.history += [
        {"id": 80, "eventType": "grabbed", "downloadId": "dl-a", "sourceTitle": "Harbor.Lights.MP3",
         "artistId": album["artistId"], "albumId": album["id"], "date": "2026-01-01T00:00:00Z"},
        {"id": 81, "eventType": "grabbed", "downloadId": "dl-b", "sourceTitle": "Harbor.Lights.Track4",
         "artistId": album["artistId"], "albumId": album["id"], "date": "2026-01-04T00:00:00Z"},
    ]  # fmt: skip
    p = report(kid, type="quality", kind="music", provider="musicbrainz", foreign_id=HARBOR).json()
    done = ready.post(f"/api/problems/{p['id']}/search").json()
    assert sorted(lidarr.failed) == [80, 81]
    assert done["fix_detail"].startswith("Blocked Harbor.Lights.Track4, Harbor.Lights.MP3. Deleted 4 tracks")


def test_with_two_lidarrs_a_report_is_fixed_where_its_album_is(app, ready, lidarr, monkeypatch):
    second = FakeLidarr(host="lidarr2.test")
    both = httpx.MockTransport(lambda r: (second if r.url.host == second.host else lidarr).handle(r))
    monkeypatch.setattr(config, "TRANSPORT", both)
    r = ready.post(
        "/api/settings/servers/lidarr", json=CONNECT | {"name": "Lidarr 2", "url": "http://lidarr2.test:8686"}
    )
    assert r.status_code in (200, 201), r.text
    two = next(
        s["id"] for s in ready.get("/api/settings/servers").json()["lidarr"] if s["name"] == "Lidarr 2"
    )
    kid = person(app, ready)
    req = ask(kid, SALT).json()
    on_server(lidarr, SALT)  # the default Lidarr has a copy too: it's left alone
    there = on_server(second, SALT)
    with SessionLocal() as db:
        row = db.get(MediaRequest, req["id"])
        row.server_id, row.status = two, "available"
        db.commit()
    p = report(kid, type="quality", request_id=req["id"]).json()
    done = ready.post(f"/api/problems/{p['id']}/search")
    assert done.status_code == 200, done.text
    assert second.commands[-1] == {"name": "AlbumSearch", "albumIds": [there["id"]]}
    assert second.files[SALT] == 0 and lidarr.files[SALT] == 10
    assert not any(c.get("name") == "AlbumSearch" for c in lidarr.commands)
    # Only the second Lidarr's new tracks close it.
    lidarr.file_dates[SALT] = LATER
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "working"
    second.files[SALT], second.file_dates[SALT] = 10, LATER
    tracking.check_now("lidarr")
    assert kid.get("/api/problems").json()[0]["status"] == "resolved"
