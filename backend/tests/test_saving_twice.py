"""Two saves of the same thing at the same moment: a double click, or two
people at once. Neither may end in a server error, and nothing is saved twice."""

import logging
import threading
import time

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError

from requestarr import logbuffer, sessions
from requestarr.api import settings as settings_api
from requestarr.api import users as users_api
from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, PushDevice, RequestFollower, Role, Setting, User
from requestarr.saving import add_once, put_setting
from requestarr.services import photos, push, requesting, roles, tmdb

from .conftest import ADMIN, make_user, sign_in
from .test_requests import connect

PASSWORD = "first password 1"


def at_once(*calls):
    """Run each call in its own thread, all let go together. Returns what
    each returned, or the exception it raised."""
    gate = threading.Barrier(len(calls))
    out: list = [None] * len(calls)

    def run(i, call):
        gate.wait(5)
        try:
            out[i] = call()
        except Exception as e:  # noqa: BLE001 - the test looks at what each one did
            out[i] = e

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return out


def count(model, *where) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def held_up(monkeypatch, module, name, parties=2):
    """Make ``module.name`` wait until ``parties`` callers have reached it, so
    every save has made its checks before any of them saves."""
    gate = threading.Barrier(parties)
    real = getattr(module, name)

    def waiting(*args, **kwargs):
        gate.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, waiting)


# --- settings ---------------------------------------------------------------------------


def test_two_saves_of_a_new_setting_at_once_both_work():
    def save(on):
        with SessionLocal() as db:
            photos.set_badges(db, on)

    for _ in range(40):
        with SessionLocal() as db:
            db.execute(delete(Setting).where(Setting.key == photos.BADGES_KEY))
            db.commit()
        out = at_once(lambda: save(True), lambda: save(False))
        assert out == [None, None], out
        assert count(Setting, Setting.key == photos.BADGES_KEY) == 1


def test_a_setting_saved_after_it_was_read_reads_back_new():
    from requestarr import saving

    with SessionLocal() as db:
        saving.put_setting(db, "t_colour", "red")
        db.commit()
        assert db.get(Setting, "t_colour").value == "red"
        saving.put_setting(db, "t_colour", "blue")
        db.commit()
        assert db.get(Setting, "t_colour").value == "blue"
        saving.put_setting(db, "t_colour", None)
        db.commit()
        assert db.get(Setting, "t_colour") is None
        saving.put_setting(db, "t_colour", None)
        saving.put_setting(db, "t_colour", "green")
        db.commit()
        assert db.get(Setting, "t_colour").value == "green"


def test_put_setting_leaves_the_commit_to_the_caller():
    from requestarr import saving

    with SessionLocal() as db:
        saving.put_setting(db, "t_left", "kept?")
        db.rollback()
    assert count(Setting, Setting.key == "t_left") == 0


def test_a_secret_made_by_two_at_once_is_the_same_for_both(monkeypatch):
    with SessionLocal() as db:
        db.execute(delete(Setting).where(Setting.key == sessions.SECRET_KEY))
        db.commit()
    made = iter(["made-first", "made-second"])
    lock = threading.Lock()

    def token_hex(_n):
        with lock:
            return next(made)

    monkeypatch.setattr(sessions.secrets, "token_hex", token_hex)
    # Both look and find no secret before either saves one.
    real_get = SessionLocal.class_.get
    gate = threading.Barrier(2)

    def get(self, model, ident, **kw):
        row = real_get(self, model, ident, **kw)
        if model is Setting and ident == sessions.SECRET_KEY:
            gate.wait(5)
        return row

    monkeypatch.setattr(SessionLocal.class_, "get", get)

    def secret():
        with SessionLocal() as db:
            return sessions._secret(db)

    out = at_once(secret, secret)
    monkeypatch.setattr(SessionLocal.class_, "get", real_get)
    with SessionLocal() as db:
        saved = db.get(Setting, sessions.SECRET_KEY).value.encode()
    assert out[0] == out[1] == saved, out


# --- requests ---------------------------------------------------------------------------


@pytest.fixture
def slow_radarr(admin_client, monkeypatch):
    from .test_requests import FakeArr, config

    fake = FakeArr()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    connect(admin_client, "radarr")
    # A pause between "is it requested already?" and saving the request,
    # long enough that two asks at once are both past the check before
    # either one saves (unless they take turns).
    real = requesting.save

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(requesting, "save", slow)
    return admin_client


def test_a_double_click_on_request_makes_one_request(app, slow_radarr):
    make_user(slow_radarr, "kid", PASSWORD, must_change_password=False)
    first, second = sign_in(app, "kid", PASSWORD), sign_in(app, "kid", PASSWORD)
    ask = {"kind": "movie", "tmdb_id": 603}
    out = at_once(
        lambda: first.post("/api/requests", json=ask), lambda: second.post("/api/requests", json=ask)
    )
    assert sorted(r.status_code for r in out) == [201, 409], [r.text for r in out]
    told = next(r for r in out if r.status_code == 409).json()["detail"]
    assert told == "The Matrix is already requested. It's on your My requests."
    assert count(MediaRequest) == 1


def test_two_people_asking_at_once_share_one_request(app, slow_radarr):
    make_user(slow_radarr, "kid", PASSWORD, must_change_password=False)
    make_user(slow_radarr, "pat", PASSWORD, must_change_password=False)
    kid, pat = sign_in(app, "kid", PASSWORD), sign_in(app, "pat", PASSWORD)
    ask = {"kind": "movie", "tmdb_id": 603}
    out = at_once(lambda: kid.post("/api/requests", json=ask), lambda: pat.post("/api/requests", json=ask))
    assert [r.status_code for r in out] == [201, 201], [r.text for r in out]
    assert out[0].json()["id"] == out[1].json()["id"]
    assert count(MediaRequest) == 1 and count(RequestFollower) == 1


def test_a_request_waits_its_turn_and_gives_up_politely(app, slow_radarr, monkeypatch):
    monkeypatch.setattr(requesting, "ASK_WAIT", 0.05)
    make_user(slow_radarr, "kid", PASSWORD, must_change_password=False)
    make_user(slow_radarr, "sam", PASSWORD, must_change_password=False)
    first, second = sign_in(app, "kid", PASSWORD), sign_in(app, "sam", PASSWORD)
    # The first holds its turn until the second has given up, however slow
    # the machine is.
    gave_up = threading.Event()
    real_save, real_busy = requesting.save, requesting._busy

    def held(*args, **kwargs):
        gave_up.wait(10)
        return real_save(*args, **kwargs)

    def busy():
        gave_up.set()
        return real_busy()

    monkeypatch.setattr(requesting, "save", held)
    monkeypatch.setattr(requesting, "_busy", busy)
    out = at_once(
        lambda: first.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}),
        lambda: second.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}),
    )
    codes = sorted(r.status_code for r in out)
    assert codes == [201, 503], [r.text for r in out]
    told = next(r for r in out if r.status_code == 503).json()["detail"]
    assert told == "Requestarr is still saving another request. Try again in a moment."
    assert len(requesting._TURNS) == 0  # the one that gave up let go too


def test_asks_for_other_titles_dont_wait(app, slow_radarr, monkeypatch):
    """Only the same title takes turns: a slow ask holds up nobody else."""
    monkeypatch.setattr(requesting, "ASK_WAIT", 0.05)
    make_user(slow_radarr, "kid", PASSWORD, must_change_password=False)
    first, second = sign_in(app, "kid", PASSWORD), sign_in(app, "kid", PASSWORD)
    out = at_once(
        lambda: first.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}),
        lambda: second.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}),
    )
    assert [r.status_code for r in out] == [201, 201], [r.text for r in out]
    assert len(requesting._TURNS) == 0  # each title's turn is dropped once nobody holds it


def test_a_batch_takes_every_titles_turn_in_one_order(monkeypatch):
    """Two batches that share titles, in any order, can't wait on each other:
    each takes its titles' turns sorted."""
    order: dict[str, list[str]] = {}
    real_join = requesting._TURNS._join

    def join(name):
        order.setdefault(threading.current_thread().name, []).append(name)
        time.sleep(0.01)  # room for the others to step in between
        return real_join(name)

    monkeypatch.setattr(requesting._TURNS, "_join", join)
    done = []

    def batch(titles):
        with requesting.one_at_a_time("book", titles):
            done.append(titles)

    out = at_once(lambda: batch(["b", "a", "c"]), lambda: batch(["c", "b"]), lambda: batch(["a"]))
    assert out == [None, None, None]
    assert len(done) == 3
    assert sorted(map(len, order.values())) == [1, 2, 3]
    assert all(names == sorted(names) for names in order.values())
    assert len(requesting._TURNS) == 0


# --- roles and people ----------------------------------------------------------------


def test_two_new_roles_with_one_name_at_once(app, admin_client, monkeypatch):
    other = sign_in(app, ADMIN["username"], ADMIN["password"])
    held_up(monkeypatch, roles, "starter")
    out = at_once(
        lambda: admin_client.post("/api/roles", json={"name": "Night owls"}),
        lambda: other.post("/api/roles", json={"name": "night  owls"}),
    )
    assert sorted(r.status_code for r in out) == [201, 409], [r.text for r in out]
    told = next(r for r in out if r.status_code == 409).json()["detail"]
    assert told.startswith("There's a role called ") and told.endswith(" already.")
    assert count(Role, Role.name_key == "night owls") == 1


def test_two_new_users_with_one_name_at_once(app, admin_client, monkeypatch):
    other = sign_in(app, ADMIN["username"], ADMIN["password"])
    held_up(monkeypatch, users_api, "hash_password")
    body = {"username": "sam", "password": PASSWORD}
    out = at_once(
        lambda: admin_client.post("/api/users", json=body),
        lambda: other.post("/api/users", json=body | {"username": "Sam"}),
    )
    assert sorted(r.status_code for r in out) == [201, 409], [r.text for r in out]
    assert next(r for r in out if r.status_code == 409).json()["detail"] == "That user name is taken."
    assert count(User, User.username_key == "sam") == 1


# --- phones -------------------------------------------------------------------------------


def test_a_phone_signing_up_twice_at_once(admin_client):
    with SessionLocal() as db:
        boss_id = db.scalar(select(User.id))

    def register(token):
        with SessionLocal() as db:
            push.register(db, db.get(User, boss_id), token, "ios")

    for n in range(25):
        token = f"ExponentPushToken[round-{n}]"
        out = at_once(lambda t=token: register(t), lambda t=token: register(t))
        assert out == [None, None], out
        assert count(PushDevice, PushDevice.token == token) == 1


# --- the safety net -------------------------------------------------------------------------


def test_a_clash_that_slips_through_is_a_409_in_words_and_logged(admin_client, monkeypatch, caplog):
    def clash(db, on):
        raise IntegrityError("INSERT INTO settings", {}, Exception("UNIQUE constraint failed: settings.key"))

    monkeypatch.setattr(photos, "set_badges", clash)
    with caplog.at_level(logging.ERROR):
        r = admin_client.put("/api/settings/photos", json={"badges": False})
    assert r.status_code == 409
    assert r.json() == {
        "detail": "Someone saved the same thing at the same moment. Reload the page to see it, then try again."
    }
    # The route and the database's own words, not the whole exception.
    said = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.ERROR]
    assert said == [
        "A save clashed with another one: PUT /api/settings/photos, at api/settings.py:"
        f"{_line_of(settings_api, 'photos.set_badges(')} in save_photos: "
        "UNIQUE constraint failed: settings.key"
    ]
    assert not any(rec.exc_info for rec in caplog.records if rec.levelno == logging.ERROR)
    assert "UNIQUE constraint" not in r.text


def _line_of(module, text: str) -> int:
    """The line of ``module`` that has ``text`` (once)."""
    import inspect

    lines = inspect.getsource(module).splitlines()
    found = [n for n, line in enumerate(lines, 1) if text in line]
    assert len(found) == 1, found
    return found[0]


def test_another_broken_database_rule_is_still_a_server_error(admin_client, monkeypatch):
    """Only a unique key broken by a second save is a 409: any other broken
    rule is a bug."""

    def broken(db, on):
        raise IntegrityError("INSERT INTO x", {}, Exception("FOREIGN KEY constraint failed"))

    monkeypatch.setattr(photos, "set_badges", broken)
    with pytest.raises(IntegrityError):
        admin_client.put("/api/settings/photos", json={"badges": False})


def test_adding_what_is_there_already_writes_nothing(admin_client):
    """A write holds the database until the commit, so add_once looks first."""
    with SessionLocal() as db:
        me = db.scalar(select(User.id))
        assert add_once(db, PushDevice, token="ExponentPushToken[here]", user_id=me)
        db.commit()
        assert not add_once(db, PushDevice, token="ExponentPushToken[here]", user_id=me)
        assert not db.connection().connection.dbapi_connection.in_transaction
    assert count(PushDevice) == 1


# --- saved values stay out of the logs -----------------------------------------------

UNSEEN = "words that stay out of every log 0731"  # made up; stands for a key or token


def _seen_in(client) -> list[str]:
    """Where UNSEEN shows: the log file, the Logs page, Copy diagnostics."""
    places = []
    folder = logbuffer.log_dir()
    assert folder is not None  # the real log setup, file and all
    if UNSEEN in (folder / logbuffer.LOG_FILE).read_text(encoding="utf-8"):
        places.append("log file")
    if UNSEEN in client.get("/api/system/logs", params={"limit": 1000}).text:
        places.append("Logs page")
    if UNSEEN in client.get("/api/system/diagnostics").text:
        places.append("Copy diagnostics")
    return places


def test_a_failing_save_of_a_secret_keeps_it_out_of_the_logs(admin_client, monkeypatch):
    # 1. A failing write logged with its whole traceback, as a timer's error is.
    with SessionLocal() as db:
        put_setting(db, tmdb.KEY_SETTING, "the first one saved")
        db.commit()
        try:
            db.execute(insert(Setting.__table__).values(key=tmdb.KEY_SETTING, value=UNSEEN))
        except IntegrityError:
            logging.getLogger("requestarr.test").exception("Saving the TMDB key failed")
        db.rollback()

    # 2. A save through the app that clashes and reaches the 409 answer.
    monkeypatch.setattr(tmdb.Tmdb, "check", lambda self: None)

    def old_style(db, key):
        db.execute(insert(Setting.__table__).values(key=tmdb.KEY_SETTING, value=key))

    monkeypatch.setattr(settings_api.tmdb, "set_key", old_style)
    r = admin_client.put("/api/settings/tmdb", json={"key": UNSEEN})
    assert r.status_code == 409, r.text

    text = (logbuffer.log_dir() / logbuffer.LOG_FILE).read_text(encoding="utf-8")
    assert "Saving the TMDB key failed" in text and "SQL parameters hidden" in text
    assert "A save clashed with another one: PUT /api/settings/tmdb, at api/settings.py:" in text
    assert _seen_in(admin_client) == []


def test_every_setting_write_goes_through_saving():
    """put_setting and first_setting(s) in saving.py are the only code that
    adds a settings row; a plain db.add(Setting(...)) can clash."""
    import re
    from pathlib import Path

    import requestarr

    made_here = re.compile(r"(?<!\w)Setting\(")
    found = [
        path.name
        for path in Path(requestarr.__file__).parent.rglob("*.py")
        if path.name not in ("saving.py", "models.py") and made_here.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []
