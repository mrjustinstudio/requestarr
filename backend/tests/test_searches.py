"""Recent searches: kept per profile, private, newest first, and never in a log."""

import logging
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from requestarr import logbuffer
from requestarr.db import SessionLocal
from requestarr.models import RecentSearch, utcnow
from requestarr.services import config, searches

from .conftest import client_for
from .fake_arr import FakeArr
from .test_requests import connect, person


@pytest.fixture
def arr(monkeypatch):
    fake = FakeArr()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    return fake


@pytest.fixture
def ready(admin_client, arr):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    return admin_client


def look(c, words, kind="movie", **extra):
    r = c.get("/api/search", params={"kind": kind, "q": words, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def recent(c):
    r = c.get("/api/searches")
    assert r.status_code == 200, r.text
    return r.json()


def test_a_search_is_kept_with_its_kind_count_and_time(app, ready):
    kid = person(app, ready)
    assert recent(kid) == []
    found = look(kid, "matrix")
    look(kid, "  the   office ", kind="tv")
    rows = recent(kid)
    assert [(r["kind"], r["words"]) for r in rows] == [("tv", "the office"), ("movie", "matrix")]
    assert rows[1]["found"] == len(found) > 0
    assert rows[0]["at"] >= rows[1]["at"] and rows[0]["at"].endswith(("Z", "+00:00"))


def test_the_same_words_move_to_the_top(app, ready):
    kid = person(app, ready)
    look(kid, "matrix")
    look(kid, "dune")
    look(kid, "MATRIX")
    look(kid, "matrix", kind="tv")
    assert [(r["kind"], r["words"]) for r in recent(kid)] == [
        ("tv", "matrix"),
        ("movie", "MATRIX"),
        ("movie", "dune"),
    ]


def test_only_the_last_twenty_stay(app, ready):
    kid = person(app, ready)
    with SessionLocal() as db:
        me = kid.get("/api/auth/status").json()["user"]["id"]
        for n in range(searches.KEEP + 5):
            at = utcnow() - timedelta(days=n + 1)
            db.add(RecentSearch(user_id=me, kind="movie", words=f"old {n}", key=f"old {n}", at=at))
        db.commit()
    look(kid, "matrix")
    words = [r["words"] for r in recent(kid)]
    assert words == ["matrix"] + [f"old {n}" for n in range(searches.KEEP - 1)]
    with SessionLocal() as db:
        assert len(db.scalars(select(RecentSearch)).all()) == searches.KEEP


def test_nobody_else_sees_or_removes_them(app, ready):
    kid, sis = person(app, ready), person(app, ready, "sis")
    look(kid, "matrix")
    look(sis, "dune")
    mine = recent(kid)[0]["id"]
    assert [r["words"] for r in recent(sis)] == ["dune"]
    assert recent(ready) == []  # the admin
    assert sis.delete(f"/api/searches/{mine}").status_code == 204
    assert ready.delete(f"/api/searches/{mine}").status_code == 204
    assert ready.delete("/api/searches").status_code == 204
    assert [r["words"] for r in recent(kid)] == ["matrix"]
    stranger = client_for(app)
    assert stranger.get("/api/searches").status_code == 401
    assert stranger.delete("/api/searches").status_code == 401


def test_removing_one_and_clearing_all(app, ready):
    kid = person(app, ready)
    for w in ("matrix", "dune", "office"):
        look(kid, w)
    gone = recent(kid)[1]["id"]
    for _ in range(2):  # the second time, as from another device, is fine too
        assert kid.delete(f"/api/searches/{gone}").status_code == 204
    assert [r["words"] for r in recent(kid)] == ["office", "matrix"]
    assert kid.delete("/api/searches").status_code == 204
    assert recent(kid) == []


def test_failed_searches_and_rereads_arent_kept(app, ready, arr):
    kid = person(app, ready)
    look(kid, "matrix", keep="false")
    # Bindarr isn't connected here.
    assert kid.get("/api/search", params={"kind": "book", "q": "hyperion"}).status_code >= 400
    assert recent(kid) == []


def test_a_search_still_works_when_it_cant_be_kept(app, ready, monkeypatch, caplog):
    kid = person(app, ready)

    def locked(*_a, **_k):
        raise OperationalError(
            "INSERT secretwords", {"words": "secretwords"}, Exception("database is locked")
        )

    monkeypatch.setattr(searches, "delete", locked)
    with caplog.at_level(logging.DEBUG):
        assert kid.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
    assert "Couldn't keep a recent search (OperationalError)" in caplog.text
    assert "secretwords" not in caplog.text


def test_a_deleted_profile_takes_its_searches(app, ready):
    kid, sis = person(app, ready), person(app, ready, "sis")
    look(kid, "matrix")
    look(sis, "dune")
    assert kid.post("/api/account/delete", json={"password": "kid password 1"}).status_code == 200
    with SessionLocal() as db:
        assert [r.words for r in db.scalars(select(RecentSearch))] == ["dune"]
    sis_id = sis.get("/api/auth/status").json()["user"]["id"]
    assert ready.delete(f"/api/users/{sis_id}").status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(RecentSearch)).all() == []


def test_the_words_stay_out_of_the_console_log():
    line = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("10.0.0.2:5", "GET", "/api/search?kind=movie&q=secret%20words&platform=n64", "1.1", 200),
        None,
    )
    assert logbuffer.RedactArgs().filter(line)
    said = line.getMessage()
    assert "secret" not in said and "words" not in said
    assert "/api/search?kind=movie&q=***&platform=n64" in said


def test_the_privacy_page_says_so(client):
    page = client.get("/privacy").text
    assert "Your last 20 searches" in page and "Only you see them" in page
