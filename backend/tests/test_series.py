"""Book series: the cards above a book search, a series' page, and asking for
all of it at once. The series and its books are made up."""

import pytest

from requestarr.services import books, catalog, config

from .conftest import make_user, sign_in
from .fake_apps import BINDARR_KEY, BINDARR_URL, FakeApps

MAIN = ["lc-1", "lc-2", "lc-3", "lc-4"]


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


def ask(client, ids, formats=("ebook",), series=7):
    items = [{"provider": "hardcover", "foreign_id": i} for i in ids]
    body = {"items": items, "formats": list(formats)} | ({} if series is None else {"series": series})
    return client.post("/api/requests/books", json=body)


def cards(client, q="lantern coast"):
    r = client.get("/api/search/series", params={"q": q})
    assert r.status_code == 200, r.text
    return r.json()


def states(book):
    return {f["format"]: f["state"] for f in book["formats"]}


def test_a_search_shows_the_series_and_where_its_books_stand(app, ready, apps):
    apps.have_book("lc-1", ebook=True)
    kid, teen = person(app, ready), person(app, ready, "teen")
    ask(teen, ["lc-2"], series=None)
    found = cards(kid)
    assert len(found["results"]) == 1
    card = found["results"][0]
    assert (card["id"], card["name"], card["author"]) == (7, "Lantern Coast", "Mira Holt")
    assert [(b["title"], b["place"], b["part"], b["out"]) for b in card["books"]] == [
        ("The Keeper's Daughter", 1.0, "main", True),
        ("Salt and Cinder", 2.0, "main", True),
        ("The Drowned Bell", 3.0, "main", True),
        ("Harbor of Glass", 4.0, "main", True),
        ("The Last Tide", 5.0, "main", False),
    ]
    assert [(b["title"], b["part"], b["holds"]) for b in card["extras"]] == [
        ("Three Lamps Burning", "story", None),
        ("Lantern Coast: Books 1-3", "box", "1-3"),
    ]
    one, two, three = card["books"][:3]
    assert states(one) == {"ebook": "available", "audiobook": "none"}
    assert states(two) == {"ebook": "requested", "audiobook": "none"}
    assert [f["joinable"] for f in two["formats"]] == [True, False]
    assert states(three) == {"ebook": "none", "audiobook": "none"}
    assert "overview" not in one
    assert found["limit"]["limit"] is None


def test_a_book_of_the_series_brings_its_card(app, ready, apps):
    assert [s["name"] for s in cards(ready, "salt and cinder")["results"]] == ["Lantern Coast"]


def test_no_card_when_there_is_none_to_show(app, ready, apps):
    assert cards(ready, "harbor of nothing")["results"] == []
    apps.series_busy = True
    assert cards(ready)["results"] == []
    apps.series_busy, apps.series_missing = False, True
    assert cards(ready)["results"] == []
    apps.series_missing, apps.down = False, True
    assert cards(ready)["results"] == []
    assert ready.get("/api/search/series", params={"q": "x"}).status_code == 422


def test_no_card_without_bindarr(admin_client, apps):
    assert cards(admin_client)["results"] == []


def test_series_need_a_profile(client, apps):
    assert client.get("/api/search/series", params={"q": "lantern"}).status_code == 401
    assert client.get("/api/series/7").status_code == 401


def test_series_lookups_arent_recent_searches(app, ready, apps):
    cards(ready)
    assert ready.get("/api/searches").json() == []


def test_one_series(app, ready, apps):
    page = ready.get("/api/series/7").json()
    assert page["name"] == "Lantern Coast" and len(page["books"]) == 5 and len(page["extras"]) == 2
    assert page["limit"]["kind"] == "book"
    r = ready.get("/api/series/99")
    assert r.status_code == 404
    assert r.json()["detail"] == "Bindarr's book source doesn't know that series."
    apps.series_busy = True
    assert ready.get("/api/series/7").status_code == 502
    assert ready.get("/api/series/0").status_code == 422


def test_a_book_says_which_series_it_opens(app, ready, apps):
    cards(ready)
    book = ready.get("/api/book/hardcover/lc-1").json()
    assert (book["series"], book["series_position"], book["series_id"]) == ("Lantern Coast", 1.0, 7)
    found = ready.get("/api/search", params={"kind": "book", "q": "Hyperion"}).json()
    assert found[0]["series_id"] is None


def test_the_admin_gets_one_request_named_after_the_series(app, ready, apps):
    kid = person(app, ready)
    cards(kid)
    out = ask(kid, MAIN).json()
    assert len(out["requests"]) == 4
    batch = {q["batch"] for q in out["requests"]}
    assert len(batch) == 1
    # One of its books leads with another series; the name stays the one asked for.
    assert {q["batch_label"] for q in out["requests"]} == {"Lantern Coast (4 books)"}
    news = [a for a in ready.get("/api/alerts").json()["alerts"] if a["event"] == "request_new"]
    assert len(news) == 1 and "Lantern Coast (4 books)" in news[0]["title"] + news[0]["body"]
    # One book is left out, then the rest go together.
    last = out["requests"][-1]["id"]
    assert ready.post(f"/api/requests/{last}/decline", json={"reason": "Not yet."}).status_code == 200
    r = ready.post(f"/api/requests/batch/{batch.pop()}/approve")
    assert [q["status"] for q in r.json()].count("approved") == 3
    # Nothing was looked up book by book: the card already said it all.
    assert not [c for c in apps.calls if c[2] == "/search/lookup"]


def test_each_book_counts_toward_the_limit(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"book": 3}})
    kid = person(app, ready)
    assert cards(kid)["limit"] == cards(kid)["limit"] | {"limit": 3, "remaining": 3, "days": 7}
    r = ask(kid, MAIN)
    assert r.status_code == 429
    assert "you have 3 of your 3 books" in r.json()["detail"]
    assert ask(kid, MAIN[:2]).status_code == 201
    assert kid.get("/api/series/7").json()["limit"]["remaining"] == 1


def test_a_series_bindarr_cant_name_is_still_asked_for(app, ready, apps):
    kid = person(app, ready)
    cards(kid)
    apps.series_busy = True
    out = ask(kid, MAIN)
    assert out.status_code == 201
    assert out.json()["requests"][0]["batch_label"] == "4 books by Mira Holt"
    assert ask(kid, MAIN, series=0).status_code == 422
