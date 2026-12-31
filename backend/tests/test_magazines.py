"""Magazines: asked for by name, through Bindarr. Capitals, accents and
apostrophes don't count, so one name is one request; a name Bindarr has
already isn't asked for. Approving adds the title wanting new issues and
has Bindarr look for them."""

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import catalog, config, magazines, search_cache, tracking

from .conftest import make_user, sign_in
from .fake_apps import BINDARR_KEY, BINDARR_URL, FakeApps


class MagazineApps(FakeApps):
    """FakeApps, plus Bindarr's /magazines/titles calls."""

    def __init__(self):
        super().__init__()
        self.titles: dict[int, dict] = {}
        self.refresh_fails = False
        self.no_magazines = False  # a Bindarr from before magazines (0.6, 0.7)

    def shelve(self, name, *, have=0, publisher=None):
        """A title someone added in Bindarr, with ``have`` issues on disk."""
        tid = 300 + len(self.titles)
        self.titles[tid] = {
            "id": tid,
            "library_folder_id": None,
            "name": name,
            "publisher": publisher,
            "cover_url": f"https://covers.example.test/{tid}.jpg",
            "description": None,
            "monitored": True,
            "monitor_new": "all",
            "monitor_since": None,
            "issues": have,
            "wanted": 0,
            "have": have,
            "latest_issue": "2026-12" if have else None,
            "last_refreshed_at": None,
        }
        return tid

    @staticmethod
    def _tokens(name):
        # Bindarr's own match: capitals and apostrophes don't count, accents do.
        import re

        return re.findall(r"[^\W_]+", (name or "").casefold().replace("'", "").replace("’", ""))

    def _bindarr(self, method, path, q, body):
        if not path.startswith("/magazines/"):
            return super()._bindarr(method, path, q, body)
        if self.no_magazines:
            # Its /api/magazines/{book_id} reads "titles" as a book number.
            if path == "/magazines/titles":
                if method == "GET":
                    return httpx.Response(422, json={"detail": [{"loc": ["path", "book_id"]}]})
                return httpx.Response(405, json={"detail": "Method Not Allowed"})
            return httpx.Response(404, json={"detail": "Not Found"})
        parts = path.split("/")[2:]
        if parts == ["titles"] and method == "GET":
            return httpx.Response(200, json=list(self.titles.values()))
        if parts == ["titles"] and method == "POST":
            for t in self.titles.values():
                if self._tokens(t["name"]) == self._tokens(body["name"]):
                    return httpx.Response(200, json=t)
            tid = self.shelve(body["name"])
            self.titles[tid]["monitor_new"] = body["monitor_new"]
            return httpx.Response(200, json=self.titles[tid])
        if parts[0] == "titles" and len(parts) >= 2:
            tid = int(parts[1])
            if tid not in self.titles:
                return httpx.Response(404, json={"detail": "magazine not found"})
            if len(parts) == 2 and method == "GET":
                return httpx.Response(200, json=self.titles[tid] | {"items": []})
            if parts[2:] == ["refresh"] and method == "POST":
                if self.refresh_fails:
                    return httpx.Response(502, json={"detail": "indexers down"})
                return httpx.Response(200, json={"added": 0, "title": self.titles[tid]})
        return httpx.Response(404, json={"detail": f"no fake for {method} {path}"})


@pytest.fixture
def apps(monkeypatch):
    fake = MagazineApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    # The issue search after approving runs at once, not on its own thread.
    monkeypatch.setattr(magazines, "LATER", lambda work: work())
    catalog.clear_caches()
    search_cache.clear()
    return fake


@pytest.fixture
def ready(admin_client, apps):
    r = admin_client.put("/api/settings/services/bindarr", json={"url": BINDARR_URL, "api_key": BINDARR_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask(client, name, **extra):
    return client.post("/api/requests", json={"kind": "magazine", "name": name, **extra})


def find(client, q):
    search_cache.clear()
    return client.get("/api/search", params={"kind": "magazine", "q": q})


def sent(apps, path, method="POST"):
    return [body for body, _ in apps.sent("bindarr", method, path)]


# --- the name ----------------------------------------------------------------------------


def test_capitals_accents_and_apostrophes_dont_count():
    assert magazines.key("Élan") == magazines.key("  elan ") == "elan"
    assert magazines.key("Rider’s  Digest!") == magazines.key("riders digest") == "riders-digest"
    assert magazines.key("?!") == ""
    assert magazines.tidy("  Harbor \n  Monthly ") == "Harbor Monthly"
    assert len(magazines.tidy("x" * 500)) == magazines.NAME_MAX


# --- search ------------------------------------------------------------------------------


def test_search_shows_bindarrs_titles_then_asks_for_the_name(app, ready, apps):
    apps.shelve("Harbor Monthly", have=4, publisher="Bay Press")
    apps.shelve("Harbor Weekly")
    apps.shelve("Garden Notes", have=1)
    found = find(ready, "harbor").json()
    assert [(r["title"], r["state"], r["ask"]) for r in found] == [
        ("Harbor Monthly", "available", False),
        ("Harbor Weekly", "requested", False),
        ("harbor", "none", True),
    ]
    monthly = found[0]
    assert (monthly["publisher"], monthly["have"], monthly["latest_issue"], monthly["kind"]) == (
        "Bay Press",
        4,
        "2026-12",
        "magazine",
    )
    assert monthly["poster"].startswith("https://covers.example.test/")
    # Typing goes word by word: the last word may be half typed.
    assert [r["title"] for r in find(ready, "harbor mon").json()] == ["Harbor Monthly", "harbor mon"]
    # The same for someone without admin rights.
    assert [r["title"] for r in find(person(app, ready), "garden").json()] == ["Garden Notes", "garden"]


def test_the_ask_card_stays_however_many_names_match(app, ready, apps):
    for i in range(40):
        apps.shelve(f"Harbor Issue {i:02}")
    found = find(ready, "harbor").json()
    assert len(found) == magazines.MAX_SEARCH
    assert (found[-1]["title"], found[-1]["ask"]) == ("harbor", True)


def test_odd_names_from_bindarr_are_left_out(app, ready, apps):
    apps.shelve("Harbor Monthly")
    tid = apps.shelve("Harbor Weekly")
    apps.titles[tid]["name"] = 42
    apps.titles[apps.shelve("Harbor Daily")]["name"] = "   "
    assert [r["title"] for r in find(ready, "harbor").json()] == ["Harbor Monthly", "harbor"]
    assert ask(person(app, ready), "Harbor Weekly").status_code == 201


def test_one_card_per_name_and_long_names_keep_one_key(app, ready, apps):
    apps.shelve("Élan")
    apps.shelve("Elan")
    assert [r["title"] for r in find(ready, "elan").json()] == ["Élan"]
    long = "Harbor " + "word " * 40
    apps.shelve(long, have=1)
    [card] = [r for r in find(ready, "harbor").json() if not r["ask"]]
    assert card["title"] == magazines.tidy(long)
    # Asking for it by that card's name finds it in Bindarr.
    r = ask(person(app, ready), card["title"])
    assert (r.status_code, r.json()["detail"]) == (409, f"{card['title']} is on the server.")


def test_no_ask_card_for_a_name_bindarr_has_whatever_its_capitals_or_accents(app, ready, apps):
    apps.shelve("Élan Weekly")
    found = find(ready, "ÉLAN weekly").json()
    assert [(r["title"], r["ask"]) for r in found] == [("Élan Weekly", False)]
    found = find(ready, "elan weekly").json()
    assert [(r["title"], r["ask"]) for r in found] == [("Élan Weekly", False)]


def test_open_requests_show_in_search_to_join(app, ready, apps):
    ask(person(app, ready), "Tide Tables")
    friend = person(app, ready, "friend")
    found = find(friend, "tide").json()
    assert [(r["title"], r["state"], r["joinable"]) for r in found] == [
        ("Tide Tables", "requested", True),
        ("tide", "none", False),
    ]
    # Typed in full, it's the request, not a second card.
    assert [r["title"] for r in find(friend, "TIDE tables").json()] == ["Tide Tables"]


def test_an_older_bindarr_says_to_update_it(app, ready, apps):
    apps.no_magazines = True
    r = find(ready, "harbor")
    assert (r.status_code, r.json()["detail"]) == (502, "Update Bindarr to ask for magazines.")
    r = find(person(app, ready), "harbor")
    assert (r.status_code, r.json()["detail"]) == (502, "Magazines can't be asked for yet.")


def test_magazines_need_bindarr(app, admin_client, apps):
    r = find(admin_client, "harbor")
    assert r.status_code == 503
    assert "Magazines can't be requested yet" in r.json()["detail"]


# --- asking -------------------------------------------------------------------------------


def test_asking_keeps_the_name_and_others_join(app, ready, apps):
    kid = person(app, ready)
    r = ask(kid, "  Élan   Weekly ")
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["title"], req["kind"], req["status"], req["note"]) == (
        "Élan Weekly",
        "magazine",
        "pending",
        "Magazine · new issues",
    )
    other = person(app, ready, "friend")
    r = ask(other, "ELAN weekly")
    assert r.status_code == 201, r.text
    assert r.json()["joined"] is True and r.json()["id"] == req["id"]
    r = ask(kid, "elan weekly")
    assert r.status_code == 409
    assert r.json()["detail"] == "Élan Weekly is already requested. It's on your My requests."
    with SessionLocal() as db:
        assert db.query(MediaRequest).filter_by(kind="magazine").count() == 1


def test_names_with_no_words_and_other_providers_are_refused(app, ready, apps):
    kid = person(app, ready)
    r = ask(kid, " ?! ")
    assert (r.status_code, r.json()["detail"]) == (422, "Type the magazine's name.")
    assert kid.post("/api/requests", json={"kind": "magazine"}).status_code == 422
    assert ask(kid, "x" * 201).status_code == 422
    r = ask(kid, "Harbor", provider="google_books")
    assert r.status_code == 422
    # The browser can't pick the id: it's made from the name.
    r = ask(kid, "Harbor", foreign_id="something-else")
    assert r.status_code == 201 and r.json()["title"] == "Harbor"
    with SessionLocal() as db:
        assert db.get(MediaRequest, r.json()["id"]).foreign_id == "harbor"


def test_a_name_bindarr_has_isnt_asked_for(app, ready, apps):
    apps.shelve("Harbor Monthly", have=2)
    apps.shelve("Rider's Digest")
    kid = person(app, ready)
    r = ask(kid, "harbor monthly")
    assert (r.status_code, r.json()["detail"]) == (409, "Harbor Monthly is on the server.")
    r = ask(kid, "Riders Digest")
    assert r.status_code == 409
    assert r.json()["detail"] == "Rider's Digest is already in Bindarr: new issues come on their own."


def test_an_older_bindarr_cant_take_a_request(app, ready, apps):
    apps.no_magazines = True
    r = ask(person(app, ready), "Harbor")
    assert (r.status_code, r.json()["detail"]) == (502, "Magazines can't be asked for yet.")
    r = ask(ready, "Harbor")
    assert (r.status_code, r.json()["detail"]) == (502, "Update Bindarr to ask for magazines.")


# --- approving and tracking ---------------------------------------------------------------


def test_approving_adds_the_title_and_looks_for_its_issues(app, ready, apps):
    kid = person(app, ready)
    req = ask(kid, "Tide Tables").json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    [added] = sent(apps, "/magazines/titles")
    assert added == {"name": "Tide Tables", "monitor_new": "all", "search_now": False}
    tid = next(t["id"] for t in apps.titles.values() if t["name"] == "Tide Tables")
    assert sent(apps, f"/magazines/titles/{tid}/refresh") == [None]

    tracking.check_now("bindarr")
    assert kid.get(f"/api/requests/{req['id']}").json()["status"] == "approved"
    apps.titles[tid]["have"] = 1
    tracking.check_now("bindarr")
    assert kid.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    alerts = kid.get("/api/alerts").json()["alerts"]
    assert any("Tide Tables" in a["title"] for a in alerts)


def test_a_title_bindarr_gained_since_is_used_not_added_again(app, ready, apps):
    """Asked for as "Elan"; an admin adds "Élan" in Bindarr before approving.
    Bindarr's own match counts accents, so Requestarr uses that title."""
    req = ask(person(app, ready), "Elan").json()
    tid = apps.shelve("Élan")
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    assert sent(apps, "/magazines/titles") == []
    assert [t["name"] for t in apps.titles.values()] == ["Élan"]
    assert sent(apps, f"/magazines/titles/{tid}/refresh") == [None]


def test_a_failed_issue_search_still_adds_the_title(app, ready, apps):
    apps.refresh_fails = True
    req = ask(person(app, ready), "Tide Tables").json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    tid = next(iter(apps.titles))
    assert sent(apps, f"/magazines/titles/{tid}/refresh")  # tried, and its 502 didn't undo the add


def test_a_bindarr_without_magazines_fails_the_request_and_says_so(app, ready, apps):
    req = ask(person(app, ready), "Tide Tables").json()
    apps.no_magazines = True
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "failed", r.text
    assert r.json()["error"] == "Update Bindarr to ask for magazines."


# --- roles and limits ---------------------------------------------------------------------


def test_a_role_without_magazines_cant_search_or_ask(app, ready, apps):
    r = ready.post("/api/roles", json={"name": "Kids", "kinds": ["movie", "comic"]})
    assert r.status_code == 201, r.text
    kid = person(app, ready, role_id=r.json()["id"])
    assert find(kid, "harbor").status_code == 403
    r = ask(kid, "Harbor")
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for magazines.")


def test_a_name_counts_as_one_magazine(app, ready, apps):
    kid = person(app, ready, limits={"magazine": 1})
    assert ask(kid, "Harbor").status_code == 201
    r = ask(kid, "Garden")
    assert r.status_code == 429, r.text
    assert "magazine" in r.json()["detail"]


# --- problem reports ----------------------------------------------------------------------


def test_reporting_a_problem_with_a_magazine_on_the_server(app, ready, apps):
    apps.shelve("Harbor Monthly", have=2)
    apps.shelve("Harbor Weekly")
    kid = person(app, ready)
    body = {"kind": "magazine", "provider": "name", "foreign_id": "harbor-monthly"}
    r = kid.post("/api/problems", json={"type": "pages", **body})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["title"], p["type_label"]) == ("Harbor Monthly", "Pages missing")
    assert p["can_fix"]["search"] is False and "Bindarr" in p["can_fix"]["why"]
    r = kid.post("/api/problems", json={"type": "wrong", **body})
    assert r.status_code == 201 and r.json()["type_label"] == "Wrong magazine or issue"
    r = kid.post("/api/problems", json={"type": "sound", **body})
    assert r.status_code == 422 and "doesn't fit a magazine" in r.json()["detail"]
    # No issue on the server yet, or not a name's key.
    r = kid.post("/api/problems", json={"type": "pages", **body, "foreign_id": "harbor-weekly"})
    assert r.status_code == 404
    r = kid.post("/api/problems", json={"type": "pages", **body, "foreign_id": "Harbor-Monthly"})
    assert r.status_code == 422
