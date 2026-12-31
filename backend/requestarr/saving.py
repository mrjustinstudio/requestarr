"""Saving rows that two saves at the same moment can both write: a double
click on Save, or two people at once.

"Look it up, then add it if it isn't there" lets both saves find nothing and
both add it, and the second breaks a unique key: an IntegrityError, a server
error. These write with SQLite's INSERT ... ON CONFLICT instead, so the
second one meets the first's row and carries on. None of them commits: they
write inside the caller's transaction, and the caller commits.

Every write to the settings table goes through put_setting or first_setting.
A rule in tests (test_saving_twice.py) keeps it that way."""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from .models import Setting

_SETTINGS = Setting.__table__


def _loaded(db: Session, key: str) -> Setting | None:
    """The settings row this session read earlier (db.get), if any."""
    return db.identity_map.get(db.identity_key(Setting, key))


def _keep_in_step(db: Session, key: str, value: str | None) -> None:
    """A row this session read before the write shows what was written, so
    reading it again in the same session gives the new value."""
    row = _loaded(db, key)
    if row is None:
        return
    if value is None:
        db.expunge(row)
    else:
        set_committed_value(row, "value", value)


def put_setting(db: Session, key: str, value: str | None) -> None:
    """Save one setting. None removes it (already gone is fine)."""
    if value is None:
        db.execute(delete(_SETTINGS).where(_SETTINGS.c.key == key))
    else:
        db.execute(
            insert(_SETTINGS)
            .values(key=key, value=value)
            .on_conflict_do_update(index_elements=[_SETTINGS.c.key], set_={"value": value})
        )
    _keep_in_step(db, key, value)


def first_settings(db: Session, values: dict[str, str]) -> dict[str, str]:
    """Save each value unless that setting has one already, and return
    what's saved. For values made once and kept (a secret, a key): two at
    once agree on one, the first saved, and both get it."""
    for key, value in values.items():
        db.execute(
            insert(_SETTINGS)
            .values(key=key, value=value)
            .on_conflict_do_update(
                index_elements=[_SETTINGS.c.key], set_={"value": value}, where=_SETTINGS.c.value == ""
            )
        )
    saved = dict(
        db.execute(select(_SETTINGS.c.key, _SETTINGS.c.value).where(_SETTINGS.c.key.in_(list(values)))).all()
    )
    for key, value in saved.items():
        _keep_in_step(db, key, value)
    return saved


def first_setting(db: Session, key: str, make: Callable[[], str]) -> str:
    """The saved value of ``key``. With none yet, ``make()`` makes one and
    it's saved (see first_settings)."""
    row = db.get(Setting, key)
    if row is not None and row.value:
        return row.value
    return first_settings(db, {key: make()})[key]


def add_once(db: Session, model, **values) -> bool:
    """Add a row unless one with the same unique key is there already (or is
    being added by another save right now). True when this one added it.
    Names no particular key, so it also works on a table whose unique key
    an old database doesn't have.

    Looks first: a write holds the database until the caller's commit, so
    the usual "it's there already" writes nothing and holds nothing."""
    table = model.__table__
    there = select(table.c[next(iter(values))]).where(*(table.c[k] == v for k, v in values.items())).limit(1)
    if db.execute(there).first() is not None:
        return False
    done = db.execute(insert(table).values(**values).on_conflict_do_nothing())
    return done.rowcount == 1


class Turns:
    """Saves of the same thing take turns; saves of other things don't wait.
    One lock per name, made when someone needs it and dropped when nobody
    holds or waits for it. Requestarr runs as one process (main.run starts
    one), so locks in memory are enough. Several names are taken in one
    order (sorted), so two saves that share names can't wait on each other.
    The same thread can take a name it holds again."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, list] = {}  # name: [lock, holders and waiters]

    def _join(self, name: str) -> threading.RLock:
        with self._guard:
            entry = self._locks.setdefault(name, [threading.RLock(), 0])
            entry[1] += 1
            return entry[0]

    def _leave(self, name: str) -> None:
        with self._guard:
            entry = self._locks[name]
            entry[1] -= 1
            if entry[1] == 0:
                del self._locks[name]

    @contextmanager
    def taken(self, names, wait: float, busy: Callable[[], Exception]) -> Iterator[None]:
        """Hold every one of ``names``, waiting up to ``wait`` seconds in
        all; past that, raise ``busy()``."""
        held: list[tuple[str, threading.RLock]] = []
        deadline = time.monotonic() + wait
        try:
            for name in sorted(set(names)):
                lock = self._join(name)
                if not lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                    self._leave(name)
                    raise busy()
                held.append((name, lock))
            yield
        finally:
            for name, lock in reversed(held):
                lock.release()
                self._leave(name)

    def __len__(self) -> int:
        with self._guard:
            return len(self._locks)


def is_clash(error: IntegrityError) -> bool:
    """A unique key broken by a second save, not some other broken rule."""
    return "UNIQUE constraint failed" in str(error.orig)


@contextmanager
def clash_means(db: Session, problem: Callable[[], Exception]) -> Iterator[None]:
    """For the saving (flush and commit) of a row with a unique name: when
    another save took the same name a moment ago, roll back and raise
    ``problem()``, the answer the check before saving gives. Any other
    IntegrityError is raised as it is."""
    try:
        yield
    except IntegrityError as e:
        db.rollback()
        if not is_clash(e):
            raise
        raise problem() from e
