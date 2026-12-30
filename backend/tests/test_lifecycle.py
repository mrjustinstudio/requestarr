"""Restart and Shut down from the account menu (admins only)."""

import threading
import time

import pytest

from requestarr.services import backups, jobs, lifecycle

from .conftest import client_for, make_user, sign_in


@pytest.fixture
def stops(monkeypatch):
    stopped = []
    monkeypatch.setattr(lifecycle, "_stop", lambda: stopped.append(time.monotonic()))
    monkeypatch.setattr(lifecycle, "_stopping", None)
    monkeypatch.setattr(lifecycle, "FIRST_PAUSE", 0)
    monkeypatch.setattr(lifecycle, "CHECK_EVERY", 0.05)
    return stopped


def wait_for(check, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_restart_in_docker_stops_cleanly_and_says_who(admin_client, stops, monkeypatch, caplog):
    monkeypatch.setattr(lifecycle, "in_container", lambda: True)
    assert admin_client.get("/api/auth/status").json()["stop"] == "restart"
    # In Docker, Shut down would come straight back.
    r = admin_client.post("/api/system/shutdown")
    assert r.status_code == 409 and "restarts instead" in r.json()["detail"]
    with caplog.at_level("WARNING"):
        r = admin_client.post("/api/system/restart")
        assert r.status_code == 202, r.text
        assert r.json() == {"stopping": "restart", "waiting_for": [], "boot": lifecycle.BOOT}
        # The Restarting page compares this with what status says once it's back.
        assert admin_client.get("/api/auth/status").json()["boot"] == lifecycle.BOOT
        # Health stays ok and the version only.
        assert set(admin_client.get("/api/system/health").json()) == {"ok", "version"}
        assert wait_for(lambda: stops)
    assert "asked Requestarr to restart" in caplog.text
    # Only once.
    r = admin_client.post("/api/system/restart")
    assert r.status_code == 409 and r.json()["detail"] == "Requestarr is stopping already."


def test_shut_down_only_when_it_runs_on_its_own(admin_client, stops, monkeypatch):
    monkeypatch.setattr(lifecycle, "in_container", lambda: False)
    assert admin_client.get("/api/auth/status").json()["stop"] == "shut_down"
    assert admin_client.post("/api/system/restart").status_code == 409
    r = admin_client.post("/api/system/shutdown")
    assert r.status_code == 202 and r.json()["stopping"] == "shut_down"
    assert wait_for(lambda: stops)


def test_it_waits_for_a_running_timer_and_a_backup(admin_client, stops, monkeypatch):
    monkeypatch.setattr(lifecycle, "in_container", lambda: True)
    monkeypatch.setattr(jobs.JOBS["backup"], "running", True)
    held = backups._lock
    # A restore running in another thread holds the backup lock.
    taken, release = threading.Event(), threading.Event()

    def restore():
        with held:
            taken.set()
            release.wait(5)

    worker = threading.Thread(target=restore)
    worker.start()
    taken.wait(2)
    try:
        r = admin_client.post("/api/system/restart")
        assert r.status_code == 202
        assert r.json()["waiting_for"] == ["Daily backup", "A backup or restore"]
        time.sleep(0.3)
        assert stops == []
        jobs.JOBS["backup"].running = False
        time.sleep(0.2)
        assert stops == []
    finally:
        release.set()
        worker.join(2)
    assert wait_for(lambda: stops)


def test_only_admins_restart(app, admin_client, stops, monkeypatch):
    monkeypatch.setattr(lifecycle, "in_container", lambda: True)
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    status = kid.get("/api/auth/status").json()
    assert "stop" not in status and "boot" not in status
    assert kid.post("/api/system/restart").status_code == 403
    assert kid.post("/api/system/shutdown").status_code == 403
    assert stops == [] and lifecycle.stopping() is None


def test_an_admin_key_cant_restart(app, admin_client, stops, monkeypatch):
    monkeypatch.setattr(lifecycle, "in_container", lambda: True)
    key = admin_client.post("/api/settings/apps", json={"name": "Script", "scope": "admin"}).json()["key"]
    script = client_for(app)
    headers = {"X-Api-Key": key}
    r = script.post("/api/system/restart", headers=headers)
    assert r.status_code == 403 and "admin key" in r.json()["detail"]
    monkeypatch.setattr(lifecycle, "in_container", lambda: False)
    assert script.post("/api/system/shutdown", headers=headers).status_code == 403
    assert stops == [] and lifecycle.stopping() is None
