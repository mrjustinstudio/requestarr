"""Manga: a whole series from AniList, through Bindarr. Adult titles are
left out for everyone, and a Bindarr too old to say which those are shows
none. A series is one request and counts as one manga."""

from copy import deepcopy

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import catalog, config, search_cache, tracking

from .conftest import make_user, sign_in
from .fake_apps import BINDARR_KEY, BINDARR_URL, FakeApps


def _manga(aid, title, adult, volumes=3, **extra):
    return {
        "provider": "anilist",
        "foreign_id": str(aid),
        "title": title,
        "authors": ["Mira Sato"],
        "cover_url": f"https://img.anilist.test/{aid}.jpg",
        "description": "A quiet story.",
        "published_date": "2015-04-01",
        "language": "ja",
        "volumes": volumes,
        "chapters": None,
        "status": "FINISHED",
        "alt_titles": [],
        "adult": adult,
    } | extra


MANGA = {
    "101": _manga(101, "Harbor Lights", False),
    "102": _manga(102, "Harbor Ferry", False, volumes=None, status="RELEASING"),
    "103": _manga(103, "Harbor After Dark", True),
    "104": _manga(104, "Harbor Mist", None),
}


class MangaApps(FakeApps):
    """FakeApps, plus Bindarr's /manga calls and AniList lookups by id."""

    def __init__(self):
        super().__init__()
        self.series: dict[int, dict] = {}  # Bindarr's series id -> series
        self.volumes: dict[int, list[dict]] = {}  # series id -> its volumes
        self.old = False  # a Bindarr from before the adult field
        self.lookups_down = False

    def _cand(self, m):
        m = deepcopy(m)
        if self.old:
            m.pop("adult")
        return m

    def _out(self, sid, items=False):
        s = self.series[sid]
        vols = self.volumes[sid]
        have = sum(1 for v in vols if v["has_manga"])
        wanted = sum(1 for v in vols if not v["has_manga"] and v["monitored"] and v["want_manga"])
        out = s | {"volumes": len(vols), "chapters": 0, "have": have, "wanted": wanted}
        return out | {"items": deepcopy(vols)} if items else out

    def _by_anilist(self, aid):
        return next((sid for sid, s in self.series.items() if s["anilist_id"] == aid), None)

    def shelve(self, aid, *, volumes=3, have=0, monitored=True):
        """A series someone added in Bindarr, with ``have`` volumes on disk."""
        sid = 70 + int(aid)
        self.series[sid] = {
            "id": sid,
            "name": MANGA[aid]["title"],
            "anilist_id": aid,
            "cover_url": MANGA[aid]["cover_url"],
            "monitored": monitored,
            "monitor_new": "all",
        }
        self.volumes[sid] = [
            {"id": sid * 100 + n, "monitored": monitored, "want_manga": monitored, "has_manga": n <= have}
            for n in range(1, volumes + 1)
        ]
        return sid

    def _bindarr(self, method, path, q, body):
        if path == "/search/lookup" and q.get("provider") == "anilist":
            if self.lookups_down:
                return httpx.Response(502, json={"detail": "anilist lookup failed"})
            m = MANGA.get(q.get("foreign_id"))
            if m is None:
                return httpx.Response(404, json={"detail": "book not found at provider"})
            return httpx.Response(200, json={"candidate": self._cand(m), "library": None})
        if not path.startswith("/manga/"):
            return super()._bindarr(method, path, q, body)
        parts = path.split("/")[2:]
        if parts == ["lookup"]:
            hits = []
            for m in MANGA.values():
                if q["q"].lower() in m["title"].lower():
                    sid = self._by_anilist(m["foreign_id"])
                    lib = None
                    if sid:
                        o = self._out(sid)
                        lib = {k: o[k] for k in ("monitor_new", "wanted", "have", "volumes")} | {
                            "series_id": sid
                        }
                    hits.append(self._cand(m) | {"library": lib})
            return httpx.Response(200, json={"query": q["q"], "results": hits})
        if parts == ["series"] and method == "GET":
            return httpx.Response(200, json=[self._out(sid) for sid in self.series])
        if parts == ["series"] and method == "POST":
            sid = self._by_anilist(body["foreign_id"])
            if sid is None:
                sid = self.shelve(body["foreign_id"], volumes=body.get("volumes") or 2)
            return httpx.Response(200, json=self._out(sid))
        if parts[0] == "series" and len(parts) == 2 and method == "GET":
            sid = int(parts[1])
            if sid not in self.series:
                return httpx.Response(404, json={"detail": "Series not found"})
            return httpx.Response(200, json=self._out(sid, items=True))
        return httpx.Response(404, json={"detail": f"no fake for {method} {path}"})


@pytest.fixture
def apps(monkeypatch):
    fake = MangaApps()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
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


def ask(client, aid, **extra):
    return client.post(
        "/api/requests", json={"kind": "manga", "provider": "anilist", "foreign_id": aid, **extra}
    )


def find(client, q="harbor"):
    return client.get("/api/search", params={"kind": "manga", "q": q})


def sent(apps, path, method="POST"):
    return [body for body, _ in apps.sent("bindarr", method, path)]


# --- search ------------------------------------------------------------------------------


def test_search_leaves_adult_and_unmarked_titles_out(app, ready, apps):
    apps.shelve("101", have=3)
    found = find(ready).json()
    assert [(r["title"], r["foreign_id"], r["state"], r["kind"]) for r in found] == [
        ("Harbor Lights", "101", "available", "manga"),
        ("Harbor Ferry", "102", "none", "manga"),
    ]
    lights = found[0]
    assert (lights["author"], lights["year"], lights["volumes"], lights["poster"]) == (
        "Mira Sato",
        2015,
        3,
        "https://img.anilist.test/101.jpg",
    )
    # The same for someone without admin rights.
    assert [r["foreign_id"] for r in find(person(app, ready)).json()] == ["101", "102"]


def test_a_series_partly_in_bindarr_shows_as_requested(app, ready, apps):
    apps.shelve("102", volumes=4, have=1)
    assert [(r["foreign_id"], r["state"], r["have"]) for r in find(ready).json()] == [
        ("101", "none", 0),
        ("102", "requested", 1),
    ]


def test_an_older_bindarr_says_to_update_it(app, ready, apps):
    apps.old = True
    r = find(ready)
    assert (r.status_code, r.json()["detail"]) == (502, "Update Bindarr to ask for manga.")
    search_cache.clear()
    r = find(person(app, ready))
    assert (r.status_code, r.json()["detail"]) == (502, "Manga can't be asked for yet.")
    # A search with nothing found is only empty.
    assert find(ready, "nothing like it").json() == []


def test_a_bindarr_without_manga_says_to_update_it(app, ready, apps, monkeypatch):
    monkeypatch.setattr(
        MangaApps, "_bindarr", lambda self, m, p, q, b: httpx.Response(404, json={"detail": "Not Found"})
    )
    r = find(ready)
    assert (r.status_code, r.json()["detail"]) == (502, "Update Bindarr to ask for manga.")
    r = find(person(app, ready))
    assert (r.status_code, r.json()["detail"]) == (502, "Manga can't be asked for yet.")


def test_manga_needs_bindarr(app, admin_client, apps):
    r = find(admin_client)
    assert r.status_code == 503
    assert "Manga can't be requested yet" in r.json()["detail"]


# --- asking -------------------------------------------------------------------------------


def test_asking_reads_the_series_from_bindarr_not_the_browser(app, ready, apps):
    kid = person(app, ready)
    r = ask(kid, "101", title="Something else", poster="https://evil.test/x.jpg")
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["title"], req["kind"], req["status"], req["poster"]) == (
        "Harbor Lights",
        "manga",
        "pending",
        "https://img.anilist.test/101.jpg",
    )
    assert req["note"] == "Manga · 3 volumes"
    assert apps.sent("bindarr", "GET", "/search/lookup")
    # Someone else asking joins it.
    other = person(app, ready, "friend")
    r = ask(other, "101")
    assert r.json()["joined"] is True and r.json()["id"] == req["id"]
    with SessionLocal() as db:
        assert db.query(MediaRequest).filter_by(kind="manga").count() == 1


@pytest.mark.parametrize("aid", ["103", "104"])
def test_adult_or_unmarked_series_cant_be_asked_for(app, ready, apps, aid):
    r = ask(person(app, ready), aid)
    assert (r.status_code, r.json()["detail"]) == (404, "AniList doesn't know that one.")


def test_bad_ids_and_providers_are_refused(app, ready, apps):
    kid = person(app, ready)
    assert ask(kid, "999").status_code == 404
    assert ask(kid, "12ab").status_code == 422
    r = kid.post("/api/requests", json={"kind": "manga", "provider": "google_books", "foreign_id": "101"})
    assert r.status_code == 422
    apps.old = True
    r = ask(kid, "101")
    assert (r.status_code, r.json()["detail"]) == (502, "Manga can't be asked for yet.")
    r = ask(ready, "101")
    assert (r.status_code, r.json()["detail"]) == (502, "Update Bindarr to ask for manga.")


def test_a_series_in_bindarr_isnt_asked_for_again(app, ready, apps):
    apps.shelve("101", have=3)
    apps.shelve("102", volumes=4, have=1)
    kid = person(app, ready)
    r = ask(kid, "101")
    assert (r.status_code, r.json()["detail"]) == (409, "Harbor Lights is on the server.")
    r = ask(kid, "102")
    assert r.status_code == 409
    assert r.json()["detail"] == "Harbor Ferry is already in Bindarr: new volumes come on their own."


# --- approving and tracking ---------------------------------------------------------------


def test_approving_adds_the_series_and_tracks_its_volumes(app, ready, apps):
    kid = person(app, ready)
    req = ask(kid, "101").json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    [added] = sent(apps, "/manga/series")
    assert (added["provider"], added["foreign_id"], added["monitor"], added["title"]) == (
        "anilist",
        "101",
        "all",
        "Harbor Lights",
    )
    assert "adult" not in added and "library" not in added
    sid = apps._by_anilist("101")
    [search] = sent(apps, "/wanted/bulk/search")
    assert search == {"book_ids": [sid * 100 + 1, sid * 100 + 2, sid * 100 + 3]}

    apps.volumes[sid][0]["has_manga"] = True
    tracking.check_now("bindarr")
    got = kid.get(f"/api/requests/{req['id']}").json()
    assert got["status"] == "downloading"
    for v in apps.volumes[sid]:
        v["has_manga"] = True
    tracking.check_now("bindarr")
    got = kid.get(f"/api/requests/{req['id']}").json()
    assert got["status"] == "available"
    alerts = kid.get("/api/alerts").json()["alerts"]
    assert any("Harbor Lights" in a["title"] for a in alerts)


def test_nothing_is_sent_while_the_series_cant_be_read_again(app, ready, apps):
    """Approving re-reads the series every time; when Bindarr or AniList
    doesn't answer, nothing is sent (it may be marked adult by now) and the
    request fails. Approving again, once they answer, sends it."""
    req = ask(person(app, ready), "102").json()
    apps.lookups_down = True
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "failed", r.text
    assert r.json()["error"] == "AniList didn't answer. Try again in a while."
    assert sent(apps, "/manga/series") == []
    apps.lookups_down = False
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    [added] = sent(apps, "/manga/series")
    assert (added["title"], added["status"]) == ("Harbor Ferry", "RELEASING")


def test_a_series_gone_from_anilist_isnt_sent(app, ready, apps, monkeypatch):
    req = ask(person(app, ready), "101").json()
    monkeypatch.delitem(MANGA, "101")
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "failed"
    assert r.json()["error"] == "AniList doesn't know that one any more, so it isn't sent."
    assert sent(apps, "/manga/series") == []


def test_a_failed_search_still_adds_the_series(app, ready, apps):
    req = ask(person(app, ready), "102").json()
    real = MangaApps._bindarr

    def no_search(self, method, path, q, body):
        if path == "/wanted/bulk/search":
            return httpx.Response(500, json={"detail": "boom"})
        return real(self, method, path, q, body)

    apps._bindarr = no_search.__get__(apps)
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    assert sent(apps, "/manga/series")
    assert sent(apps, "/wanted/bulk/search")  # tried, and its 500 didn't undo the add


def test_a_series_marked_adult_since_isnt_sent_or_joined(app, ready, apps, monkeypatch):
    req = ask(person(app, ready), "101").json()
    monkeypatch.setitem(MANGA, "101", MANGA["101"] | {"adult": True})
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "failed"
    assert r.json()["error"] == "AniList doesn't know that one any more, so it isn't sent."
    assert sent(apps, "/manga/series") == []
    # Nobody joins the open request any more.
    r = ask(person(app, ready, "friend"), "101")
    assert (r.status_code, r.json()["detail"]) == (404, "AniList doesn't know that one.")


# --- roles and limits ---------------------------------------------------------------------


def test_a_role_without_manga_cant_search_or_ask(app, ready, apps):
    r = ready.post("/api/roles", json={"name": "Kids", "kinds": ["movie", "comic"]})
    assert r.status_code == 201, r.text
    kid = person(app, ready, role_id=r.json()["id"])
    assert find(kid).status_code == 403
    r = ask(kid, "101")
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for manga.")


def test_a_series_counts_as_one_manga(app, ready, apps):
    kid = person(app, ready, limits={"manga": 1})
    assert ask(kid, "101").status_code == 201
    r = ask(kid, "102")
    assert r.status_code == 429, r.text
    assert "manga series" in r.json()["detail"]


# --- problem reports ----------------------------------------------------------------------


def test_reporting_a_problem_with_a_series_on_the_server(app, ready, apps):
    apps.shelve("101", have=2)
    kid = person(app, ready)
    body = {"kind": "manga", "provider": "anilist", "foreign_id": "101"}
    r = kid.post("/api/problems", json={"type": "pages", **body})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["title"], p["type_label"]) == ("Harbor Lights", "Pages or volumes missing")
    assert p["can_fix"]["search"] is False and "Bindarr" in p["can_fix"]["why"]
    r = kid.post("/api/problems", json={"type": "wrong", **body})
    assert r.status_code == 201 and r.json()["type_label"] == "Wrong manga"
    r = kid.post("/api/problems", json={"type": "sound", **body})
    assert r.status_code == 422 and "doesn't fit a manga" in r.json()["detail"]
    r = kid.post("/api/problems", json={"type": "pages", **body, "foreign_id": "102"})
    assert r.status_code == 404


def test_no_problem_report_for_an_adult_series_an_admin_added(app, ready, apps):
    apps.shelve("103", have=2)
    r = person(app, ready).post(
        "/api/problems", json={"type": "pages", "kind": "manga", "provider": "anilist", "foreign_id": "103"}
    )
    assert r.status_code == 404, r.text
    assert "Harbor" not in r.text
