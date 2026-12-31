"""Database upgrades, one numbered step at a time.

- The database remembers its schema version in SQLite's own ``user_version``.
- A new, empty database gets every table at once and the latest version.
- An older one runs each step above its version, in order, each in its own
  transaction, and its version moves up after each step. A step that fails
  leaves the database at the last step that worked.
- Version 1 is the schema of Requestarr 0.9.0. A database from before
  versions were kept (``user_version`` 0) is brought up to it the way older
  Requestarr did it: missing tables made, missing nullable columns added.
- A database with a higher version than this Requestarr knows was made by a
  newer Requestarr. It isn't touched: Requestarr stops and says so, rather
  than guess at a schema it doesn't know.
- Steps only add: new tables, new nullable columns, filled-in values. Every
  step checks before it changes anything, so running one twice is harmless.

Adding a step: append a function to STEPS (its number is its place in the
list), and keep models.py in step with it. tests/test_migrations.py upgrades
a database made by 0.9.0 and checks it ends up exactly like a new one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import Connection, Engine, inspect, text

log = logging.getLogger(__name__)


class SchemaTooNew(RuntimeError):
    """The database was made by a newer Requestarr."""


def _columns(conn: Connection, table: str) -> set[str]:
    return {c["name"] for c in inspect(conn).get_columns(table)}


def _has_table(conn: Connection, table: str) -> bool:
    return inspect(conn).has_table(table)


def _add_column(conn: Connection, table: str, column: str, sql_type: str) -> None:
    if column in _columns(conn, table):
        return
    # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
    log.info("schema: added %s.%s", table, column)


def _rebuild_with_autoincrement(conn: Connection, table: str) -> None:
    """SQLite can't add AUTOINCREMENT to a table, so it's made again from
    the model with every row (and id) kept. Nothing points at it with a
    foreign key. Does nothing when it already has it."""
    from .db import Base

    sql = conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": table}
    ).scalar()
    if sql is None or "AUTOINCREMENT" in sql.upper():
        return
    model = Base.metadata.tables[table]
    cols = ", ".join(c for c in model.c.keys() if c in _columns(conn, table))
    old = f"{table}_before"
    # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    conn.execute(text(f"ALTER TABLE {table} RENAME TO {old}"))
    for (name,) in conn.execute(
        text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = :t AND sql IS NOT NULL"),
        {"t": old},
    ).all():
        # Reviewed: the index name is read from sqlite_master, Requestarr's own.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        conn.execute(text(f'DROP INDEX "{name}"'))
    Base.metadata.create_all(conn, tables=[model])
    # Reviewed: the column names come from Requestarr's models.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    conn.execute(text(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {old}"))
    # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    conn.execute(text(f"DROP TABLE {old}"))
    log.info("schema: %s ids are never reused now", table)


# --- the steps ---------------------------------------------------------------------


def step_1_baseline(conn: Connection) -> None:
    """Requestarr 0.9.0's schema. Databases from before versions were kept
    got new tables and nullable columns added at each start; this does the
    same once more, so any of them reaches 0.9.0's schema."""
    from .db import Base

    Base.metadata.create_all(
        conn, tables=[t for t in Base.metadata.sorted_tables if t.name in BASELINE_TABLES]
    )
    for table in Base.metadata.sorted_tables:
        if table.name not in BASELINE_TABLES:
            continue
        existing = _columns(conn, table.name)
        for column in table.columns:
            if column.name in existing or column.name not in BASELINE_TABLES[table.name]:
                continue
            if not column.nullable:
                log.warning("schema: cannot add NOT NULL column %s.%s", table.name, column.name)
                continue
            _add_column(conn, table.name, column.name, column.type.compile(dialect=conn.dialect))


def step_2_admin_keys(conn: Connection) -> None:
    """App keys get a scope ("app" for other apps asking for people, "admin"
    for scripts and dashboards) and, for admin keys, the admin they act as."""
    _add_column(conn, "service_keys", "scope", "VARCHAR(16)")
    _add_column(conn, "service_keys", "user_id", "INTEGER REFERENCES users (id) ON DELETE CASCADE")
    conn.execute(text("UPDATE service_keys SET scope = 'app' WHERE scope IS NULL"))


def step_3_alert_targets(conn: Connection) -> None:
    """Discord, ntfy and webhook targets for alerts (Settings > Webhooks)."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["alert_targets"]])


def step_4_request_choices(conn: Connection) -> None:
    """A movie or show request can carry its own quality profile and folder."""
    _add_column(conn, "requests", "quality_profile_id", "INTEGER")
    _add_column(conn, "requests", "root_folder", "VARCHAR(512)")


def step_5_auto_approve_kinds(conn: Connection) -> None:
    """Auto-approve per kind. Profiles that auto-approved everything keep
    doing so."""
    _add_column(conn, "users", "auto_approve_kinds", "VARCHAR(64)")
    conn.execute(
        text(
            "UPDATE users SET auto_approve_kinds = 'movie,tv,book,game,comic' "
            "WHERE auto_approve = 1 AND auto_approve_kinds IS NULL"
        )
    )


def step_6_media_links(conn: Connection) -> None:
    """Profiles can sign in with a Plex, Jellyfin or Emby account."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["media_links"]])


def step_7_better_copies(conn: Connection) -> None:
    """Better copies (a request marked redo, with a problem report for some
    of a season's episodes), and requests for single episodes."""
    _add_column(conn, "requests", "redo", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(conn, "requests", "episodes", "TEXT")
    _add_column(conn, "problems", "episodes", "VARCHAR(2000)")


def step_8_watch_history(conn: Connection) -> None:
    """What each profile watched on Plex (services/watching.py)."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["watches"]])


def step_9_free_ups(conn: Connection) -> None:
    """No longer needed: titles waiting to be freed up, and who asked."""
    from .db import Base

    Base.metadata.create_all(
        conn, tables=[Base.metadata.tables["free_ups"], Base.metadata.tables["free_up_asks"]]
    )


def step_10_watch_along(conn: Connection) -> None:
    """Watch as you go: show requests that follow their requester's watching,
    and why a free-up is on the list when nobody asked."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["watch_alongs"]])
    _add_column(conn, "free_ups", "reason", "VARCHAR(32)")


def step_11_roles(conn: Connection) -> None:
    """Roles an admin can change and add to. The two old roles become the
    starting roles with what they could do before, and every profile that
    isn't an admin gets the one it had. Their own limits and auto-approve
    stay theirs, ahead of the role's."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["roles"]])
    _add_column(conn, "users", "role_id", "INTEGER REFERENCES roles (id) ON DELETE SET NULL")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_role_id ON users (role_id)"))
    starting_roles(conn)
    ids = dict(conn.execute(text("SELECT key, id FROM roles WHERE key IS NOT NULL")).all())
    conn.execute(
        text("UPDATE users SET role_id = :id, role = 'user' WHERE role = 'manager' AND role_id IS NULL"),
        {"id": ids["manager"]},
    )
    conn.execute(
        text("UPDATE users SET role_id = :id, role = 'user' WHERE role <> 'admin' AND role_id IS NULL"),
        {"id": ids["user"]},
    )


# The Radarr and Sonarr settings that moved to arr_servers in step 12.
SERVER_FIELDS = (
    "url",
    "api_key",
    "root_folder",
    "quality_profile_id",
    "quality_profile_name",
    "minimum_availability",
    "anime_root_folder",
    "anime_quality_profile_id",
    "anime_quality_profile_name",
)


def step_12_servers(conn: Connection) -> None:
    """Several Radarr and Sonarr servers, some for 4K. The one of each that
    was set up becomes that service's default server, and the requests
    already sent stay with it. Roles get "Request in 4K" (off) and 4K
    auto-approve (none)."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["arr_servers"]])
    now = conn.execute(text("SELECT CURRENT_TIMESTAMP")).scalar()
    for service, name, kind in (("radarr", "Radarr", "movie"), ("sonarr", "Sonarr", "tv")):
        keys = {f"{service}_{field}": field for field in SERVER_FIELDS}
        rows = conn.execute(
            # Reviewed: the keys are built from SERVER_FIELDS and two fixed names.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text("SELECT key, value FROM settings WHERE key IN (" + ", ".join(f"'{k}'" for k in keys) + ")")
        ).all()
        saved = {keys[k]: v for k, v in rows if v not in (None, "")}
        if saved.get("url") or saved.get("api_key"):
            for field in ("quality_profile_id", "anime_quality_profile_id"):
                try:
                    saved[field] = int(saved[field]) if saved.get(field) else None
                except ValueError:
                    saved[field] = None
            values = {field: saved.get(field) for field in SERVER_FIELDS}
            conn.execute(
                # Reviewed: SERVER_FIELDS and the names joined here are fixed in this file; the values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(
                    "INSERT INTO arr_servers (service, name, "
                    + ", ".join(SERVER_FIELDS)
                    + ", is_4k, is_default,"
                    " created_at) VALUES (:service, :name, "
                    + ", ".join(f":{f}" for f in SERVER_FIELDS)
                    + ", 0, 1, :now)"
                ),
                values | {"service": service, "name": name, "now": now},
            )
            server_id = conn.execute(text("SELECT max(id) FROM arr_servers")).scalar()
        else:
            server_id = None
        # Reviewed: the keys are built from SERVER_FIELDS and two fixed names.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        conn.execute(text("DELETE FROM settings WHERE key IN (" + ", ".join(f"'{k}'" for k in keys) + ")"))
        if server_id is not None:
            _add_column(
                conn, "requests", "server_id", "INTEGER REFERENCES arr_servers (id) ON DELETE SET NULL"
            )
            conn.execute(
                text("UPDATE requests SET server_id = :id WHERE kind = :kind AND arr_id IS NOT NULL"),
                {"id": server_id, "kind": kind},
            )
    _add_column(conn, "requests", "server_id", "INTEGER REFERENCES arr_servers (id) ON DELETE SET NULL")
    _add_column(conn, "requests", "is_4k", "BOOLEAN NOT NULL DEFAULT 0")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_requests_server_id ON requests (server_id)"))
    _add_column(conn, "roles", "can_4k", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(conn, "roles", "auto_4k_kinds", "VARCHAR(64) NOT NULL DEFAULT ''")


def step_13_web_push(conn: Connection) -> None:
    """Browsers that show alerts (Web Push)."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["web_push_subs"]])


def step_14_personal_channels(conn: Connection) -> None:
    """Each person's own alert channels live with the admins' targets,
    marked with whose they are."""
    _add_column(conn, "alert_targets", "user_id", "INTEGER REFERENCES users (id) ON DELETE CASCADE")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_alert_targets_user_id ON alert_targets (user_id)"))


def step_15_language_region(conn: Connection) -> None:
    """Each person's own language and country (My account)."""
    _add_column(conn, "users", "language", "VARCHAR(16)")
    _add_column(conn, "users", "region", "VARCHAR(2)")


def step_16_routing(conn: Connection) -> None:
    """Tags for each Radarr and Sonarr, and rules for where requests go."""
    from .db import Base

    _add_column(conn, "arr_servers", "tags", "VARCHAR(500)")
    _add_column(conn, "arr_servers", "tag_requester", "BOOLEAN NOT NULL DEFAULT 0")
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["routing_rules"]])


def step_17_on_behalf(conn: Connection) -> None:
    """Requests made for someone else (who made them), a server picked
    when asking, and the role right to pick it."""
    _add_column(conn, "requests", "made_by_id", "INTEGER REFERENCES users (id) ON DELETE SET NULL")
    _add_column(conn, "requests", "server_picked", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(conn, "roles", "can_advanced", "BOOLEAN NOT NULL DEFAULT 0")


def step_18_people_sync(conn: Connection) -> None:
    """Keeping media-server people in step: the email Plex last gave each
    linked account, and when a profile was turned off for lost access."""
    _add_column(conn, "media_links", "email", "VARCHAR(255)")
    _add_column(conn, "media_links", "lost_at", "DATETIME")


def step_19_music(conn: Connection) -> None:
    """Music through Lidarr: a Music limit for roles and profiles, and a
    metadata profile for Lidarr servers. Roles that could ask for every
    kind can ask for music too, and what auto-approved every kind
    auto-approves music. A role narrowed to a few kinds (a kids' role, say)
    stays as it was: an admin adds music to it."""
    _add_column(conn, "roles", "limit_music", "INTEGER")
    _add_column(conn, "users", "limit_music", "INTEGER")
    _add_column(conn, "arr_servers", "metadata_profile_id", "INTEGER")
    _add_column(conn, "arr_servers", "metadata_profile_name", "VARCHAR(200)")
    old = ("movie", "tv", "book", "game", "comic")
    for table, column, where in (
        ("roles", "kinds", "1 = 1"),
        ("roles", "auto_kinds", "1 = 1"),
        ("users", "auto_approve_kinds", "auto_approve = 1"),
    ):
        rows = conn.execute(
            # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(f"SELECT id, {column} FROM {table} WHERE {where} AND {column} IS NOT NULL")
        ).all()
        for row_id, value in rows:
            chosen = [k for k in value.split(",") if k]
            if "music" in chosen:
                continue
            # Only where it was every kind there was.
            if not set(old) <= set(chosen):
                continue
            conn.execute(
                # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request. The values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                {"v": ",".join([*chosen, "music"]), "id": row_id},
            )


def starting_roles(conn: Connection) -> None:
    """The two roles every server starts with, as the old roles were:
    Request manager approves and sees everyone's requests, User doesn't.
    Both can ask for every kind and use every feature."""
    every = "movie,tv,book,game,comic,music,manga,magazine,podcast,youtube,subtitles"
    now = conn.execute(text("SELECT CURRENT_TIMESTAMP")).scalar()
    for key, name, approve in (("manager", "Request manager", 1), ("user", "User", 0)):
        if conn.execute(text("SELECT 1 FROM roles WHERE key = :k"), {"k": key}).first():
            continue
        conn.execute(
            text(
                "INSERT INTO roles (key, name, name_key, kinds, auto_kinds, can_approve, see_others, can_report,"
                " can_better, can_free, can_along, can_problems, can_users, can_settings, created_at)"
                " VALUES (:key, :name, :name_key, :kinds, '', :approve, :approve, 1, 1, 1, 1, 0, 0, 0, :now)"
            ),
            {
                "key": key,
                "name": name,
                "name_key": name.lower(),
                "kinds": every,
                "approve": approve,
                "now": now,
            },
        )


def step_20_problem_albums(conn: Connection) -> None:
    """Problem reports keep whose album (or book) it is, and for albums,
    which Lidarr has it."""
    _add_column(conn, "problems", "author", "VARCHAR(255)")
    _add_column(conn, "problems", "server_id", "INTEGER")


def step_21_events(conn: Connection) -> None:
    """System > Events: what admins (and profile helpers) did, kept 90 days."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["events"]])


def step_22_anime(conn: Connection) -> None:
    """Anime: tags each Radarr and Sonarr adds to it, and the series type a
    rule makes Sonarr use."""
    _add_column(conn, "arr_servers", "anime_tags", "VARCHAR(500)")
    _add_column(conn, "routing_rules", "series_type", "VARCHAR(16)")


def step_23_manga(conn: Connection) -> None:
    """Manga through Bindarr: a Manga limit for roles and profiles, and a
    server default, the same as their Comics limit. Roles that could ask for every kind can ask
    for manga too, and what auto-approved every kind auto-approves manga. A
    role narrowed to a few kinds (a kids' role, say) stays as it was: an
    admin adds manga to it."""
    _add_column(conn, "roles", "limit_manga", "INTEGER")
    _add_column(conn, "users", "limit_manga", "INTEGER")
    conn.execute(text("UPDATE roles SET limit_manga = limit_comic WHERE limit_manga IS NULL"))
    conn.execute(text("UPDATE users SET limit_manga = limit_comic WHERE limit_manga IS NULL"))
    conn.execute(
        text(
            "INSERT INTO settings (key, value) SELECT 'limit_default_manga', value FROM settings"
            " WHERE key = 'limit_default_comic'"
            " AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'limit_default_manga')"
        )
    )
    old = ("movie", "tv", "book", "game", "comic", "music")
    for table, column, where in (
        ("roles", "kinds", "1 = 1"),
        ("roles", "auto_kinds", "1 = 1"),
        ("users", "auto_approve_kinds", "auto_approve = 1"),
    ):
        rows = conn.execute(
            # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(f"SELECT id, {column} FROM {table} WHERE {where} AND {column} IS NOT NULL")
        ).all()
        for row_id, value in rows:
            chosen = [k for k in value.split(",") if k]
            if "manga" in chosen:
                continue
            # Only where it was every kind there was.
            if not set(old) <= set(chosen):
                continue
            conn.execute(
                # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request. The values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                {"v": ",".join([*chosen, "manga"]), "id": row_id},
            )


def step_24_sign_ins(conn: Connection) -> None:
    """Each sign-in is kept on the server (sign_ins), so signing out ends
    it there. Tokens from before carry no sign-in id, so they stop working:
    everyone signs in once more, the phone and TV apps too."""
    from .db import Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables["sign_ins"]])


def step_25_alerts_by_sign_in(conn: Connection) -> None:
    """Phone and browser alerts keep the sign-in they signed up from, so
    signing that one out stops them. Alerts from before have none: they
    keep working and get it when that phone or browser next opens
    Requestarr. Sign-in ids are never given out twice from now on
    (AUTOINCREMENT), so an alert never points at a newer sign-in."""
    _rebuild_with_autoincrement(conn, "sign_ins")
    for table in ("push_devices", "web_push_subs"):
        _add_column(conn, table, "sign_in_id", "INTEGER")
        # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_sign_in_id ON {table} (sign_in_id)"))


def step_26_magazines(conn: Connection) -> None:
    """Magazines through Bindarr: a Magazines limit for roles and profiles,
    and a server default, the same as their Comics limit. Roles that could
    ask for every kind can ask for magazines too, and what auto-approved
    every kind auto-approves magazines. A role narrowed to a few kinds stays
    as it was: an admin adds magazines to it."""
    _add_column(conn, "roles", "limit_magazine", "INTEGER")
    _add_column(conn, "users", "limit_magazine", "INTEGER")
    conn.execute(text("UPDATE roles SET limit_magazine = limit_comic WHERE limit_magazine IS NULL"))
    conn.execute(text("UPDATE users SET limit_magazine = limit_comic WHERE limit_magazine IS NULL"))
    conn.execute(
        text(
            "INSERT INTO settings (key, value) SELECT 'limit_default_magazine', value FROM settings"
            " WHERE key = 'limit_default_comic'"
            " AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'limit_default_magazine')"
        )
    )
    old = ("movie", "tv", "book", "game", "comic", "music", "manga")
    for table, column, where in (
        ("roles", "kinds", "1 = 1"),
        ("roles", "auto_kinds", "1 = 1"),
        ("users", "auto_approve_kinds", "auto_approve = 1"),
    ):
        rows = conn.execute(
            # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(f"SELECT id, {column} FROM {table} WHERE {where} AND {column} IS NOT NULL")
        ).all()
        for row_id, value in rows:
            chosen = [k for k in value.split(",") if k]
            # Only where it was every kind there was.
            if "magazine" in chosen or not set(old) <= set(chosen):
                continue
            conn.execute(
                # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request. The values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                {"v": ",".join([*chosen, "magazine"]), "id": row_id},
            )


def step_27_podcasts(conn: Connection) -> None:
    """Podcasts through Audiobookshelf: a Podcasts limit for roles and
    profiles, and a server default, the same as their Music limit. Roles
    that could ask for every kind can ask for podcasts too, and what
    auto-approved every kind auto-approves podcasts. A role narrowed to a few
    kinds stays as it was: an admin adds podcasts to it. Roles can hide
    podcasts marked explicit (off for every role), and a request says
    whether it's for one."""
    _add_column(conn, "roles", "limit_podcast", "INTEGER")
    _add_column(conn, "users", "limit_podcast", "INTEGER")
    _add_column(conn, "roles", "hide_explicit_podcasts", "BOOLEAN NOT NULL DEFAULT 0")
    if _has_table(conn, "requests"):
        _add_column(conn, "requests", "explicit", "BOOLEAN NOT NULL DEFAULT 0")
    conn.execute(text("UPDATE roles SET limit_podcast = limit_music WHERE limit_podcast IS NULL"))
    conn.execute(text("UPDATE users SET limit_podcast = limit_music WHERE limit_podcast IS NULL"))
    conn.execute(
        text(
            "INSERT INTO settings (key, value) SELECT 'limit_default_podcast', value FROM settings"
            " WHERE key = 'limit_default_music'"
            " AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'limit_default_podcast')"
        )
    )
    old = ("movie", "tv", "book", "game", "comic", "music", "manga", "magazine")
    for table, column, where in (
        ("roles", "kinds", "1 = 1"),
        ("roles", "auto_kinds", "1 = 1"),
        ("users", "auto_approve_kinds", "auto_approve = 1"),
    ):
        rows = conn.execute(
            # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(f"SELECT id, {column} FROM {table} WHERE {where} AND {column} IS NOT NULL")
        ).all()
        for row_id, value in rows:
            chosen = [k for k in value.split(",") if k]
            # Only where it was every kind there was.
            if "podcast" in chosen or not set(old) <= set(chosen):
                continue
            conn.execute(
                # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request. The values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                {"v": ",".join([*chosen, "podcast"]), "id": row_id},
            )


def step_28_youtube(conn: Connection) -> None:
    """YouTube channels, by hand: a YouTube channels limit for roles and
    profiles, and a server default, the same as their Podcasts limit. Roles
    that could ask for every kind can ask for YouTube channels too, and what
    auto-approved every kind auto-approves them (an admin still adds each
    one in Pinchflat). A role narrowed to a few kinds stays as it was."""
    _add_column(conn, "roles", "limit_youtube", "INTEGER")
    _add_column(conn, "users", "limit_youtube", "INTEGER")
    conn.execute(text("UPDATE roles SET limit_youtube = limit_podcast WHERE limit_youtube IS NULL"))
    conn.execute(text("UPDATE users SET limit_youtube = limit_podcast WHERE limit_youtube IS NULL"))
    conn.execute(
        text(
            "INSERT INTO settings (key, value) SELECT 'limit_default_youtube', value FROM settings"
            " WHERE key = 'limit_default_podcast'"
            " AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'limit_default_youtube')"
        )
    )
    old = ("movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast")
    for table, column, where in (
        ("roles", "kinds", "1 = 1"),
        ("roles", "auto_kinds", "1 = 1"),
        ("users", "auto_approve_kinds", "auto_approve = 1"),
    ):
        rows = conn.execute(
            # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(f"SELECT id, {column} FROM {table} WHERE {where} AND {column} IS NOT NULL")
        ).all()
        for row_id, value in rows:
            chosen = [k for k in value.split(",") if k]
            # Only where it was every kind there was.
            if "youtube" in chosen or not set(old) <= set(chosen):
                continue
            conn.execute(
                # Reviewed: the table and column names are Requestarr's own, fixed in this file, never from a request. The values are bound.
                # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                {"v": ",".join([*chosen, "youtube"]), "id": row_id},
            )


def step_29_subtitles(conn: Connection) -> None:
    """Subtitles through Bazarr: a Subtitles limit for roles and profiles,
    and a server default, the same as their Movies limit. Roles that can ask
    for better copies of movies or shows (which covered missing or wrong
    subtitles) can ask for subtitles too. Auto-approve lists don't gain it:
    those requests wait for an approver until a role says otherwise. (The
    kinds lists grew past 64 characters: SQLite doesn't hold a column to its
    length, so nothing changes in the tables for that.)"""
    _add_column(conn, "roles", "limit_subtitles", "INTEGER")
    _add_column(conn, "users", "limit_subtitles", "INTEGER")
    conn.execute(text("UPDATE roles SET limit_subtitles = limit_movie WHERE limit_subtitles IS NULL"))
    conn.execute(text("UPDATE users SET limit_subtitles = limit_movie WHERE limit_subtitles IS NULL"))
    conn.execute(
        text(
            "INSERT INTO settings (key, value) SELECT 'limit_default_subtitles', value FROM settings"
            " WHERE key = 'limit_default_movie'"
            " AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'limit_default_subtitles')"
        )
    )
    rows = conn.execute(text("SELECT id, kinds FROM roles WHERE can_better = 1 AND kinds IS NOT NULL")).all()
    for row_id, value in rows:
        chosen = [k for k in value.split(",") if k]
        if "subtitles" in chosen or not {"movie", "tv"} & set(chosen):
            continue
        conn.execute(
            text("UPDATE roles SET kinds = :v WHERE id = :id"),
            {"v": ",".join([*chosen, "subtitles"]), "id": row_id},
        )


STEPS: list[Callable[[Connection], None]] = [
    step_1_baseline,
    step_2_admin_keys,
    step_3_alert_targets,
    step_4_request_choices,
    step_5_auto_approve_kinds,
    step_6_media_links,
    step_7_better_copies,
    step_8_watch_history,
    step_9_free_ups,
    step_10_watch_along,
    step_11_roles,
    step_12_servers,
    step_13_web_push,
    step_14_personal_channels,
    step_15_language_region,
    step_16_routing,
    step_17_on_behalf,
    step_18_people_sync,
    step_19_music,
    step_20_problem_albums,
    step_21_events,
    step_22_anime,
    step_23_manga,
    step_24_sign_ins,
    step_25_alerts_by_sign_in,
    step_26_magazines,
    step_27_podcasts,
    step_28_youtube,
    step_29_subtitles,
]
SCHEMA_VERSION = len(STEPS)

# The tables and columns Requestarr 0.9.0 had (version 1). Step 1 only makes
# these, so the steps after it find the database as 0.9.0 left it.
BASELINE_TABLES: dict[str, set[str]] = {
    "users": {
        "id", "username_key", "username", "display_name", "avatar", "password_hash", "role", "is_active",
        "must_change_password", "auto_approve", "session_epoch", "created_at", "last_login_at",
        "password_changed_at", "limit_movie", "limit_tv", "limit_book", "limit_game", "limit_comic", "email",
        "email_alerts", "email_events", "push_events", "ombi_ref",
    },
    "requests": {
        "id", "user_id", "kind", "title", "units", "status", "created_at", "updated_at", "year", "tmdb_id",
        "tvdb_id", "imdb_id", "poster", "seasons", "provider", "foreign_id", "author", "formats", "details",
        "platform", "platform_name", "batch", "batch_name", "decided_by_id", "decided_at", "decline_reason",
        "arr_id", "sent_at", "error", "checked_at", "available_at", "searches", "unlisted", "ombi_ref", "source",
        "link",
    },
    "request_followers": {"id", "request_id", "user_id", "created_at"},
    "problems": {
        "id", "user_id", "request_id", "type", "note", "status", "answer", "history", "kind", "title", "year",
        "poster", "tmdb_id", "tvdb_id", "provider", "foreign_id", "platform", "platform_name", "at_time",
        "season", "episode", "fix", "fix_at", "fix_by_id", "fix_detail", "fix_arr_id", "fix_episodes", "fix_part",
        "created_at", "resolved_by_id", "resolved_at",
    },
    "alerts": {"id", "user_id", "event", "title", "body", "link", "poster", "created_at", "read_at"},
    "push_devices": {"id", "user_id", "token", "platform", "session_epoch", "created_at", "seen_at"},
    "recent_searches": {"id", "user_id", "kind", "words", "key", "platform", "platform_name", "found", "at"},
    "service_keys": {"id", "name", "key_hash", "prefix", "created_at", "last_used_at"},
    "saved_lists": {"key", "saved_at", "data"},
    "settings": {"key", "value"},
}  # fmt: skip


# --- running them ------------------------------------------------------------------


def _begin(conn: Connection) -> None:
    """Makes the step one transaction, its table changes too. Python's
    sqlite3 starts one only before a row change, so on its own each CREATE,
    ALTER or DROP is kept at once and a step that fails halfway (or a stop
    mid-step) would leave the database half-changed."""
    if not conn.connection.dbapi_connection.in_transaction:
        conn.exec_driver_sql("BEGIN")


def current_version(conn: Connection) -> int:
    return int(conn.exec_driver_sql("PRAGMA user_version").scalar() or 0)


def _set_version(conn: Connection, version: int) -> None:
    conn.exec_driver_sql(f"PRAGMA user_version = {int(version)}")


def needs_upgrade(engine: Engine) -> bool:
    """An existing database from an older schema (a new one is made whole)."""
    with engine.connect() as conn:
        return _has_table(conn, "users") and current_version(conn) < SCHEMA_VERSION


def upgrade(engine: Engine) -> int:
    """Bring the database up to SCHEMA_VERSION and return the version it
    started at (SCHEMA_VERSION for a new database)."""
    from . import models  # noqa: F401  (registers the tables)
    from .db import Base

    with engine.begin() as conn:
        _begin(conn)
        start = current_version(conn)
        if start > SCHEMA_VERSION:
            raise SchemaTooNew(
                f"This database is from a newer Requestarr (schema {start}; this one knows up to "
                f"{SCHEMA_VERSION}). Run that newer version, or restore a backup made by this one."
            )
        if not _has_table(conn, "users"):
            Base.metadata.create_all(conn)
            starting_roles(conn)
            _set_version(conn, SCHEMA_VERSION)
            return SCHEMA_VERSION
    for number in range(start + 1, SCHEMA_VERSION + 1):
        with engine.begin() as conn:
            _begin(conn)
            STEPS[number - 1](conn)
            _set_version(conn, number)
        log.info("schema: upgraded to %s (%s)", number, STEPS[number - 1].__name__)
    return start


def missing_columns(engine: Engine) -> list[str]:
    """Columns models.py has that the database doesn't: a model change with
    no step for it. Empty when the steps and models.py agree."""
    from .db import Base

    out = []
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            if not _has_table(conn, table.name):
                out.append(table.name)
                continue
            have = _columns(conn, table.name)
            out += [f"{table.name}.{c.name}" for c in table.columns if c.name not in have]
    return out
