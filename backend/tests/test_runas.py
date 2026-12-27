"""Running as an ordinary user: the root-to-PUID:PGID switch and the Docker files."""

import os
import sys
from pathlib import Path

import pytest

from requestarr import main, runas

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def as_root(monkeypatch):
    """Pretend to be root and record the switch instead of making it."""
    calls = []
    state = {"euid": 0}
    monkeypatch.setattr(os, "geteuid", lambda: state["euid"], raising=False)
    monkeypatch.setattr(os, "setgroups", lambda groups: calls.append(("setgroups", groups)), raising=False)
    monkeypatch.setattr(os, "setgid", lambda gid: calls.append(("setgid", gid)), raising=False)

    def setuid(uid):
        calls.append(("setuid", uid))
        state["euid"] = uid

    monkeypatch.setattr(os, "setuid", setuid, raising=False)
    return calls


def test_root_switches_to_puid_and_pgid_groups_first(as_root):
    assert runas.drop_root({"PUID": "1026", "PGID": "100"}) is True
    assert as_root == [("setgroups", []), ("setgid", 100), ("setuid", 1026)]


def test_not_root_changes_nothing(monkeypatch, as_root):
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    assert runas.drop_root({"PUID": "1026", "PGID": "100"}) is False
    assert as_root == []


def test_root_without_puid_stays_but_warns(as_root, caplog):
    assert runas.drop_root({}) is False
    assert as_root == []
    assert "running as root" in caplog.text


@pytest.mark.parametrize(
    ("env", "said"),
    [
        ({"PUID": "0", "PGID": "100"}, "PUID can't be 0"),
        ({"PUID": "1000", "PGID": "0"}, "PGID can't be 0"),
        ({"PUID": "abc", "PGID": "100"}, "PUID must be a number"),
        ({"PUID": "1000"}, "both PUID and PGID"),
    ],
)
def test_bad_ids_are_refused_before_anything_changes(as_root, env, said):
    with pytest.raises(runas.RunAsError, match=said):
        runas.drop_root(env)
    assert as_root == []


def test_a_switch_that_leaves_root_is_an_error(monkeypatch, as_root):
    monkeypatch.setattr(os, "setuid", lambda uid: None, raising=False)  # pretends, stays root
    with pytest.raises(runas.RunAsError, match="Couldn't stop running as root"):
        runas.drop_root({"PUID": "1000", "PGID": "1000"})


def test_the_command_switches_before_anything_else(monkeypatch):
    class Switched(Exception):
        pass

    def stop():
        raise Switched

    monkeypatch.setattr(runas, "drop_root", stop)
    monkeypatch.setattr(sys, "argv", ["requestarr", "reset-password", "someone"])
    with pytest.raises(Switched):
        main.run()


def test_image_starts_through_the_entrypoint_with_ids_set():
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert 'ENTRYPOINT ["docker-entrypoint.sh"]' in dockerfile
    assert "PUID=1000 PGID=1000" in dockerfile
    # A Windows checkout or archive can turn the script's line endings into
    # CRLF; the image strips them before the script is made runnable.
    assert "RUN sed -i 's/\\r$//' /usr/local/bin/docker-entrypoint.sh" in dockerfile
    raw = (REPO / "docker-entrypoint.sh").read_bytes()
    assert b"\r" not in raw  # read as bytes: text mode would hide CRLF
    script = raw.decode("utf-8")
    assert script.startswith("#!/bin/sh\n")
    # It only hands the data folder over, refuses root ids, and runs the command.
    assert 'chown -R "$PUID:$PGID" "$data"' in script
    assert '-eq 0 ] || [ "$PGID" -eq 0 ]' in script
    assert script.rstrip().endswith('exec "$@"')


def test_published_compose_uses_the_image_and_trusts_no_proxy_range():
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert "image: ghcr.io/mrjustinstudio/requestarr:latest" in compose
    assert "build:" not in compose
    active = [line.strip() for line in compose.splitlines() if not line.strip().startswith("#")]
    assert not any("REQUESTARR_TRUSTED_PROXIES" in line for line in active)
    assert "- PUID=" in compose and "- PGID=" in compose
