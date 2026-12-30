"""Albums Plex, Jellyfin or Emby has count as on the server (step 4 of
music): found by release group, any release, or artist and title
(services/library.py and services/music.py). Plex, Jellyfin, Lidarr and
MusicBrainz are fakes; the Cold War Kids album is a real one's shape."""

import json

from requestarr.db import SessionLocal
from requestarr.models import SavedList
from requestarr.services import library, music, tracking

from .test_library import (  # noqa: F401
    CWK_ARTIST,
    CWK_GROUP,
    CWK_RELEASE,
    _jellyfin,
    libs,
    plex_link,
    plex_on,
)
from .test_music import (  # noqa: F401
    BELL,
    GLASS,
    HARBOR,
    KEEPERS,
    MIRA,
    SALT,
    ask,
    ask_all,
    lidarr,
    mb,
    ready,
)

# --- reading and matching ------------------------------------------------------------


def test_plex_music_ids_and_titles():
    assert library.plex_mbid(["plex://album/5d07c", f"mbid://{CWK_RELEASE.upper()}"]) == CWK_RELEASE
    assert library.plex_mbid(["local://502", None]) is None
    # A library's title also counts without brackets that only name an edition...
    assert library.title_keys("Salt & Cinder (Deluxe Edition)") == {
        "salt and cinder deluxe edition",
        "salt and cinder",
    }
    assert library.title_keys("Séance [2011 Remaster]") == {"seance 2011 remaster", "seance"}
    assert "abbey road" in library.title_keys("Abbey Road (2019 Super Deluxe Edition)")
    # ...but brackets that name another album stay.
    assert library.title_keys("Weezer (Blue Album)") == {"weezer blue album"}
    assert library.title_keys("Fearless (Taylor's Version)") == {"fearless taylor s version"}
    assert library.title_keys("The Wall (Instrumental Version)") == {"the wall instrumental version"}
    assert library.music_ids(
        {
            "MusicBrainzAlbum": "R1",
            "MusicBrainzReleaseGroup": "G1",
            "MusicBrainzAlbumArtist": "A1",
            "Tmdb": "5",
        }
    ) == {"release": "r1", "group": "g1", "artist": "a1"}


def test_a_real_plex_album_is_found_by_its_release_or_its_artist_and_title(plex_on, libs):
    library.scan_all()
    status = plex_on.get("/api/settings/media").json()["plex"]["library"]
    assert status["albums"] == 2
    # Plex's album id is a release: the release group alone doesn't find it...
    assert library.album_here(group_id=CWK_GROUP) is None
    # ...one of its releases does...
    assert library.album_here(group_id=CWK_GROUP, release_ids=[CWK_RELEASE]) == ("plex", "501", CWK_RELEASE)
    # ...and so do its artist and title, when the releases aren't known
    # (a MusicBrainz page)...
    assert library.album_here(group_id=CWK_GROUP, artist_id=CWK_ARTIST, title="Acoustic at the District") == (
        "plex",
        "501",
        None,
    )
    # ...but not when they are and Plex's isn't one of them: it's another album.
    assert (
        library.album_here(
            group_id=CWK_GROUP,
            release_ids=["another"],
            artist_id=CWK_ARTIST,
            title="Acoustic at the District",
        )
        is None
    )
    assert library.album_here(artist_id=CWK_ARTIST, title="Robbers & Cowards") is None
    # An album Plex didn't match: by its artist's name and title, with
    # track counts within double.
    assert library.album_here(artist_name="Home Recordings", title="kitchen tapes") == ("plex", "502", None)
    assert library.album_here(artist_id="x", artist_name="Home Recordings", title="Kitchen Tapes", tracks=5)
    assert library.album_here(artist_name="Home Recordings", title="Kitchen Tapes", tracks=12) is None
    assert library.album_here(artist_name="Someone Else", title="Kitchen Tapes") is None

    # Lidarr's album (its release group, with that release): on Plex.
    row = music.album_row(
        {
            "foreignAlbumId": CWK_GROUP,
            "title": "Acoustic at the District",
            "albumType": "EP",
            "artist": {"artistName": "Cold War Kids", "foreignArtistId": CWK_ARTIST},
            "releases": [{"foreignReleaseId": CWK_RELEASE, "trackCount": 5}],
        }
    )
    assert (row["state"], row["on"]) == ("available", "Plex")
    assert row["play"] == {"on": "plex", "name": "Plex", "verb": "play", "url": plex_link("501")}


def test_albums_of_one_artist_with_the_same_title_stay_apart(plex_on, libs):
    libs.plex_albums = [
        *libs.plex_albums,
        # Matched by Plex: an album, and a self-titled one it didn't match.
        {
            "ratingKey": "503",
            "type": "album",
            "title": "Robbers",
            "parentTitle": "Cold War Kids",
            "parentRatingKey": "401",
            "guid": "plex://album/3",
            "Guid": [{"id": "mbid://rel-robbers-album"}],
            "year": 2008,
            "leafCount": 12,
        },
        {
            "ratingKey": "504",
            "type": "album",
            "title": "Cold War Kids",
            "parentTitle": "Cold War Kids",
            "parentRatingKey": "401",
            "guid": "local://504",
            "year": 2006,
            "leafCount": 10,
        },
    ]
    library.scan_all()
    who = {"artist_id": CWK_ARTIST, "artist_name": "Cold War Kids"}
    assert library.album_here(group_id="g-album", release_ids=["rel-robbers-album"], title="Robbers", **who)
    # The single of the same name (its own releases): not on Plex.
    assert library.album_here(group_id="g-single", release_ids=["rel-single"], title="Robbers", **who) is None
    # Two self-titled albums: the years tell them apart, then the track counts.
    first = {"release_ids": ["rel-cwk-1"], "title": "Cold War Kids", **who}
    assert library.album_here(group_id="g-2006", year=2006, **first) == ("plex", "504", None)
    assert library.album_here(group_id="g-2014", year=2014, **first) is None
    assert library.album_here(group_id="g-2006", year=2006, tracks=30, **first) is None

    # A MusicBrainz page lists both Robbers: neither is found by name.
    group = {
        "id": "g-single",
        "title": "Robbers",
        "year": 2008,
        "date": "2008-01-01",
        "type": "Single",
        "secondary": [],
        "cover": None,
    }
    artist = {"artistName": "Cold War Kids", "foreignArtistId": CWK_ARTIST}
    assert music._group_row(group, artist, shared=True)["on"] is None
    assert music._group_row(group, artist)["on"] == "Plex"


def test_jellyfin_albums_by_release_group_release_or_name(admin_client, libs):
    libs.jelly_items = [
        *libs.jelly_items,
        {
            "Id": "jf-harbor",
            "Type": "MusicAlbum",
            "Name": "Harbor Lights",
            "AlbumArtist": "The Lantern Keepers",
            "ProviderIds": {"MusicBrainzReleaseGroup": HARBOR, "MusicBrainzAlbum": "jf-release-1"},
        },
        # No album ids: found by its artist's id and title only.
        {
            "Id": "jf-stone",
            "Type": "MusicAlbum",
            "Name": "Sixteen Stone",
            "AlbumArtist": "Bush",
            "ProductionYear": 1994,
            "ProviderIds": {"MusicBrainzAlbumArtist": "artist-bush-uk"},
        },
        # Nothing at all: by its artist's name, title and year.
        {"Id": "jf-ferry", "Type": "MusicAlbum", "Name": "Night Ferry", "AlbumArtist": "Dock Lights"},
    ]
    _jellyfin(admin_client)
    library.scan_all()
    assert library.album_here(group_id=HARBOR) == ("jellyfin", "jf-harbor", HARBOR)
    assert library.album_here(release_ids=["JF-RELEASE-1"]) == ("jellyfin", "jf-harbor", "jf-release-1")
    link = library.album_link(group_id=HARBOR)
    assert link["on"] == "jellyfin" and link["url"].endswith("details?id=jf-harbor&serverId=jf-server")

    stone = {"title": "Sixteen Stone", "artist_name": "Bush", "release_ids": ["r-stone"]}
    assert library.album_here(artist_id="artist-bush-uk", year=1995, **stone) == (
        "jellyfin",
        "jf-stone",
        None,
    )
    # Another band of the same name: its id tells it apart.
    assert library.album_here(artist_id="artist-bush-us", **stone) is None
    assert library.album_here(artist_id="artist-bush-uk", year=2004, **stone) is None
    assert library.album_here(artist_id="a", artist_name="Dock Lights", title="Night Ferry")[1] == "jf-ferry"
    assert admin_client.get("/api/settings/media").json()["jellyfin"]["library"]["albums"] == 3


def test_a_music_section_that_fails_keeps_the_rest(plex_on, libs):
    library.scan_all()
    libs.plex_music_broken = True
    library.scan_all()
    status = plex_on.get("/api/settings/media").json()["plex"]["library"]
    assert status["error"] is None and status["movies"] and status["albums"] == 2
    assert library.find("movie", tmdb_id=603)["on"] == "plex"
    assert library.album_here(release_ids=[CWK_RELEASE])[1] == "501", "last read's albums stay"


def test_a_copy_saved_before_albums_were_read_still_loads(plex_on, libs):
    library.scan_all()
    with SessionLocal() as db:
        row = db.get(SavedList, "media:plex")
        entry = json.loads(row.data)
        entry.pop("music")
        entry["count"].pop("music")
        row.data = json.dumps(entry)
        db.commit()
    library.clear()  # a restart
    libs.broken = True
    status = plex_on.get("/api/settings/media").json()["plex"]["library"]
    assert status["albums"] is None and status["movies"]
    assert library.album_here(release_ids=[CWK_RELEASE], title="Acoustic at the District") is None
    assert library.find("movie", tmdb_id=603)["on"] == "plex"


# --- on the music pages ----------------------------------------------------------------


def _plex_has(libs, *albums, artists=()):
    libs.plex_artists = [*libs.plex_artists, *artists]
    libs.plex_albums = [*libs.plex_albums, *albums]
    library.scan_all()


def _row(page, mbid):
    return next(a for g in page["groups"] for a in g["albums"] if a["foreign_id"] == mbid)


# Plex's copy of Salt and Cinder: found only by its release (Plex's own
# title and artist don't match).
SALT_ON_PLEX = {
    "ratingKey": "511",
    "type": "album",
    "title": "Salt + Cinder",
    "parentTitle": "Keepers",
    "guid": "plex://album/1",
    "Guid": [{"id": f"mbid://r-{SALT}"}],
}


def test_albums_plex_has_are_on_the_server(ready, lidarr, plex_on, libs):
    lidarr.have_album(SALT, 0)  # Lidarr is getting it: nothing on disk yet
    _plex_has(
        libs,
        SALT_ON_PLEX,
        # Not matched by Plex: found by artist (without "The") and title
        # (without the edition).
        {
            "ratingKey": "512",
            "type": "album",
            "title": "The Drowned Bell (Deluxe Edition)",
            "parentTitle": "Lantern Keepers",
            "guid": "local://512",
        },
    )
    page = ready.get(f"/api/music/artist/{KEEPERS}").json()
    salt, bell, harbor = _row(page, SALT), _row(page, BELL), _row(page, HARBOR)
    assert (salt["state"], salt["on"], salt["play"]["url"]) == ("available", "Plex", plex_link("511"))
    assert (bell["state"], bell["on"], bell["play"]["url"]) == ("available", "Plex", plex_link("512"))
    assert (harbor["state"], harbor["on"], harbor["play"]) == ("none", None, None)
    assert salt["badge"]["on"] == "Plex"
    assert page["missing"] == page["album_count"] - 2

    r = ask(ready, SALT)
    assert r.status_code == 409 and r.json()["detail"] == "Salt and Cinder is already on Plex."
    out = ask_all(ready).json()
    assert {"Salt and Cinder", "The Drowned Bell"} <= set(out["skipped"])
    assert not {r["foreign_id"] for r in out["requests"]} & {SALT, BELL}

    album = ready.get(f"/api/music/album/{BELL}").json()
    assert (album["state"], album["on"]) == ("available", "Plex")


def test_a_library_is_said_before_an_open_request(ready, plex_on, libs):
    assert ask(ready, SALT).json()["status"] == "approved"
    _plex_has(libs, SALT_ON_PLEX)
    r = ask(ready, SALT)
    assert r.status_code == 409 and r.json()["detail"] == "Salt and Cinder is already on Plex."


def test_an_artist_lidarr_lacks_is_matched_by_its_musicbrainz_id(ready, plex_on, libs):
    _plex_has(
        libs,
        {
            "ratingKey": "513",
            "type": "album",
            "title": "Glass",
            "parentTitle": "M. Holt",
            "parentRatingKey": "413",
            "guid": "local://513",
        },
        artists=[
            {"ratingKey": "413", "type": "artist", "title": "M. Holt", "Guid": [{"id": f"mbid://{MIRA}"}]}
        ],
    )
    page = ready.get(f"/api/music/artist/{MIRA}").json()
    assert page["source"] == "musicbrainz"
    glass = _row(page, GLASS)
    assert (glass["state"], glass["on"], glass["play"]["url"]) == ("available", "Plex", plex_link("513"))


def test_a_request_is_ready_once_a_library_has_the_album(ready, plex_on, libs):
    req = ask(ready, HARBOR).json()
    assert req["status"] == "approved"
    tracking.check_now("lidarr")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "approved"

    _plex_has(
        libs,
        {
            "ratingKey": "514",
            "type": "album",
            "title": "Harbor Lights",
            "parentTitle": "The Lantern Keepers",
            "guid": "local://514",
        },
    )
    tracking.check_now("lidarr")
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert out["status"] == "available"
    assert out["play"] == {"on": "plex", "name": "Plex", "verb": "play", "url": plex_link("514")}
    assert out["badge"]["on"] == "Plex"


def test_a_request_found_by_its_release_links_to_plex(ready, plex_on, libs):
    req = ask(ready, SALT).json()
    tracking.check_now("lidarr")
    _plex_has(libs, SALT_ON_PLEX)
    tracking.check_now("lidarr")
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert out["status"] == "available"
    assert (out["play"]["url"], out["badge"]["on"]) == (plex_link("511"), "Plex")
    # Open pages get the same link.
    live = ready.get("/api/live", params={"ids": str(req["id"]), "wait": 0}).json()
    assert live["requests"][str(req["id"])]["play"]["url"] == plex_link("511")
