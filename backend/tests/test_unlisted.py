"""Asking for a book search can't find, and the admin matching or declining it."""

import json

import pytest

from requestarr.config import settings
from requestarr.services import books, unlisted

from .test_tracking import ask, check, fakes, person, ready, status  # noqa: F401

LOST = {
    "title": "The Lost Pilgrim",
    "author": "Dan Simmons",
    "formats": ["ebook"],
    "series": "Hyperion Cantos",
    "ref": "https://example.test/lost-pilgrim",
    "note": "My book club reads it in January.",
}
HYPERION = {"provider": "google_books", "foreign_id": "gb-1"}


@pytest.fixture(autouse=True)
def _fresh():
    books.clear_cache()


def want(client, **extra):
    r = client.post("/api/requests/unlisted", json=LOST | extra)
    assert r.status_code == 201, r.text
    return r.json()


def get(client, req) -> dict:
    return client.get(f"/api/requests/{req['id']}").json()


def match(admin, req, book=HYPERION):
    return admin.post(f"/api/requests/{req['id']}/match", json=book)


def alerts(client) -> list[tuple[str, str, str | None]]:
    return [(a["event"], a["title"], a["body"]) for a in client.get("/api/alerts").json()["alerts"]]


def file_rows() -> list[dict]:
    text = (settings.data_dir / "reports" / "not-listed-books.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


# --- asking ---------------------------------------------------------------------------


def test_it_waits_for_the_admin_even_when_auto_approved(app, ready, fakes):  # noqa: F811
    kid = person(app, ready, auto_approve=True)
    req = want(kid, title="  The  Lost Pilgrim ")
    assert (req["status"], req["title"], req["author"]) == ("pending", "The Lost Pilgrim", "Dan Simmons")
    assert (req["kind"], req["formats"], req["provider"], req["foreign_id"]) == (
        "book",
        ["ebook"],
        None,
        None,
    )
    assert req["unlisted"] == {
        "waiting": True,
        "title": "The Lost Pilgrim",
        "author": "Dan Simmons",
        "series": "Hyperion Cantos",
        "ref": "https://example.test/lost-pilgrim",
        "note": "My book club reads it in January.",
    }
    # An admin's own waits as well: someone has to say which book it is.
    assert want(ready)["joined"] is True
    assert want(ready, title="Another One")["status"] == "pending"
    assert alerts(ready)[0] == (
        "request_new",
        "Not listed: The Lost Pilgrim (ebook)",
        "By Dan Simmons. kid couldn't find it and asked for it. Match it to a book, or decline it.",
    )
    assert not [c for c in fakes.apps.calls if c[0] == "bindarr" and c[1] == "POST"], "nothing is sent"
    assert "unlisted" in get(kid, ask(kid, {"kind": "movie", "tmdb_id": 603}))


@pytest.mark.parametrize(
    "bad",
    [
        {"title": ""},
        {"author": " "},
        {"title": "?!"},
        {"formats": []},
        {"formats": ["comic"]},
        {"note": "x" * 501},
    ],
)
def test_title_author_and_format_are_needed(ready, bad):  # noqa: F811
    assert ready.post("/api/requests/unlisted", json=LOST | bad).status_code == 422


def test_only_title_author_and_format_are_needed(ready):  # noqa: F811
    r = ready.post(
        "/api/requests/unlisted", json={"title": "It", "author": "Stephen King", "formats": ["ebook"]}
    )
    assert r.status_code == 201
    assert r.json()["unlisted"]["note"] is None


def test_the_same_book_twice_is_caught(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    want(kid)
    r = kid.post("/api/requests/unlisted", json=LOST | {"title": "lost pilgrim!", "author": "Simmons, Dan"})
    assert r.status_code == 409
    assert r.json()["detail"] == "You already asked for that book. It's on your My requests."
    # The other format is new; only that one is asked for.
    assert want(kid, formats=["ebook", "audiobook"])["formats"] == ["audiobook"]
    # One asked for the normal way counts too.
    kid.get("/api/search?kind=book&q=hyperion")
    ask(kid, {"kind": "book", **HYPERION, "formats": ["ebook"]})
    r = kid.post("/api/requests/unlisted", json=LOST | {"title": "Hyperion"})
    assert r.status_code == 409
    # Another book by the same author, or one with another subtitle, doesn't.
    assert want(kid, title="The Lost Pilgrim: Part Two")["formats"] == ["ebook"]


def test_asking_again_after_a_no_is_fine(app, ready):  # noqa: F811
    kid = person(app, ready)
    req = want(kid)
    assert (
        ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "Can't find it."}).status_code == 200
    )
    assert want(kid)["id"] != req["id"]


def test_someone_elses_is_joined(app, ready, fakes):  # noqa: F811
    kid, sis = person(app, ready), person(app, ready, "sis")
    first = want(kid)
    second = want(sis, formats=["ebook"], note="Please!")
    assert second["id"] == first["id"] and second["joined"] and second["following"]
    # Neither who asked nor what they wrote.
    assert second["user"] is None and second["unlisted"] == {"waiting": True}
    r = sis.post("/api/requests/unlisted", json=LOST)
    assert (r.status_code, r.json()["detail"]) == (
        409,
        "The Lost Pilgrim is already requested. It's on your My requests.",
    )
    assert get(ready, first)["followers"] == ["sis"]
    # The first one takes it back: it's the other's now, without the note.
    assert kid.delete(f"/api/requests/{first['id']}").status_code == 204
    assert get(sis, first)["unlisted"]["note"] is None
    assert match(ready, first).status_code == 200
    assert any(title.startswith("Approved: ") for _, title, _ in alerts(sis))


def test_limits_count(app, ready):  # noqa: F811
    kid = person(app, ready, limits={"book": 2})
    req = want(kid, formats=["ebook", "audiobook"])
    r = kid.post("/api/requests/unlisted", json=LOST | {"title": "Another One"})
    assert r.status_code == 429
    # A no gives it back.
    ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "No such book."})
    assert want(kid, title="Another One")["status"] == "pending"


def test_it_needs_bindarr_connected(admin_client):
    r = admin_client.post("/api/requests/unlisted", json=LOST)
    assert r.status_code == 503


# --- the admin ------------------------------------------------------------------------


def test_matching_makes_it_a_normal_request(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    req = want(kid, formats=["ebook", "audiobook"])
    ready.get("/api/search?kind=book&q=hyperion&keep=false")
    r = match(ready, req)
    assert r.status_code == 200, r.text
    done = get(kid, req)
    assert (done["status"], done["title"], done["author"]) == ("approved", "Hyperion", "Dan Simmons")
    assert (done["provider"], done["foreign_id"], done["formats"]) == (
        "google_books",
        "gb-1",
        ["ebook", "audiobook"],
    )
    assert done["poster"] == "https://img.test/hyperion.jpg"
    assert done["unlisted"]["waiting"] is False and done["unlisted"]["title"] == "The Lost Pilgrim"
    [book] = fakes.apps.books.values()
    assert book["foreign_id"] == "gb-1" and book["want_ebook"] and book["want_audiobook"]
    assert alerts(kid)[0] == (
        "request_approved",
        "Approved: Hyperion (ebook and audiobook)",
        "An admin found the book you described: Hyperion by Dan Simmons. It's being looked for now.",
    )
    # From here on it's followed like any other.
    book["has_ebook"] = book["has_audiobook"] = True
    check(ready)
    assert status(kid, req) == "available"
    # Asked for and matched: neither its old words nor its new ones can be asked for again.
    for title in ("The Lost Pilgrim", "Hyperion"):
        assert kid.post("/api/requests/unlisted", json=LOST | {"title": title}).status_code == 409
    assert match(ready, req).status_code == 409, "only once"


def test_a_match_thats_here_already_is_ready(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    req = want(kid)
    fakes.apps.have_book("gb-1", ebook=True)
    assert match(ready, req).json()["status"] == "available"
    assert alerts(kid)[0][1:] == ("Ready: Hyperion (ebook)", "It's ready to read.")


def test_a_match_thats_half_here_asks_for_the_rest(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    req = want(kid, formats=["ebook", "audiobook"])
    fakes.apps.have_book("gb-1", ebook=True)
    done = match(ready, req).json()
    assert (done["status"], done["formats"]) == ("approved", ["audiobook"])
    assert alerts(kid)[0][2].endswith("It's being looked for now. The ebook is on the server already.")
    [used] = [x for x in kid.get("/api/requests/limits").json() if x["kind"] == "book"]
    assert used["used"] == 1


def test_it_cant_be_approved_without_a_book(app, ready, fakes):  # noqa: F811
    req = want(person(app, ready))
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 409 and "Match it to a book first" in r.json()["detail"]
    assert status(ready, req) == "pending"


def test_a_match_bindarr_cant_take_can_be_tried_again(app, ready, fakes, monkeypatch):  # noqa: F811
    from requestarr.services import catalog
    from requestarr.services.arr import ArrError

    kid = person(app, ready)
    req = want(kid)
    assert match(ready, req, {"provider": "google_books", "foreign_id": "nope"}).status_code == 502
    assert get(kid, req)["unlisted"]["waiting"] is True, "still to be matched"

    def broken(cfg, req):
        raise ArrError("Bindarr is full.")

    with monkeypatch.context() as m:
        m.setattr(catalog, "send_book", broken)
        assert match(ready, req).json()["status"] == "failed"
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"


def test_matching_to_one_they_already_asked_for(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    ask(kid, {"kind": "book", **HYPERION, "formats": ["ebook"]})
    req = want(kid)
    r = match(ready, req)
    assert r.status_code == 409 and "already asked for that book" in r.json()["detail"]
    assert get(kid, req)["unlisted"]["waiting"] is True
    # Someone else having asked is no problem: both are followed.
    other = want(person(app, ready, "sis"), title="Pilgrims")
    assert match(ready, other).json()["status"] == "approved"


def test_declining_needs_a_reason_and_tells_them(app, ready):  # noqa: F811
    kid = person(app, ready)
    req = want(kid)
    for body in ({}, {"reason": "  "}):
        r = ready.post(f"/api/requests/{req['id']}/decline", json=body)
        assert (r.status_code, r.json()["detail"]) == (422, "Say why, so they know.")
    ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "It's out of print."})
    assert get(kid, req)["decline_reason"] == "It's out of print."
    assert alerts(kid)[0] == ("request_declined", "Declined: The Lost Pilgrim (ebook)", "It's out of print.")


def test_only_admins_match_and_only_unlisted_books(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    req = want(kid)
    assert match(kid, req).status_code == 403
    normal = ask(
        kid, {"kind": "book", "provider": "google_books", "foreign_id": "gb-2", "formats": ["ebook"]}
    )
    assert match(ready, normal).status_code == 409


# --- the files ------------------------------------------------------------------------


def test_theyre_kept_as_files(app, ready, fakes):  # noqa: F811
    kid = person(app, ready)
    first = want(kid)
    [row] = file_rows()
    assert row == {
        "id": first["id"],
        "status": "waiting",
        "asked_at": row["asked_at"],
        "asked_by": "kid",
        "title": "The Lost Pilgrim",
        "author": "Dan Simmons",
        "series": "Hyperion Cantos",
        "link_or_isbn": "https://example.test/lost-pilgrim",
        "note": "My book club reads it in January.",
        "formats": ["ebook"],
        "matched_to": None,
        "answered_at": None,
        "answered_by": None,
        "reason": None,
        "error": None,
    }
    match(ready, first)
    second = want(kid, title="Another One", note="Line one\n\n## Line two")
    ready.post(f"/api/requests/{second['id']}/decline", json={"reason": "No such book."})
    third = want(kid, title="A Third")
    rows = file_rows()
    assert [(r["id"], r["status"]) for r in rows] == [
        (third["id"], "waiting"),
        (second["id"], "declined"),
        (first["id"], "approved"),
    ]
    assert rows[1]["reason"] == "No such book." and rows[1]["answered_by"] == "Boss"
    assert rows[2]["matched_to"]["title"] == "Hyperion" and rows[2]["title"] == "The Lost Pilgrim"
    md = (settings.data_dir / "reports" / "not-listed-books.md").read_text(encoding="utf-8")
    assert "1 waiting." in md and f"#{third['id']} · waiting · A Third by Dan Simmons · ebook · by kid" in md
    assert "Matched to: Hyperion by Dan Simmons (google_books gb-1)" in md
    assert "Their words: Line one ## Line two" in md, "a note stays on its own line"
    # Taken back, it goes; with the profile gone, so does the name.
    kid.delete(f"/api/requests/{third['id']}")
    assert len(file_rows()) == 2
    uid = next(u["id"] for u in ready.get("/api/users").json() if u["username"] == "kid")
    assert ready.delete(f"/api/users/{uid}").status_code == 204
    assert {r["asked_by"] for r in file_rows()} == {None}


# --- the same book? -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("J.R.R. Tolkien", "Tolkien, J. R. R.", True),
        ("JRR Tolkien", "J R R Tolkien", True),
        ("Gabriel García Márquez", "gabriel garcia marquez", True),
        ("Neil Gaiman", "Terry Pratchett, Neil Gaiman", True),
        ("Neil Gaiman and Terry Pratchett", "Terry Pratchett", True),
        ("Dan Simmons", "Dan Brown", False),
        ("Stephen King", "Owen King", False),
        ("", "", False),
    ],
)
def test_authors_written_differently(a, b, same):
    assert bool(unlisted.author_keys(a) & unlisted.author_keys(b)) is same


def test_titles_written_differently():
    key = unlisted.title_key
    assert key("The Handmaid’s Tale") == key("handmaids tale")
    assert key("Pride & Prejudice") == key("Pride and Prejudice")
    assert key("Star Wars: Heir to the Empire") != key("Star Wars: Dark Force Rising")
    assert key("A") == "a" and key("星の王子さま")
