"""Comics: series runs, story arcs and issues from ComicVine, through
Bindarr. A run, an arc or an issue is one request and counts as one comic;
approving a run makes Bindarr follow it."""

from copy import deepcopy

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import catalog, config, tracking

from .conftest import make_user, sign_in
from .fake_apps import BINDARR_KEY, BINDARR_URL, FakeApps

SAGA = {"id": 99, "name": "Saga"}
PAPER = {"id": 200, "name": "Paper Girls"}


def _issue(iid, number, vol, name=None):
    return {
        "id": iid,
        "number": number,
        "name": name,
        "image": f"https://cv/{iid}.jpg",
        "cover_date": "2012-03-01",
        "volume": vol,
    }


ISSUES = {
    1001: _issue(1001, "1", SAGA, "Chapter One"),
    1002: _issue(1002, "2", SAGA),
    1003: _issue(1003, "3", SAGA),
    3001: _issue(3001, "1", PAPER),
}
RUNS = {
    99: {
        "id": 99,
        "name": "Saga",
        "start_year": 2012,
        "publisher": "Image",
        "image": "https://cv/saga.jpg",
        "issue_count": 3,
        "deck": "Space opera.",
    },
    200: {
        "id": 200,
        "name": "Paper Girls",
        "start_year": 2015,
        "publisher": "Image",
        "image": None,
        "issue_count": 30,
        "deck": None,
    },
    300: {
        "id": 300,
        "name": "Ex Machina",
        "start_year": 2004,
        "publisher": "WildStorm",
        "image": None,
        "issue_count": 50,
        "deck": None,
    },
}
RUN_ISSUES = {99: [1001, 1002, 1003], 200: [3001], 300: []}
ARC = {
    "id": 55,
    "name": "Chapter One",
    "image": None,
    "publisher": "Image",
    "count": 2,
    "issues": [1002, 3001],
}
PERSON = {
    "id": 8,
    "name": "Fiona Staples",
    "image": "https://cv/fiona.jpg",
    "born_year": 1985,
    "death_year": None,
    "country": "Canada",
    "issue_count": 120,
    "deck": "Canadian comic artist.",
    "description": "Draws Saga.",
    "runs": [
        {"id": 99, "roles": ["Artist", "Cover"], "by_person": 2},
        {"id": 300, "roles": ["Writer"], "by_person": 1},
        {"id": 200, "roles": [], "by_person": 1},
    ],
}


class ComicApps(FakeApps):
    """FakeApps, plus Bindarr's /comicvine pages."""

    def __init__(self):
        super().__init__()
        self.followed: dict[int, dict] = {}  # run id -> series
        self.comic_books: dict[int, dict] = {}  # issue id -> library
        self.comic_status = None  # answer every /comicvine call with this status

    def shelve(self, issue_id, *, has=True, status=None):
        book = self.comic_books.setdefault(
            issue_id,
            {
                "book_id": 500 + issue_id,
                "monitored": False,
                "status": "wanted",
                "want_comic": False,
                "has_comic": False,
            },
        )
        book["has_comic"] = has
        book["status"] = status or ("downloaded" if has else "wanted")

    def _lib(self, issue_id):
        return deepcopy(self.comic_books.get(issue_id))

    def _run_lib(self, run_id):
        series = self.followed.get(run_id)
        if not series:
            return None
        have = sum(1 for i in RUN_ISSUES[run_id] if (self.comic_books.get(i) or {}).get("has_comic"))
        return series | {"have": have}

    def _want(self, issue_ids):
        for iid in issue_ids:
            book = self.comic_books.setdefault(
                iid, {"book_id": 500 + iid, "status": "wanted", "has_comic": False}
            )
            book.update(monitored=True, want_comic=True)
        return [self.comic_books[i]["book_id"] for i in issue_ids]

    def _bindarr(self, method, path, q, body):
        if not path.startswith("/comicvine/"):
            return super()._bindarr(method, path, q, body)
        if self.comic_status == 404:
            return httpx.Response(404, json={"detail": "Not Found"})
        if self.comic_status:
            return httpx.Response(self.comic_status, json={"detail": "Add a ComicVine API key first."})
        parts = path.split("/")[2:]
        if parts == ["search"]:
            hits = [r for r in RUNS.values() if q["q"].lower() in r["name"].lower()]
            return httpx.Response(
                200, json={"results": [r | {"library": self._run_lib(r["id"])} for r in hits]}
            )
        if parts[0] == "volume":
            rid = int(parts[1])
            run = RUNS[rid] | {
                "description": "An epic.",
                "site_url": "https://comicvine.gamespot.com/saga/4050-99/",
                "people": [{"id": 7, "name": "Brian K. Vaughan", "count": 54, "image": "https://cv/bkv.jpg"}],
                "issues": [ISSUES[i] | {"library": self._lib(i)} for i in RUN_ISSUES[rid]],
                "library": self._run_lib(rid),
            }
            return httpx.Response(200, json=run)
        if parts[0] == "issue":
            iid = int(parts[1])
            if iid not in ISSUES:
                return httpx.Response(404, json={"detail": "ComicVine doesn't know that one."})
            issue = ISSUES[iid] | {
                "deck": None,
                "description": "The start.",
                "credits": [
                    {"id": 7, "name": "Brian K. Vaughan", "roles": ["Writer"], "image": "https://cv/bkv.jpg"},
                    {"id": 8, "name": "Fiona Staples", "roles": ["Artist", "Cover"], "image": None},
                ],
                "arcs": [{"id": 55, "name": "Chapter One"}],
                "library": self._lib(iid),
                "run_library": self._run_lib(ISSUES[iid]["volume"]["id"]),
            }
            return httpx.Response(200, json=issue)
        if parts[0] == "arc":
            arc = ARC | {"issues": [ISSUES[i] | {"library": self._lib(i)} for i in ARC["issues"]]}
            return httpx.Response(200, json=arc)
        if parts[0] == "person":
            runs = [RUNS[r["id"]] | r | {"library": self._run_lib(r["id"])} for r in PERSON["runs"]]
            return httpx.Response(200, json=PERSON | {"runs": runs})
        if parts == ["want"]:
            kind, _, cid = body["target"].partition("-")
            cid = int(cid)
            if kind == "4050":
                self.followed[cid] = {"series_id": 70 + cid, "monitored": True}
                return httpx.Response(
                    200, json={"series_id": 70 + cid, "book_ids": self._want(RUN_ISSUES[cid])}
                )
            ids = ARC["issues"] if kind == "4045" else [cid]
            return httpx.Response(200, json={"series_id": None, "book_ids": self._want(ids)})
        if parts == ["progress"]:
            if body.get("series_id"):
                rid = next(r for r, s in self.followed.items() if s["series_id"] == body["series_id"])
                books = [self.comic_books[i] for i in RUN_ISSUES[rid] if i in self.comic_books]
            else:
                books = [b for b in self.comic_books.values() if b["book_id"] in body["book_ids"]]
            return httpx.Response(
                200,
                json={
                    "total": len(books),
                    "have": sum(1 for b in books if b["has_comic"]),
                    "downloading": sum(1 for b in books if b["status"] == "downloading"),
                    "followed": None,
                },
            )
        return httpx.Response(404, json={"detail": f"no fake for {method} {path}"})


@pytest.fixture
def apps(monkeypatch):
    fake = ComicApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    catalog.clear_caches()
    return fake


@pytest.fixture
def ready(admin_client, apps):
    r = admin_client.put("/api/settings/services/bindarr", json={"url": BINDARR_URL, "api_key": BINDARR_KEY})
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask(client, target):
    return client.post("/api/requests", json={"kind": "comic", "provider": "comicvine", "foreign_id": target})


def calls(apps, path, method="POST"):
    return [c for c in apps.calls if c[0] == "bindarr" and c[1] == method and c[2] == path]


def alerts(client):
    return client.get("/api/alerts").json()["alerts"]


# --- pages ------------------------------------------------------------------------------


def test_search_finds_runs_and_the_run_page_marks_each_issue(app, ready, apps):
    apps.shelve(1002)
    found = ready.get("/api/search", params={"kind": "comic", "q": "saga"}).json()
    assert [(r["title"], r["target"], r["state"], r["issue_count"]) for r in found] == [
        ("Saga", "4050-99", "none", 3)
    ]
    page = ready.get("/api/comic/run/99").json()
    assert (page["title"], page["year"], page["publisher"], page["state"]) == ("Saga", 2012, "Image", "none")
    assert [(i["title"], i["target"], i["state"]) for i in page["issues"]] == [
        ("Saga #1: Chapter One", "4000-1001", "none"),
        ("Saga #2", "4000-1002", "available"),
        ("Saga #3", "4000-1003", "none"),
    ]
    assert (page["missing"], page["have"]) == (2, 1)
    assert page["people"] == [
        {"id": 7, "name": "Brian K. Vaughan", "count": 54, "photo": "https://cv/bkv.jpg"}
    ]
    assert page["mine"] is False and page["joinable"] is False


def test_issue_page_has_creators_arcs_and_its_run(app, ready, apps):
    page = ready.get("/api/comic/issue/1001").json()
    assert page["title"] == "Saga #1: Chapter One" and page["state"] == "none"
    assert [(c["name"], c["roles"], c["photo"]) for c in page["credits"]] == [
        ("Brian K. Vaughan", ["Writer"], "https://cv/bkv.jpg"),
        ("Fiona Staples", ["Artist", "Cover"], None),
    ]
    assert page["arcs"] == [{"id": 55, "name": "Chapter One", "target": "4045-55"}]
    assert page["run"] == {
        "id": 99,
        "name": "Saga",
        "target": "4050-99",
        "followed": False,
        "requested": False,
    }


def test_person_page_groups_runs_by_role(app, ready, apps):
    apps.followed[99] = {"series_id": 169, "monitored": True}
    page = ready.get("/api/comic/person/8").json()
    assert (page["name"], page["born_year"], page["issue_count"], page["photo"]) == (
        "Fiona Staples",
        1985,
        120,
        "https://cv/fiona.jpg",
    )
    assert [(g["role"], [r["title"] for r in g["runs"]]) for g in page["groups"]] == [
        ("Writer", ["Ex Machina"]),
        ("Artist", ["Saga"]),
        ("More runs", ["Paper Girls"]),
    ]
    saga = page["groups"][1]["runs"][0]
    assert (saga["state"], saga["roles"], saga["by_person"]) == ("requested", ["Artist", "Cover"], 2)
    assert page["total"] == 3


def test_problems_are_explained(app, ready, apps):
    assert ready.get("/api/comic/issue/4242").status_code == 404
    assert ready.get("/api/comic/movie/1").status_code == 422
    apps.comic_status = 503
    r = ready.get("/api/comic/run/99")
    assert r.status_code == 503 and "ComicVine API key" in r.json()["detail"]
    apps.comic_status = 429
    assert "hourly limit" in ready.get("/api/search", params={"kind": "comic", "q": "saga"}).json()["detail"]
    apps.comic_status = 404
    r = ready.get("/api/comic/arc/55")
    assert r.status_code == 502 and "needs an update" in r.json()["detail"]


def test_comics_need_bindarr(app, admin_client, apps):
    r = admin_client.get("/api/comic/run/99")
    assert r.status_code == 503 and "Comics can't be requested yet" in r.json()["detail"]


# --- asking -----------------------------------------------------------------------------


def test_a_request_manager_asks_for_a_comic_for_someone_else(app, ready, apps):
    make_user(ready, "mia", "mia password 1", must_change_password=False, role="manager")
    mia = sign_in(app, "mia", "mia password 1")
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    r = mia.post(
        "/api/requests",
        json={"kind": "comic", "provider": "comicvine", "foreign_id": "4050-99", "for_user_id": kid_id},
    )
    assert r.status_code == 201, r.text
    req = r.json()
    # The kid's, approved at once: the run is followed in Bindarr.
    assert (req["user"], req["made_by"], req["status"]) == ("kid", "mia", "approved")
    assert [c[3] for c in calls(apps, "/comicvine/want")] == [{"target": "4050-99"}]
    page = kid.get("/api/comic/run/99").json()
    assert page["mine"] is True


def test_a_run_counts_as_one_comic_and_is_followed_when_approved(app, ready, apps):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"comic": 1}})
    kid = person(app, ready)
    r = ask(kid, "4050-99")
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["kind"], req["title"], req["year"], req["status"], req["note"]) == (
        "comic",
        "Saga",
        2012,
        "pending",
        "Series run · Image",
    )
    limits = {x["kind"]: x for x in kid.get("/api/requests/limits").json()}
    assert limits["comic"]["used"] == 1
    r = ask(kid, "4000-3001")
    assert r.status_code == 429
    assert "comic" in r.json()["detail"]

    page = kid.get("/api/comic/run/99").json()
    assert page["state"] == "requested" and page["mine"] is True
    assert {i["state"] for i in page["issues"]} == {"requested"}

    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert [c[3] for c in calls(apps, "/comicvine/want")] == [{"target": "4050-99"}]
    assert calls(apps, "/wanted/bulk/search")[0][3] == {"book_ids": [1501, 1502, 1503]}
    assert apps.followed[99]["monitored"] is True
    with SessionLocal() as db:
        saved = db.get(MediaRequest, req["id"])
        assert saved.arr_id == 169


def test_a_run_is_ready_when_every_issue_is_in(app, ready, apps):
    kid = person(app, ready, auto_approve=True)
    req = ask(kid, "4050-99").json()
    assert req["status"] == "approved"
    apps.shelve(1001)
    tracking.check_now("bindarr")
    assert kid.get("/api/requests").json()[0]["status"] == "downloading"
    apps.shelve(1002)
    apps.shelve(1003)
    tracking.check_now("bindarr")
    assert kid.get("/api/requests").json()[0]["status"] == "available"
    assert any(a["title"] == "Ready: Saga (series run)" for a in alerts(kid))


def test_asking_again_joins_and_an_issue_in_an_asked_for_run_joins_it(app, ready, apps):
    kid = person(app, ready)
    first = ask(kid, "4050-99").json()
    other = person(app, ready, "other")
    again = ask(other, "4050-99").json()
    assert again["joined"] is True and again["id"] == first["id"]
    issue = ask(person(app, ready, "third"), "4000-1002").json()
    assert issue["joined"] is True and issue["id"] == first["id"]
    page = other.get("/api/comic/run/99").json()
    assert page["mine"] is True


def test_an_arc_is_one_request_that_covers_its_issues(app, ready, apps):
    kid = person(app, ready)
    r = ask(kid, "4045-55")
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["title"], req["note"]) == ("Chapter One", "Story arc · 2 issues")
    assert kid.get("/api/comic/arc/55").json()["state"] == "requested"
    issue = kid.get("/api/comic/issue/1002").json()
    assert issue["state"] == "requested"
    # Another arc issue's run isn't covered by the arc.
    assert kid.get("/api/comic/run/99").json()["state"] == "none"
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved"
    assert [c[3] for c in calls(apps, "/comicvine/want")] == [{"target": "4045-55"}]


def test_what_cant_be_asked_for(app, ready, apps):
    kid = person(app, ready)
    assert ask(kid, "4040-8").status_code == 422
    assert ask(kid, "saga").status_code == 422
    for i in RUN_ISSUES[99]:
        apps.shelve(i)
    r = ask(kid, "4050-99")
    assert r.status_code == 409 and "on the server" in r.json()["detail"]
    r = ask(kid, "4000-1001")
    assert r.status_code == 409 and "on the server" in r.json()["detail"]
    apps.followed[200] = {"series_id": 270, "monitored": True}
    r = ask(kid, "4050-200")
    assert r.status_code == 409 and "already followed" in r.json()["detail"]


# --- problem reports ----------------------------------------------------------------------


def test_reporting_a_problem_with_an_issue_on_the_server(app, ready, apps):
    apps.shelve(1001)
    kid = person(app, ready)
    issue = {"kind": "comic", "provider": "comicvine"}
    r = kid.post("/api/problems", json={"type": "pages", **issue, "foreign_id": "4000-1001"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["title"], p["year"], p["type_label"]) == ("Saga #1: Chapter One", 2012, "Pages missing")
    assert p["can_fix"] == {"replace": False, "search": True, "why": None}
    apps.book_files[1501] = [{"format": "comic", "name": "Saga 001.cbz", "release": "Saga 001 (2012)"}]
    got = ready.get(f"/api/problems/{p['id']}/files").json()
    assert got == {"files": ["Saga 001.cbz"], "missing_only": False, "choices": []}
    fixed = ready.post(f"/api/problems/{p['id']}/search").json()
    assert fixed["fix_detail"] == "Blocked Saga 001 (2012). Deleted Saga 001.cbz. Searching for a new copy"
    sent = apps.sent("bindarr", "POST", "/books/1501/search-again")
    assert [body for body, _ in sent] == [{"format": "comic", "reason": "Pages missing"}]
    r = kid.post("/api/problems", json={"type": "pages", **issue, "foreign_id": "4000-1002"})
    assert r.status_code == 404 and "isn't on the server" in r.json()["detail"]
    r = kid.post("/api/problems", json={"type": "pages", **issue, "foreign_id": "4050-99"})
    assert r.status_code == 422 and "one issue" in r.json()["detail"]
    r = kid.post("/api/problems", json={"type": "sound", **issue, "foreign_id": "4000-1001"})
    assert r.status_code == 422 and "doesn't fit a comic" in r.json()["detail"]
