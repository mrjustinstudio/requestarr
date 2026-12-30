"""System > Status's "Copy diagnostics" (STUDIO-GAPS.md, gap 7)."""

from __future__ import annotations

import json
import logging
import time

from requestarr.db import SessionLocal
from requestarr.models import ArrServer, MediaLink, ServiceKey, Setting, User
from requestarr.services import diagnostics

from .conftest import client_for, make_user, sign_in

URL = "http://192.168.1.50:7878"
KEY = "dddddddddddddddddddddddddddddddd"


def _private_things(app, admin_client):
    make_user(admin_client, "kidname", "first password 1", must_change_password=False)
    with SessionLocal() as db:
        kid = db.query(User).filter(User.username == "kidname").one()
        db.add(ArrServer(service="radarr", name="Living room Radarr", url=URL, api_key=KEY))
        db.add(
            MediaLink(user_id=kid.id, kind="plex", ref="123", name="plexfriend", email="friend@example.test")
        )
        db.commit()
    logging.getLogger("requestarr.services.test").warning(
        "Radarr at %s with key %s failed for kidname (kid@example.test) on nas.home.lan in /volume1/My Movies/x.mkv",
        URL,
        KEY,
    )


def test_diagnostics_leave_out_names_addresses_keys_and_paths(app, admin_client):
    _private_things(app, admin_client)
    r = admin_client.get("/api/system/diagnostics", headers={"Accept-Language": "de"})
    assert r.status_code == 200
    text = r.json()["text"]
    assert text.startswith("Requestarr diagnostics, made ")
    # English for any reader, whatever the asker's language: the checks' own
    # words too. The app's words ("Data folder", "Radarr") aren't hidden.
    assert "OK: Database: The database answers." in text
    assert "OK: Data folder: Requestarr can write in its data folder." in text
    assert "Counts: 2 users (1 admin)" in text
    assert "Servers set up: radarr 1" in text
    assert (
        "Radarr at [private] with key [private] failed for [private] ([email]) on [address] in [path]" in text
    )
    for never in (
        URL,
        "192.168.1.50",
        KEY,
        "kidname",
        "Boss",
        "Living room",
        "plexfriend",
        "friend@",
        "kid@",
        "volume1",
        "nas.home",
    ):
        assert never not in text, never


def test_only_admins_get_diagnostics(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    assert sign_in(app, "kid", "first password 1").get("/api/system/diagnostics").status_code == 403
    assert client_for(app).get("/api/system/diagnostics").status_code == 401


def test_the_private_list_has_saved_names_but_not_the_apps_own(app, admin_client):
    with SessionLocal() as db:
        db.add(ArrServer(service="radarr", name="Radarr", url=URL, api_key=KEY))
        db.add(ArrServer(service="sonarr", name="Sonarr 4K", url="http://10.0.0.9:8989", api_key=KEY))
        db.add(ServiceKey(name="Mum's iPad", key_hash="e" * 64, prefix="rqk_abc"))
        db.add(Setting(key="extra_things", value=json.dumps({"hosts": ["mynas", "othernas"]})))
        db.commit()
    private = diagnostics.private_values()
    assert {"Mum's iPad", "mynas", "othernas", URL, KEY} <= set(private)
    assert not {"Radarr", "Sonarr 4K", "data"} & set(private)
    said = diagnostics.scrub("Can't reach Radarr from Mum's iPad on mynas: free in the data folder", private)
    assert said == "Can't reach Radarr from [private] on [private]: free in the data folder"


def test_a_broken_part_says_so_and_the_rest_still_comes(app, admin_client, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database is locked at /volume1/docker/requestarr")

    listing = diagnostics.jobs.listing
    monkeypatch.setattr(diagnostics, "_counts", broken)
    monkeypatch.setattr(diagnostics.jobs, "listing", broken)
    text = admin_client.get("/api/system/diagnostics").json()["text"]
    assert "Counts: couldn't be read (the database didn't answer)" in text
    assert "Tasks:\n  couldn't be read (RuntimeError)" in text
    assert "Checks:" in text and "volume1" not in text

    # Without the private list, no free text goes out at all.
    monkeypatch.setattr(diagnostics.jobs, "listing", listing)
    monkeypatch.setattr(diagnostics, "private_values", broken)
    logging.getLogger("requestarr.services.test").warning("failed for kidname")
    text = admin_client.get("/api/system/diagnostics").json()["text"]
    assert "the private list couldn't be read" in text and "kidname" not in text
    assert "OK: [left out]: [left out]" in text


def test_scrub_takes_out_what_looks_private():
    said = diagnostics.scrub(
        "Can't reach https://radarr.example.test:7878/api for me@example.test at D:\\Media\\data and "
        "/srv/requestarr/data/requestarr.db, 10.0.0.2:8989, fe80::1, setup ABCD-EFGH-1234, "
        "key 0123456789abcdefABCDEF0123456789 at 12:34:56",
        [],
    )
    assert said == (
        "Can't reach [link] for [email] at [path] and [path], [address], [address], setup [key], "
        "key [key] at 12:34:56"
    )


def test_a_very_long_line_is_cut_before_the_patterns_run(monkeypatch):
    # Some patterns take time that grows with the square of a line's length on odd text
    # like these (tens of seconds for 30,000 letters before the cut).
    for line in (
        "a." * 15_000,
        "x" * 100_000,
        "word " * 20_000,
        "nas.test:" * 5_000,
        "a." * 999 + " end",  # one long word inside the cut
        ("a." * 100 + " ") * 300,  # words just short enough to keep
    ):
        started = time.perf_counter()
        out = diagnostics.scrub(line, ["someone"])
        assert time.perf_counter() - started < 0.5, line[:20]
        assert len(out) <= diagnostics.LINE_MAX
    # The word the cut goes through is dropped, not left in half.
    monkeypatch.setattr(diagnostics, "LINE_MAX", 10_000)
    words = diagnostics.SCRUB_MAX // 2 - 1
    cut = diagnostics.scrub("a " * words + "0123456789abcdefABCDEF" * 10, [])
    assert "0123" not in cut and cut.endswith("a …")
    # A private name of several words that the cut goes through ("Jane" before it, "Doe"
    # after) is taken out first, so the cut can't leave half of it behind.
    out = diagnostics.scrub("abcd " * 399 + "Jane Doe and more", ["Jane Doe"])  # "Jane" at 1,995
    assert "Jane" not in out and "Doe" not in out and out.endswith("abcd …")


def test_scrub_takes_keys_out_before_private_values():
    # A private value inside a key mustn't end the key's match and leave its tail.
    assert diagnostics.scrub("check failed: password=jane.secret99", ["jane"]) == "check failed: password=***"
    assert diagnostics.scrub("apikey=kkkk-nas-kkkk at nas", ["nas"]) == "apikey=*** at [private]"


def test_a_private_value_with_double_spaces_still_matches(admin_client):
    with SessionLocal() as db:
        db.add(ServiceKey(name="Mum's  old  iPad", key_hash="f" * 64, prefix="rqk_abd"))
        db.commit()
    private = diagnostics.private_values()
    assert diagnostics.scrub("asked from Mum's old iPad today", private) == "asked from [private] today"


def test_scrub_takes_out_whole_paths_hosts_and_tokens():
    cases = {
        "/volume1/Movies/Amelie (2001)/Amelie (2001) - 1080p.mkv failed": "[path] failed",
        "/volume1/Movies/The Matrix.mkv": "[path]",
        "C:\\Media\\My Movies is gone": "[path] is gone",
        "\\\\nas\\DS_Games\\Gigabit Arcade": "[path]",
        "monnas.fr:8443, casa.es, nas.test, servidor.com.br": "[address], [address], [address], [address]",
        "nas:7878 refused": "[address] refused",
        "sqlalchemy.exc.OperationalError: database is locked": "sqlalchemy.exc.OperationalError: database is locked",
        "Saved /data/requestarr.db (5.1 MB) at 10:00": "Saved [path] at 10:00",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc and ExponentPushToken[abcdefghijklmnopqrstuv]": "[key] and [key]",
        "plex token xyzABC123def456ghi789": "plex token [key]",
        "Python 3.13.1 at 12:34:56": "Python 3.13.1 at 12:34:56",
    }
    for given, said in cases.items():
        assert diagnostics.scrub(given, []) == said, given
