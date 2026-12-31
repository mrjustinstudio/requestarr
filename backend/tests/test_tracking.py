"""Step 5: following requests to "ready" (regular checks and webhooks), and
problem reports."""

import json
import logging
import os
import shutil
import time
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.schema import CreateTable

from requestarr import logbuffer
from requestarr.config import settings
from requestarr.db import SessionLocal, engine, init_db
from requestarr.models import Problem
from requestarr.services import catalog, config, events, problem_files, tracking

from .conftest import client_for, make_user, sign_in
from .fake_apps import ARCADARR_KEY, ARCADARR_URL, BINDARR_KEY, BINDARR_URL, FakeApps
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr


class Fakes:
    """Radarr, Sonarr, Bindarr and Arcadarr behind one transport."""

    def __init__(self):
        self.arr = FakeArr()
        self.apps = FakeApps()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in ("radarr.test", "sonarr.test"):
            return self.arr.handle(request)
        return self.apps.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    catalog.clear_caches()
    tracking._last.clear()
    return f


@pytest.fixture
def heard(monkeypatch):
    """Every event, as (name, context)."""
    got = []
    monkeypatch.setattr(events, "_listeners", [lambda db, event, **ctx: got.append((event, ctx))])
    return got


@pytest.fixture
def ready(admin_client, fakes):
    for service, url, key, extra in (
        ("radarr", RADARR_URL, RADARR_KEY, {"root_folder": "/movies", "quality_profile_id": 7}),
        ("sonarr", SONARR_URL, SONARR_KEY, {"root_folder": "/tv", "quality_profile_id": 7}),
        ("bindarr", BINDARR_URL, BINDARR_KEY, {}),
        ("arcadarr", ARCADARR_URL, ARCADARR_KEY, {}),
    ):
        r = admin_client.put(f"/api/settings/services/{service}", json={"url": url, "api_key": key, **extra})
        assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask(client, body):
    r = client.post("/api/requests", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def status(client, req) -> str:
    return client.get(f"/api/requests/{req['id']}").json()["status"]


def check(admin) -> dict:
    r = admin.post("/api/settings/tracking/check")
    assert r.status_code == 200, r.text
    return r.json()


def arr_id(req_id: int) -> int:
    from requestarr.db import SessionLocal
    from requestarr.models import MediaRequest

    with SessionLocal() as db:
        return db.get(MediaRequest, req_id).arr_id


# --- tracking -----------------------------------------------------------------------


def test_a_movie_goes_downloading_then_ready(ready, fakes, heard):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    assert req["status"] == "approved"
    rid = arr_id(req["id"])

    assert check(ready) | {"problems": []} == {
        "checked": 1,
        "changed": 0,
        "ready": 0,
        "fixed": 0,
        "problems": [],
    }
    assert status(ready, req) == "approved"

    fakes.arr.queue.append({"app": "radarr", "movieId": rid})
    assert check(ready)["changed"] == 1
    assert status(ready, req) == "downloading"

    fakes.arr.queue.clear()
    fakes.arr.radarr_library[rid]["hasFile"] = True
    summary = check(ready)
    assert (summary["changed"], summary["ready"]) == (1, 1)
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert out["status"] == "available" and out["available_at"]

    # Ready requests aren't checked again.
    assert check(ready)["checked"] == 0
    changes = [(c["req"].status, c["old_status"]) for e, c in heard if e == "request_changed"]
    assert changes == [("downloading", "approved"), ("available", "downloading")]


def test_tv_is_ready_when_every_asked_season_is(ready, fakes):
    req = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [1, 2]})
    show = fakes.arr.sonarr_library[arr_id(req["id"])]

    def season(n, files):
        s = next(s for s in show["seasons"] if s["seasonNumber"] == n)
        s["statistics"] = {
            "totalEpisodeCount": 10,
            "episodeFileCount": files,
            "percentOfEpisodes": files * 10.0,
        }

    check(ready)
    assert status(ready, req) == "approved"
    fakes.arr.queue.append({"app": "sonarr", "seriesId": show["id"], "seasonNumber": 3})
    check(ready)
    assert status(ready, req) == "approved", "season 3 wasn't asked for"
    season(1, 10)
    check(ready)
    assert status(ready, req) == "downloading"
    season(2, 10)
    check(ready)
    assert status(ready, req) == "available"


def test_books_follow_each_format_asked_for(ready, fakes):
    both = ask(
        ready,
        {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["ebook", "audiobook"]},
    )
    book = fakes.apps.books[arr_id(both["id"])]
    check(ready)
    assert status(ready, both) == "approved"
    book["status"] = "downloading"
    check(ready)
    assert status(ready, both) == "downloading"
    book["has_ebook"] = True
    book["status"] = None
    check(ready)
    assert status(ready, both) == "downloading", "the audiobook isn't there yet"
    book["has_audiobook"] = True
    check(ready)
    assert status(ready, both) == "available"


def test_games_follow_arcadarr(ready, fakes):
    req = ask(ready, {"kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"})
    game = fakes.apps.games[arr_id(req["id"])]
    check(ready)
    assert status(ready, req) == "approved"
    game["status"] = "importing"
    check(ready)
    assert status(ready, req) == "downloading"
    game["status"] = "owned"
    check(ready)
    assert status(ready, req) == "available"


def test_search_says_downloading(app, ready, fakes):
    movie = ask(ready, {"kind": "movie", "tmdb_id": 603})
    show = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    book = ask(
        ready, {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["audiobook"]}
    )
    game = ask(ready, {"kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"})
    fakes.arr.queue += [
        {"app": "radarr", "movieId": arr_id(movie["id"])},
        {"app": "sonarr", "seriesId": arr_id(show["id"]), "seasonNumber": 2},
    ]
    fakes.apps.books[arr_id(book["id"])]["status"] = "downloading"
    fakes.apps.games[arr_id(game["id"])]["status"] = "downloading"
    assert check(ready)["changed"] == 4

    def find(kind, q):
        return ready.get("/api/search", params={"kind": kind, "q": q}).json()

    assert next(m for m in find("movie", "matrix") if m["tmdb_id"] == 603)["state"] == "downloading"
    seasons = next(s for s in find("tv", "breaking") if s["tvdb_id"] == 81189)["seasons"]
    assert [(s["number"], s["state"]) for s in seasons] == [(1, "none"), (2, "downloading"), (3, "none")]
    formats = next(b for b in find("book", "hyperion") if b["foreign_id"] == "gb-1")["formats"]
    assert {f["format"]: f["state"] for f in formats}["audiobook"] == "downloading"
    assert next(g for g in find("game", "mario") if g["platform"] == "n64")["state"] == "downloading"


def test_asking_for_a_downloading_request_joins_it(app, ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    fakes.arr.queue.append({"app": "radarr", "movieId": arr_id(req["id"])})
    check(ready)
    kid = person(app, ready)
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 201 and r.json()["id"] == req["id"] and r.json()["joined"] is True
    assert r.json()["status"] == "downloading"
    assert ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 409


def test_an_app_that_is_down_changes_nothing(ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    ask(ready, {"kind": "movie", "tmdb_id": 604})
    fakes.arr.down = True
    summary = check(ready)
    assert summary["checked"] == 0
    assert len(summary["problems"]) == 1, "stops at the first unreachable request"
    assert "Radarr" in summary["problems"][0]
    assert status(ready, req) == "approved"
    last = ready.get("/api/settings/tracking").json()["last"]
    assert last["radarr"]["problems"] and last["radarr"]["at"]


def posts(fakes, app, path) -> int:
    return sum(1 for a, m, p, _ in fakes.arr.calls if (a, m, p) == (app, "POST", path))


def test_a_movie_removed_from_radarr_is_marked_and_never_added_back(ready, fakes, heard):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    ask(ready, {"kind": "movie", "tmdb_id": 604})
    del fakes.arr.radarr_library[arr_id(req["id"])]
    summary = check(ready)
    assert (summary["checked"], summary["changed"], summary["problems"]) == (2, 1, [])
    out = ready.get(f"/api/requests/{req['id']}").json()
    assert (out["status"], out["error"]) == ("removed", "Removed from Radarr.")
    changes = [(c["req"].status, c["old_status"]) for e, c in heard if e == "request_changed"]
    assert changes == [("removed", "approved")]
    # Not followed any more, and nothing sends it again by itself.
    added = posts(fakes, "radarr", "/movie")
    assert check(ready)["checked"] == 1
    assert posts(fakes, "radarr", "/movie") == added
    # It's not coming: My requests lists it under Declined.
    declined = ready.get("/api/requests/mine", params={"show": "declined"}).json()["requests"]
    assert [r["id"] for r in declined] == [req["id"]]
    # An admin sends it again on purpose.
    again = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert (again["status"], again["error"]) == ("approved", None)
    assert posts(fakes, "radarr", "/movie") == added + 1
    assert status(ready, req) == "approved" and check(ready)["checked"] == 2


def test_a_removed_request_can_be_closed(ready, fakes):
    req = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    fakes.arr.sonarr_library.clear()
    check(ready)
    assert status(ready, req) == "removed"
    out = ready.post(f"/api/requests/{req['id']}/decline", json={"reason": ""}).json()
    assert (out["status"], out["decline_reason"]) == ("declined", "Removed from Sonarr.")
    # Someone can ask for it afresh: a removed request isn't an open one.
    again = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    assert again["id"] != req["id"] and again["joined"] is False


def test_a_show_deleted_and_added_again_is_followed_under_its_new_id(ready, fakes):
    req = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    lib = fakes.arr.sonarr_library
    show = lib.pop(arr_id(req["id"]))
    show["id"] = 99
    lib[99] = show
    summary = check(ready)
    assert (summary["checked"], summary["problems"]) == (1, [])
    assert arr_id(req["id"]) == 99 and status(ready, req) == "approved"


@pytest.mark.parametrize("answer", [404, 500])
def test_a_404_is_not_removed_when_the_lookup_fails_too(ready, fakes, monkeypatch, answer):
    # A wrong address answers 404 for everything: that mustn't mark anything removed.
    from requestarr.services import arr

    def fails(self, ident):
        raise arr.ArrError(f"Radarr answered {answer}.", answer)

    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    del fakes.arr.radarr_library[arr_id(req["id"])]
    monkeypatch.setattr(arr.Radarr, "in_library", fails)
    summary = check(ready)
    assert summary["checked"] == 0 and f"Request {req['id']}" in summary["problems"][0]
    assert status(ready, req) == "approved"


# --- webhooks -----------------------------------------------------------------------


def test_webhooks_need_the_token_and_start_a_check(app, ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    settings = ready.get("/api/settings/tracking").json()
    assert settings["minutes"] == 5
    hook = settings["hooks"]["radarr"]
    assert hook.startswith("/api/hooks/radarr?token=")

    fakes.arr.radarr_library[arr_id(req["id"])]["hasFile"] = True
    stranger = client_for(app, "203.0.113.9")
    assert stranger.post("/api/hooks/radarr").status_code == 404
    assert stranger.post("/api/hooks/radarr?token=nope").status_code == 404
    assert stranger.post(hook.replace("radarr", "plex", 1)).status_code == 404
    assert status(ready, req) == "approved"

    r = stranger.post(hook, json={"eventType": "Download", "movie": {"title": "anything"}})
    assert r.status_code == 202
    assert status(ready, req) == "available"
    # Sonarr's webhook may use PUT.
    assert stranger.put(settings["hooks"]["sonarr"], json={}).status_code == 202


def test_new_webhook_addresses_retire_the_old_ones(ready, fakes):
    old = ready.get("/api/settings/tracking").json()["hooks"]["radarr"]
    new = ready.post("/api/settings/tracking/new-token").json()["hooks"]["radarr"]
    assert new != old
    assert ready.post(old).status_code == 404
    assert ready.post(new).status_code == 202


def test_only_admins_see_tracking_settings(app, ready):
    kid = person(app, ready)
    assert kid.get("/api/settings/tracking").status_code == 403
    assert kid.post("/api/settings/tracking/check").status_code == 403
    assert kid.post("/api/settings/tracking/new-token").status_code == 403


def test_webhook_tokens_stay_out_of_logs():
    assert "s3cr3t" not in logbuffer.redact("POST /api/hooks/radarr?token=s3cr3t HTTP/1.1")
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s"',
        ("1.2.3.4", "POST", "/api/hooks/x?token=abc"),
        None,
    )
    logbuffer.RedactArgs().filter(record)
    assert "abc" not in record.getMessage()


# --- events -------------------------------------------------------------------------


def test_requests_raise_events(app, ready, fakes, heard):
    kid = person(app, ready)
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    other = ask(kid, {"kind": "movie", "tmdb_id": 604})
    ready.post(f"/api/requests/{req['id']}/approve")
    ready.post(f"/api/requests/{other['id']}/decline", json={"reason": "No"})
    names = [(e, c["req"].id, c["req"].status) for e, c in heard]
    assert names == [
        ("request_created", req["id"], "pending"),
        ("request_created", other["id"], "pending"),
        ("request_decided", req["id"], "approved"),
        ("request_decided", other["id"], "declined"),
    ]


def test_a_broken_alert_never_breaks_a_request(app, ready, fakes, monkeypatch):
    def boom(db, event, **ctx):
        raise RuntimeError("mail server down")

    monkeypatch.setattr(events, "_listeners", [boom])
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 201


# --- problem reports ----------------------------------------------------------------


def report(client, body, code=201):
    r = client.post("/api/problems", json=body)
    assert r.status_code == code, r.text
    return r.json()


def test_reporting_a_problem_with_your_request(app, ready, fakes, heard):
    kid = person(app, ready)
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    p = report(kid, {"type": "audio", "request_id": req["id"], "note": "It's in German"})
    assert (p["title"], p["kind"], p["status"], p["user"]) == ("The Matrix", "movie", "open", "kid")
    assert p["type_label"] == "Wrong language"
    assert "already reported" in report(kid, {"type": "audio", "request_id": req["id"]}, 409)["detail"]
    assert heard[-1][0] == "problem_reported"

    # Someone else can't see it or report on that request.
    other = person(app, ready, "sis")
    assert other.get("/api/problems").json() == []
    report(other, {"type": "audio", "request_id": req["id"]}, 404)

    # The admin sees it and answers.
    assert [x["id"] for x in ready.get("/api/problems").json()] == [p["id"]]
    assert ready.get("/api/problems", params={"mine": True}).json() == []
    done = ready.post(f"/api/problems/{p['id']}/answer", json={"answer": "  Swapped for the English one  "})
    assert done.status_code == 200
    assert done.json()["answer"] == "Swapped for the English one"
    assert done.json()["resolved_by"] == "Boss"
    assert heard[-1][0] == "problem_answered"
    assert ready.post(f"/api/problems/{p['id']}/answer", json={}).status_code == 409

    mine = kid.get("/api/problems").json()
    assert mine[0]["status"] == "resolved"
    assert kid.delete(f"/api/problems/{p['id']}").status_code == 409, "answered reports stay"
    assert kid.post(f"/api/problems/{p['id']}/answer", json={}).status_code == 403


def test_a_report_moves_on_and_keeps_its_history(app, ready, fakes, heard):
    kid = person(app, ready)
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    p = report(kid, {"type": "audio", "request_id": req["id"], "note": "It's in German"})
    url = f"/api/problems/{p['id']}/status"

    r = ready.post(url, json={"status": "working", "note": "Looking for an English copy"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["status_label"], out["answer"]) == (
        "working",
        "In progress",
        "Looking for an English copy",
    )
    assert heard[-1][0] == "problem_progress"
    assert [(h["label"], h["by"], h["note"]) for h in out["history"]] == [
        ("Reported", "kid", None),
        ("In progress", "Boss", "Looking for an English copy"),
    ]
    # Still listed with the open ones, and the person can't take it back now.
    assert [x["id"] for x in kid.get("/api/problems", params={"status": "open"}).json()] == [p["id"]]
    assert kid.get("/api/problems", params={"status": "resolved"}).json() == []
    assert "working on it" in kid.delete(f"/api/problems/{p['id']}").json()["detail"]
    assert "already reported" in report(kid, {"type": "audio", "request_id": req["id"]}, 409)["detail"]
    # An update needs a note; Can't fix needs a reason; only admins move it.
    assert "Add a note" in ready.post(url, json={"status": "working"}).json()["detail"]
    assert (
        "why it can't be fixed" in ready.post(url, json={"status": "wontfix", "note": " "}).json()["detail"]
    )
    assert kid.post(url, json={"status": "resolved"}).status_code == 403
    assert ready.post(url, json={"status": "gone"}).status_code == 422

    out = ready.post(url, json={"status": "wontfix", "note": "No English copy exists"}).json()
    assert (out["status"], out["status_label"], out["resolved_by"]) == ("wontfix", "Can't fix", "Boss")
    assert heard[-1][0] == "problem_answered"
    assert [x["id"] for x in kid.get("/api/problems", params={"status": "resolved"}).json()] == [p["id"]]
    assert ready.post(url, json={"status": "resolved"}).status_code == 409

    # Back to open (by mistake, say), then fixed the old way.
    n = len(heard)
    out = ready.post(url, json={"status": "open"}).json()
    assert (out["status"], out["answer"], out["resolved_by"]) == ("open", None, None)
    assert len(heard) == n, "reopening tells nobody"
    assert (
        ready.post(f"/api/problems/{p['id']}/answer", json={"answer": "Found one"}).json()["status"]
        == "resolved"
    )
    labels = [h["label"] for h in kid.get("/api/problems").json()[0]["history"]]
    assert labels == ["Reported", "In progress", "Can't fix", "Reopened", "Fixed"]


def test_reports_are_kept_as_files(app, ready, fakes):
    kid = person(app, ready)
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": False})
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    p = report(kid, {"type": "audio", "request_id": req["id"], "note": "It's in German"})
    ready.post(f"/api/problems/{p['id']}/status", json={"status": "working", "note": "Looking"})
    folder = settings.data_dir / "reports"
    lines = (folder / "problem-reports.jsonl").read_text(encoding="utf-8").splitlines()
    [r] = [json.loads(x) for x in lines]
    assert (r["id"], r["status"], r["status_label"], r["title"], r["kind"]) == (
        p["id"],
        "in_progress",
        "In progress",
        "The Matrix",
        "movie",
    )
    assert (r["reported_by"], r["note"], r["admin_note"], r["issue"], r["issue_label"]) == (
        "kid",
        "It's in German",
        "Looking",
        "audio",
        "Wrong language",
    )
    assert (r["ids"]["request_id"], r["ids"]["tmdb"]) == (req["id"], 603)
    assert [(h["status"], h["by"], h["note"], h["via"]) for h in r["history"]] == [
        ("in_progress", "Boss", "Looking", "app")
    ]
    md = (folder / "problem-reports.md").read_text(encoding="utf-8")
    assert f"#{p['id']} · In progress · movie · The Matrix (1999)" in md
    assert "Their words: It's in German" in md and "Admin: Looking" in md
    assert "@" not in md + "".join(lines), "no email addresses"
    # Taking it away takes it out.
    ready.delete(f"/api/problems/{p['id']}")
    assert (folder / "problem-reports.jsonl").read_text(encoding="utf-8") == ""


def test_names_in_the_files_are_never_emails():
    assert problem_files._name({1: "kid@example.test"}, 1) == "kid"
    assert problem_files._name({2: "Kid"}, 2) == "Kid"
    assert problem_files._name({}, None) is None


def test_the_inbox_moves_reports_on(app, ready, fakes, heard):
    kid = person(app, ready)
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    a = report(kid, {"type": "audio", "request_id": req["id"]})
    b = report(kid, {"type": "subtitles", "request_id": req["id"]})
    box = problem_files.inbox()
    shutil.rmtree(box, ignore_errors=True)
    box.mkdir(parents=True)
    (box / "one.json").write_text(json.dumps({"id": a["id"], "status": "In progress", "note": "On it"}))
    (box / "two.json").write_text(
        json.dumps(
            [
                {"id": f"#{b['id']}", "status": "cant_fix"},
                {"id": b["id"], "status": "cant-fix", "note": "None exist"},
                {"id": 999, "status": "fixed"},
                {"status": "fixed"},
            ]
        )
    )
    (box / "half.json").write_text('{"id": ')  # still being written
    old = box / "old.json"
    old.write_text("not json")
    os.utime(old, (time.time() - 600, time.time() - 600))
    (box / "notes.txt").write_text("ignored")

    with SessionLocal() as db:
        assert problem_files.read_inbox(db) == 3
    assert sorted(x.name for x in box.iterdir() if x.is_file()) == ["half.json", "notes.txt"]
    results = {}
    for f in (box / "done").glob("*.result.json"):
        out = json.loads(f.read_text(encoding="utf-8"))
        results[out["file"]] = out
    assert results["one.json"]["ok"] is True
    assert [(c.get("id"), c["ok"]) for c in results["two.json"]["changes"]] == [
        (b["id"], False),
        (b["id"], True),
        (999, False),
        (None, False),
    ]
    assert "why it can't be fixed" in results["two.json"]["changes"][0]["message"]
    assert results["old.json"]["ok"] is False and "Not JSON" in results["old.json"]["message"]
    assert len(list((box / "done").glob("*-one.json"))) == 1

    mine = {x["id"]: x for x in kid.get("/api/problems").json()}
    assert (mine[a["id"]]["status"], mine[a["id"]]["answer"]) == ("working", "On it")
    assert mine[a["id"]]["history"][-1]["by"] is None
    assert (mine[b["id"]]["status"], mine[b["id"]]["answer"]) == ("wontfix", "None exist")
    assert [e for e, _ in heard[-2:]] == ["problem_progress", "problem_answered"]
    with SessionLocal() as db:
        assert problem_files.read_inbox(db) == 0


def test_problem_types_have_to_fit(app, ready, fakes):
    kid = person(app, ready)
    req = ask(kid, {"kind": "movie", "tmdb_id": 603})
    assert "doesn't fit a movie" in report(kid, {"type": "episodes", "request_id": req["id"]}, 422)["detail"]
    assert "doesn't fit a movie" in report(kid, {"type": "pages", "request_id": req["id"]}, 422)["detail"]
    assert "few words" in report(kid, {"type": "other", "request_id": req["id"]}, 422)["detail"]
    report(kid, {"type": "other", "request_id": req["id"], "note": "The ending is cut off"})
    assert report(kid, {"type": "wrong", "request_id": req["id"]})["type_label"] == "Wrong movie"
    types = {t["type"]: t for t in kid.get("/api/problems/types").json()}
    assert types["episodes"]["kinds"] == ["podcast", "tv"]
    assert types["other"]["kinds"] == [
        "book",
        "comic",
        "game",
        "magazine",
        "manga",
        "movie",
        "music",
        "podcast",
        "tv",
    ]
    assert types["other"]["note_needed"] and not types["wrong"]["note_needed"]
    # Each kind gets its own words; older apps read "label".
    assert types["play"]["labels"] == {
        "movie": "Won't play, or stops partway",
        "tv": "Won't play, or stops partway",
        "book": "Won't open",
        "comic": "Won't open",
        "game": "Won't start",
        "music": "Won't play, or stops partway",
        "manga": "Won't open",
        "magazine": "Won't open",
        "podcast": "Won't play, or stops partway",
    }
    assert types["play"]["label"] == "Won't play or open"
    assert [t for t, x in types.items() if "movie" in x["kinds"]] == [
        "sound",
        "audio",
        "subtitles",
        "picture",
        "play",
        "wrong",
        "other",
    ]
    assert [t for t, x in types.items() if "game" in x["kinds"]] == ["play", "wrong", "discs", "other"]


def test_reporting_anything_on_the_server(app, ready, fakes):
    fakes.arr.have_movie(603)
    fakes.arr.have_movie(604, has_file=False)
    fakes.arr.have_show(81189, {1: True})
    fakes.apps.have_book("gb-1", ebook=True)
    fakes.apps.have_game("1074", "n64")
    kid = person(app, ready)

    movie = report(kid, {"type": "picture", "kind": "movie", "tmdb_id": 603})
    assert (movie["title"], movie["year"], movie["request_id"]) == ("The Matrix", 1999, None)
    assert (
        "isn't on the server"
        in report(kid, {"type": "picture", "kind": "movie", "tmdb_id": 604}, 404)["detail"]
    )

    show = report(kid, {"type": "episodes", "kind": "tv", "tvdb_id": 81189, "season": 1, "note": "Ep 3"})
    assert (show["title"], show["note"], show["season"], show["where"]) == (
        "Breaking Bad",
        "Ep 3",
        1,
        "Season 1",
    )
    report(kid, {"type": "episodes", "kind": "tv", "tvdb_id": 121361}, 404)

    book = report(kid, {"type": "quality", "kind": "book", "provider": "google_books", "foreign_id": "gb-1"})
    assert book["title"] == "Hyperion"
    report(kid, {"type": "quality", "kind": "book", "provider": "google_books", "foreign_id": "gb-2"}, 404)

    game = report(
        kid,
        {
            "type": "wrong",
            "kind": "game",
            "provider": "igdb",
            "foreign_id": "1074",
            "platform": "n64",
            "note": "Bad dump",
        },
    )
    assert game["title"] == "Super Mario 64"
    report(
        kid,
        {
            "type": "wrong",
            "kind": "game",
            "provider": "igdb",
            "foreign_id": "1070",
            "platform": "snes",
            "note": "x",
        },
        404,
    )
    report(kid, {"type": "audio"}, 422)
    report(kid, {"type": "audio", "kind": "movie"}, 422)


def test_withdrawing_an_open_report(app, ready, fakes):
    fakes.arr.have_movie(603)
    kid = person(app, ready)
    p = report(kid, {"type": "subtitles", "kind": "movie", "tmdb_id": 603})
    other = person(app, ready, "sis")
    assert other.delete(f"/api/problems/{p['id']}").status_code == 404
    assert kid.delete(f"/api/problems/{p['id']}").status_code == 204
    assert kid.get("/api/problems").json() == []


def test_reports_need_the_app_connected(app, admin_client, fakes):
    kid = person(app, admin_client)
    r = kid.post("/api/problems", json={"type": "picture", "kind": "movie", "tmdb_id": 603})
    assert r.status_code == 503 and "isn't connected" in r.json()["detail"]


# --- where in it, and fixing through Radarr and Sonarr ------------------------------------


def now() -> str:
    return datetime.now(UTC).isoformat()


def test_saying_when_and_which_episode(app, ready, fakes):
    fakes.arr.have_movie(603)
    fakes.arr.have_show(81189, {1: True})
    fakes.apps.have_book("gb-1", ebook=True)
    kid = person(app, ready)
    movie = {"kind": "movie", "tmdb_id": 603}

    p = report(kid, {"type": "picture", **movie, "at": "1:12:30"})
    assert (p["at_time"], p["where"], p["season"]) == ("1:12:30", "At 1:12:30", None)
    assert report(kid, {"type": "sound", **movie, "at": "72:05"})["at_time"] == "1:12:05"
    assert report(kid, {"type": "subtitles", **movie, "at": " 12:30 ", "season": 2})["where"] == "At 12:30"
    book = {"kind": "book", "provider": "google_books", "foreign_id": "gb-1"}
    assert "only fits a movie" in report(kid, {"type": "pages", **book, "at": "1:00"}, 422)["detail"]

    show = {"kind": "tv", "tvdb_id": 81189}
    ep = report(kid, {"type": "sound", **show, "season": 1, "episode": 3, "at": "48:10"})
    assert ep["where"] == "Season 1, episode 3 at 48:10"
    assert "Which season" in report(kid, {"type": "sound", **show, "episode": 3}, 422)["detail"]
    # The same reason for another episode, or the whole season, is a new report.
    report(kid, {"type": "sound", **show, "season": 1, "episode": 4})
    assert report(kid, {"type": "sound", **show, "season": 1})["where"] == "Season 1"
    report(kid, {"type": "sound", **show, "season": 1}, 409)
    assert report(kid, {"type": "sound", **show})["where"] is None


def test_saying_when_in_words(app, ready, fakes):
    """Nothing typed in "When does it happen?" stops a report, and the words
    show everywhere a time does."""
    fakes.arr.have_movie(603)
    fakes.arr.have_show(81189, {1: True})
    kid = person(app, ready)
    show = {"kind": "tv", "tvdb_id": 81189, "season": 1, "episode": 1}
    movie = {"kind": "movie", "tmdb_id": 603}

    words = "Whole episode is out of sync"
    p = report(kid, {"type": "sound", **show, "at": words, "note": "0:01"})
    assert (p["at_time"], p["where"], p["note"]) == (words, f"Season 1, episode 1: {words}", "0:01")
    seen = next(r for r in ready.get("/api/problems").json() if r["id"] == p["id"])
    assert seen["where"] == f"Season 1, episode 1: {words}"
    alert = next(a for a in ready.get("/api/alerts").json()["alerts"] if a["event"] == "problem_new")
    assert f"Season 1, episode 1: {words}. 0:01" in alert["body"]
    folder = settings.data_dir / "reports"
    [kept] = [
        json.loads(x) for x in (folder / "problem-reports.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert (kept["id"], kept["where"]) == (p["id"], f"Season 1, episode 1: {words}")
    assert f"Season 1, episode 1: {words}" in (folder / "problem-reports.md").read_text(encoding="utf-8")

    # Not quite a time, odd spacing, several lines, and far too long.
    assert report(kid, {"type": "audio", **movie, "at": "12:61"})["where"] == "12:61"
    assert report(kid, {"type": "picture", **movie, "at": "  an  hour in "})["where"] == "an  hour in"
    assert report(kid, {"type": "subtitles", **movie, "at": "start\nand end"})["where"] == "start and end"
    assert report(kid, {"type": "sound", **movie, "at": "x" * 5000})["at_time"] == "x" * 200
    assert report(kid, {"type": "play", **movie, "at": "   "})["where"] is None


def test_an_older_database_keeps_the_words_whole(app, ready, fakes):
    """The time used to be a VARCHAR(16); longer words still fit there."""
    old = str(CreateTable(Problem.__table__).compile(engine)).replace(
        "at_time VARCHAR(200)", "at_time VARCHAR(16)"
    )
    assert "at_time VARCHAR(16)" in old
    Problem.__table__.drop(engine)
    with engine.begin() as conn:
        conn.execute(text(old))
        conn.exec_driver_sql("PRAGMA user_version = 0")
    init_db()
    fakes.arr.have_movie(603)
    words = "The whole movie is a second out of sync, all the way to the end"
    p = report(person(app, ready), {"type": "sound", "kind": "movie", "tmdb_id": 603, "at": words})
    assert (p["at_time"], p["where"]) == (words, words)


def test_the_episode_picker(app, ready, fakes):
    show = fakes.arr.have_show(81189, {1: True})
    fakes.arr.give_episodes(show, 1, 2)
    fakes.arr.give_episodes(show, 0, 1, files=False)
    kid = person(app, ready)
    got = kid.get("/api/problems/episodes", params={"tvdb_id": 81189}).json()
    assert [s["season"] for s in got] == [1, 0], "specials last"
    assert got[0]["episodes"] == [
        {"episode": 1, "title": "Episode 1", "has_file": True},
        {"episode": 2, "title": "Episode 2", "has_file": True},
    ]
    assert got[1]["episodes"][0]["has_file"] is False
    assert kid.get("/api/problems/episodes", params={"tvdb_id": 121361}).status_code == 404


def release(guid, title, *, quality="Bluray-1080p", rejected=False, **extra):
    return {
        "guid": guid,
        "indexerId": 2,
        "indexer": "Nyaa",
        "title": title,
        "quality": {"quality": {"id": 7, "name": quality}},
        "size": 9_000_000_000,
        "languages": [{"id": 1, "name": "English"}],
        "seeders": 40,
        "leechers": 2,
        "protocol": "torrent",
        "age": 12,
        "rejected": rejected,
        "rejections": ["Not an upgrade for existing movie file"] if rejected else [],
        **extra,
    }


def test_replacing_a_bad_movie_with_a_copy_the_admin_picks(app, ready, fakes, heard):
    movie = fakes.arr.have_movie(603)
    fakes.arr.give_movie_file(movie, "The.Matrix.1999.GERMAN.mkv")
    fakes.arr.imported("radarr", "dl-1", "The.Matrix.1999.GERMAN.1080p", movieId=movie["id"])
    kid = person(app, ready)
    p = report(kid, {"type": "audio", "kind": "movie", "tmdb_id": 603, "note": "German"})
    assert p["can_fix"] == {"replace": True, "search": True, "why": None}

    files = ready.get(f"/api/problems/{p['id']}/files").json()
    assert files == {"files": ["The.Matrix.1999.GERMAN.mkv"], "missing_only": False, "choices": []}
    assert kid.get(f"/api/problems/{p['id']}/files").status_code == 403
    assert kid.get(f"/api/problems/{p['id']}/releases").status_code == 403

    fakes.arr.releases = [
        release("g-same", "The.Matrix.1999.GERMAN.1080p", rejected=True),
        release(
            "g-good", "The.Matrix.1999.1080p.English", languages=[{"name": "English"}, {"name": "French"}]
        ),
    ]
    shown = ready.get(f"/api/problems/{p['id']}/releases").json()
    assert [r["guid"] for r in shown] == ["g-good", "g-same"], "the ones Radarr would turn down go last"
    assert shown[0] | {"guid": None} == {
        "guid": None,
        "indexer_id": 2,
        "indexer": "Nyaa",
        "title": "The.Matrix.1999.1080p.English",
        "quality": "Bluray-1080p",
        "size": 9_000_000_000,
        "languages": ["English", "French"],
        "seeders": 40,
        "leechers": 2,
        "protocol": "torrent",
        "age_days": 12,
        "full_season": False,
        "discography": False,
        "rejected": False,
        "rejections": [],
    }
    assert shown[1]["rejections"] == ["Not an upgrade for existing movie file"]
    assert ("radarr", "/release", {"movieId": str(movie["id"])}) in fakes.arr.queries

    # A release Radarr no longer has: nothing is blocked or deleted.
    r = ready.post(f"/api/problems/{p['id']}/replace", json={"guid": "g-gone", "indexer_id": 2})
    assert r.status_code == 502
    assert movie["hasFile"] and fakes.arr.posts("radarr", "/history/failed/1") == []

    r = ready.post(f"/api/problems/{p['id']}/replace", json={"guid": "g-good", "indexer_id": 2})
    assert r.status_code == 200, r.text
    fixing = r.json()
    assert (fixing["status"], fixing["fix"], fixing["answer"]) == (
        "working",
        "replace",
        "Downloading a new copy.",
    )
    assert heard[-1][0] == "problem_progress", "the person hears it's in progress"
    assert fixing["fix_detail"] == (
        "Downloading The.Matrix.1999.1080p.English. Blocked The.Matrix.1999.GERMAN.1080p. "
        "Deleted The.Matrix.1999.GERMAN.mkv"
    )
    assert fakes.arr.posts("radarr", "/release")[-1] == {"guid": "g-good", "indexerId": 2}
    assert fakes.arr.posts("radarr", "/history/failed/1") == [{}], "the grab behind the bad copy is blocked"
    assert movie["hasFile"] is False
    assert (
        kid.post(f"/api/problems/{p['id']}/replace", json={"guid": "g", "indexer_id": 2}).status_code == 403
    )

    # Closes by itself once the new copy is in, and tells the person.
    assert check(ready)["fixed"] == 0
    assert kid.get("/api/problems").json()[0]["status"] == "working"
    fakes.arr.give_movie_file(movie, "The.Matrix.1999.1080p.English.mkv", added=now())
    assert check(ready)["fixed"] == 1
    done = kid.get("/api/problems").json()[0]
    assert (done["status"], done["answer"], done["resolved_by"]) == (
        "resolved",
        "A new copy is on the server.",
        "Boss",
    )
    assert heard[-1][0] == "problem_answered"
    assert check(ready)["fixed"] == 0


def test_searching_again_for_a_season(app, ready, fakes, heard):
    show = fakes.arr.have_show(81189, {1: True})
    eps = fakes.arr.give_episodes(show, 1, 3)
    for e in eps:
        fakes.arr.imported(
            "sonarr",
            "dl-s1",
            "Breaking.Bad.S01.GERMAN",
            seriesId=show["id"],
            seasonNumber=1,
            episodeId=e["id"],
        )
    kid = person(app, ready)
    p = report(kid, {"type": "audio", "kind": "tv", "tvdb_id": 81189, "season": 1})
    assert ready.get(f"/api/problems/{p['id']}/files").json()["files"] == [
        "S01E01.mkv",
        "S01E02.mkv",
        "S01E03.mkv",
    ]
    fakes.arr.releases = [release("g-s1", "Breaking.Bad.S01.1080p", fullSeason=True)]
    assert ready.get(f"/api/problems/{p['id']}/releases").json()[0]["full_season"] is True
    assert ("sonarr", "/release", {"seriesId": str(show["id"]), "seasonNumber": "1"}) in fakes.arr.queries

    r = ready.post(f"/api/problems/{p['id']}/search")
    assert r.status_code == 200, r.text
    assert r.json()["fix_detail"] == (
        "Blocked Breaking.Bad.S01.GERMAN. Deleted S01E01.mkv. Deleted S01E02.mkv. Deleted S01E03.mkv. "
        "Searching for a new copy"
    )
    assert len([c for c in fakes.arr.calls if c[2].startswith("/history/failed/")]) == 1, (
        "one pack, one block"
    )
    assert (
        "sonarr",
        {"name": "SeasonSearch", "seriesId": show["id"], "seasonNumber": 1},
    ) in fakes.arr.commands
    assert fakes.arr.episode_files[show["id"]] == []

    # Two of three back: still open. All three: closed.
    def arrive(e):
        e.update(hasFile=True, episodeFileId=e["id"] + 50)
        fakes.arr.episode_files[show["id"]].append(
            {"id": e["id"] + 50, "relativePath": "new.mkv", "dateAdded": now()}
        )

    for e in fakes.arr.episodes[show["id"]][:2]:
        arrive(e)
    assert check(ready)["fixed"] == 0
    arrive(fakes.arr.episodes[show["id"]][2])
    assert check(ready)["fixed"] == 1
    assert kid.get("/api/problems").json()[0]["status"] == "resolved"


def test_one_episode_and_missing_episodes(app, ready, fakes):
    show = fakes.arr.have_show(81189, {1: True, 2: False})
    eps = fakes.arr.give_episodes(show, 1, 3)
    fakes.arr.give_episodes(show, 2, 2, files=False)
    kid = person(app, ready)

    one = report(kid, {"type": "picture", "kind": "tv", "tvdb_id": 81189, "season": 1, "episode": 2})
    ready.get(f"/api/problems/{one['id']}/releases")
    assert ("sonarr", "/release", {"episodeId": str(eps[1]["id"])}) in fakes.arr.queries
    r = ready.post(f"/api/problems/{one['id']}/search")
    assert r.json()["fix_detail"] == "Deleted S01E02.mkv. Searching for a new copy", (
        "no history: nothing to block"
    )
    assert ("sonarr", {"name": "EpisodeSearch", "episodeIds": [eps[1]["id"]]}) in fakes.arr.commands
    assert len(fakes.arr.episode_files[show["id"]]) == 2

    gone = report(kid, {"type": "episodes", "kind": "tv", "tvdb_id": 81189, "season": 2})
    assert ready.get(f"/api/problems/{gone['id']}/files").json() == {
        "files": [],
        "missing_only": True,
        "choices": [],
    }
    r = ready.post(f"/api/problems/{gone['id']}/search")
    assert r.json()["fix_detail"] == "Searching for a new copy"
    for e in fakes.arr.episodes[show["id"]]:
        if e["seasonNumber"] == 2:
            e.update(hasFile=True, episodeFileId=e["id"])
            fakes.arr.episode_files[show["id"]].append(
                {"id": e["id"], "relativePath": "x.mkv", "dateAdded": now()}
            )
    assert check(ready)["fixed"] == 1
    assert [x["status"] for x in kid.get("/api/problems").json() if x["id"] == gone["id"]] == ["resolved"]


def test_what_can_be_fixed_from_here(app, ready, fakes):
    fakes.arr.have_show(81189, {1: True})
    fakes.apps.have_book("gb-1", ebook=True)
    kid = person(app, ready)
    whole = report(kid, {"type": "sound", "kind": "tv", "tvdb_id": 81189})
    assert whole["can_fix"] == {"replace": False, "search": False, "why": "It doesn't say which season."}
    r = ready.post(f"/api/problems/{whole['id']}/search")
    assert r.status_code == 422 and "which season" in r.json()["detail"]

    book = report(kid, {"type": "pages", "kind": "book", "provider": "google_books", "foreign_id": "gb-1"})
    assert book["can_fix"] == {"replace": False, "search": True, "why": None}
    assert ready.post(f"/api/problems/{book['id']}/replace", json=PICK).status_code == 422
    assert kid.post(f"/api/problems/{book['id']}/search").status_code == 403

    season = report(kid, {"type": "sound", "kind": "tv", "tvdb_id": 81189, "season": 7})
    assert "no season 7" in ready.post(f"/api/problems/{season['id']}/search").json()["detail"]
    fakes.arr.down = True
    assert ready.get(f"/api/problems/{season['id']}/releases").status_code == 502

    # Answered reports have no buttons.
    ready.post(f"/api/problems/{book['id']}/answer", json={"answer": "Fixed"})
    mine = {x["id"]: x for x in kid.get("/api/problems").json()}
    assert mine[book["id"]]["can_fix"]["search"] is False


PICK = {"guid": "g", "indexer_id": 1}


def test_searching_again_for_a_book(app, ready, fakes, heard):
    b = fakes.apps.have_book("gb-1", ebook=True, audiobook=True)
    fakes.apps.book_files[b["id"]] = [
        {"format": "ebook", "name": "Hyperion.epub", "release": "Hyperion (retail epub)"},
        {"format": "audiobook", "name": "Hyperion (audio)"},
    ]
    kid = person(app, ready)
    book = report(kid, {"type": "pages", "kind": "book", "provider": "google_books", "foreign_id": "gb-1"})
    got = ready.get(f"/api/problems/{book['id']}/files").json()
    assert got["files"] == ["Hyperion.epub", "Hyperion (audio)"] and got["missing_only"] is False
    assert got["choices"] == [
        {"part": "ebook", "label": "Ebook", "files": ["Hyperion.epub"]},
        {"part": "audiobook", "label": "Audiobook", "files": ["Hyperion (audio)"]},
    ]
    r = ready.post(f"/api/problems/{book['id']}/search")
    assert r.status_code == 422 and r.json()["detail"] == "Which copy: the ebook or the audiobook?"
    r = ready.post(f"/api/problems/{book['id']}/search", json={"part": "ebook"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["fix"] == "search" and out["status"] == "working"
    assert out["fix_detail"] == (
        "Blocked Hyperion (retail epub). Deleted Hyperion.epub. Searching for a new copy"
    )
    assert out["can_fix"]["search"] is True
    sent = fakes.apps.sent("bindarr", "POST", f"/books/{b['id']}/search-again")
    assert [body for body, _ in sent] == [{"format": "ebook", "reason": "Pages or chapters missing"}]

    # Not yet: only the audiobook is there.
    assert check(ready)["fixed"] == 0
    fakes.apps.book_files[b["id"]].append({"format": "ebook", "name": "Hyperion (better).epub"})
    assert check(ready)["fixed"] == 1
    done = next(x for x in kid.get("/api/problems").json() if x["id"] == book["id"])
    assert done["status"] == "resolved" and done["answer"] == "A new copy is on the server."
    assert [e for e, _ in heard].count("problem_answered") == 1


def test_searching_again_for_a_comic_issue_and_a_game(app, ready, fakes):
    b2 = fakes.apps.have_book("gb-2", ebook=True)
    fakes.apps.book_files[b2["id"]] = []
    g = fakes.apps.have_game("1074", "n64")
    fakes.apps.game_files[g["id"]] = [
        {"name": "Mario (Disc 1).z64", "release": "Mario (USA)"},
        {"name": "Mario (Disc 2).z64", "release": "Mario (USA)"},
    ]
    kid = person(app, ready)
    game = report(
        kid, {"type": "discs", "kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"}
    )
    assert game["can_fix"] == {"replace": False, "search": True, "why": None}
    got = ready.get(f"/api/problems/{game['id']}/files").json()
    assert got == {
        "files": ["Mario (Disc 1).z64", "Mario (Disc 2).z64"],
        "missing_only": False,
        "choices": [],
    }
    out = ready.post(f"/api/problems/{game['id']}/search").json()
    assert out["fix_detail"] == (
        "Blocked Mario (USA). Deleted Mario (Disc 1).z64 and Mario (Disc 2).z64. Searching for a new copy"
    )
    sent = fakes.apps.sent("arcadarr", "POST", f"/games/{g['id']}/search-again")
    assert [body for body, _ in sent] == [{"reason": "Missing discs"}]
    assert ready.get(f"/api/problems/{game['id']}/files").status_code == 404
    fakes.apps.game_files[g["id"]].append({"name": "Mario.z64"})
    assert check(ready)["fixed"] == 1

    # Nothing left to take out: say so.
    ebook = report(kid, {"type": "quality", "kind": "book", "provider": "google_books", "foreign_id": "gb-2"})
    r = ready.post(f"/api/problems/{ebook['id']}/search")
    assert r.status_code == 404 and r.json()["detail"] == "Bindarr has no copy of it any more."


def test_a_read_only_game_library_says_to_replace_it_by_hand(app, ready, fakes):
    g = fakes.apps.have_game("1074", "n64")
    fakes.apps.game_files[g["id"]] = [{"name": "Mario.z64", "release": "Mario (USA)"}]
    fakes.apps.games_read_only = True
    kid = person(app, ready)
    game = report(
        kid, {"type": "play", "kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"}
    )
    words = (
        "Arcadarr can't change the game library (it's read-only). Replace the file yourself, then Mark fixed."
    )
    r = ready.get(f"/api/problems/{game['id']}/files")
    assert r.status_code == 409 and r.json()["detail"] == words
    r = ready.post(f"/api/problems/{game['id']}/search")
    assert r.status_code == 409 and r.json()["detail"] == words
    assert fakes.apps.sent("arcadarr", "POST", f"/games/{g['id']}/search-again") == []
    assert ready.get("/api/problems").json()[0]["fix"] is None


def test_an_older_bindarr_says_it_needs_an_update(app, ready, fakes):
    fakes.apps.have_book("gb-1", ebook=True)
    fakes.apps.no_search_again = True
    kid = person(app, ready)
    book = report(kid, {"type": "play", "kind": "book", "provider": "google_books", "foreign_id": "gb-1"})
    r = ready.get(f"/api/problems/{book['id']}/files")
    assert r.status_code == 502 and r.json()["detail"] == "Bindarr needs an update to search again from here."
    r = ready.post(f"/api/problems/{book['id']}/search")
    assert r.status_code == 502 and "needs an update" in r.json()["detail"]
