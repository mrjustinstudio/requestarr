import re

import pytest

from requestarr import sessions
from requestarr.auth import COOKIE
from requestarr.config import settings
from requestarr.db import SessionLocal
from requestarr.main import create_app

from .conftest import ADMIN, client_for, make_user, sign_in


def test_status_before_setup(client):
    r = client.get("/api/auth/status").json()
    assert r == {"setup_needed": True, "user": None, "media_sign_in": [], "setup_code_needed": False}


def test_setup_makes_the_first_admin_and_signs_in(client):
    r = client.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 200
    me = client.get("/api/auth/status").json()
    assert me["setup_needed"] is False
    assert me["user"]["username"] == "Boss"
    assert me["user"]["is_admin"] is True
    assert me["user"]["auto_approve"] is True
    assert me["user"]["must_change_password"] is False
    assert client.get("/api/system/status").status_code == 200


def test_setup_only_once(admin_client):
    r = admin_client.post("/api/auth/setup", json={"username": "other", "password": "another password"})
    assert r.status_code == 409


def test_setup_refused_from_outside_the_home_network(app):
    with client_for(app, "8.8.8.8") as c:
        r = c.post("/api/auth/setup", json=ADMIN)
        assert r.status_code == 403
        assert "setup code" in r.json()["detail"]
        status = c.get("/api/auth/status").json()
        assert status["setup_needed"] is True
        assert status["setup_code_needed"] is True


def test_setup_from_outside_allowed_when_switched_on(app, monkeypatch):
    monkeypatch.setattr(settings, "allow_remote_setup", True)
    with client_for(app, "8.8.8.8") as c:
        assert c.get("/api/auth/status").json()["setup_code_needed"] is False
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 200


def logged_codes(caplog) -> list[str]:
    return re.findall(r"setup code: ([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4})", caplog.text)


def test_the_setup_code_from_the_log_works_from_anywhere(app, caplog):
    with client_for(app, "8.8.8.8") as c:
        codes = logged_codes(caplog)
        assert codes, "the code is written to the log at start-up"
        wrong = c.post("/api/auth/setup", json={**ADMIN, "setup_code": "AAAA-BBBB-CCCC"})
        assert wrong.status_code == 403
        assert "isn't right" in wrong.json()["detail"]
        assert c.get("/api/auth/status").json()["setup_needed"] is True
        # Typed loosely: small letters, spaces for dashes.
        typed = codes[-1].lower().replace("-", " ")
        assert c.post("/api/auth/setup", json={**ADMIN, "setup_code": typed}).status_code == 200
    # Used up: it's forgotten, and setup is done.
    assert app.state.setup_code is None
    with client_for(app, "8.8.8.8") as c:
        again = c.post("/api/auth/setup", json={**ADMIN, "setup_code": codes[-1]})
        assert again.status_code == 409


def test_wrong_setup_codes_are_limited_like_wrong_passwords(app, caplog):
    with client_for(app, "8.8.8.8") as c:
        answers = [
            c.post("/api/auth/setup", json={**ADMIN, "setup_code": "AAAA-BBBB-CCCC"}).status_code
            for _ in range(7)
        ]
        assert answers[0] == 403
        assert answers[-1] == 429
        # Locked out: even the right code waits.
        right = c.post("/api/auth/setup", json={**ADMIN, "setup_code": logged_codes(caplog)[-1]})
        assert right.status_code == 429


def test_no_setup_code_once_there_is_an_admin(admin_client, caplog):
    caplog.clear()
    with client_for(create_app()) as c:
        assert c.get("/api/system/health").status_code == 200
    assert not logged_codes(caplog)


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Forwarded-For": "192.168.1.20"},
        {"Forwarded": "for=192.168.1.20"},
        {"X-Real-IP": "192.168.1.20"},
    ],
)
@pytest.mark.parametrize("peer", ["172.18.0.5", "192.168.1.2"])
def test_forwarded_headers_from_an_address_that_isnt_trusted_arent_home(app, peer, headers):
    # A reverse proxy that isn't in REQUESTARR_TRUSTED_PROXIES: whoever is
    # behind it could be anyone, and the headers could be made up.
    with client_for(app, peer) as c:
        assert c.post("/api/auth/setup", json=ADMIN, headers=headers).status_code == 403
        assert c.get("/api/auth/status", headers=headers).json()["setup_code_needed"] is True


def test_a_docker_address_needs_the_setup_code_for_the_first_admin(app):
    # It may be a proxy in another container that says nothing about its
    # visitors.
    with client_for(app, "172.18.0.5") as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 403


def test_a_trusted_proxy_passes_on_who_the_visitor_is(app, monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", "172.18.0.5")
    with client_for(app, "172.18.0.5") as c:
        outside = c.post("/api/auth/setup", json=ADMIN, headers={"X-Forwarded-For": "8.8.8.8"})
        assert outside.status_code == 403
        # The proxy without saying who the visitor is.
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 403
        home = c.post(
            "/api/auth/setup",
            json=ADMIN,
            headers={"X-Forwarded-For": "192.168.1.20", "X-Forwarded-Proto": "https"},
        )
        assert home.status_code == 200
        assert "secure" in home.headers["set-cookie"].lower()


def test_forwarded_scheme_is_ignored_from_an_untrusted_address(app, admin_client):
    c = client_for(app, "172.18.0.5")
    r = c.post(
        "/api/auth/login",
        json={"username": "Boss", "password": ADMIN["password"]},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r.status_code == 200
    assert "secure" not in r.headers["set-cookie"].lower()


@pytest.mark.parametrize(
    "body",
    [
        {"username": "Boss", "password": "short"},
        {"username": "Boss", "password": "BOSS"},
        {"username": "longenough", "password": "LongEnough"},
        {"username": "x", "password": "a fine password"},
        {"username": "bad/name", "password": "a fine password"},
        {"username": "Boss", "password": "        "},
    ],
)
def test_setup_checks_names_and_passwords(client, body):
    assert client.post("/api/auth/setup", json=body).status_code == 422


def test_login_and_logout(app, admin_client):
    c = client_for(app)
    bad = c.post("/api/auth/login", json={"username": "Boss", "password": "nope nope nope"})
    assert bad.status_code == 401
    assert bad.json()["detail"] == "Wrong user name or password."
    unknown = c.post("/api/auth/login", json={"username": "ghost", "password": "nope nope nope"})
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == bad.json()["detail"]
    ok = c.post("/api/auth/login", json={"username": "bOSS", "password": ADMIN["password"]})
    assert ok.status_code == 200
    assert c.get("/api/auth/status").json()["user"]["username"] == "Boss"
    c.post("/api/auth/logout")
    assert c.get("/api/auth/status").json()["user"] is None
    assert c.get("/api/system/status").status_code == 401


def test_cookie_is_httponly_and_lax(app, admin_client):
    c = client_for(app)
    r = c.post("/api/auth/login", json={"username": "Boss", "password": ADMIN["password"]})
    header = r.headers["set-cookie"].lower()
    assert COOKIE in header and "httponly" in header and "samesite=lax" in header
    assert "secure" not in header  # plain http here; https gets Secure


def test_wrong_password_limit(app, admin_client):
    c = client_for(app, "10.0.0.9")
    for _ in range(5):
        assert (
            c.post("/api/auth/login", json={"username": "Boss", "password": "guess guess"}).status_code == 401
        )
    r = c.post("/api/auth/login", json=ADMIN)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    # Another address is not locked out.
    assert client_for(app, "10.0.0.10").post("/api/auth/login", json=ADMIN).status_code == 200


def test_change_own_password_signs_out_other_sessions(app, admin_client):
    other = sign_in(app, "Boss", ADMIN["password"])
    r = admin_client.post(
        "/api/auth/password",
        json={"current_password": ADMIN["password"], "new_password": "a brand new secret"},
    )
    assert r.status_code == 200, r.text
    assert admin_client.get("/api/system/status").status_code == 200  # this session got a new cookie
    assert other.get("/api/system/status").status_code == 401
    assert client_for(app).post("/api/auth/login", json=ADMIN).status_code == 401
    sign_in(app, "Boss", "a brand new secret")


def test_change_password_needs_the_current_one(admin_client):
    r = admin_client.post(
        "/api/auth/password", json={"current_password": "not it at all", "new_password": "a brand new secret"}
    )
    assert r.status_code == 400
    same = admin_client.post(
        "/api/auth/password", json={"current_password": ADMIN["password"], "new_password": ADMIN["password"]}
    )
    assert same.status_code == 422


def test_new_profile_must_choose_its_own_password(app, admin_client):
    make_user(admin_client, "kid", "first password 1")
    kid = sign_in(app, "kid", "first password 1")
    assert kid.get("/api/auth/status").json()["user"]["must_change_password"] is True
    assert kid.get("/api/system/status").status_code == 403
    r = kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "my own secret"}
    )
    assert r.status_code == 200
    assert kid.get("/api/system/status").status_code == 200
    assert kid.get("/api/auth/status").json()["user"]["must_change_password"] is False


def test_turned_off_profile_cannot_sign_in_and_is_signed_out(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    kid = sign_in(app, "kid", "first password 1")
    assert admin_client.patch(f"/api/users/{kid_id}", json={"is_active": False}).status_code == 200
    assert kid.get("/api/system/status").status_code == 401
    r = client_for(app).post("/api/auth/login", json={"username": "kid", "password": "first password 1"})
    assert r.status_code == 401


def test_tampered_or_old_cookie_is_refused(app, admin_client):
    token = admin_client.cookies.get(COOKIE)
    c = client_for(app)
    c.cookies.set(COOKIE, token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert c.get("/api/system/status").status_code == 401
    with SessionLocal() as db:
        data = sessions.read_token(db, token)
        assert data is not None
        assert sessions.read_token(db, token, now=data.issued + sessions.MAX_AGE + 1) is None
        assert sessions.read_token(db, "garbage") is None
        assert sessions.read_token(db, None) is None


def test_the_phone_app_signs_in_with_a_token(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    phone = client_for(app)
    r = phone.post(
        "/api/auth/login", json={"username": "kid", "password": "first password 1", "want_token": True}
    )
    assert r.status_code == 200
    token = r.json()["token"]
    # No cookie: the phone sends the token itself.
    assert COOKIE not in r.cookies and COOKIE not in phone.cookies
    assert phone.get("/api/requests").status_code == 401
    signed = {"Authorization": f"Bearer {token}"}
    assert phone.get("/api/requests", headers=signed).status_code == 200
    status = phone.get("/api/auth/status", headers=signed).json()
    assert status["user"]["username"] == "kid" and status["token"]
    assert phone.get("/api/requests", headers={"Authorization": "Bearer nonsense.abc"}).status_code == 401
    assert phone.get("/api/requests", headers={"Authorization": f"Basic {token}"}).status_code == 401
    # The web doesn't get a token back.
    assert "token" not in admin_client.get("/api/auth/status").json()


def test_a_password_change_gives_the_phone_a_new_token(app, admin_client):
    make_user(admin_client, "kid", "first password 1")
    phone = client_for(app)
    token = phone.post(
        "/api/auth/login", json={"username": "kid", "password": "first password 1", "want_token": True}
    ).json()["token"]
    old = {"Authorization": f"Bearer {token}"}
    assert phone.get("/api/requests", headers=old).status_code == 403  # has to choose a password
    r = phone.post(
        "/api/auth/password",
        json={"current_password": "first password 1", "new_password": "my own password 2"},
        headers=old,
    )
    assert r.status_code == 200
    new = {"Authorization": f"Bearer {r.json()['token']}"}
    assert phone.get("/api/requests", headers=old).status_code == 401
    assert phone.get("/api/requests", headers=new).status_code == 200


def test_tokens_are_hidden_in_the_logs(app, admin_client):
    phone = client_for(app)
    token = phone.post("/api/auth/login", json={**ADMIN, "want_token": True}).json()["token"]
    phone.get("/api/requests", headers={"Authorization": f"Bearer {token}"})
    assert token not in admin_client.get("/api/system/logs").text
