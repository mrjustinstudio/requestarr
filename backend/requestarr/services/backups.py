"""Backups: Requestarr's database and profile photos, in one zip file.

- A backup holds the whole database (profiles, requests, problem reports,
  alerts, and every setting, keys and passwords for Radarr, Sonarr, TMDB and
  the mail account included) and the profile photos. Never media, never the
  logs. Because of the keys, it must be kept private.
- Backups are kept in <data>/backups. Admins see them in System, Backup:
  date, size, the version that made them. They can make one, download one,
  delete one, or restore one.
- Every day Requestarr makes one by itself ("daily"), unless that's turned
  off, and keeps the last few daily ones (7 unless changed). Ones made by
  hand, before a restore, or uploaded stay until an admin deletes them.
- Restoring always makes a fresh backup first ("before-restore"), so a
  restore can itself be undone. An uploaded file is checked first: it has
  to be a Requestarr backup, its database has to pass SQLite's own check,
  and it can't come from a newer Requestarr. A backup from an older one is
  upgraded (migrations.py) after it's put back.
- The database is copied with SQLite's own backup, so a backup made while
  Requestarr is busy is still whole.
- Inside the zip: backup.json (what made it, when), requestarr.db, and
  avatars/<profile number>.webp.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import threading
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import __version__, migrations
from ..config import settings
from ..models import Setting
from .words import tr

log = logging.getLogger(__name__)

KINDS = ("manual", "daily", "before-restore", "before-upgrade", "uploaded")
NAME = re.compile(
    r"^requestarr-(\d{8}-\d{6})-(manual|daily|before-restore|before-upgrade|uploaded)(?:-(\d{1,3}))?\.zip$"
)
AVATAR = re.compile(r"^\d{1,10}\.webp$")
META = "backup.json"
DB = "requestarr.db"
KEEP_DEFAULT = 7
KEEP_MAX = 60
# Bigger than any real Requestarr database; stops a crafted zip from
# filling the disk when it's unpacked.
MAX_DB_BYTES = 4 * 1024**3
MAX_UPLOAD_BYTES = 2 * 1024**3
MAX_AVATAR_BYTES = 2 * 1024**2
# A daily backup is due once the last one is this old.
DAILY_EVERY = timedelta(hours=23, minutes=30)

_DAILY_KEY = "backup_daily"
_KEEP_KEY = "backup_keep"
_lock = threading.RLock()


def busy() -> bool:
    """True while a backup or a restore is running (in another thread)."""
    if not _lock.acquire(blocking=False):
        return True
    _lock.release()
    return False


class BackupProblem(Exception):
    """Something wrong with a backup, in words for the admin."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def folder() -> Path:
    return settings.data_dir / "backups"


def _avatars() -> Path:
    return settings.data_dir / "avatars"


# --- settings ----------------------------------------------------------------------


def get_settings(db: Session) -> dict:
    daily = db.get(Setting, _DAILY_KEY)
    keep = db.get(Setting, _KEEP_KEY)
    try:
        n = int(keep.value) if keep else KEEP_DEFAULT
    except ValueError:
        n = KEEP_DEFAULT
    return {"daily": daily is None or daily.value != "0", "keep": max(1, min(n, KEEP_MAX))}


def save_settings(db: Session, daily: bool, keep: int) -> dict:
    for key, value in ((_DAILY_KEY, "1" if daily else "0"), (_KEEP_KEY, str(max(1, min(keep, KEEP_MAX))))):
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    return get_settings(db)


# --- making ------------------------------------------------------------------------


def _copy_database(dest: Path, source: Path | None = None) -> None:
    src = sqlite3.connect(source or settings.db_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _free_name(stamp: str, kind: str) -> Path:
    base = folder() / f"requestarr-{stamp}-{kind}.zip"
    n = 2
    path = base
    while path.exists():
        path = base.with_name(f"requestarr-{stamp}-{kind}-{n}.zip")
        n += 1
    return path


def _private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def make(kind: str = "manual") -> dict:
    """Make a backup now and return what the list shows about it."""
    if kind not in KINDS or kind == "uploaded":
        raise ValueError(kind)
    with _lock:
        folder().mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC)
        path = _free_name(now.strftime("%Y%m%d-%H%M%S"), kind)
        work = folder() / f".work-{secrets.token_hex(6)}"
        work.mkdir()
        try:
            _copy_database(work / DB)
            meta = {
                "app": "Requestarr",
                "version": __version__,
                "schema": _schema_of(work / DB),
                "made_at": now.isoformat(),
                "kind": kind,
            }
            part = work / "backup.zip"
            with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(META, json.dumps(meta, indent=2))
                zf.write(work / DB, DB)
                if _avatars().is_dir():
                    for photo in sorted(_avatars().iterdir()):
                        if photo.is_file() and AVATAR.match(photo.name):
                            zf.write(photo, f"avatars/{photo.name}")
            _private(part)
            os.replace(part, path)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    info = read_info(path)
    log.info("Backup %s made (%s bytes)", path.name, info["size"])
    return info


def _schema_of(path: Path) -> int:
    """The schema version inside a database file (migrations.py)."""
    con = sqlite3.connect(path)
    try:
        return int(con.execute("PRAGMA user_version").fetchone()[0])
    finally:
        con.close()


def make_daily_if_due() -> dict | None:
    """The daily backup, when it's on and the last daily one is old enough.
    Also drops daily ones past the number to keep."""
    from ..db import SessionLocal

    with SessionLocal() as db:
        choice = get_settings(db)
    if not choice["daily"]:
        return None
    daily = [b for b in listing() if b.get("kind") == "daily" and b.get("made_at")]
    made = None
    if not daily or datetime.now(UTC) - datetime.fromisoformat(daily[0]["made_at"]) >= DAILY_EVERY:
        made = make("daily")
    prune(choice["keep"])
    return made


def prune(keep: int) -> list[str]:
    """Delete daily backups past the newest ``keep``."""
    daily = [b for b in listing() if b.get("kind") == "daily"]
    gone = []
    for b in daily[keep:]:
        (folder() / b["name"]).unlink(missing_ok=True)
        gone.append(b["name"])
    if gone:
        log.info("Old daily backups deleted: %s", ", ".join(gone))
    return gone


# --- the list ----------------------------------------------------------------------


def read_info(path: Path) -> dict:
    m = NAME.match(path.name)
    info: dict = {
        "name": path.name,
        "size": path.stat().st_size,
        "kind": m.group(2) if m else None,
        "made_at": None,
        "version": None,
        "schema": None,
    }
    try:
        with zipfile.ZipFile(path) as zf:
            entry = zf.getinfo(META)
            if entry.file_size > 64 * 1024:
                raise ValueError("backup.json too big")
            meta = json.loads(zf.read(entry))
        info.update(
            made_at=str(meta.get("made_at") or "") or None,
            version=str(meta.get("version") or "") or None,
            schema=meta.get("schema") if isinstance(meta.get("schema"), int) else None,
        )
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        info["broken"] = True
    if info["made_at"] is None and m:
        info["made_at"] = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=UTC).isoformat()
    return info


def listing() -> list[dict]:
    """Every backup, newest first."""
    if not folder().is_dir():
        return []
    found = [read_info(p) for p in folder().iterdir() if p.is_file() and NAME.match(p.name)]
    return sorted(found, key=lambda b: (NAME.match(b["name"]).group(1), b["name"]), reverse=True)


def latest() -> dict | None:
    found = listing()
    return found[0] if found else None


def path_of(name: str) -> Path:
    if not NAME.match(name or ""):
        raise BackupProblem(tr("There's no such backup."), 404)
    path = folder() / name
    if not path.is_file():
        raise BackupProblem(tr("There's no such backup."), 404)
    return path


def delete(name: str) -> None:
    path = path_of(name)
    path.unlink()
    log.info("Backup %s deleted", name)


# --- checking and restoring --------------------------------------------------------


def _unpack_db(zf: zipfile.ZipFile, dest: Path) -> None:
    try:
        entry = zf.getinfo(DB)
    except KeyError as e:
        raise BackupProblem(tr("That file isn't a Requestarr backup.")) from e
    if entry.file_size > MAX_DB_BYTES:
        raise BackupProblem(tr("The database in that backup is too big."))
    with zf.open(entry) as src, open(dest, "wb") as out:
        copied = 0
        while chunk := src.read(1024 * 1024):
            copied += len(chunk)
            if copied > MAX_DB_BYTES:
                raise BackupProblem(tr("The database in that backup is too big."))
            out.write(chunk)


def check(path: Path) -> dict:
    """What's in a backup, or BackupProblem when it can't be restored."""
    if not zipfile.is_zipfile(path):
        raise BackupProblem(tr("That file isn't a Requestarr backup."))
    work = folder() / f".check-{secrets.token_hex(6)}"
    work.mkdir(parents=True)
    try:
        with zipfile.ZipFile(path) as zf:
            try:
                meta = json.loads(zf.read(META))
            except (KeyError, ValueError) as e:
                raise BackupProblem(tr("That file isn't a Requestarr backup.")) from e
            if not isinstance(meta, dict) or meta.get("app") != "Requestarr":
                raise BackupProblem(tr("That file isn't a Requestarr backup."))
            _unpack_db(zf, work / DB)
        con = sqlite3.connect(work / DB)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            schema = int(con.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.DatabaseError as e:
            raise BackupProblem(tr("The database in that backup is damaged.")) from e
        finally:
            con.close()
        if not ok or "users" not in tables:
            raise BackupProblem(tr("The database in that backup is damaged."))
        if schema > migrations.SCHEMA_VERSION:
            if meta.get("version"):
                raise BackupProblem(
                    tr(
                        "That backup was made by a newer Requestarr ({version}). Update Requestarr first, then restore it.",
                        version=meta.get("version"),
                    )
                )
            raise BackupProblem(
                tr(
                    "That backup was made by a newer Requestarr (unknown version). Update Requestarr first, then restore it."
                )
            )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {
        "made_at": meta.get("made_at"),
        "version": meta.get("version"),
        "schema": schema,
        "kind": meta.get("kind"),
    }


def _put_back_avatars(zf: zipfile.ZipFile) -> None:
    folder_ = _avatars()
    folder_.mkdir(parents=True, exist_ok=True)
    for old in folder_.iterdir():
        if old.is_file() and AVATAR.match(old.name):
            old.unlink()
    for entry in zf.infolist():
        name = entry.filename
        if not name.startswith("avatars/"):
            continue
        base = name[len("avatars/") :]
        if not AVATAR.match(base) or entry.file_size > MAX_AVATAR_BYTES:
            continue
        (folder_ / base).write_bytes(zf.read(entry))


def restore(path: Path) -> dict:
    """Put a backup back: a fresh backup first, then the database and photos
    from ``path``, then any upgrade it needs. Returns both backups' details."""
    from ..db import engine

    info = check(path)
    with _lock:
        before = make("before-restore")
        work = folder() / f".restore-{secrets.token_hex(6)}"
        work.mkdir()
        try:
            with zipfile.ZipFile(path) as zf:
                _unpack_db(zf, work / DB)
                # Who is signed in, as late as can be: just before the copy.
                live = _live_sign_ins()
                # Copy into the live database (not over its file), so open
                # connections see the new contents and nothing is half-written.
                _copy_database(settings.db_path, source=work / DB)
                engine.dispose()
                _put_back_avatars(zf)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        migrations.upgrade(engine)
        _keep_sign_ins(live)
    _after_restore()
    log.warning("Backup %s restored (made %s by %s)", path.name, info["made_at"], info["version"])
    return {"restored": read_info(path), "before": before}


def _alert_rows(db, model) -> list[dict]:
    keys = [a.key for a in model.__mapper__.column_attrs if a.key != "id"]
    return [{k: getattr(row, k) for k in keys} for row in db.scalars(select(model))]


def _live_sign_ins() -> dict:
    """Who is signed in now, the secret their tokens are signed with, and
    the phones and browsers that get their alerts."""
    from ..db import SessionLocal
    from ..models import PushDevice, SignIn, User, WebPushSub
    from ..sessions import SECRET_KEY

    with SessionLocal() as db:
        row = db.get(Setting, SECRET_KEY)
        rows = [
            {
                "id": s.id,
                "user_id": s.user_id,
                "sid_hash": s.sid_hash,
                "kind": s.kind,
                "label": s.label,
                "created_at": s.created_at,
                "last_seen_at": s.last_seen_at,
            }
            for s in db.scalars(select(SignIn))
        ]
        # Whose they are: kept only for the same person in the backup.
        people = {u.id: (u.username_key, u.session_epoch) for u in db.scalars(select(User))}
        # The highest id ever given, so ids used since the backup aren't given again.
        last = max((r["id"] for r in rows), default=0)
        if db.execute(text("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'")).scalar():
            seq = db.execute(text("SELECT seq FROM sqlite_sequence WHERE name = 'sign_ins'")).scalar()
            last = max(last, seq or 0)
        return {
            "secret": row.value if row is not None else None,
            "rows": rows,
            "people": people,
            "last_id": last,
            "phones": _alert_rows(db, PushDevice),
            "browsers": _alert_rows(db, WebPushSub),
        }


def _keep_sign_ins(live: dict) -> None:
    """A restore keeps the sign-ins (and their secret) from just before,
    not the backup's. So a sign-in ended since the backup (a lost phone
    signed out) doesn't come back, and the admin restoring stays signed in.
    One is kept only when the restored data has the same person: the same
    user id, user name and session number. Anyone else (a user the backup
    doesn't have, or whose password changed or who was turned off since)
    signs in again.

    Phone and browser alerts are kept the same way: as they were just
    before, for the people whose sign-ins are kept. So a phone signed out
    (or a browser turned off) since the backup doesn't get alerts again,
    and one turned on since keeps them. Anyone else's alerts stop until
    they turn them on again (the phone app does it when it signs in)."""
    from ..db import SessionLocal
    from ..models import PushDevice, SignIn, User, WebPushSub
    from ..sessions import SECRET_KEY

    with SessionLocal() as db:
        db.execute(sql_delete(SignIn))
        if live["secret"]:
            row = db.get(Setting, SECRET_KEY)
            if row is None:
                db.add(Setting(key=SECRET_KEY, value=live["secret"]))
            else:
                row.value = live["secret"]
        there = {u.id: (u.username_key, u.session_epoch) for u in db.scalars(select(User))}
        kept = {uid for uid, same in live["people"].items() if there.get(uid) == same}
        for r in live["rows"]:
            if r["user_id"] in kept:
                db.add(SignIn(**r))
        for model, rows in ((PushDevice, live.get("phones", [])), (WebPushSub, live.get("browsers", []))):
            db.execute(sql_delete(model))
            for r in rows:
                if r["user_id"] in kept:
                    db.add(model(**r))
        db.flush()
        last = {"last": live.get("last_id", 0)}
        db.execute(text("UPDATE sqlite_sequence SET seq = MAX(seq, :last) WHERE name = 'sign_ins'"), last)
        db.execute(
            text(
                "INSERT INTO sqlite_sequence (name, seq) SELECT 'sign_ins', :last"
                " WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'sign_ins')"
            ),
            last,
        )
        db.commit()


def _after_restore() -> None:
    """Files kept alongside the database follow the restored one."""
    from . import problem_files, unlisted

    for refresh in (problem_files.refresh_now, unlisted.refresh_now):
        try:
            refresh()
        except Exception:
            log.exception("After the restore, %s failed", refresh.__module__)


def save_upload_start() -> Path:
    """Where an uploaded backup is written while it arrives."""
    folder().mkdir(parents=True, exist_ok=True)
    return folder() / f".upload-{secrets.token_hex(8)}.part"


def keep_upload(part: Path) -> Path:
    """An uploaded backup that checked out, moved into the list."""
    path = _free_name(datetime.now(UTC).strftime("%Y%m%d-%H%M%S"), "uploaded")
    os.replace(part, path)
    _private(path)
    return path
