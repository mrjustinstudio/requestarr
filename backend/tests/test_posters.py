"""TMDB posters go out at w342 (about 30 KB), whatever size Radarr gave or a
request was saved with: Radarr gives `original`, about 1.8 MB each, and a
search page shows twenty. Saved rows are left as they are."""

import pytest
from sqlalchemy import select

from requestarr.db import SessionLocal
from requestarr.models import Alert, FreeUp, MediaRequest, Problem, User
from requestarr.services import alerts, freeing, tmdb

from . import fake_arr
from .test_requests import arr, person, ready  # noqa: F401 -- fixtures

ORIGINAL = "https://image.tmdb.org/t/p/original/abc.jpg"
W342 = "https://image.tmdb.org/t/p/w342/abc.jpg"


@pytest.mark.parametrize(
    ("url", "sized"),
    [
        (ORIGINAL, W342),
        ("https://image.tmdb.org/t/p/w500/a_b-c.jpg", "https://image.tmdb.org/t/p/w342/a_b-c.jpg"),
        (W342, W342),
        # Not TMDB's, or not one of its pictures: as it is.
        ("https://artworks.thetvdb.com/banners/posters/81189-1.jpg", None),
        ("https://image.tmdb.org.example.test/t/p/original/abc.jpg", None),
        ("https://image.tmdb.org/t/p/original/abc.jpg?x=1", None),
        ("/api/covers?url=x", None),
        (None, None),
        ("", None),
    ],
)
def test_a_tmdb_poster_is_sent_at_w342(url, sized):
    assert tmdb.sized_poster(url) == (sized if sized is not None else url)


def test_radarrs_full_size_posters_are_shown_and_saved_at_w342(app, ready, arr, monkeypatch):
    for tmdb_id in fake_arr.MOVIES:
        monkeypatch.setitem(
            fake_arr.MOVIES[tmdb_id], "images", [{"coverType": "poster", "remoteUrl": ORIGINAL}]
        )
    kid = person(app, ready)
    found = kid.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
    assert found and {m["poster"] for m in found} == {W342}
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert req["poster"] == W342
    with SessionLocal() as db:
        assert db.get(MediaRequest, req["id"]).poster == W342


def test_a_request_saved_full_size_is_shown_and_sent_at_w342(app, ready):
    kid = person(app, ready)
    with SessionLocal() as db:
        kid_id = db.scalar(select(User.id).where(User.username == "kid"))
        db.add(MediaRequest(user_id=kid_id, kind="movie", title="Old", year=1999, tmdb_id=1, poster=ORIGINAL))
        db.add(Alert(user_id=kid_id, event="request_ready", title="Old is ready", poster=ORIGINAL))
        db.commit()
    mine = kid.get("/api/requests/mine").json()
    rows = mine["requests"] if isinstance(mine, dict) else mine
    assert [r["poster"] for r in rows] == [W342]
    assert [a["poster"] for a in kid.get("/api/alerts").json()["alerts"]] == [W342]
    # Webhooks, Discord and ntfy get the same.
    assert alerts._image({}, ORIGINAL) == W342
    with SessionLocal() as db:
        assert db.scalar(select(MediaRequest.poster)) == ORIGINAL  # the saved row as it was


def test_problem_reports_and_free_up_show_a_saved_full_size_poster_at_w342(app, ready):
    kid = person(app, ready)
    with SessionLocal() as db:
        kid_id = db.scalar(select(User.id).where(User.username == "kid"))
        db.add(Problem(user_id=kid_id, kind="movie", title="Old", type="audio", poster=ORIGINAL))
        row = FreeUp(media_kind="movie", tmdb_id=1, title="Old", year=1999, poster=ORIGINAL)
        db.add(row)
        db.commit()
        assert freeing._entry(db, row, None)["poster"] == W342
    assert [p["poster"] for p in kid.get("/api/problems").json()] == [W342]
    assert [p["poster"] for p in ready.get("/api/problems").json()] == [W342]
    with SessionLocal() as db:
        assert db.scalar(select(Problem.poster)) == ORIGINAL and db.scalar(select(FreeUp.poster)) == ORIGINAL
