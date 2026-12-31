"""Kinds whose app isn't connected are hidden: the sign-in status lists the
kinds that can be searched for and asked for, and person pages list only
those."""

from requestarr.db import SessionLocal
from requestarr.services import config, requesting, youtube

from . import test_people
from .conftest import client_for
from .fake_tmdb import TMDB_KEY
from .test_discover import connect, person

# The people tests' fakes, shared (assigned, so tests can take them by name).
fakes = test_people.fakes
page = test_people.page


def kinds(client) -> list[str]:
    r = client.get("/api/auth/status")
    assert r.status_code == 200, r.text
    return r.json()["kinds"]


def test_the_status_lists_what_can_be_asked_for(app, admin_client, fakes):
    kid = person(app, admin_client)
    assert kinds(kid) == []
    connect(admin_client, "radarr")
    assert kinds(kid) == ["movie"]
    connect(admin_client, "sonarr")
    assert kinds(kid) == ["movie", "tv"]
    # Signed out: nothing about what's connected.
    assert "kinds" not in client_for(app).get("/api/auth/status").json()


def test_bindarr_brings_books_and_comics_and_arcadarr_games():
    with SessionLocal() as db:
        config.save_config(db, "bindarr", {"url": "http://bindarr:8000", "api_key": "b" * 32})
        assert requesting.ready_kinds(db) == ["book", "comic", "manga", "magazine"]
        config.save_config(db, "arcadarr", {"url": "http://arcadarr:8686", "api_key": "a" * 32})
        assert requesting.ready_kinds(db) == ["book", "game", "comic", "manga", "magazine"]
        # Audiobookshelf brings podcasts once its podcast library and folder are picked.
        config.save_config(db, "audiobookshelf", {"url": "http://shelf:13378", "api_key": "s" * 32})
        assert "podcast" not in requesting.ready_kinds(db)
        config.save_config(db, "audiobookshelf", {"library_id": "lib-1", "folder_id": "fold-1"})
        assert requesting.ready_kinds(db)[-1] == "podcast"
        # YouTube channels are added by hand: offered only once turned on.
        assert "youtube" not in requesting.ready_kinds(db)
        youtube.save_settings(db, False, "http://pinchflat.test:8945")
        assert "youtube" not in requesting.ready_kinds(db)
        youtube.save_settings(db, True, "")
        assert requesting.ready_kinds(db)[-1] == "youtube"
        # Radarr with no folder or quality profile picked can't take requests.
        config.save_config(db, "radarr", {"url": "http://radarr:7878", "api_key": "r" * 32})
        assert "movie" not in requesting.ready_kinds(db)


def test_a_person_page_lists_only_kinds_that_are_set_up(app, admin_client, fakes):
    connect(admin_client, "radarr")
    assert admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY}).status_code == 200
    kid = person(app, admin_client)
    p = page(kid, 6384)
    items = [i for g in p["credits"] for i in g["items"]]
    assert items and {i["kind"] for i in items} == {"movie"}
    assert all(g["count"] == len(g["items"]) for g in p["credits"])
    # No "Sonarr isn't connected" note: shows simply aren't there.
    assert "Sonarr" not in (p.get("server_note") or "")


def test_a_phone_sign_in_says_what_can_be_asked_for(app, admin_client, fakes):
    connect(admin_client, "sonarr")
    person(app, admin_client)
    r = client_for(app).post(
        "/api/auth/login", json={"username": "kid", "password": "kid password 1", "want_token": True}
    )
    assert r.status_code == 200, r.text
    assert r.json()["kinds"] == ["tv"]
