import os
import tempfile

import httpx

_TMP = tempfile.mkdtemp(prefix="requestarr-test-")
os.environ["REQUESTARR_DATA_DIR"] = _TMP
# Tests call Discover's refresh themselves.
os.environ["REQUESTARR_DISCOVER_REFRESH_MINUTES"] = "0"
# Tests read the report inbox themselves.
os.environ["REQUESTARR_REPORT_INBOX_SECONDS"] = "0"
# No daily backup or new-version check while tests run.
os.environ["REQUESTARR_TIMERS_ON"] = "false"
# Tests read the media libraries themselves.
os.environ["REQUESTARR_LIBRARY_SECONDS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from requestarr import migrations, models, passwords, sessions  # noqa: E402, F401
from requestarr.db import Base, engine  # noqa: E402
from requestarr.main import create_app  # noqa: E402
from requestarr.services import (  # noqa: E402
    library,
    listenbrainz,
    music,
    musicbrainz,
    photos,
    progress,
    reach,
    search_cache,
    subtitles,
)

# Real installs use 600,000 rounds; tests don't need to wait for them.
passwords.ITERATIONS = 1000

HOME = "192.168.1.50"
ADMIN = {"username": "Boss", "password": "correct horse battery"}


@pytest.fixture(autouse=True)
def fresh_db():
    # Search answers are kept for a few minutes; each test starts without them.
    search_cache.clear()
    # So are the status badges' stages.
    progress.clear()
    # And the media libraries read.
    library.clear()
    # And which connected apps answered lately (System, Status asks them at
    # once in tests, not in the background).
    reach.clear()
    reach.BACKGROUND = False
    # Cast photos: kept answers forgotten, and Wikimedia never really asked
    # (it knows nobody unless a test says otherwise).
    photos.clear()
    photos.TRANSPORT = httpx.MockTransport(lambda r: httpx.Response(200, json={"query": {"search": []}}))
    # MusicBrainz: never really asked, and no waiting a second between calls.
    musicbrainz.forget()
    musicbrainz.PACE = 0.0
    musicbrainz.TRANSPORT = httpx.MockTransport(lambda r: httpx.Response(503))
    # ListenBrainz and Lidarr's answers for Popular albums: never really asked.
    listenbrainz.forget()
    listenbrainz.TRANSPORT = httpx.MockTransport(lambda r: httpx.Response(503))
    music.forget_held()
    # Bazarr's answers: forgotten, and its background work done at once.
    subtitles.forget()
    subtitles.LATER = lambda work: work()
    # Sign-ins whose "last used" waits for a quiet database.
    sessions._retry_at.clear()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    # A new database: at the latest schema version (migrations.py).
    with engine.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version = {migrations.SCHEMA_VERSION}")
    yield


@pytest.fixture
def app():
    return create_app()


def client_for(app, ip: str = HOME) -> TestClient:
    return TestClient(app, client=(ip, 50000))


@pytest.fixture
def client(app):
    with client_for(app) as c:
        yield c


@pytest.fixture
def admin_client(client):
    r = client.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 200, r.text
    return client


def make_user(admin, username="kid", password="first password 1", **extra) -> dict:
    r = admin.post("/api/users", json={"username": username, "password": password, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def sign_in(app, username, password, ip: str = HOME) -> TestClient:
    c = client_for(app, ip)
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return c
