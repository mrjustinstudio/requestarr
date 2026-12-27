"""Books Bindarr is still looking for: shown on the request and the book's
page, and only while Bindarr says it will look again."""

from datetime import timedelta

import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, utcnow
from requestarr.services import books, looking

from .test_tracking import arr_id, ask, check, fakes, person, ready, status  # noqa: F401

BOTH = {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["ebook", "audiobook"]}
EBOOK = BOTH | {"formats": ["ebook"]}
AT = "2026-12-16T17:15:00+00:00"


def search(fmt="ebook", looking=True, at="2026-12-16T09:15:00-08:00", misses=3):
    return {"format": fmt, "looking": looking, "last_searched_at": at, "misses": misses}


def shown(client, req) -> list[dict]:
    return client.get(f"/api/requests/{req['id']}").json()["searches"]


@pytest.fixture(autouse=True)
def _fresh():
    books.clear_cache()


def test_a_request_says_its_still_looked_for(app, ready, fakes):  # noqa: F811
    req = ask(ready, BOTH)
    assert shown(ready, req) == [], "nothing is known before the first check"
    fakes.apps.searches[arr_id(req["id"])] = [search("audiobook", misses=0, at=None), search()]
    check(ready)
    expected = [
        {"format": "ebook", "last_searched_at": AT, "misses": 3},
        {"format": "audiobook", "last_searched_at": None, "misses": 0},
    ]
    assert shown(ready, req) == expected
    # In the lists too: yours, and the admin's.
    assert ready.get("/api/requests?mine=true").json()[0]["searches"] == expected
    assert ready.get("/api/requests?limit=50").json()[0]["searches"] == expected


def test_only_the_formats_asked_for(ready, fakes):  # noqa: F811
    req = ask(ready, EBOOK)
    fakes.apps.searches[arr_id(req["id"])] = [search("audiobook"), search(), search("comic")]
    check(ready)
    assert [s["format"] for s in shown(ready, req)] == ["ebook"]


def test_nothing_is_promised_unless_bindarr_will_look_again(ready, fakes):  # noqa: F811
    req = ask(ready, EBOOK)
    book = arr_id(req["id"])
    fakes.apps.searches[book] = [search()]
    check(ready)
    assert len(shown(ready, req)) == 1
    # No longer followed in Bindarr, or its searches are off.
    fakes.apps.searches[book] = [search(looking=False)]
    check(ready)
    assert shown(ready, req) == []
    # An older Bindarr says nothing about it.
    fakes.apps.searches[book] = [search()]
    check(ready)
    del fakes.apps.searches[book]
    check(ready)
    assert shown(ready, req) == []
    assert status(ready, req) == "approved"


def test_nothing_is_promised_while_bindarr_is_away(ready, fakes):  # noqa: F811
    first, second = ask(ready, EBOOK), ask(ready, EBOOK | {"foreign_id": "gb-2"})
    for req in (first, second):
        fakes.apps.searches[arr_id(req["id"])] = [search()]
    check(ready)
    assert len(shown(ready, first)) == len(shown(ready, second)) == 1
    fakes.apps.down = True
    check(ready)
    assert shown(ready, first) == shown(ready, second) == []
    fakes.apps.down = False
    check(ready)
    assert len(shown(ready, first)) == len(shown(ready, second)) == 1
    # Taken out of Bindarr: only that one.
    del fakes.apps.books[arr_id(first["id"])]
    check(ready)
    assert shown(ready, first) == [] and len(shown(ready, second)) == 1


def test_an_old_answer_isnt_repeated(ready, fakes):  # noqa: F811
    req = ask(ready, EBOOK)
    fakes.apps.searches[arr_id(req["id"])] = [search()]
    check(ready)
    with SessionLocal() as db:
        db.get(MediaRequest, req["id"]).checked_at = utcnow() - timedelta(hours=2)
        db.commit()
    assert shown(ready, req) == []


def test_a_book_thats_ready_isnt_looked_for(ready, fakes):  # noqa: F811
    req = ask(ready, EBOOK)
    book = fakes.apps.books[arr_id(req["id"])]
    fakes.apps.searches[book["id"]] = [search()]
    book["has_ebook"] = True
    check(ready)
    assert status(ready, req) == "available"
    assert shown(ready, req) == []


def test_the_book_page_says_so_too(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    page = "/api/book/google_books/gb-1"
    assert kid.get(page).json()["searches"] == []
    req = ask(ready, EBOOK)
    assert kid.get(page).json()["searches"] == [], "an older Bindarr"
    fakes.apps.searches[arr_id(req["id"])] = [search()]
    assert kid.get(page).json()["searches"] == [{"format": "ebook", "last_searched_at": AT, "misses": 3}]


@pytest.mark.parametrize(
    "answer",
    [
        None,
        {},
        {"searches": None},
        {"searches": "soon"},
        {"searches": ["ebook", None, {"format": "ebook"}, {"format": "x", "looking": True}]},
        {"searches": [{"format": "ebook", "looking": "yes"}]},
    ],
)
def test_odd_answers_say_nothing(answer):
    assert looking.read(answer) == []


def test_odd_times_and_counts_are_left_out():
    odd = [search(at="2026-12-16T09:15:00", misses="x"), search("audiobook", at=5, misses=-1)]
    assert [(s["last_searched_at"], s["misses"]) for s in looking.read({"searches": odd})] == [(None, 0)] * 2
