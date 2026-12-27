import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="requestarr-test-")
os.environ["REQUESTARR_DATA_DIR"] = _TMP
# Tests call Discover's refresh themselves.
os.environ["REQUESTARR_DISCOVER_REFRESH_MINUTES"] = "0"
# Tests read the report inbox themselves.
os.environ["REQUESTARR_REPORT_INBOX_SECONDS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from requestarr import models, passwords  # noqa: E402, F401
from requestarr.db import Base, engine  # noqa: E402
from requestarr.main import create_app  # noqa: E402

# Real installs use 600,000 rounds; tests don't need to wait for them.
passwords.ITERATIONS = 1000

HOME = "192.168.1.50"
ADMIN = {"username": "Boss", "password": "correct horse battery"}


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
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
