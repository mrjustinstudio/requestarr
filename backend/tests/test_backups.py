"""Backups: making, listing, downloading, deleting, restoring (from the list
and from an uploaded file), the daily backup and what's refused."""

import io
import json
import shutil
import sqlite3
import zipfile

import pytest

from requestarr import migrations
from requestarr.config import settings
from requestarr.services import backups

from .conftest import client_for, make_user, sign_in


@pytest.fixture(autouse=True)
def no_old_backups():
    shutil.rmtree(backups.folder(), ignore_errors=True)
    shutil.rmtree(settings.data_dir / "avatars", ignore_errors=True)
    yield
    shutil.rmtree(backups.folder(), ignore_errors=True)


def _names(admin) -> list[str]:
    return [b["name"] for b in admin.get("/api/settings/backups").json()["backups"]]


def _usernames(admin) -> set[str]:
    return {u["username"] for u in admin.get("/api/users").json()}


def test_admins_back_up_and_see_the_list(app, admin_client):
    r = admin_client.post("/api/settings/backups")
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["kind"] == "manual" and made["size"] > 0
    assert made["schema"] == migrations.SCHEMA_VERSION and made["version"]
    listed = admin_client.get("/api/settings/backups").json()
    assert listed["settings"] == {"daily": True, "keep": 7}
    assert [b["name"] for b in listed["backups"]] == [made["name"]]
    with zipfile.ZipFile(backups.folder() / made["name"]) as zf:
        assert set(zf.namelist()) >= {"backup.json", "requestarr.db"}
        assert json.loads(zf.read("backup.json"))["app"] == "Requestarr"


def test_backups_are_for_admins_only(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    name = admin_client.post("/api/settings/backups").json()["name"]
    assert kid.get("/api/settings/backups").status_code == 403
    assert kid.post("/api/settings/backups").status_code == 403
    assert kid.get(f"/api/settings/backups/{name}").status_code == 403
    assert kid.delete(f"/api/settings/backups/{name}").status_code == 403
    assert kid.post(f"/api/settings/backups/{name}/restore", json={"confirm": True}).status_code == 403
    assert client_for(app).get("/api/settings/backups").status_code == 401


def test_download_and_delete(app, admin_client):
    name = admin_client.post("/api/settings/backups").json()["name"]
    r = admin_client.get(f"/api/settings/backups/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert name in r.headers["content-disposition"]
    assert zipfile.is_zipfile(io.BytesIO(r.content))
    assert admin_client.delete(f"/api/settings/backups/{name}").status_code == 204
    assert _names(admin_client) == []
    assert admin_client.get(f"/api/settings/backups/{name}").status_code == 404


@pytest.mark.parametrize(
    "name", ["..%2Frequestarr.db", "requestarr.db", "x.zip", "requestarr-2026-manual.zip"]
)
def test_only_real_backup_names(app, admin_client, name):
    assert admin_client.get(f"/api/settings/backups/{name}").status_code == 404
    # A name with a slash in it doesn't even reach the route (405).
    assert admin_client.delete(f"/api/settings/backups/{name}").status_code in (404, 405)
    assert (settings.data_dir / "requestarr.db").is_file()


def test_restore_from_the_list_makes_a_backup_first(app, admin_client):
    make_user(admin_client, "kid", "first password 1")
    name = admin_client.post("/api/settings/backups").json()["name"]
    make_user(admin_client, "later", "first password 2")
    assert "later" in _usernames(admin_client)
    assert (
        admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": False}).status_code == 422
    )
    r = admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["before"]["kind"] == "before-restore"
    assert out["restored"]["name"] == name
    # Still signed in (same profile, same session secret), and "later" is gone.
    assert _usernames(admin_client) == {"Boss", "kid"}
    kinds = [b["kind"] for b in admin_client.get("/api/settings/backups").json()["backups"]]
    assert sorted(kinds) == ["before-restore", "manual"]
    # The backup made first can undo the restore.
    r = admin_client.post(f"/api/settings/backups/{out['before']['name']}/restore", json={"confirm": True})
    assert r.status_code == 200
    assert "later" in _usernames(admin_client)


def test_restore_an_uploaded_file(app, admin_client):
    name = admin_client.post("/api/settings/backups").json()["name"]
    data = admin_client.get(f"/api/settings/backups/{name}").content
    make_user(admin_client, "later", "first password 2")
    r = admin_client.post(
        "/api/settings/backups/upload", content=data, headers={"Content-Type": "application/zip"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["restored"]["kind"] == "uploaded"
    assert "later" not in _usernames(admin_client)
    kinds = sorted(b["kind"] for b in admin_client.get("/api/settings/backups").json()["backups"])
    assert kinds == ["before-restore", "manual", "uploaded"]
    assert not list(backups.folder().glob(".*"))


@pytest.mark.parametrize("body", [b"", b"not a zip at all", b"PK\x03\x04broken"])
def test_junk_uploads_are_refused(app, admin_client, body):
    make_user(admin_client, "kid", "first password 1")
    r = admin_client.post(
        "/api/settings/backups/upload", content=body, headers={"Content-Type": "application/zip"}
    )
    assert r.status_code == 422
    assert "kid" in _usernames(admin_client)
    assert _names(admin_client) == []
    assert not list(backups.folder().glob(".*"))


def _zip_with(tmp_path, *, schema=None, meta=None, db_bytes=None) -> bytes:
    db = tmp_path / "x.db"
    if db_bytes is None:
        backups._copy_database(db)
        if schema is not None:
            con = sqlite3.connect(db)
            con.execute(f"PRAGMA user_version = {schema}")
            con.commit()
            con.close()
    else:
        db.write_bytes(db_bytes)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr(
            "backup.json", json.dumps(meta if meta is not None else {"app": "Requestarr", "version": "9.9.9"})
        )
        zf.write(db, "requestarr.db")
    return out.getvalue()


def test_backups_from_a_newer_requestarr_or_other_apps_are_refused(app, admin_client, tmp_path):
    newer = _zip_with(tmp_path, schema=migrations.SCHEMA_VERSION + 1)
    r = admin_client.post("/api/settings/backups/upload", content=newer)
    assert r.status_code == 422 and "newer Requestarr" in r.json()["detail"]
    other = _zip_with(tmp_path, meta={"app": "Ombi"})
    assert (
        "isn't a Requestarr backup" in admin_client.post("/api/settings/backups/upload", content=other).text
    )
    damaged = _zip_with(tmp_path, db_bytes=b"SQLite format 3\x00" + b"\x00" * 200)
    assert admin_client.post("/api/settings/backups/upload", content=damaged).status_code == 422
    assert _names(admin_client) == []


def test_an_admin_key_cant_restore(app, admin_client):
    key = admin_client.post("/api/settings/apps", json={"name": "Script", "scope": "admin"}).json()["key"]
    name = admin_client.post("/api/settings/backups").json()["name"]
    script = client_for(app)
    headers = {"X-Api-Key": key}
    assert script.get("/api/settings/backups", headers=headers).status_code == 200
    assert script.post("/api/settings/backups", headers=headers).status_code == 201
    r = script.post(f"/api/settings/backups/{name}/restore", json={"confirm": True}, headers=headers)
    assert r.status_code == 403 and "admin key" in r.json()["detail"]
    assert script.post("/api/settings/backups/upload", content=b"x", headers=headers).status_code == 403


def test_photos_come_back(app, admin_client):
    photos = settings.data_dir / "avatars"
    photos.mkdir(parents=True, exist_ok=True)
    (photos / "1.webp").write_bytes(b"RIFF-made-up-photo")
    (photos / "notes.txt").write_text("not a photo")
    name = admin_client.post("/api/settings/backups").json()["name"]
    with zipfile.ZipFile(backups.folder() / name) as zf:
        assert "avatars/1.webp" in zf.namelist() and "avatars/notes.txt" not in zf.namelist()
    (photos / "1.webp").unlink()
    (photos / "2.webp").write_bytes(b"newer photo")
    assert (
        admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True}).status_code == 200
    )
    assert (photos / "1.webp").read_bytes() == b"RIFF-made-up-photo"
    assert not (photos / "2.webp").exists()


def test_daily_backups_and_how_many_are_kept(app, admin_client):
    assert backups.make_daily_if_due()["kind"] == "daily"
    assert backups.make_daily_if_due() is None  # not due yet
    first = backups.folder() / _names(admin_client)[0]
    for day in ("20261201-030000", "20261202-030000", "20261203-030000"):
        shutil.copy(first, backups.folder() / f"requestarr-{day}-daily.zip")
    shutil.copy(first, backups.folder() / "requestarr-20261101-030000-manual.zip")
    r = admin_client.put("/api/settings/backups/settings", json={"daily": True, "keep": 2})
    assert r.json() == {"daily": True, "keep": 2}
    backups.make_daily_if_due()
    names = _names(admin_client)
    daily = [n for n in names if n.endswith("-daily.zip")]
    assert len(daily) == 2 and "requestarr-20261203-030000-daily.zip" in daily
    assert "requestarr-20261101-030000-manual.zip" in names  # made by hand: kept


def test_daily_backups_can_be_turned_off(app, admin_client):
    admin_client.put("/api/settings/backups/settings", json={"daily": False, "keep": 7})
    assert backups.make_daily_if_due() is None
    assert _names(admin_client) == []
    assert (
        admin_client.put("/api/settings/backups/settings", json={"daily": True, "keep": 0}).status_code == 422
    )
