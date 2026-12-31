import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def _engine():
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    eng = create_engine(
        f"sqlite:///{settings.db_path}",
        future=True,
        connect_args={"check_same_thread": False},
        # A database error's text leaves out the values it was saving (a key,
        # a token, a password hash), so a logged traceback can't show them.
        hide_parameters=True,
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    return eng


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    """Make or upgrade the database (migrations.py)."""
    from . import migrations

    if migrations.needs_upgrade(engine):
        # Upgrading changes the data: keep a copy of how it was first. With
        # no copy, nothing is changed (the log says why).
        from .services import backups

        made = backups.make("before-upgrade")
        log.warning("schema: backup %s made before upgrading the database", made["name"])
    migrations.upgrade(engine)
    missing = migrations.missing_columns(engine)
    if missing:
        log.warning("schema: models.py has columns no upgrade step adds: %s", ", ".join(missing))


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
