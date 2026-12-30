"""Sign-in from a reverse proxy's header (services/proxy_sign_in.py)."""

import pytest
from sqlalchemy import select

from requestarr.config import settings
from requestarr.db import SessionLocal
from requestarr.models import MEDIA_PROXY, MediaLink, User

from .conftest import ADMIN, client_for, make_user

PROXY = "172.18.0.5"
ON = {"on": True, "header": "Remote-User", "email_header": "Remote-Email", "new_profiles": False}


@pytest.fixture
def proxied(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", PROXY)


def turn_on(admin, **changes):
    r = admin.put("/api/settings/proxy-sign-in", json=ON | changes)
    assert r.status_code == 200, r.text
    return r.json()


def who(c, name, **headers):
    r = c.get("/api/auth/status", headers={"Remote-User": name, **headers})
    assert r.status_code == 200, r.text
    return r.json()


def test_off_until_an_admin_turns_it_on(app, admin_client, proxied):
    with client_for(app, PROXY) as c:
        assert who(c, "Boss")["user"] is None
    assert admin_client.get("/api/settings/proxy-sign-in").json()["on"] is False


def test_the_proxy_signs_in_a_profile_with_that_name(app, admin_client, proxied):
    turn_on(admin_client)
    with client_for(app, PROXY) as c:
        out = who(c, "boss")
        assert out["user"]["username"] == "Boss"
        assert out["by_proxy"] is True
        # Every call is signed in the same way, with no cookie.
        assert c.get("/api/requests", headers={"Remote-User": "boss"}).status_code == 200
        assert "set-cookie" not in c.get("/api/auth/status", headers={"Remote-User": "boss"}).headers
    # Linked from then on, so renaming the profile changes nothing.
    with SessionLocal() as db:
        boss = db.scalar(select(User).where(User.username == "Boss"))
        boss.username, boss.username_key = "Chief", "chief"
        db.commit()
    with client_for(app, PROXY) as c:
        assert who(c, "Boss")["user"]["username"] == "Chief"


def test_only_a_trusted_proxy_counts(app, admin_client, proxied, monkeypatch):
    turn_on(admin_client)
    # Anyone else could send the header themselves.
    with client_for(app, "172.18.0.9") as c:
        assert who(c, "Boss")["user"] is None
    with client_for(app) as c:
        assert who(c, "Boss")["user"] is None
    # "Trust everyone" never counts for this.
    monkeypatch.setattr(settings, "trusted_proxies", "*")
    with client_for(app, PROXY) as c:
        assert who(c, "Boss")["user"] is None
    assert admin_client.get("/api/settings/proxy-sign-in").json()["seen"]["wildcard"] is True


def test_someone_new_needs_an_admin_or_gets_a_profile(app, admin_client, proxied):
    turn_on(admin_client)
    with client_for(app, PROXY) as c:
        out = who(c, "mom")
        assert out["user"] is None
        assert "mom has no Requestarr account yet" in out["proxy_problem"]
    turn_on(admin_client, new_profiles=True)
    with client_for(app, PROXY) as c:
        out = who(c, "mom.smith@example.com", **{"Remote-Email": "mom@example.com"})
        me = out["user"]
        assert me["username"] == "mom.smith"
        assert me["role"] == "user"
        # The next visit finds the same profile.
        assert who(c, "MOM.SMITH@example.com")["user"]["id"] == me["id"]
    with SessionLocal() as db:
        links = db.scalars(select(MediaLink).where(MediaLink.kind == MEDIA_PROXY)).all()
        assert [(link.user_id, link.ref) for link in links] == [(me["id"], "mom.smith@example.com")]
        # The email is kept for alerts, which they turn on themselves.
        assert db.get(User, me["id"]).email == "mom@example.com"
    # It isn't listed with the media accounts.
    profiles = admin_client.get("/api/users").json()
    assert next(p for p in profiles if p["id"] == me["id"])["media"] == []


def test_the_header_goes_before_the_cookie(app, admin_client, proxied):
    make_user(admin_client, "kid", password="first password 1")
    turn_on(admin_client)
    with client_for(app, PROXY) as c:
        r = c.post("/api/auth/login", json={"username": "kid", "password": "first password 1"})
        assert r.status_code == 200
        assert c.get("/api/auth/status").json()["user"]["username"] == "kid"
        # The proxy decides who is signed in on this browser.
        assert who(c, "Boss")["user"]["username"] == "Boss"
        # A name with no profile: the password sign-in still works.
        assert who(c, "stranger")["user"]["username"] == "kid"


def test_phone_tokens_and_turned_off_profiles(app, admin_client, proxied):
    kid = make_user(admin_client, "kid", password="first password 1")
    turn_on(admin_client)
    with client_for(app, PROXY) as c:
        r = c.post(
            "/api/auth/login", json={"username": "kid", "password": "first password 1", "want_token": True}
        )
        token = r.json()["token"]
        out = c.get(
            "/api/auth/status", headers={"Authorization": f"Bearer {token}", "Remote-User": "Boss"}
        ).json()
        assert out["user"]["username"] == "kid"
    admin_client.patch(f"/api/users/{kid['id']}", json={"is_active": False})
    with client_for(app, PROXY) as c:
        out = who(c, "kid")
        assert out["user"] is None
        assert "turned off" in out["proxy_problem"]


def test_sign_out_goes_to_the_proxy(app, admin_client, proxied):
    turn_on(admin_client, sign_out_url="https://auth.example.com/logout")
    with client_for(app, PROXY) as c:
        assert who(c, "Boss")["sign_out_url"] == "https://auth.example.com/logout"
        r = c.post("/api/auth/logout", headers={"Remote-User": "Boss"})
        assert r.json() == {"ok": True, "sign_out_url": "https://auth.example.com/logout"}
    assert admin_client.post("/api/auth/logout").json() == {"ok": True}


def test_the_settings_card_shows_what_came_through(app, proxied):
    with client_for(app, PROXY) as c:
        assert (
            c.post("/api/auth/setup", json=ADMIN, headers={"X-Forwarded-For": "192.168.1.20"}).status_code
            == 200
        )
        out = c.get(
            "/api/settings/proxy-sign-in", headers={"Remote-User": "boss", "Remote-Email": "b@example.com"}
        )
        seen = out.json()["seen"]
        assert seen == {"through_proxy": True, "wildcard": False, "name": "boss", "email": None}
        # The email header is read once it's named.
        turn_on(c, on=False)
        seen = c.get(
            "/api/settings/proxy-sign-in", headers={"Remote-User": "boss", "Remote-Email": "b@example.com"}
        )
        assert seen.json()["seen"]["email"] == "b@example.com"


@pytest.mark.parametrize(
    "changes, words",
    [
        ({"header": ""}, "Enter the header"),
        ({"header": "Cookie"}, "can't be used"),
        ({"header": "X-Api-Key"}, "can't be used"),
        ({"header": "Remote User"}, "can't be used"),
        ({"email_header": "remote-user"}, "different one"),
        ({"sign_out_url": "javascript:alert(1)"}, "http:// or https://"),
    ],
)
def test_settings_are_checked(admin_client, changes, words):
    r = admin_client.put("/api/settings/proxy-sign-in", json=ON | changes)
    assert r.status_code == 422
    assert words in r.json()["detail"]


def test_only_a_signed_in_admin_changes_it(app, admin_client):
    make_user(admin_client, "kid", password="first password 1")
    with client_for(app) as c:
        c.post("/api/auth/login", json={"username": "kid", "password": "first password 1"})
        assert c.get("/api/settings/proxy-sign-in").status_code == 403
        assert c.put("/api/settings/proxy-sign-in", json=ON).status_code == 403
