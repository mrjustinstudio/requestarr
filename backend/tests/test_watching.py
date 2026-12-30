"""What each profile watched, read from Plex's play history and what's
playing now (services/watching.py). plex.tv and the Plex server are fakes:
test_library's, plus the history, sessions and accounts."""

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MEDIA_PLEX, MediaLink, Watch
from requestarr.services import jobs, library, watching

from . import test_library
from .conftest import make_user, sign_in

SHOW = "/library/metadata/201"


def play(account, at, kind="episode", **extra) -> dict:
    if kind == "movie":
        return {
            "type": "movie",
            "key": "/library/metadata/101",
            "title": "The Matrix",
            "accountID": account,
            "viewedAt": at,
        } | extra
    if kind == "track":
        return {
            "type": "track",
            "key": "/library/metadata/900",
            "title": "A song",
            "accountID": account,
            "viewedAt": at,
        }
    return {"type": "episode", "key": "/library/metadata/301", "grandparentKey": SHOW,
            "grandparentTitle": "Breaking Bad", "parentIndex": 1, "index": 2, "accountID": account,
            "viewedAt": at} | extra  # fmt: skip


class History(test_library.Libraries):
    """The Plex server also has a play history (newest first), what's
    playing now, its accounts and each title's details."""

    def __init__(self):
        super().__init__()
        self.plays = [
            play(22, 3000, index=3),
            play(1, 2500, kind="movie"),
            play(99, 2400, kind="movie"),
            play(22, 2000),
            play(1, 1500, kind="track"),
            {"type": "movie", "key": "/library/metadata/102", "title": "Birthday 2019", "accountID": 1,
             "viewedAt": 1200},
        ]  # fmt: skip
        self.playing = []
        self.pages = []

    def _plex_server(self, request, path):
        if path == "/identity":  # answers anyone, like a real Plex server
            return super()._plex_server(request, path)
        if request.headers.get("x-plex-token") not in ("server-token", test_library.OWNER):
            return httpx.Response(401)
        params = request.url.params
        if path == "/status/sessions/history/all":
            assert params["sort"] == "viewedAt:desc"
            start, size = int(params["X-Plex-Container-Start"]), int(params["X-Plex-Container-Size"])
            self.pages.append(start)
            plays = sorted(self.plays, key=lambda p: -p["viewedAt"])
            return httpx.Response(
                200,
                json={"MediaContainer": {"Metadata": plays[start : start + size], "totalSize": len(plays)}},
            )
        if path == "/status/sessions":
            return httpx.Response(200, json={"MediaContainer": {"Metadata": self.playing}})
        if path == "/accounts":
            accounts = [
                {"id": 1, "name": "BossPlex"},
                {"id": 22, "name": "Friend"},
                {"id": 99, "name": "Stranger"},
            ]
            return httpx.Response(200, json={"MediaContainer": {"Account": accounts}})
        if path.startswith("/library/metadata/"):
            ref = path.rsplit("/", 1)[1]
            item = {i["ratingKey"]: i for i in [*self.plex_movies, *self.plex_shows]}.get(ref)
            if item is None:
                return httpx.Response(404)
            assert params["includeGuids"] == "1"
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [item]}})
        return super()._plex_server(request, path)


@pytest.fixture
def plex(monkeypatch):
    f = History()
    monkeypatch.setattr(test_library.media, "TRANSPORT", httpx.MockTransport(f.handle))
    return f


@pytest.fixture
def ready(admin_client, plex):
    """Plex connected by the admin (plex.tv account 11, the server's owner),
    and a friend's profile linked to Plex account 22."""
    r = test_library._plex(admin_client, plex, test_library.OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    r = admin_client.put("/api/settings/media/plex", json={"machine_id": test_library.SERVER})
    assert r.status_code == 200, r.text
    kid = make_user(admin_client, "kid", "kid password 1")
    with SessionLocal() as db:
        db.add(MediaLink(user_id=kid["id"], kind=MEDIA_PLEX, ref="22", name="Friend"))
        db.commit()
    return admin_client


def rows() -> list[tuple]:
    with SessionLocal() as db:
        return sorted(
            (w.user_id, w.item, w.season, w.episode, w.finished, w.progress) for w in db.query(Watch).all()
        )


def read() -> dict:
    with SessionLocal() as db:
        return watching.read_plex(db)


def test_plays_go_to_the_linked_profiles(ready, plex):
    with SessionLocal() as db:
        library.scan(db, MEDIA_PLEX)
    last = read()
    # The owner (account 1) is the admin; account 22 is the friend. The
    # stranger is linked to no profile; music and home videos aren't kept.
    assert rows() == [
        (1, "tmdb:603", 0, 0, True, 100),
        (2, "tvdb:81189", 1, 2, True, 100),
        (2, "tvdb:81189", 1, 3, True, 100),
    ]
    assert last["plays"] == 3 and last["unmatched"] == ["Stranger"]
    card = ready.get("/api/settings/watching").json()
    assert card["on"] and card["plex"]
    assert card["owner"] == {"account": "BossPlex", "profile": "Boss"}
    assert [(p["name"], p["watched"]) for p in card["profiles"]] == [("kid", 2), ("Boss", 1)]
    assert card["unmatched"] == ["Stranger"]


def test_a_title_not_in_the_library_read_is_asked_for_once(ready, plex):
    read()
    assert len([c for c in plex.calls if c.endswith("/library/metadata/201")]) == 1
    assert (2, "tvdb:81189", 1, 3, True, 100) in rows()


def test_each_read_starts_where_the_last_one_stopped(ready, plex, monkeypatch):
    monkeypatch.setattr(watching, "PAGE", 2)
    read()
    assert plex.pages == [0, 2, 4]
    plex.pages.clear()
    plex.plays.insert(0, play(22, 4000, parentIndex=2, index=1))
    assert read()["plays"] == 2  # the new one, and the newest already read again
    assert plex.pages == [0, 2]  # stops at the first play read before
    assert len(rows()) == 4


def test_whats_playing_now_is_partway_until_it_is_watched(ready, plex):
    plex.plays = []
    plex.playing = [
        {"type": "movie", "key": "/library/metadata/101", "title": "The Matrix", "viewOffset": 2_000_000,
         "duration": 5_000_000, "User": {"id": "22", "title": "Friend"}},
    ]  # fmt: skip
    read()
    assert rows() == [(2, "tmdb:603", 0, 0, False, 40)]
    with SessionLocal() as db:
        seen = watching.watched_by(db, "movie", tmdb_id=603)
    assert seen[2]["partway"] == 1 and seen[2]["finished"] == 0
    plex.playing = []
    plex.plays = [play(22, 9000, kind="movie")]
    read()
    assert rows() == [(2, "tmdb:603", 0, 0, True, 100)]


def test_who_watched_a_show(ready, plex):
    read()
    with SessionLocal() as db:
        seen = watching.watched_by(db, "tv", tvdb_id=81189)
        assert watching.watched_by(db, "tv", tvdb_id=1) == {}
    assert list(seen) == [2]
    assert seen[2]["finished"] == 2 and seen[2]["episodes"] == {(1, 2): True, (1, 3): True}


def test_turning_it_off_forgets_and_stops_reading(ready, plex, app, monkeypatch):
    read()
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/watching").status_code == 403
    started = []
    monkeypatch.setattr(jobs, "run_now", lambda key: started.append(key))
    r = ready.put("/api/settings/watching", json={"on": False})
    assert r.status_code == 200 and r.json()["on"] is False
    assert rows() == [] and r.json()["profiles"] == []
    plex.calls.clear()
    assert watching.read_now() == 0
    assert not plex.calls
    r = ready.put("/api/settings/watching", json={"on": True})
    assert r.json()["on"] is True and started == ["watched"]
    assert watching.read_now() == 3


def test_without_plex_nothing_is_read(admin_client, plex):
    assert watching.read_now() == 0
    card = admin_client.get("/api/settings/watching").json()
    assert card["plex"] is False and card["read_at"] is None


def test_reading_watch_history_is_a_timer(app):
    assert jobs.JOBS["watched"].label == "Read watch history"
