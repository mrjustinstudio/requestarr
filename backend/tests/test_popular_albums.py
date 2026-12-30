"""Discover's Popular albums: ListenBrainz's sitewide list for last week, once a
day, with Lidarr's copy where it has one and an admin's off switch."""

from __future__ import annotations

import time

import httpx
import pytest

from requestarr import __version__
from requestarr.db import SessionLocal
from requestarr.models import SavedList
from requestarr.services import discover, listenbrainz, music, musicbrainz

from .test_music import BELL, GLASS, SALT, lidarr, mb, person, ready  # noqa: F401  (fixtures)

NEW = "c3000000-0000-4000-8000-000000000001"  # an album Lidarr has never heard of
ARTIST = "a9000000-0000-4000-8000-000000000001"


def _group(mbid, name, artist="Someone", artists=(ARTIST,)):
    return {
        "release_group_mbid": mbid,
        "release_group_name": name,
        "artist_name": artist,
        "artist_mbids": list(artists),
        "listen_count": 100,
        "caa_id": 1,
        "caa_release_mbid": mbid,
    }


WEEK = [
    _group(SALT, "Salt and Cinder", "The Lantern Keepers"),
    _group(BELL, "The Drowned Bell", "The Lantern Keepers"),
    _group(GLASS, "Glass", "Mira Holt"),
    _group(GLASS, "Glass (again)", "Mira Holt"),  # in the list twice: shows once
    _group("not-an-id", "Broken"),
    _group(NEW, "A New Record", "Newcomer", artists=()),
]


class FakeListenBrainz:
    def __init__(self):
        self.asked: list[httpx.Request] = []
        self.status = 200
        self.groups = WEEK

        self.body: bytes | None = None  # sent as it is, instead of the list

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        if self.status != 200:
            return httpx.Response(self.status, headers={"Location": "https://example.test/"})
        if self.body is not None:
            kind = "text/html" if self.body.lstrip()[:1] == b"<" else "application/json"
            return httpx.Response(200, headers={"content-type": kind}, content=self.body)
        return httpx.Response(200, json={"payload": {"release_groups": self.groups, "range": "week"}})


@pytest.fixture
def lb(monkeypatch):
    fake = FakeListenBrainz()
    monkeypatch.setattr(listenbrainz, "TRANSPORT", httpx.MockTransport(fake.handle))
    return fake


def music_rows(client):
    r = client.get("/api/discover", params={"kind": "music"})
    assert r.status_code == 200, r.text
    return r.json()


def test_popular_albums_come_from_listenbrainz_without_what_is_on_the_server(ready, lidarr, lb):  # noqa: F811
    lidarr.have_album(SALT)  # every track on disk: left out
    lidarr.have_album(BELL, tracks=3)  # some: shown, with what's there
    reply = music_rows(ready)
    assert reply["ready"] is True
    [row] = reply["rows"]
    assert row["id"] == "popular-music" and row["title"] == "Popular albums"
    items = row["items"]
    assert [i["foreign_id"] for i in items] == [BELL, GLASS, NEW]
    bell, glass, new = items
    assert bell["state"] == "partial" and bell["tracks_have"] == 3 and bell["in_lidarr"] is True
    assert glass["title"] == "Glass" and glass["artist"] == "Mira Holt" and glass["state"] == "none"
    assert new["artist_id"] is None and new["poster"].startswith("https://coverartarchive.org/release-group/")
    assert all(i["kind"] == "music" and i["scope"] == "album" for i in items)

    # Asked once, for the week, with only the program's name, version and website.
    [asked] = lb.asked
    assert asked.url.host == "api.listenbrainz.org"
    assert asked.url.path == "/1/stats/sitewide/release-groups"
    assert dict(asked.url.params) == {"range": "week", "count": "100"}
    assert asked.headers["user-agent"] == f"Requestarr/{__version__} ( https://requestarr.app )"
    assert "authorization" not in asked.headers and "cookie" not in asked.headers
    # A second visit uses the list; it's saved for a restart, too.
    music_rows(ready)
    assert len(lb.asked) == 1
    with SessionLocal() as db:
        assert db.get(SavedList, listenbrainz.SAVED) is not None
    listenbrainz.forget()
    assert [i["foreign_id"] for i in music_rows(ready)["rows"][0]["items"]] == [BELL, GLASS, NEW]
    assert len(lb.asked) == 1


def test_a_popular_album_can_be_asked_for_and_shows_as_yours(app, ready, lidarr, lb):  # noqa: F811
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "music", "foreign_id": GLASS}).status_code in (200, 201)
    glass = next(i for i in music_rows(kid)["rows"][0]["items"] if i["foreign_id"] == GLASS)
    assert glass["mine"] is True


def wake():
    """Six hours on: the rest is over (a restart alone keeps it)."""
    listenbrainz.forget()
    listenbrainz._read_rest()
    listenbrainz._resting_until = 0.0


def test_off_never_asks_listenbrainz(app, ready, lb):  # noqa: F811
    assert ready.get("/api/settings/listenbrainz").json() == {"on": True, "list": None, "problem": None}
    # Saving answers as reading does, so the card keeps what it shows.
    assert ready.put("/api/settings/listenbrainz", json={"on": False}).json() == {
        "on": False,
        "list": None,
        "problem": None,
    }
    assert music_rows(ready) == {"ready": True, "off": True, "rows": []}
    discover.refresh()
    assert lb.asked == []
    # Only admins change it.
    kid = person(app, ready)
    assert kid.put("/api/settings/listenbrainz", json={"on": True}).status_code == 403
    assert ready.put("/api/settings/listenbrainz", json={"on": True}).json()["on"] is True
    assert music_rows(ready)["rows"][0]["items"]


def test_no_answer_keeps_the_last_list_and_no_list_hides_the_row(ready, lb, monkeypatch):  # noqa: F811
    lb.status = 503
    assert music_rows(ready) == {"ready": True, "rows": []}
    # It rests six hours after no answer, and a list not worked out yet (204) is no list.
    music_rows(ready)
    assert len(lb.asked) == 1
    wake()
    lb.status = 204
    assert music_rows(ready)["rows"] == []

    # Yesterday's list, two days old by now: ListenBrainz is asked, doesn't
    # answer, and the old list stays.
    wake()
    old = [{"foreign_id": NEW, "title": "A New Record", "artist": "Newcomer", "artist_id": None}]
    monkeypatch.setattr(listenbrainz, "_kept", (time.time() - 3 * listenbrainz.EVERY, old))
    lb.status = 500
    asked = len(lb.asked)
    assert [i["foreign_id"] for i in music_rows(ready)["rows"][0]["items"]] == [NEW]
    assert len(lb.asked) == asked + 1


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (302, None),  # a redirect isn't followed
        (200, b"<html>not the list</html>"),
        (200, b'{"payload": "no"}'),
        (200, b"[" * 5000 + b"]" * 5000),  # nested too deep to read
        (200, b'{"payload": {"release_groups": []}, "pad": "' + b"x" * 1_100_000 + b'"}'),
    ],
)
def test_an_answer_that_isnt_the_list_is_no_answer(ready, lb, status, body):  # noqa: F811
    lb.status, lb.body = status, body
    assert music_rows(ready) == {"ready": True, "rows": []}
    assert len(lb.asked) == 1


@pytest.mark.parametrize(
    ("status", "kind"), [(200, "text/html"), (200, "application/json"), (403, "text/html")]
)
def test_a_browser_check_is_its_own_case_and_the_card_says_so(ready, lb, monkeypatch, caplog, status, kind):  # noqa: F811
    # ListenBrainz's browser check: a web page where the list should be (even one that
    # calls itself JSON, or comes with a 403). It's known before anything is read, and
    # not worked around.
    def page(request):
        lb.asked.append(request)
        return httpx.Response(
            status, headers={"content-type": kind}, content=b"  <!DOCTYPE html><p>Verifying your browser"
        )

    monkeypatch.setattr(listenbrainz, "TRANSPORT", httpx.MockTransport(page))
    with caplog.at_level("WARNING"):
        assert music_rows(ready) == {"ready": True, "rows": []}
    assert "ListenBrainz asked for a browser check, so there's no list this time" in caplog.text
    music_rows(ready)
    discover.refresh()
    assert len(lb.asked) == 1, "it rests six hours: no quick retry"
    # Asked the same way as ever: the program's name, version and website only, the same address.
    (asked,) = lb.asked
    assert asked.headers["User-Agent"] == listenbrainz.USER_AGENT
    assert asked.url.host == "api.listenbrainz.org" and asked.url.params["range"] == "week"
    card = ready.get("/api/settings/listenbrainz").json()
    assert (card["on"], card["list"], card["problem"]["what"]) == (True, None, "browser_check")
    assert card["problem"]["again_at"] > card["problem"]["at"]
    # A restart keeps the rest and the card's reason: still no quick retry.
    listenbrainz.forget()
    music_rows(ready)
    discover.refresh()
    assert len(lb.asked) == 1
    again = ready.get("/api/settings/listenbrainz").json()["problem"]
    assert (again["what"], again["at"]) == ("browser_check", card["problem"]["at"])
    assert again["again_at"]


def test_the_card_shows_the_last_list_and_a_later_failure(ready, lb):  # noqa: F811
    music_rows(ready)
    card = ready.get("/api/settings/listenbrainz").json()
    assert (card["list"]["albums"], card["list"]["shown"], card["problem"]) == (4, True, None)
    # A day later it doesn't answer: the list stays, and the card says why there's no new one.
    listenbrainz.forget()
    lb.status = 503
    with SessionLocal() as db:
        listenbrainz.popular(db, slack=0)
    card = ready.get("/api/settings/listenbrainz").json()
    assert (card["list"]["albums"], card["problem"]["what"]) == (4, "no_answer")
    # A good answer, once the rest is over, clears it (and what was saved).
    wake()
    lb.status = 200
    with SessionLocal() as db:
        listenbrainz.popular(db, slack=0)
    assert ready.get("/api/settings/listenbrainz").json()["problem"] is None
    listenbrainz.forget()
    assert ready.get("/api/settings/listenbrainz").json()["problem"] is None, "after a restart too"


def test_a_list_too_old_isnt_shown(ready, lb, monkeypatch):  # noqa: F811
    old = [{"foreign_id": NEW, "title": "A New Record", "artist": "Newcomer", "artist_id": None}]
    monkeypatch.setattr(listenbrainz, "_kept", (time.time() - listenbrainz.MAX_AGE - 60, old))
    lb.status = 503
    assert music_rows(ready)["rows"] == []


def test_the_list_keeps_at_most_count_albums():
    many = [_group(f"d{n:07d}-0000-4000-8000-000000000001", f"Album {n}") for n in range(150)]
    assert len(listenbrainz.albums_of({"release_groups": many})) == listenbrainz.COUNT


def test_lidarr_is_asked_once_and_not_while_it_isnt_answering(ready, lidarr, lb):  # noqa: F811
    def album_asks():
        return [c for c in lidarr.calls if c[0] == "GET" and c[1] == "/album"]

    music_rows(ready)
    assert len(album_asks()) == 4  # one per album in the list
    music_rows(ready)
    assert len(album_asks()) == 4  # kept for HELD_TTL
    # Asking for one forgets what Lidarr said about it.
    r = ready.post("/api/requests", json={"kind": "music", "foreign_id": GLASS})
    assert r.status_code in (200, 201), r.text
    with music._held_lock:
        assert not [k for k in music._held if k[1] == GLASS]
    music.forget_held(BELL)
    with music._held_lock:
        assert not [k for k in music._held if k[1] == BELL]

    # Lidarr stops answering: the row still shows, as not asked for yet, and
    # Lidarr isn't asked again for a while.
    music.forget_held()
    lidarr.down = True
    items = music_rows(ready)["rows"][0]["items"]
    assert [i["foreign_id"] for i in items] == [SALT, BELL, GLASS, NEW]
    assert all(i["state"] == "none" for i in items)
    lidarr.down = False
    with music._held_lock:
        assert music._lidarr_resting
    lidarr.calls.clear()
    music_rows(ready)
    assert album_asks() == []


def test_a_page_waits_on_lidarr_only_so_long(ready, lidarr, lb, monkeypatch):  # noqa: F811
    lidarr.have_album(SALT)
    lidarr.have_album(BELL, tracks=3)
    monkeypatch.setattr(music, "POPULAR_BUDGET", -1.0)  # out of time at once
    items = music_rows(ready)["rows"][0]["items"]
    # Nothing was looked up: all show as not asked for yet.
    assert [i["foreign_id"] for i in items] == [SALT, BELL, GLASS, NEW]
    assert all(i["state"] == "none" for i in items)
    assert not [c for c in lidarr.calls if c[1] == "/album"]
    # The refresh looks them all up, so the next page has them.
    monkeypatch.setattr(discover, "SYNC", True)
    discover.refresh()
    items = music_rows(ready)["rows"][0]["items"]
    assert [(i["foreign_id"], i["state"]) for i in items] == [
        (BELL, "partial"),
        (GLASS, "none"),
        (NEW, "none"),
    ]


def test_an_album_lidarr_has_without_its_artist_keeps_listenbrainzs(ready, lidarr, lb):  # noqa: F811
    lidarr.nest_artist = False
    lidarr.have_album(BELL, tracks=3)
    bell = next(i for i in music_rows(ready)["rows"][0]["items"] if i["foreign_id"] == BELL)
    assert bell["state"] == "partial" and bell["artist"] == "The Lantern Keepers"


def test_with_musicbrainz_off_there_are_no_covers(ready, lb):  # noqa: F811
    assert ready.put("/api/settings/musicbrainz", json={"on": False}).status_code == 200
    items = music_rows(ready)["rows"][0]["items"]
    assert items and all(i["poster"] is None for i in items)


def test_a_role_without_music_gets_no_row_and_nothing_is_asked(app, ready, lb):  # noqa: F811
    r = ready.post("/api/roles", json={"name": "Films", "kinds": ["movie"]})
    kid = person(app, ready, role_id=r.json()["id"])
    assert music_rows(kid) == {"ready": True, "rows": []}
    assert lb.asked == []


def test_the_refresh_renews_a_day_old_list(ready, lb, monkeypatch):  # noqa: F811
    monkeypatch.setattr(discover, "SYNC", True)
    old = [{"foreign_id": NEW, "title": "A New Record", "artist": "Newcomer", "artist_id": None}]
    monkeypatch.setattr(listenbrainz, "_kept", (time.time() - listenbrainz.EVERY - 60, old))
    discover.refresh()
    assert len(lb.asked) == 1
    assert [a["foreign_id"] for a in listenbrainz._saved()[1]] == [SALT, BELL, GLASS, NEW]


def test_without_lidarr_music_isnt_ready(admin_client, lb):
    assert music_rows(admin_client) == {"ready": False, "rows": []}
    assert lb.asked == []


def test_albums_of_drops_repeats_and_bad_ids():
    albums = listenbrainz.albums_of({"release_groups": WEEK + [None, {"release_group_mbid": NEW}]})
    assert [a["foreign_id"] for a in albums] == [SALT, BELL, GLASS, NEW]
    assert albums[2]["title"] == "Glass" and albums[2]["artist_id"] == ARTIST


def test_listenbrainz_gets_only_the_website_as_contact():
    """The owner's choice: ListenBrainz is told Requestarr's website, the way
    MusicBrainz is, so it can get in touch. Never an email or the server's
    own address."""
    assert listenbrainz.USER_AGENT == f"Requestarr/{__version__} ( https://requestarr.app )"
    assert listenbrainz.USER_AGENT == musicbrainz.HEADERS["User-Agent"]
    assert "@" not in listenbrainz.USER_AGENT
    assert listenbrainz.HEADERS["User-Agent"] == listenbrainz.USER_AGENT
