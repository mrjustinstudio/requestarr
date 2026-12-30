"""Book pages, author pages, and asking for many books at once: all of an
author's, or a series, as ebook, audiobook or both."""

import pytest

from requestarr.services import books, catalog, config

from .conftest import make_user, sign_in
from .fake_apps import BINDARR_KEY, BINDARR_URL, FakeApps


@pytest.fixture
def apps(monkeypatch):
    fake = FakeApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    catalog.clear_caches()
    books.clear_cache()
    return fake


@pytest.fixture
def ready(admin_client, apps):
    r = admin_client.put("/api/settings/services/bindarr", json={"url": BINDARR_URL, "api_key": BINDARR_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


MISTBORN = [("hardcover", "hc-1"), ("hardcover", "hc-2"), ("hardcover", "hc-3")]


def ask_books(client, items=MISTBORN, formats=("ebook",)):
    return client.post(
        "/api/requests/books",
        json={"items": [{"provider": p, "foreign_id": f} for p, f in items], "formats": list(formats)},
    )


def alerts(client):
    return client.get("/api/alerts").json()["alerts"]


def calls(apps, path, method="GET"):
    return [c for c in apps.calls if c[0] == "bindarr" and c[1] == method and c[2] == path]


# --- the author page -----------------------------------------------------------------


def test_author_page_groups_series_in_order(app, ready, apps):
    apps.have_book("hc-4", ebook=True)
    kid = person(app, ready)
    r = kid.get("/api/author", params={"name": "Brandon Sanderson"})
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["name"] == "Brandon Sanderson"
    assert page["photo"] == "https://img.test/sanderson.jpg"
    assert page["bio"] == "Writes long books."
    assert page["born_year"] == 1975
    assert page["series_known"] is True
    assert page["total"] == 5
    assert [s["name"] for s in page["series"]] == ["Mistborn"]
    mistborn = page["series"][0]["books"]
    assert [b["title"] for b in mistborn] == ["The Final Empire", "The Well of Ascension", "The Hero of Ages"]
    assert [b["series_position"] for b in mistborn] == [1.0, 2.0, 3.0]
    # Skyward is its series' only book here: it's with the other books.
    assert [b["title"] for b in page["books"]] == ["Elantris", "Skyward"]
    elantris = page["books"][0]
    assert {f["format"]: f["state"] for f in elantris["formats"]} == {
        "ebook": "available",
        "audiobook": "none",
    }
    assert all(f["joinable"] is False for b in mistborn for f in b["formats"])
    assert "overview" not in elantris


def test_author_answer_is_kept_but_the_library_is_asked_each_time(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    apps.have_book("hc-1", ebook=True)
    page = kid.get("/api/author", params={"name": "brandon  SANDERSON"}).json()
    assert len(calls(apps, "/search/author")) == 1
    first = page["series"][0]["books"][0]
    assert first["formats"][0] == first["formats"][0] | {"format": "ebook", "state": "available"}


def test_author_nobody_knows(app, ready, apps):
    page = ready.get("/api/author", params={"name": "Nobody Atall"}).json()
    assert page["total"] == 0 and page["series"] == [] and page["books"] == []
    assert page["series_known"] is False


def test_author_page_needs_a_newer_bindarr_and_a_name(app, ready, apps):
    apps.author_missing = True
    r = ready.get("/api/author", params={"name": "Brandon Sanderson"})
    assert r.status_code == 502
    assert r.json()["detail"] == "Bindarr needs an update to show author pages."
    assert ready.get("/api/author", params={"name": "x"}).status_code == 422
    assert ready.get("/api/author").status_code == 422


def test_author_page_without_bindarr(admin_client, apps):
    r = admin_client.get("/api/author", params={"name": "Brandon Sanderson"})
    assert r.status_code == 503
    assert "connects Bindarr" in r.json()["detail"]


def test_author_page_needs_a_profile(client, apps):
    assert client.get("/api/author", params={"name": "Brandon Sanderson"}).status_code == 401


# --- the book page --------------------------------------------------------------------


def test_book_page_has_the_whole_story(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    r = kid.get("/api/book/hardcover/hc-1")
    assert r.status_code == 200, r.text
    book = r.json()
    assert book["title"] == "The Final Empire"
    assert book["authors"] == ["Brandon Sanderson"]
    assert (book["series"], book["series_position"]) == ("Mistborn", 1.0)
    assert book["overview"] == "A thief."
    assert (book["publisher"], book["pages"], book["published"]) == ("Tor", 541, "2006")
    assert book["poster"] == "https://img.test/hc-1.jpg"
    assert [f["state"] for f in book["formats"]] == ["none", "none"]
    assert book["mine"] is False


def test_book_page_from_a_lookup_alone(app, ready, apps):
    apps.have_book("gb-1", audiobook=True)
    book = ready.get("/api/book/google_books/gb-1").json()
    assert book["title"] == "Hyperion"
    assert book["overview"] == ""
    assert {f["format"]: f["state"] for f in book["formats"]} == {
        "ebook": "requested",
        "audiobook": "available",
    }


def test_book_page_unknown_and_bad_ids(app, ready, apps):
    r = ready.get("/api/book/google_books/nope")
    assert r.status_code == 404
    assert r.json()["detail"] == "Bindarr couldn't find that book."
    assert ready.get("/api/book/Bad-Provider/gb-1").status_code == 422
    assert ready.get("/api/book/google_books/" + "x" * 129).status_code == 422


# --- asking for many ------------------------------------------------------------------


def test_a_series_makes_one_request_per_book_in_one_batch(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    r = ask_books(kid, formats=["ebook", "audiobook"])
    assert r.status_code == 201, r.text
    out = r.json()
    reqs = out["requests"]
    assert [q["title"] for q in reqs] == ["The Final Empire", "The Well of Ascension", "The Hero of Ages"]
    assert all(q["status"] == "pending" and q["formats"] == ["ebook", "audiobook"] for q in reqs)
    assert len({q["batch"] for q in reqs}) == 1 and reqs[0]["batch"]
    assert reqs[0]["batch_label"] == "Mistborn (3 books)"
    assert out["skipped"] == [] and out["joined"] == 0
    # Each book and format counts.
    limits = {x["kind"]: x for x in kid.get("/api/requests/limits").json()}
    assert limits["book"]["used"] == 6
    # Remembered from the author page: Bindarr isn't asked again per book.
    assert calls(apps, "/search/lookup") == []
    # One alert for the admin, not three.
    news = [a for a in alerts(ready) if a["event"] == "request_new"]
    assert [a["title"] for a in news] == ["New requests: Mistborn (3 books)"]
    # Nothing sent to Bindarr until it's approved.
    assert calls(apps, "/ebooks", "POST") == []


def test_approving_a_batch_sends_them_all_and_searches_once(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    batch = ask_books(kid, formats=["audiobook"]).json()["requests"][0]["batch"]
    r = ready.post(f"/api/requests/batch/{batch}/approve")
    assert r.status_code == 200, r.text
    assert [q["status"] for q in r.json()] == ["approved"] * 3
    assert len(calls(apps, "/audiobooks", "POST")) == 3
    searches = calls(apps, "/wanted/bulk/search", "POST")
    assert len(searches) == 1
    assert sorted(searches[0][3]["book_ids"]) == [1, 2, 3]
    assert all(b["want_audiobook"] and not b["want_ebook"] for b in apps.books.values())
    approved = [a for a in alerts(kid) if a["event"] == "request_approved"]
    assert [a["title"] for a in approved] == ["Approved: Mistborn (3 books)"]
    # Again: nothing left to approve.
    assert ready.post(f"/api/requests/batch/{batch}/approve").status_code == 409


def test_declining_a_batch(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    batch = ask_books(kid).json()["requests"][0]["batch"]
    r = ready.post(f"/api/requests/batch/{batch}/decline", json={"reason": "Too many at once."})
    assert [q["status"] for q in r.json()] == ["declined"] * 3
    declined = [a for a in alerts(kid) if a["event"] == "request_declined"]
    assert [(a["title"], a["body"]) for a in declined] == [
        ("Declined: Mistborn (3 books)", "Too many at once.")
    ]
    assert kid.post(f"/api/requests/batch/{batch}/approve").status_code == 403
    assert ready.post("/api/requests/batch/000000000000/approve").status_code == 404
    assert ready.post("/api/requests/batch/NOT-A-BATCH/approve").status_code == 422


def test_admins_requests_go_straight_through(app, ready, apps):
    ready.get("/api/author", params={"name": "Brandon Sanderson"})
    reqs = ask_books(ready, formats=["ebook"]).json()["requests"]
    assert [q["status"] for q in reqs] == ["approved"] * 3
    assert len(calls(apps, "/wanted/bulk/search", "POST")) == 1
    assert not [a for a in alerts(ready) if a["event"] in ("request_new", "request_approved")]


def test_bulk_skips_what_is_there_and_joins_others(app, ready, apps):
    apps.have_book("hc-4", ebook=True)
    kid = person(app, ready)
    teen = person(app, ready, "teen")
    teen.get("/api/author", params={"name": "Brandon Sanderson"})
    asked = ask_books(teen, items=[("hardcover", "hc-2")]).json()["requests"][0]
    assert asked["batch"] is None
    items = [*MISTBORN, ("hardcover", "hc-4"), ("hardcover", "hc-4")]
    out = ask_books(kid, items=items).json()
    assert [q["title"] for q in out["requests"]] == ["The Final Empire", "The Hero of Ages"]
    assert out["joined"] == 1
    assert out["skipped"] == ["Elantris"]
    mine = kid.get("/api/requests").json()
    assert {q["title"] for q in mine} == {"The Final Empire", "The Hero of Ages", "The Well of Ascension"}
    # All of it there or asked for already.
    r = ask_books(kid, items=[("hardcover", "hc-4")])
    assert r.status_code == 409


def test_bulk_doesnt_ask_for_any_if_they_dont_all_fit(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"book": 5}})
    kid = person(app, ready)
    kid.get("/api/author", params={"name": "Brandon Sanderson"})
    r = ask_books(kid, formats=["ebook", "audiobook"])
    assert r.status_code == 429
    assert "you have 5 of your 5 books" in r.json()["detail"]
    assert kid.get("/api/requests").json() == []
    assert ask_books(kid, items=MISTBORN[:2], formats=["ebook", "audiobook"]).status_code == 201


def test_a_request_manager_asks_for_a_series_for_someone_else(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"book": 1}})
    make_user(ready, "mia", "mia password 1", must_change_password=False, role="manager")
    mia = sign_in(app, "mia", "mia password 1")
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    teen = person(app, ready, "teen")
    teen.get("/api/author", params={"name": "Brandon Sanderson"})
    ask_books(teen, items=[("hardcover", "hc-2")])

    body = {"items": [{"provider": p, "foreign_id": f} for p, f in MISTBORN], "formats": ["ebook"]}
    r = mia.post("/api/requests/books", json={**body, "for_user_id": kid_id})
    assert r.status_code == 201, r.text
    out = r.json()
    # The kid's, approved by the manager at once; their limit of 1 doesn't stop it.
    assert [(q["title"], q["user"], q["made_by"], q["status"]) for q in out["requests"]] == [
        ("The Final Empire", "kid", "mia", "approved"),
        ("The Hero of Ages", "kid", "mia", "approved"),
    ]
    assert out["joined"] == 1, "the kid joins the teen's request"
    assert len(calls(apps, "/ebooks", "POST")) == 2
    mine = kid.get("/api/requests/mine").json()["requests"]
    assert {q["title"] for q in mine} == {"The Final Empire", "The Hero of Ages", "The Well of Ascension"}
    # Nothing waits for an admin.
    assert not [a for a in alerts(ready) if a["event"] == "request_new" and "Mistborn" in a["title"]]

    # Only managers ask for someone else, for real profiles whose role allows it.
    r = kid.post("/api/requests/books", json={**body, "for_user_id": 1})
    assert r.status_code == 403
    r = mia.post("/api/requests/books", json={**body, "for_user_id": 9999})
    assert r.status_code == 404
    r = ready.post("/api/roles", json={"name": "Watchers", "kinds": ["movie"]})
    watcher = person(app, ready, "watcher", role_id=r.json()["id"])
    watcher_id = watcher.get("/api/auth/status").json()["user"]["id"]
    r = mia.post("/api/requests/books", json={**body, "for_user_id": watcher_id})
    assert r.status_code == 403 and "watcher's role can't ask for that" in r.json()["detail"]


def test_bulk_looks_up_books_it_doesnt_remember(app, ready, apps):
    out = ask_books(ready, items=[("google_books", "gb-1"), ("google_books", "nope")]).json()
    assert [q["title"] for q in out["requests"]] == ["Hyperion"]
    assert out["unknown"] == 1
    assert out["requests"][0]["batch"] is None


def test_bulk_checks_what_it_is_given(app, ready, apps):
    assert ask_books(ready, formats=[]).status_code == 422
    assert ask_books(ready, formats=["paperback"]).status_code == 422
    assert ask_books(ready, items=[]).status_code == 422
    many = [("hardcover", f"hc-{n}") for n in range(101)]
    assert ask_books(ready, items=many).status_code == 422
    apps.lookups_fail = True
    r = ask_books(ready, items=[("google_books", "gb-1")])
    assert r.status_code == 502
