import json

import pytest

from requestarr.services import catalog, config

from .conftest import make_user, sign_in
from .fake_apps import ARCADARR_KEY, ARCADARR_URL, BINDARR_KEY, BINDARR_URL, FakeApps


@pytest.fixture
def apps(monkeypatch):
    fake = FakeApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    catalog.clear_caches()
    return fake


def connect(admin, service):
    url, key = (BINDARR_URL, BINDARR_KEY) if service == "bindarr" else (ARCADARR_URL, ARCADARR_KEY)
    r = admin.put(f"/api/settings/services/{service}", json={"url": url, "api_key": key})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def ready(admin_client, apps):
    connect(admin_client, "bindarr")
    connect(admin_client, "arcadarr")
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask_book(client, foreign_id="gb-1", formats=("ebook",)):
    return client.post(
        "/api/requests",
        json={"kind": "book", "provider": "google_books", "foreign_id": foreign_id, "formats": list(formats)},
    )


def ask_game(client, provider_id="1074", platform="n64"):
    return client.post(
        "/api/requests",
        json={"kind": "game", "provider": "igdb", "foreign_id": provider_id, "platform": platform},
    )


# --- connecting ------------------------------------------------------------------


def test_connecting_bindarr_and_arcadarr_needs_only_address_and_key(admin_client, apps):
    assert connect(admin_client, "bindarr") == {"url": BINDARR_URL, "api_key_set": True, "ready": True}
    assert connect(admin_client, "arcadarr") == {"url": ARCADARR_URL, "api_key_set": True, "ready": True}
    services = admin_client.get("/api/settings/services").json()
    # Every app, and under "servers" each Radarr, Sonarr and Lidarr.
    assert set(services) == {
        "radarr",
        "sonarr",
        "lidarr",
        "bindarr",
        "arcadarr",
        "audiobookshelf",
        "bazarr",
        "servers",
    }
    assert services["servers"] == {"radarr": [], "sonarr": [], "lidarr": []}
    r = admin_client.post(
        "/api/settings/services/arcadarr/test", json={"url": ARCADARR_URL, "api_key": ARCADARR_KEY}
    )
    assert r.json()["platforms"] == 2


@pytest.mark.parametrize(
    ("service", "body", "words"),
    [
        ("bindarr", {"url": BINDARR_URL, "api_key": "wrong"}, "turned down the API key"),
        ("arcadarr", {"url": ARCADARR_URL, "api_key": "wrong"}, "turned down the API key"),
        ("bindarr", {"url": ARCADARR_URL, "api_key": ARCADARR_KEY}, "doesn't look like Bindarr"),
        ("arcadarr", {"url": BINDARR_URL, "api_key": BINDARR_KEY}, "doesn't look like Arcadarr"),
    ],
)
def test_bad_connections_say_why(admin_client, apps, service, body, words):
    r = admin_client.post(f"/api/settings/services/{service}/test", json=body)
    assert r.status_code == 502
    assert words in r.json()["detail"]


def test_nothing_until_connected(admin_client, apps):
    r = admin_client.get("/api/search?kind=book&q=hyperion")
    assert r.status_code == 503
    assert "Bindarr" in r.json()["detail"]
    assert admin_client.get("/api/search/platforms").json() == []


# --- books -------------------------------------------------------------------------


def test_book_search_shows_each_format(ready, apps):
    apps.have_book("gb-1", ebook=True)
    rows = ready.get("/api/search?kind=book&q=hyperion").json()
    by_id = {r["foreign_id"]: r for r in rows}
    hyperion = by_id["gb-1"]
    assert hyperion["author"] == "Dan Simmons"
    assert hyperion["year"] == 1989
    assert [(f["format"], f["state"]) for f in hyperion["formats"]] == [
        ("ebook", "available"),
        ("audiobook", "none"),
    ]
    assert hyperion["state"] == "none"  # the audiobook can still be asked for
    assert by_id["gb-2"]["state"] == "none"
    # Bindarr was asked to mark what it has.
    assert apps.sent("bindarr", "GET", "/search")[0][1]["with_library"] == "true"


def test_request_a_book_waits_then_goes_to_bindarr(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/search?kind=book&q=hyperion")
    r = ask_book(kid, formats=["ebook", "audiobook"])
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "pending"
    assert req["formats"] == ["ebook", "audiobook"]
    assert req["author"] == "Dan Simmons"  # from the search, though the lookup only had the title
    assert apps.sent("bindarr", "POST", "/ebooks") == []

    # Both formats count against the book limit.
    limits = {x["kind"]: x for x in kid.get("/api/requests/limits").json()}
    assert limits["book"]["used"] == 2

    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    ((body, _),) = apps.sent("bindarr", "POST", "/ebooks")
    assert body["title"] == "Hyperion"
    assert body["authors"] == ["Dan Simmons"]
    assert body["also_audiobook"] is True
    ((search, params),) = apps.sent("bindarr", "POST", "/wanted/bulk/search")
    assert search == {"book_ids": [1]}
    assert params == {"background": "true"}
    assert apps.books[1]["want_ebook"] and apps.books[1]["want_audiobook"]


def test_book_details_are_kept_for_sending_later(app, ready, apps):
    kid = person(app, ready)
    kid.get("/api/search?kind=book&q=hyperion")
    req = ask_book(kid).json()
    # The server restarts (search memory gone) before an admin approves.
    catalog.clear_caches()
    ready.post(f"/api/requests/{req['id']}/approve")
    ((body, _),) = apps.sent("bindarr", "POST", "/ebooks")
    assert body["cover_url"] == "https://img.test/hyperion.jpg"
    assert body["also_audiobook"] is False


def test_a_request_manager_asks_for_a_book_and_a_game_for_someone_else(app, ready, apps):
    make_user(ready, "mia", "mia password 1", must_change_password=False, role="manager")
    mia = sign_in(app, "mia", "mia password 1")
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    mia.get("/api/search?kind=book&q=hyperion")
    r = mia.post(
        "/api/requests",
        json={
            "kind": "book",
            "provider": "google_books",
            "foreign_id": "gb-1",
            "formats": ["ebook"],
            "for_user_id": kid_id,
        },
    )
    assert r.status_code == 201, r.text
    book = r.json()
    # The kid's, approved by the manager at once, and sent to Bindarr.
    assert (book["user"], book["made_by"], book["status"]) == ("kid", "mia", "approved")
    assert [b["title"] for b, _ in apps.sent("bindarr", "POST", "/ebooks")] == ["Hyperion"]

    r = mia.post(
        "/api/requests",
        json={
            "kind": "game",
            "provider": "igdb",
            "foreign_id": "1074",
            "platform": "n64",
            "for_user_id": kid_id,
        },
    )
    assert r.status_code == 201, r.text
    game = r.json()
    assert (game["user"], game["made_by"], game["status"]) == ("kid", "mia", "approved")
    mine = kid.get("/api/requests/mine").json()["requests"]
    assert sorted((x["kind"], x["made_by"]) for x in mine) == [("book", "mia"), ("game", "mia")]
    # The kid can't ask for someone else.
    r = kid.post(
        "/api/requests",
        json={"kind": "game", "provider": "igdb", "foreign_id": "1070", "platform": "snes", "for_user_id": 1},
    )
    assert r.status_code == 403


def test_request_without_search_uses_the_lookup(app, ready, apps):
    kid = person(app, ready)
    req = ask_book(kid, "gb-2").json()
    assert req["title"] == "The Fall of Hyperion"


def test_a_book_bindarr_has_gets_the_new_format_switched_on(app, ready, apps):
    apps.have_book("gb-1", ebook=True)
    ready.get("/api/search?kind=book&q=hyperion")
    r = ask_book(ready, formats=["ebook", "audiobook"])
    req = r.json()
    # Only the missing format is asked for, and admins go straight through.
    assert req["formats"] == ["audiobook"]
    assert req["status"] == "approved"
    assert apps.sent("bindarr", "POST", "/audiobooks") == []
    ((patch, _),) = apps.sent("bindarr", "PATCH", "/ebooks/1")
    assert patch == {"monitored": True, "want_audiobook": True}


@pytest.mark.parametrize(
    ("setup", "formats", "words"),
    [
        (lambda a: a.have_book("gb-1", ebook=True), ["ebook"], "already on the server."),
        (lambda a: a.have_book("gb-1", want_ebook=True), ["ebook"], "already on the server or requested"),
    ],
)
def test_books_already_there_or_wanted_cant_be_requested(app, ready, apps, setup, formats, words):
    setup(apps)
    kid = person(app, ready)
    r = ask_book(kid, formats=formats)
    assert r.status_code == 409
    assert words in r.json()["detail"]


def test_one_open_request_per_book_format(app, ready, apps):
    kid = person(app, ready)
    other = person(app, ready, "other")
    first = ask_book(kid).json()
    rows = other.get("/api/search?kind=book&q=hyperion").json()
    hyperion = next(r for r in rows if r["foreign_id"] == "gb-1")
    by = {f["format"]: (f["state"], f["mine"], f["joinable"]) for f in hyperion["formats"]}
    assert by == {"ebook": ("requested", False, True), "audiobook": ("none", False, False)}
    # Asking for the same format joins the kid's request; the other format
    # is a new one.
    r = ask_book(other, formats=["ebook", "audiobook"])
    assert r.status_code == 201, r.text
    assert r.json()["formats"] == ["audiobook"] and r.json()["joined"] is False
    assert {q["id"]: q["following"] for q in other.get("/api/requests").json()} == {
        first["id"]: True,
        r.json()["id"]: False,
    }
    assert ask_book(other).status_code == 409
    third = person(app, ready, "third")
    r = ask_book(third)
    assert r.status_code == 201 and r.json()["id"] == first["id"] and r.json()["joined"] is True
    rows = other.get("/api/search?kind=book&q=hyperion").json()
    hyperion = next(r for r in rows if r["foreign_id"] == "gb-1")
    assert hyperion["state"] == "requested" and hyperion["mine"] is True


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "book", "provider": "google_books", "foreign_id": "gb-1"},  # no format
        {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["comic"]},
        {"kind": "book", "foreign_id": "gb-1", "formats": ["ebook"]},
        {"kind": "book", "provider": "Google Books!", "foreign_id": "gb-1", "formats": ["ebook"]},
        {"kind": "book", "provider": "google_books", "foreign_id": "has space", "formats": ["ebook"]},
    ],
)
def test_bad_book_requests(app, ready, apps, body):
    kid = person(app, ready)
    assert kid.post("/api/requests", json=body).status_code == 422


def test_unknown_book(app, ready, apps):
    kid = person(app, ready)
    r = ask_book(kid, "nope")
    assert r.status_code == 502
    assert "Bindarr" in r.json()["detail"]


def test_book_limit(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"book": 1}})
    kid = person(app, ready)
    r = ask_book(kid, formats=["ebook", "audiobook"])
    assert r.status_code == 429


def test_bindarr_down_on_approval_marks_the_request_failed(app, ready, apps):
    kid = person(app, ready)
    req = ask_book(kid).json()
    apps.down = True
    r = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert r["status"] == "failed"
    assert "Can't reach Bindarr" in r["error"]
    assert "http" not in r["error"]  # the person who asked doesn't see inside addresses
    apps.down = False
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"


def test_a_lookup_hiccup_still_sends_the_book(app, ready, apps):
    kid = person(app, ready)
    req = ask_book(kid).json()
    apps.lookups_fail = True
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    assert len(apps.sent("bindarr", "POST", "/ebooks")) == 1


def test_stored_details_are_json(app, ready, apps):
    from requestarr.db import SessionLocal
    from requestarr.models import MediaRequest

    kid = person(app, ready)
    kid.get("/api/search?kind=book&q=hyperion")
    req = ask_book(kid).json()
    with SessionLocal() as db:
        details = json.loads(db.get(MediaRequest, req["id"]).details)
    assert details["isbn13"] == "9780553283686"
    assert "library" not in details


# --- games -------------------------------------------------------------------------


def test_game_platforms(app, ready, apps):
    kid = person(app, ready)
    assert kid.get("/api/search/platforms").json() == [
        {"slug": "n64", "name": "Nintendo 64"},
        {"slug": "snes", "name": "Super Nintendo"},
    ]


def test_game_search_only_offers_arcadarr_platforms(app, ready, apps):
    apps.have_game("1070", "snes", status="owned")
    kid = person(app, ready)
    rows = kid.get("/api/search?kind=game&q=mario").json()
    got = {(r["title"], r["platform"]): r for r in rows}
    assert set(got) == {("Super Mario 64", "n64"), ("Super Mario World", "snes")}
    assert got[("Super Mario 64", "n64")]["state"] == "none"
    assert got[("Super Mario 64", "n64")]["platform_name"] == "Nintendo 64"
    assert got[("Super Mario 64", "n64")]["year"] == 1996
    assert got[("Super Mario World", "snes")]["state"] == "available"

    rows = kid.get("/api/search?kind=game&q=mario&platform=n64").json()
    assert [r["platform"] for r in rows] == ["n64"]


def test_library_games_the_search_missed_still_show(app, ready, apps):
    g = apps.have_game("1074", "n64", status="owned")
    g["igdb_id"] = 999999  # not matched to any candidate
    g["title"] = "Super Mario 64 (Rev 1)"
    apps.have_game("1070", "snes", status="wanted", monitored=False)  # not owned, not wanted: hidden
    kid = person(app, ready)
    rows = kid.get("/api/search?kind=game&q=mario").json()
    extra = [r for r in rows if r["foreign_id"] is None]
    assert [(r["title"], r["state"]) for r in extra] == [("Super Mario 64 (Rev 1)", "available")]


def test_request_a_game_and_approve(app, ready, apps):
    kid = person(app, ready)
    r = ask_game(kid)
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["title"], req["platform"], req["platform_name"]) == ("Super Mario 64", "n64", "Nintendo 64")
    assert req["status"] == "pending"
    r = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert r["status"] == "approved", r
    ((added, _),) = apps.sent("arcadarr", "POST", "/games")
    assert added == {"provider": "igdb", "provider_id": "1074", "platform_slug": "n64", "monitored": True}
    assert len(apps.sent("arcadarr", "POST", "/games/1/search")) == 1
    # Now it's on its way, it can't be asked for again.
    rows = kid.get("/api/search?kind=game&q=mario&platform=n64").json()
    assert rows[0]["state"] == "requested"


def test_an_unmonitored_game_in_arcadarr_is_monitored_again(app, ready, apps):
    apps.have_game("1074", "n64", status="unmonitored", monitored=False)
    r = ask_game(ready).json()
    assert r["status"] == "approved"
    assert apps.sent("arcadarr", "POST", "/games") == []
    ((patch, _),) = apps.sent("arcadarr", "PATCH", "/games/1")
    assert patch == {"monitored": True}
    assert len(apps.sent("arcadarr", "POST", "/games/1/search")) == 1


@pytest.mark.parametrize(
    ("setup", "status", "words"),
    [
        (lambda a: a.have_game("1074", "n64", status="owned"), 409, "already on the server"),
        (lambda a: a.have_game("1074", "n64", status="downloading"), 409, "already been requested"),
        (lambda a: None, 201, None),
    ],
)
def test_games_already_there_or_coming(app, ready, apps, setup, status, words):
    setup(apps)
    kid = person(app, ready)
    r = ask_game(kid)
    assert r.status_code == status
    if words:
        assert words in r.json()["detail"]


def test_one_open_request_per_game_and_platform(app, ready, apps):
    kid = person(app, ready)
    first = ask_game(kid).json()
    assert ask_game(kid).status_code == 409
    # Someone else asking joins it.
    other = person(app, ready, "other")
    r = ask_game(other)
    assert r.status_code == 201 and r.json()["id"] == first["id"] and r.json()["joined"] is True
    # The same game on another platform is a different request.
    assert ask_game(kid, platform="snes").status_code == 201


@pytest.mark.parametrize(
    ("platform", "status"),
    [("gb", 422), ("switch", 422), (None, 422), ("bad platform", 422)],
)
def test_game_platform_must_be_one_arcadarr_has(app, ready, apps, platform, status):
    kid = person(app, ready)
    body = {"kind": "game", "provider": "igdb", "foreign_id": "1074"}
    if platform:
        body["platform"] = platform
    assert kid.post("/api/requests", json=body).status_code == status


def test_game_limit_and_my_requests(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"game": 1}})
    kid = person(app, ready)
    assert ask_game(kid).status_code == 201
    r = ask_game(kid, platform="snes")
    assert r.status_code == 429
    mine = kid.get("/api/requests").json()
    assert [(m["kind"], m["platform_name"]) for m in mine] == [("game", "Nintendo 64")]


# --- Discover: popular books --------------------------------------------------------


@pytest.fixture
def fresh_lists():
    from requestarr.services import discover

    discover.clear_caches()
    yield discover
    discover.clear_caches()


def test_discover_books_from_open_library_minus_what_bindarr_has(app, ready, apps, fresh_lists):
    # Bindarr has Hyperion in both formats (by another provider's id:
    # matched by title). One format only would leave it, like a show with
    # seasons still to get.
    apps.have_book("gb-1", ebook=True, audiobook=True)
    kid = person(app, ready)
    data = kid.get("/api/discover?kind=book").json()
    assert data["ready"] is True
    trending, popular = data["rows"]
    assert (trending["id"], trending["kind"], trending["title"]) == (
        "trending-book",
        "book",
        "Trending books",
    )
    assert popular["title"] == "Popular books"
    # Hyperion is on the server; books with a cover come first.
    assert [i["title"] for i in trending["items"]] == ["Atomic Habits", "The Lord of the Rings"]
    atomic = trending["items"][0]
    assert atomic["provider"] == "open_library"
    assert atomic["foreign_id"] == "OL17930368W"
    assert atomic["author"] == "James Clear"
    assert atomic["poster"] == "https://covers.openlibrary.org/b/id/12539702-M.jpg"
    assert [f["state"] for f in atomic["formats"]] == ["none", "none"]
    # A book in both lists shows once.
    assert [i["title"] for i in popular["items"]] == ["Dune"]
    # Bindarr was asked once per row, with title and author to match on.
    (body, _), _second = apps.sent("bindarr", "POST", "/search/match")
    assert body["items"][0] == {
        "provider": "open_library",
        "foreign_id": "OL17930368W",
        "title": "Atomic Habits",
        "author": "James Clear",
    }

    # Requesting one keeps Open Library's details for Bindarr.
    r = kid.post(
        "/api/requests",
        json={
            "kind": "book",
            "provider": "open_library",
            "foreign_id": "OL17930368W",
            "formats": ["audiobook"],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["author"] == "James Clear"
    again = kid.get("/api/discover?kind=book").json()["rows"][0]["items"][0]
    assert [f["state"] for f in again["formats"]] == ["none", "requested"]
    # The lists are saved for hours: Open Library was asked once per list.
    assert len([c for c in apps.calls if c[0] == "openlibrary"]) == 2


def test_discover_books_needs_bindarr_and_says_when_open_library_is_down(
    app, admin_client, apps, fresh_lists
):
    assert admin_client.get("/api/discover?kind=book").json() == {"ready": False, "rows": []}
    connect(admin_client, "bindarr")
    apps.open_library_down = True
    rows = admin_client.get("/api/discover?kind=book").json()["rows"]
    assert all(r["items"] == [] and "Open Library didn't answer" in r["error"] for r in rows)
    # Once it answers, the rows fill; if it goes down again, the last lists stay.
    apps.open_library_down = False
    assert admin_client.get("/api/discover?kind=book").json()["rows"][0]["items"]
    old = fresh_lists.BOOK_TTL * fresh_lists.PAGE_SLACK
    fresh_lists._books.update({k: (v[0] - old, v[1]) for k, v in fresh_lists._books.items()})
    apps.open_library_down = True
    assert admin_client.get("/api/discover?kind=book").json()["rows"][0]["items"]


def test_discover_books_one_row_at_a_time(app, ready, apps, fresh_lists):
    kid = person(app, ready)
    first = kid.get("/api/discover?kind=book&row=trending").json()["rows"]
    assert [r["id"] for r in first] == ["trending-book"]
    second = kid.get("/api/discover?kind=book&row=popular").json()["rows"]
    assert [r["id"] for r in second] == ["popular-book"]
    # Still no book in both rows.
    both = {i["foreign_id"] for i in first[0]["items"]} & {i["foreign_id"] for i in second[0]["items"]}
    assert not both and second[0]["items"]


def test_discover_books_with_an_older_bindarr(app, ready, apps, fresh_lists):
    apps.match_missing = True
    apps.have_book("gb-1", ebook=True, audiobook=True)
    items = ready.get("/api/discover?kind=book").json()["rows"][0]["items"]
    # Without the match call nothing is hidden; requesting still checks.
    assert "Hyperion" in [i["title"] for i in items]


def test_discover_kind_must_be_known(ready, fresh_lists):
    assert ready.get("/api/discover?kind=game").status_code == 422


def test_a_game_search_is_kept_with_its_platform(app, ready, apps):
    kid = person(app, ready)
    found = kid.get("/api/search?kind=game&q=mario&platform=n64").json()
    kid.get("/api/search?kind=book&q=hyperion")
    book, game = kid.get("/api/searches").json()
    assert (book["kind"], book["platform"], book["platform_name"]) == ("book", None, None)
    assert (game["words"], game["platform"], game["platform_name"]) == ("mario", "n64", "Nintendo 64")
    assert game["found"] == len(found) > 0
    # The same words on every platform are the same search, moved up.
    kid.get("/api/search?kind=game&q=mario")
    assert [(r["words"], r["platform"]) for r in kid.get("/api/searches").json()] == [
        ("mario", None),
        ("hyperion", None),
    ]
