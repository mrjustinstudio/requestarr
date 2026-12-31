"""The Status section: health, timers, the new-version check and admin keys."""

import httpx
import pytest

from requestarr import migrations
from requestarr.api import system as system_api
from requestarr.services import jobs, updates
from requestarr.services.media import MediaError
from requestarr.services.words import say

from .conftest import client_for, make_user, sign_in

# --- health and status -------------------------------------------------------------


def test_health_says_ok_and_the_version_only(client):
    r = client.get("/api/system/health")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"ok", "version"} and body["ok"] is True


def test_health_fails_when_the_database_cant_be_read(client, monkeypatch):
    def broken():
        raise RuntimeError("disk gone")

    monkeypatch.setattr(system_api, "SessionLocal", broken)
    r = client.get("/api/system/health")
    assert r.status_code == 503 and r.json()["ok"] is False


def test_status_for_admins(app, admin_client):
    r = admin_client.get("/api/system/info")
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["schema_version"] == migrations.SCHEMA_VERSION
    assert info["database_bytes"] > 0 and info["version"]
    assert info["last_backup"] is None or "name" in info["last_backup"]
    keys = [j["key"] for j in info["jobs"]]
    assert keys == [
        "requests",
        "discover",
        "live",
        "library",
        "people",
        "watched",
        "along",
        "reports",
        "backup",
        "events",
        "sign_ins",
        "subtitles",
        "update",
    ]
    by_key = {j["key"]: j for j in info["jobs"]}
    # Tests turn these off.
    assert by_key["backup"]["on"] is False and by_key["discover"]["on"] is False
    assert by_key["events"]["on"] is False
    assert by_key["sign_ins"]["on"] is False
    assert info["update"]["current"] == info["version"]
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    assert kid.get("/api/system/info").status_code == 403
    assert kid.post("/api/system/jobs/requests/run").status_code == 403


def test_run_a_timer_now(app, admin_client, monkeypatch):
    ran = []
    monkeypatch.setattr(jobs.JOBS["reports"], "run", lambda: ran.append(1))
    assert admin_client.post("/api/system/jobs/nothing/run").status_code == 404
    assert jobs.run_job(jobs.JOBS["reports"]) is True
    assert ran == [1]
    job = next(j for j in admin_client.get("/api/system/info").json()["jobs"] if j["key"] == "reports")
    assert job["last_ok"] is True and job["last_start"] and job["last_end"]
    assert admin_client.post("/api/system/jobs/reports/run").status_code == 202


def test_a_failing_timer_says_what_went_wrong(app, admin_client, monkeypatch):
    def boom():
        raise RuntimeError("Sonarr took too long")

    monkeypatch.setattr(jobs.JOBS["requests"], "run", boom)
    jobs.run_job(jobs.JOBS["requests"])
    job = next(j for j in admin_client.get("/api/system/info").json()["jobs"] if j["key"] == "requests")
    assert job["last_ok"] is False and job["last_error"] == "Sonarr took too long"


def test_a_timers_error_reads_in_each_readers_language(app, admin_client, monkeypatch):
    # The timer runs in the background; its error keeps its words and is put
    # into the language of whoever opens System > Tasks.
    def boom():
        raise MediaError(say("Plex isn't set up."), 409)

    monkeypatch.setattr(jobs.JOBS["requests"], "run", boom)
    jobs.run_job(jobs.JOBS["requests"])

    def error(lang):
        info = admin_client.get("/api/system/info", headers={"Accept-Language": lang}).json()
        return next(j for j in info["jobs"] if j["key"] == "requests")["last_error"]

    assert error("de") == "Plex ist nicht eingerichtet."
    assert error("en") == "Plex isn't set up."


# --- new version -------------------------------------------------------------------


@pytest.fixture
def github(monkeypatch):
    calls = []
    answer = {"status": 200, "json": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if answer.get("error"):
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(answer["status"], json=answer["json"])

    monkeypatch.setattr(updates, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(updates, "__version__", "0.9.0")
    return calls, answer


def release(tag, **extra):
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/mrjustinstudio/requestarr/releases/tag/{tag}",
        "published_at": "2027-01-05T12:00:00Z",
        "prerelease": False,
        "draft": False,
        **extra,
    }


def test_a_newer_release_shows_for_admins(app, admin_client, github):
    calls, answer = github
    answer["json"] = [release("v1.0.0")]
    state = admin_client.post("/api/system/update/check").json()
    assert state["newer"] is True and state["latest"]["version"] == "1.0.0"
    assert state["latest"]["url"].endswith("/v1.0.0")
    assert admin_client.get("/api/system/update").json()["newer"] is True
    # Only GitHub's address, no sign-in, nothing about this server.
    req = calls[0]
    assert str(req.url) == updates.URL
    assert "authorization" not in req.headers and req.content == b""
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    assert sign_in(app, "kid", "first password 1").get("/api/system/update").status_code == 403


@pytest.mark.parametrize(
    "answer_json",
    [
        [release("v1.0.0-beta.1")],
        [release("v1.0.0", prerelease=True)],
        [release("v1.0.0", draft=True)],
        [release("nightly")],
    ],
)
def test_a_full_release_never_hears_of_test_versions(app, admin_client, github, answer_json):
    _, answer = github
    answer["json"] = answer_json
    state = admin_client.post("/api/system/update/check").json()
    assert state["newer"] is False and state["latest"] is None


def test_same_or_older_isnt_newer(app, admin_client, github):
    _, answer = github
    for tag in ("v0.9.0", "0.8.5"):
        answer["json"] = [release(tag)]
        assert admin_client.post("/api/system/update/check").json()["newer"] is False


def test_updates_lists_every_release_with_its_notes(app, admin_client, github):
    _, answer = github
    answer["json"] = [
        release("v0.9.0", body="## Added\n- Requests"),
        release("v1.1.0-beta.1", body="not this one"),
        release("v1.0.0", body="**New:** Restart"),
        release("v0.8.0", draft=True),
        release("v1.0.0", body="a repeat"),
        "not a release",
    ]
    admin_client.post("/api/system/update/check")
    page = admin_client.get("/api/system/updates").json()
    assert [r["version"] for r in page["releases"]] == ["1.0.0", "0.9.0"]
    newest, mine = page["releases"]
    assert newest["newer"] is True and newest["running"] is False and newest["notes"] == "**New:** Restart"
    assert mine["running"] is True and mine["notes"].startswith("## Added")
    assert page["latest"]["version"] == "1.0.0" and "notes" not in page["latest"]
    # The banner's answer stays small.
    assert "releases" not in admin_client.get("/api/system/update").json()
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    assert sign_in(app, "kid", "first password 1").get("/api/system/updates").status_code == 403


def test_updates_is_empty_while_the_check_is_off(app, admin_client, github):
    _, answer = github
    answer["json"] = [release("v1.0.0")]
    admin_client.post("/api/system/update/check")
    admin_client.put("/api/system/update", json={"on": False})
    assert admin_client.get("/api/system/updates").json()["releases"] == []


def test_a_failed_check_says_why_and_keeps_the_list(app, admin_client, github):
    _, answer = github
    answer["json"] = [release("v1.0.0")]
    admin_client.post("/api/system/update/check")
    answer["error"] = True
    state = admin_client.post("/api/system/update/check").json()
    assert state["problem"] == "ConnectError" and state["tried_at"] >= state["checked_at"]
    assert [r["version"] for r in admin_client.get("/api/system/updates").json()["releases"]] == ["1.0.0"]
    answer.pop("error")
    assert admin_client.post("/api/system/update/check").json()["problem"] is None


def test_notes_are_cut_to_a_size(app, admin_client, github):
    _, answer = github
    answer["json"] = [release("v1.0.0", body="x" * (updates.NOTES_MAX + 50))]
    admin_client.post("/api/system/update/check")
    assert len(admin_client.get("/api/system/updates").json()["releases"][0]["notes"]) == updates.NOTES_MAX


# --- health checks and the System count --------------------------------------------


def test_status_has_health_checks_and_about(app, admin_client):
    info = admin_client.get("/api/system/info").json()
    by_key = {c["key"]: c for c in info["checks"]}
    assert list(by_key) == ["database", "data_folder", "space", "backups", "tasks"]
    assert by_key["database"]["ok"] is True and "SQLite" in by_key["database"]["detail"]
    assert by_key["data_folder"]["ok"] is True and by_key["data_folder"]["fix"] is None
    about = info["about"]
    assert about["version"] == info["version"] and about["schema_version"] == migrations.SCHEMA_VERSION
    assert about["runtime"].startswith("Python ") and about["data_dir"]


def test_a_failed_task_counts_on_the_system_link(app, admin_client, monkeypatch):
    assert admin_client.get("/api/system/badge").json() == {"problems": 0, "update": False, "count": 0}

    def boom():
        raise RuntimeError("Sonarr took too long")

    monkeypatch.setattr(jobs.JOBS["requests"], "run", boom)
    jobs.run_job(jobs.JOBS["requests"])
    badge = admin_client.get("/api/system/badge").json()
    assert badge["problems"] == 1 and badge["count"] == 1
    tasks = next(c for c in admin_client.get("/api/system/info").json()["checks"] if c["key"] == "tasks")
    assert tasks["ok"] is False and tasks["fix"] == "tasks" and jobs.JOBS["requests"].label in tasks["detail"]
    monkeypatch.setattr(jobs.JOBS["requests"], "run", lambda: None)
    jobs.run_job(jobs.JOBS["requests"])
    assert admin_client.get("/api/system/badge").json()["count"] == 0


def test_a_newer_version_counts_on_the_system_link(app, admin_client, github):
    _, answer = github
    answer["json"] = [release("v1.0.0")]
    admin_client.post("/api/system/update/check")
    assert admin_client.get("/api/system/badge").json() == {"problems": 0, "update": True, "count": 1}


def test_low_space_and_no_backup_are_problems(app, admin_client, monkeypatch):
    from collections import namedtuple
    from datetime import timedelta

    from requestarr.services import backups, health

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(health.shutil, "disk_usage", lambda _: usage(10, 9, 200 * 1024**2))
    monkeypatch.setattr(health.settings, "timers_on", True)
    monkeypatch.setattr(backups, "get_settings", lambda db: {"daily": True, "keep": 7})
    monkeypatch.setattr(backups, "listing", lambda: [])
    monkeypatch.setattr(health, "STARTED_AT", health.STARTED_AT - timedelta(days=1))
    by_key = {c["key"]: c for c in health.checks()}
    assert by_key["space"]["ok"] is False and "0.2 GB" in by_key["space"]["detail"]
    assert by_key["space"]["fix"] == "install"
    assert by_key["backups"]["ok"] is False and by_key["backups"]["fix"] == "backup"
    assert admin_client.get("/api/system/badge").json()["problems"] == 2


def test_the_backups_check_goes_by_when_each_was_made(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from requestarr.services import backups, health

    now = datetime.now(UTC)
    monkeypatch.setattr(health.settings, "timers_on", True)
    monkeypatch.setattr(backups, "get_settings", lambda db: {"daily": True, "keep": 7})
    # The newest name is an upload made elsewhere long ago; a daily one is from today,
    # with a time that has no zone; a broken one doesn't count.
    monkeypatch.setattr(
        backups,
        "listing",
        lambda: [
            {"name": "c", "made_at": (now - timedelta(days=30)).isoformat()},
            {"name": "b", "made_at": (now - timedelta(hours=3)).replace(tzinfo=None).isoformat()},
            {"name": "a", "made_at": now.isoformat(), "broken": True},
            {"name": "z", "made_at": "not a time"},
            {"name": "y", "made_at": None},
        ],
    )
    check = health._backups(now)
    assert check["ok"] is True, check
    monkeypatch.setattr(
        backups, "listing", lambda: [{"name": "c", "made_at": (now - timedelta(days=5)).isoformat()}]
    )
    check = health._backups(now)
    assert check["ok"] is False and "5" in check["detail"]
    # Without timers no daily backup is made, so none is missed.
    monkeypatch.setattr(health.settings, "timers_on", False)
    assert health._backups(now)["ok"] is True


def test_sqlites_whole_check_is_kept_ten_minutes(app, admin_client, monkeypatch):
    from requestarr.services import health

    asked = []
    monkeypatch.setattr(health, "_deep", {"at": None, "answer": None})
    from sqlalchemy.orm import Session

    original = Session.execute

    def counting(self, statement, *a, **k):
        if "quick_check" in str(statement):
            asked.append(1)
        return original(self, statement, *a, **k)

    monkeypatch.setattr(Session, "execute", counting)
    admin_client.get("/api/system/info")
    admin_client.get("/api/system/info")
    assert asked == [1]
    # Tasks leaves the checks out.
    assert admin_client.get("/api/system/info?checks=false").json()["checks"] is None


def test_task_names_come_in_the_readers_language(app, admin_client):
    jobs_de = admin_client.get("/api/system/info", headers={"Accept-Language": "de"}).json()["jobs"]
    assert {j["key"]: j["label"] for j in jobs_de}["requests"] == "Anfragen prüfen"
    jobs_en = admin_client.get("/api/system/info").json()["jobs"]
    assert {j["key"]: j["label"] for j in jobs_en}["requests"] == "Check requests"


def test_a_pre_release_server_hears_about_the_full_release(app, admin_client, github, monkeypatch):
    _, answer = github
    monkeypatch.setattr(updates, "__version__", "1.0.0-beta.2")
    answer["json"] = [release("v1.0.0"), release("v0.9.0")]
    assert admin_client.post("/api/system/update/check").json()["newer"] is True
    page = admin_client.get("/api/system/updates").json()
    assert [(r["version"], r["running"], r["newer"]) for r in page["releases"]] == [
        ("1.0.0", False, True),
        ("0.9.0", False, False),
    ]
    monkeypatch.setattr(updates, "__version__", "1.0.0")
    page = admin_client.get("/api/system/updates").json()
    assert page["releases"][0]["running"] is True and page["newer"] is False


def test_pips_beta_number_is_shown_as_the_tag_and_never_offers_an_older_release(
    app, admin_client, github, monkeypatch
):
    """pip writes 0.10.0-beta.1 as 0.10.0b1: Requestarr says it the tag's
    way, so a beta of 0.10.0 isn't offered 0.9.1, and is offered 0.10.0."""
    from requestarr import __version__, _tag_form

    assert _tag_form("0.10.0b1") == "0.10.0-beta.1"
    assert _tag_form("1.2.0rc2") == "1.2.0-rc.2"
    assert _tag_form("0.10.0") == "0.10.0"
    assert "b" not in __version__.split("-")[0]
    _, answer = github
    monkeypatch.setattr(updates, "__version__", _tag_form("0.10.0b1"))
    answer["json"] = [release("v0.9.1"), release("v0.9.0")]
    assert admin_client.post("/api/system/update/check").json()["newer"] is False
    answer["json"] = [release("v0.10.0"), release("v0.9.1")]
    assert admin_client.post("/api/system/update/check").json()["newer"] is True


def test_right_after_an_upgrade_the_list_is_fetched_at_once(app, admin_client, github):
    calls, answer = github
    answer["json"] = [release("v1.0.0")]
    # What an older Requestarr saved: a recent answer, but no list of releases.
    from requestarr.db import SessionLocal

    with SessionLocal() as db:
        updates._write(
            db,
            updates._LATEST_KEY,
            {"latest": None, "checked_at": updates.datetime.now(updates.UTC).isoformat()},
        )
        db.commit()
    updates.check_now()
    assert len(calls) == 1
    assert [r["version"] for r in admin_client.get("/api/system/updates").json()["releases"]] == ["1.0.0"]
    updates.check_now()
    assert len(calls) == 1  # once the list is there, once a day again


@pytest.mark.parametrize("kept", [[{"version": "0.9.0", "url": updates.RELEASES, "notes": ""}], []])
def test_a_list_from_before_test_versions_were_kept_is_fetched_again(app, admin_client, github, kept):
    calls, answer = github
    answer["json"] = [release("v1.0.0")]
    from requestarr.db import SessionLocal

    now = updates.datetime.now(updates.UTC).isoformat()
    with SessionLocal() as db:
        updates._write(db, updates._LATEST_KEY, {"latest": None, "checked_at": now})
        updates._write(db, updates._RELEASES_KEY, kept)
        db.commit()
    updates.check_now()
    assert len(calls) == 1
    updates.check_now()
    assert len(calls) == 1  # saved the new way now: once a day again


def test_a_beta_is_offered_the_next_beta(app, admin_client, github, monkeypatch):
    _, answer = github
    monkeypatch.setattr(updates, "__version__", "0.10.0-beta.1")
    answer["json"] = [
        release("v0.10.0-beta.2", prerelease=True),
        release("v0.10.0-beta.1"),
        release("v0.9.1"),
    ]
    state = admin_client.post("/api/system/update/check").json()
    assert state["newer"] is True and state["latest"]["version"] == "0.10.0-beta.2"
    page = admin_client.get("/api/system/updates").json()
    assert [(r["version"], r["running"], r["newer"], r["prerelease"]) for r in page["releases"]] == [
        ("0.10.0-beta.2", False, True, True),
        ("0.10.0-beta.1", True, False, True),
        ("0.9.1", False, False, False),
    ]


def test_a_beta_is_offered_the_full_release_when_that_is_newest(app, admin_client, github, monkeypatch):
    _, answer = github
    monkeypatch.setattr(updates, "__version__", "0.10.0-beta.2")
    answer["json"] = [release("v0.10.0"), release("v0.10.0-beta.2"), release("v0.10.0-beta.1")]
    state = admin_client.post("/api/system/update/check").json()
    assert state["newer"] is True and state["latest"]["version"] == "0.10.0"
    # The next minor's beta is newer still, so that's the one offered.
    answer["json"] = [release("v0.11.0-beta.1"), release("v0.10.0")]
    state = admin_client.post("/api/system/update/check").json()
    assert state["latest"]["version"] == "0.11.0-beta.1" and state["newer"] is True


def test_on_a_full_release_test_versions_are_neither_offered_nor_listed(
    app, admin_client, github, monkeypatch
):
    _, answer = github
    monkeypatch.setattr(updates, "__version__", "0.10.0")
    answer["json"] = [
        release("v0.11.0-beta.1", prerelease=True),
        release("v0.10.0"),
        release("v0.10.0-beta.1"),
    ]
    state = admin_client.post("/api/system/update/check").json()
    assert state["newer"] is False and state["latest"]["version"] == "0.10.0"
    page = admin_client.get("/api/system/updates").json()
    assert [(r["version"], r["running"]) for r in page["releases"]] == [("0.10.0", True)]
    # Moving to the beta needs no new check: the newest of all was kept.
    monkeypatch.setattr(updates, "__version__", "0.11.0-beta.1")
    state = admin_client.get("/api/system/update").json()
    assert state["latest"]["version"] == "0.11.0-beta.1" and state["newer"] is False
    page = admin_client.get("/api/system/updates").json()
    assert [(r["version"], r["running"]) for r in page["releases"]] == [
        ("0.11.0-beta.1", True),
        ("0.10.0", False),
        ("0.10.0-beta.1", False),
    ]


def test_only_admins_see_the_count(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    assert sign_in(app, "kid", "first password 1").get("/api/system/badge").status_code == 403
    assert client_for(app).get("/api/system/badge").status_code == 401


def test_offline_is_quiet(app, admin_client, github):
    _, answer = github
    answer["json"] = [release("v1.0.0")]
    admin_client.post("/api/system/update/check")
    answer["error"] = True
    r = admin_client.post("/api/system/update/check")
    assert r.status_code == 200
    assert r.json()["newer"] is True  # the last answer stays


def test_no_releases_yet(app, admin_client, github):
    _, answer = github
    answer["status"], answer["json"] = 404, {"message": "Not Found"}
    assert admin_client.post("/api/system/update/check").json()["latest"] is None


def test_turned_off_asks_nothing(app, admin_client, github):
    calls, answer = github
    answer["json"] = [release("v1.0.0")]
    assert admin_client.put("/api/system/update", json={"on": False}).json()["on"] is False
    assert admin_client.post("/api/system/update/check").json()["newer"] is False
    assert calls == []
    admin_client.put("/api/system/update", json={"on": True})
    assert admin_client.post("/api/system/update/check").json()["newer"] is True


def test_once_a_day_unless_asked(app, admin_client, github):
    calls, answer = github
    answer["json"] = [release("v1.0.0")]
    updates.check_now()
    updates.check_now()
    assert len(calls) == 1
    updates.check_now(force=True)
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("v1.2.3", (1, 2, 3, 1, ())),
        ("1.2.3", (1, 2, 3, 1, ())),
        ("0.9.0+local", (0, 9, 0, 1, ())),
        ("1.0.0-rc.1", (1, 0, 0, 0, ((1, 0, "rc"), (0, 1, "")))),
        ("", None),
        ("nightly", None),
        ("1.0", None),
        ("1.0.0-", None),
        ("1.0.0-beta-2", (1, 0, 0, 0, ((1, 0, "beta-2"),))),
    ],
)
def test_version_numbers(text, key):
    assert updates.order(text) == key


def test_versions_sort_the_way_semver_says():
    # semver.org's own example, then the next patch.
    ordered = [
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.beta",
        "1.0.0-beta",
        "1.0.0-beta.2",
        "1.0.0-beta.11",
        "1.0.0-rc.1",
        "1.0.0",
        "1.0.1",
    ]
    assert sorted(reversed(ordered), key=updates.order) == ordered
    assert updates.is_test(updates.order("1.0.0-beta.2")) and not updates.is_test(updates.order("1.0.0"))


# --- admin keys --------------------------------------------------------------------


def _key(admin, scope="admin", name="Dashboard"):
    r = admin.post("/api/settings/apps", json={"name": name, "scope": scope})
    assert r.status_code == 201, r.text
    return r.json()


def test_admin_keys_act_as_their_admin(app, admin_client):
    made = _key(admin_client)
    assert made["scope"] == "admin" and made["acts_as"] == "Boss"
    listed = admin_client.get("/api/settings/apps").json()
    assert listed[0]["scope"] == "admin" and "key" not in listed[0]
    script = client_for(app)
    h = {"X-Api-Key": made["key"]}
    assert script.get("/api/requests", headers=h).status_code == 200
    assert script.get("/api/users", headers=h).status_code == 200
    assert script.get("/api/system/info", headers=h).status_code == 200
    assert script.get("/api/auth/status", headers=h).json()["user"]["username"] == "Boss"


def test_app_keys_still_open_only_the_service_routes(app, admin_client):
    made = _key(admin_client, "app", "The Vault")
    assert made["scope"] == "app" and made["acts_as"] is None
    script = client_for(app)
    assert script.get("/api/requests", headers={"X-Api-Key": made["key"]}).status_code == 401
    assert script.get("/api/service/ping", headers={"X-Api-Key": made["key"]}).status_code == 200


def test_admin_keys_cant_make_keys(app, admin_client):
    made = _key(admin_client)
    script = client_for(app)
    h = {"X-Api-Key": made["key"]}
    assert script.post("/api/settings/apps", json={"name": "More"}, headers=h).status_code == 403
    assert script.delete(f"/api/settings/apps/{made['id']}", headers=h).status_code == 403
    assert script.get("/api/settings/apps", headers=h).status_code == 200


def test_admin_keys_stop_with_their_admin(app, admin_client):
    ann = make_user(admin_client, "Ann", "first password 3", role="admin", must_change_password=False)
    ann_client = sign_in(app, "Ann", "first password 3")
    key = _key(ann_client)["key"]
    script = client_for(app)
    assert script.get("/api/users", headers={"X-Api-Key": key}).status_code == 200
    admin_client.patch(f"/api/users/{ann['id']}", json={"role": "user"})
    assert script.get("/api/users", headers={"X-Api-Key": key}).status_code == 401
    admin_client.patch(f"/api/users/{ann['id']}", json={"role": "admin"})
    assert script.get("/api/users", headers={"X-Api-Key": key}).status_code == 200
    assert admin_client.delete(f"/api/users/{ann['id']}").status_code == 204
    assert script.get("/api/users", headers={"X-Api-Key": key}).status_code == 401
    assert admin_client.get("/api/settings/apps").json() == []


def test_admin_keys_from_another_site_are_turned_down(app, admin_client):
    key = _key(admin_client)["key"]
    script = client_for(app)
    r = script.post("/api/settings/backups", headers={"X-Api-Key": key, "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_wrong_or_missing_keys(app, admin_client):
    script = client_for(app)
    assert script.get("/api/requests", headers={"X-Api-Key": "rqa_made-up"}).status_code == 401
    assert script.get("/api/requests", headers={"X-Api-Key": ""}).status_code == 401
