"""Upgrading old databases: one made by Requestarr 0.9.0 (tests/fixtures,
made with that version's own code) ends up exactly like a new one, with
nothing lost."""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from requestarr import migrations

FIXTURE = Path(__file__).parent / "fixtures" / "db-0.9.0.sql"


def _engine(path: Path):
    return create_engine(f"sqlite:///{path}", future=True)


def _schema(engine) -> dict[str, set[str]]:
    insp = inspect(engine)
    return {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names()}


def _from_090(tmp_path: Path) -> Path:
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    con.close()
    return path


def test_new_database_gets_every_table_and_the_latest_version(tmp_path):
    eng = _engine(tmp_path / "new.db")
    assert migrations.upgrade(eng) == migrations.SCHEMA_VERSION
    with eng.connect() as conn:
        assert migrations.current_version(conn) == migrations.SCHEMA_VERSION
    assert migrations.missing_columns(eng) == []


def test_090_database_upgrades_to_match_a_new_one(tmp_path):
    old = _engine(_from_090(tmp_path))
    with old.connect() as conn:
        assert migrations.current_version(conn) == 0
    assert migrations.upgrade(old) == 0
    with old.connect() as conn:
        assert migrations.current_version(conn) == migrations.SCHEMA_VERSION
    new = _engine(tmp_path / "new.db")
    migrations.upgrade(new)
    assert _schema(old) == _schema(new)
    assert migrations.missing_columns(old) == []


def test_090_data_survives_the_upgrade(tmp_path):
    old = _engine(_from_090(tmp_path))
    with old.connect() as conn:
        before = {
            t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            for t in (
                "users",
                "requests",
                "problems",
                "alerts",
                "settings",
                "service_keys",
                "request_followers",
            )
        }
    migrations.upgrade(old)
    with old.connect() as conn:
        # Radarr's address moved from settings to its own server (step 12).
        before["settings"] -= 1
        for table, count in before.items():
            assert conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == count, table
        radarr = conn.execute(text("SELECT service, name, url, is_4k, is_default FROM arr_servers")).one()
        assert tuple(radarr) == ("radarr", "Radarr", "http://radarr.invalid:7878", 0, 1)
        kid = conn.execute(
            text(
                "SELECT username, auto_approve, auto_approve_kinds, limit_movie, email FROM users WHERE username_key='kid'"
            )
        )
        # Auto-approving everything before 1.0 means every kind now.
        assert tuple(kid.one()) == (
            "Kid",
            1,
            "movie,tv,book,game,comic,music,manga,magazine,podcast,youtube",
            5,
            "kid@example.invalid",
        )
        # Roles that could ask for every kind can ask for music (step 19),
        # manga (step 23), magazines (step 26), podcasts (step 27) and
        # YouTube channels (step 28); and, as they can ask for better
        # copies, subtitles (step 29).
        kinds = conn.execute(text("SELECT kinds FROM roles")).scalars().all()
        assert kinds and all(
            k.split(",")[-6:] == ["music", "manga", "magazine", "podcast", "youtube", "subtitles"]
            for k in kinds
        )
        boss = conn.execute(text("SELECT auto_approve_kinds FROM users WHERE username_key='boss'")).scalar()
        assert boss is None
        show = conn.execute(text("SELECT seasons, status FROM requests WHERE kind='tv'")).one()
        assert tuple(show) == ("1,2", "approved")
        # The Vault's key from 0.9.0 is an app key now.
        assert conn.execute(text("SELECT scope, user_id FROM service_keys")).one() == ("app", None)


def test_upgrading_twice_changes_nothing(tmp_path):
    old = _engine(_from_090(tmp_path))
    migrations.upgrade(old)
    first = _schema(old)
    assert migrations.upgrade(old) == migrations.SCHEMA_VERSION
    assert _schema(old) == first


def test_each_step_is_safe_to_run_again(tmp_path):
    old = _engine(_from_090(tmp_path))
    migrations.upgrade(old)
    for step in migrations.STEPS:
        with old.begin() as conn:
            step(conn)
    assert migrations.missing_columns(old) == []


def test_database_from_a_newer_requestarr_is_left_alone(tmp_path):
    path = tmp_path / "newer.db"
    eng = _engine(path)
    migrations.upgrade(eng)
    with eng.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version = {migrations.SCHEMA_VERSION + 1}")
    with pytest.raises(migrations.SchemaTooNew, match="newer Requestarr"):
        migrations.upgrade(eng)
    with eng.connect() as conn:
        assert migrations.current_version(conn) == migrations.SCHEMA_VERSION + 1


def test_music_goes_only_where_every_kind_was():
    """Step 19: a role narrowed to a few kinds, or auto-approve for only
    some, doesn't gain music. Running it twice changes nothing more."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT)"))
        conn.execute(
            text("CREATE TABLE users (id INTEGER PRIMARY KEY, auto_approve INTEGER, auto_approve_kinds TEXT)")
        )
        conn.execute(text("CREATE TABLE arr_servers (id INTEGER PRIMARY KEY)"))
        every = "movie,tv,book,game,comic"
        conn.execute(text(f"INSERT INTO roles VALUES (1, '{every}', '{every}'), (2, 'movie,tv', 'movie')"))
        conn.execute(text(f"INSERT INTO users VALUES (1, 1, '{every}'), (2, 1, 'movie'), (3, 0, '{every}')"))
        migrations.step_19_music(conn)
        migrations.step_19_music(conn)
        roles = conn.execute(text("SELECT kinds, auto_kinds FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT auto_approve_kinds FROM users ORDER BY id")).scalars().all()
        columns = {c["name"] for c in inspect(conn).get_columns("arr_servers")}
    assert [tuple(r) for r in roles] == [(f"{every},music", f"{every},music"), ("movie,tv", "movie")]
    assert users == [f"{every},music", "movie", every]
    assert {"metadata_profile_id", "metadata_profile_name"} <= columns


def test_manga_goes_only_where_every_kind_was_with_the_comics_limit():
    """Step 23: roles and auto-approve lists that had every kind gain
    manga; narrowed ones don't. The Manga limit starts as the Comics one,
    the server's default too. Running it twice changes nothing more."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT, limit_comic INTEGER)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, auto_approve INTEGER, auto_approve_kinds TEXT,"
                " limit_comic INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(
            text("INSERT INTO settings VALUES ('limit_default_comic', '5'), ('limit_default_tv', '2')")
        )
        every = "movie,tv,book,game,comic,music"
        conn.execute(
            text(f"INSERT INTO roles VALUES (1, '{every}', NULL, 3), (2, 'movie,comic', 'movie', NULL)")
        )
        conn.execute(
            text(
                f"INSERT INTO users VALUES (1, 1, '{every}', NULL), (2, 1, 'movie', 2), (3, 0, '{every}', NULL)"
            )
        )
        migrations.step_23_manga(conn)
        migrations.step_23_manga(conn)
        roles = conn.execute(text("SELECT kinds, auto_kinds, limit_manga FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT auto_approve_kinds, limit_manga FROM users ORDER BY id")).all()
        default = conn.execute(text("SELECT value FROM settings WHERE key = 'limit_default_manga'")).all()
    assert [tuple(d) for d in default] == [("5",)]
    assert [tuple(r) for r in roles] == [(f"{every},manga", None, 3), ("movie,comic", "movie", None)]
    assert [tuple(u) for u in users] == [(f"{every},manga", None), ("movie", 2), (every, None)]


def test_magazines_go_only_where_every_kind_was_with_the_comics_limit():
    """Step 26: roles and auto-approve lists that had every kind (manga
    too) gain magazines; narrowed ones and ones without manga don't. The
    Magazines limit starts as the Comics one, the server's default too.
    Running it twice changes nothing more."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT, limit_comic INTEGER)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, auto_approve INTEGER, auto_approve_kinds TEXT,"
                " limit_comic INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(text("INSERT INTO settings VALUES ('limit_default_comic', '4')"))
        every = "movie,tv,book,game,comic,music,manga"
        no_manga = "movie,tv,book,game,comic,music"
        conn.execute(
            text(
                f"INSERT INTO roles VALUES (1, '{every}', '{every}', 3), (2, 'movie,comic', 'movie', NULL),"
                f" (3, '{no_manga}', NULL, 1)"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO users VALUES (1, 1, '{every}', NULL), (2, 1, 'movie', 2), (3, 0, '{every}', NULL)"
            )
        )
        migrations.step_26_magazines(conn)
        migrations.step_26_magazines(conn)
        roles = conn.execute(text("SELECT kinds, auto_kinds, limit_magazine FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT auto_approve_kinds, limit_magazine FROM users ORDER BY id")).all()
        default = conn.execute(text("SELECT value FROM settings WHERE key = 'limit_default_magazine'")).all()
    assert [tuple(d) for d in default] == [("4",)]
    assert [tuple(r) for r in roles] == [
        (f"{every},magazine", f"{every},magazine", 3),
        ("movie,comic", "movie", None),
        (no_manga, None, 1),
    ]
    assert [tuple(u) for u in users] == [(f"{every},magazine", None), ("movie", 2), (every, None)]


def test_podcasts_go_only_where_every_kind_was_with_the_music_limit():
    """Step 27: roles and auto-approve lists that had every kind (magazines
    too) gain podcasts; narrowed ones and ones without magazines don't. The
    Podcasts limit starts as the Music one, the server's default too.
    Running it twice changes nothing more."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT, limit_music INTEGER)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, auto_approve INTEGER, auto_approve_kinds TEXT,"
                " limit_music INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(text("INSERT INTO settings VALUES ('limit_default_music', '6')"))
        every = "movie,tv,book,game,comic,music,manga,magazine"
        no_magazine = "movie,tv,book,game,comic,music,manga"
        conn.execute(
            text(
                f"INSERT INTO roles VALUES (1, '{every}', '{every}', 3), (2, 'movie,music', 'movie', NULL),"
                f" (3, '{no_magazine}', NULL, 1)"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO users VALUES (1, 1, '{every}', NULL), (2, 1, 'movie', 2), (3, 0, '{every}', NULL)"
            )
        )
        conn.execute(text("CREATE TABLE requests (id INTEGER PRIMARY KEY, kind TEXT)"))
        conn.execute(text("INSERT INTO requests VALUES (1, 'movie')"))
        migrations.step_27_podcasts(conn)
        migrations.step_27_podcasts(conn)
        # Hiding podcasts marked explicit is off for every role, and no request is for one.
        assert conn.execute(text("SELECT hide_explicit_podcasts FROM roles")).scalars().all() == [0, 0, 0]
        assert conn.execute(text("SELECT explicit FROM requests")).scalars().all() == [0]
        roles = conn.execute(text("SELECT kinds, auto_kinds, limit_podcast FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT auto_approve_kinds, limit_podcast FROM users ORDER BY id")).all()
        default = conn.execute(text("SELECT value FROM settings WHERE key = 'limit_default_podcast'")).all()
    assert [tuple(d) for d in default] == [("6",)]
    assert [tuple(r) for r in roles] == [
        (f"{every},podcast", f"{every},podcast", 3),
        ("movie,music", "movie", None),
        (no_magazine, None, 1),
    ]
    assert [tuple(u) for u in users] == [(f"{every},podcast", None), ("movie", 2), (every, None)]


def test_youtube_goes_only_where_every_kind_was_with_the_podcasts_limit():
    """Step 28: roles and auto-approve lists that had every kind (podcasts
    too) gain YouTube channels; narrowed ones and ones without podcasts
    don't. The limit starts as the Podcasts one, the server's default too.
    Running it twice changes nothing more."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT, limit_podcast INTEGER)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, auto_approve INTEGER, auto_approve_kinds TEXT,"
                " limit_podcast INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(text("INSERT INTO settings VALUES ('limit_default_podcast', '4')"))
        every = "movie,tv,book,game,comic,music,manga,magazine,podcast"
        no_podcast = "movie,tv,book,game,comic,music,manga,magazine"
        conn.execute(
            text(
                f"INSERT INTO roles VALUES (1, '{every}', '{every}', 3), (2, 'movie,podcast', 'movie', NULL),"
                f" (3, '{no_podcast}', NULL, 1)"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO users VALUES (1, 1, '{every}', NULL), (2, 1, 'movie', 2), (3, 0, '{every}', NULL)"
            )
        )
        migrations.step_28_youtube(conn)
        migrations.step_28_youtube(conn)
        roles = conn.execute(text("SELECT kinds, auto_kinds, limit_youtube FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT auto_approve_kinds, limit_youtube FROM users ORDER BY id")).all()
        default = conn.execute(text("SELECT value FROM settings WHERE key = 'limit_default_youtube'")).all()
    assert [tuple(d) for d in default] == [("4",)]
    assert [tuple(r) for r in roles] == [
        (f"{every},youtube", f"{every},youtube", 3),
        ("movie,podcast", "movie", None),
        (no_podcast, None, 1),
    ]
    assert [tuple(u) for u in users] == [(f"{every},youtube", None), ("movie", 2), (every, None)]


def test_step_25_keeps_every_sign_in_and_never_gives_an_id_twice(tmp_path):
    engine = _engine(_from_090(tmp_path))
    migrations.upgrade(engine)
    with engine.begin() as conn:
        made = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'sign_ins'")).scalar()
        assert "AUTOINCREMENT" in made
        user_id = conn.execute(text("SELECT MIN(id) FROM users")).scalar()
        # sign_ins as schema 24 made it, where an id could be given twice.
        conn.execute(text("DROP TABLE sign_ins"))
        conn.execute(text(made.replace(" AUTOINCREMENT", "")))
        conn.execute(text("CREATE UNIQUE INDEX ix_sign_ins_sid_hash ON sign_ins (sid_hash)"))
        conn.execute(text("CREATE INDEX ix_sign_ins_user_id ON sign_ins (user_id)"))
        add = text(
            "INSERT INTO sign_ins (id, user_id, sid_hash, kind, label, created_at, last_seen_at)"
            " VALUES (:id, :u, :h, 'web', 'Firefox', '2026-12-30 10:00:00', '2026-12-30 10:00:00')"
        )
        for n in (3, 9):
            conn.execute(add, {"id": n, "u": user_id, "h": f"{n:064d}"})
        migrations.step_25_alerts_by_sign_in(conn)
        migrations.step_25_alerts_by_sign_in(conn)  # safe to run again
        assert (
            "AUTOINCREMENT"
            in conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'sign_ins'")).scalar()
        )
        assert conn.execute(text("SELECT id FROM sign_ins ORDER BY id")).scalars().all() == [3, 9]
        conn.execute(text("DELETE FROM sign_ins WHERE id = 9"))
        conn.execute(
            text(
                "INSERT INTO sign_ins (user_id, sid_hash, kind, label, created_at, last_seen_at)"
                " VALUES (:u, :h, 'web', 'Firefox', '2026-12-30 11:00:00', '2026-12-30 11:00:00')"
            ),
            {"u": user_id, "h": "f" * 64},
        )
        assert conn.execute(text("SELECT MAX(id) FROM sign_ins")).scalar() == 10
    assert migrations.missing_columns(engine) == []
    new = _engine(tmp_path / "new.db")
    migrations.upgrade(new)
    assert _schema(engine) == _schema(new)


def _schema_24(engine) -> list[int]:
    """Turns a new database back into schema 24's shape: sign_ins with no
    AUTOINCREMENT, alerts with no sign_in_id. Returns the sign-in ids."""
    with engine.begin() as conn:
        made = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'sign_ins'")).scalar()
        user_id = conn.execute(text("SELECT MIN(id) FROM users")).scalar()
        conn.execute(text("DROP TABLE sign_ins"))
        conn.execute(text(made.replace(" AUTOINCREMENT", "")))
        conn.execute(text("CREATE UNIQUE INDEX ix_sign_ins_sid_hash ON sign_ins (sid_hash)"))
        conn.execute(text("CREATE INDEX ix_sign_ins_user_id ON sign_ins (user_id)"))
        for table in ("push_devices", "web_push_subs"):
            conn.execute(text(f"DROP INDEX ix_{table}_sign_in_id"))
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN sign_in_id"))
        for n in (3, 9):
            conn.execute(
                text(
                    "INSERT INTO sign_ins (id, user_id, sid_hash, kind, label, created_at, last_seen_at)"
                    " VALUES (:id, :u, :h, 'web', 'Firefox', '2026-12-30 10:00:00', '2026-12-30 10:00:00')"
                ),
                {"id": n, "u": user_id, "h": f"{n:064d}"},
            )
        conn.exec_driver_sql("PRAGMA user_version = 24")
    return [3, 9]


def _with_foreign_keys(engine):
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


def test_a_step_that_fails_halfway_changes_nothing(tmp_path, monkeypatch):
    """Each step is one transaction, its table changes too: stopping
    between making sign_ins again and copying its rows loses nothing."""
    from requestarr.db import Base

    engine = _with_foreign_keys(_engine(_from_090(tmp_path)))
    migrations.upgrade(engine)
    ids = _schema_24(engine)
    real = Base.metadata.create_all

    def stops(*args, **kwargs):
        raise RuntimeError("stopped mid-step")

    monkeypatch.setattr(Base.metadata, "create_all", stops)
    with pytest.raises(RuntimeError):
        migrations.upgrade(engine)
    with engine.connect() as conn:
        assert migrations.current_version(conn) == 24
        assert conn.execute(text("SELECT id FROM sign_ins ORDER BY id")).scalars().all() == ids
        assert not conn.execute(text("SELECT 1 FROM sqlite_master WHERE name = 'sign_ins_before'")).scalar()
    # Run again as it should: every sign-in is kept, with its id.
    monkeypatch.setattr(Base.metadata, "create_all", real)
    assert migrations.upgrade(engine) == 24
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id FROM sign_ins ORDER BY id")).scalars().all() == ids
        assert (
            "AUTOINCREMENT"
            in conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'sign_ins'")).scalar()
        )
    new = _engine(tmp_path / "new.db")
    migrations.upgrade(new)
    assert _schema(engine) == _schema(new)
    assert _indexes(engine) == _indexes(new)


def _indexes(engine) -> set[tuple[str, str]]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text("SELECT tbl_name, name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")
            ).all()
        )
