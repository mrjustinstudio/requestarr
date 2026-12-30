"""Fixes from the Dec 11 security review."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from requestarr import auth
from requestarr.config import settings
from requestarr.login_throttle import LoginThrottle, bucket

from .conftest import ADMIN, client_for, make_user, sign_in

# --- forged requests from other sites -------------------------------------------------


def test_other_sites_pages_cant_make_changes(admin_client):
    body = {"username": "sneaky", "password": "sneaky password 1", "role": "admin"}
    # A page on a sibling site (same domain name): the browser says same-site.
    r = admin_client.post("/api/users", json=body, headers={"Sec-Fetch-Site": "same-site"})
    assert r.status_code == 403
    assert admin_client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    # An older browser with only an Origin from somewhere else.
    r = admin_client.post("/api/users", json=body, headers={"Origin": "https://dsm.example.test"})
    assert r.status_code == 403
    assert "sneaky" not in admin_client.get("/api/users").text
    # Requestarr's own pages, and apps that aren't browsers, go through.
    r = admin_client.post("/api/users", json=body, headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 201, r.text
    body["username"] = "sneaky2"
    r = admin_client.post("/api/users", json=body, headers={"Origin": "http://testserver"})
    assert r.status_code == 201, r.text
    # Reading is never blocked (it changes nothing).
    assert admin_client.get("/api/users", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


def test_security_headers_and_no_public_api_docs(app):
    with TestClient(app, base_url="https://testserver", client=("192.168.1.50", 50000)) as c:
        r = c.get("/api/auth/status")
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["strict-transport-security"].startswith("max-age=")
        assert r.headers["cross-origin-opener-policy"] == "same-origin"
        for path in ("/docs", "/redoc", "/openapi.json"):
            # 404, or the website's own page when it's built: never an API description.
            r = c.get(path)
            assert r.status_code == 404 or "swagger" not in r.text.lower() and '"openapi"' not in r.text, path
    with client_for(app) as c:
        assert "strict-transport-security" not in c.get("/api/auth/status").headers


# --- a removed profile's sign-ins -----------------------------------------------------


def test_a_removed_profiles_sign_in_doesnt_fit_the_next_profile(app, admin_client):
    kid = make_user(admin_client, "kid", "kid password 1", must_change_password=False)
    old = sign_in(app, "kid", "kid password 1")
    assert old.get("/api/auth/status").json()["user"]["username"] == "kid"
    assert admin_client.delete(f"/api/users/{kid['id']}").status_code == 204
    bob = make_user(admin_client, "bob", "bob password 1", must_change_password=False, role="admin")
    assert bob["id"] == kid["id"]  # SQLite hands out the same id again
    assert old.get("/api/auth/status").json()["user"] is None
    assert old.get("/api/users").status_code == 401


# --- saved passwords only go where they were typed for ---------------------------------

MAIL = {
    "smtp_provider": "other",
    "smtp_host": "smtp.example.test",
    "smtp_port": 587,
    "smtp_security": "starttls",
    "smtp_username": "sender",
    "smtp_password": "app-password-1234",
    "smtp_from": "requests@example.test",
}


def test_the_saved_mail_password_stays_with_its_server(admin_client):
    assert admin_client.put("/api/settings/alerts", json=MAIL).status_code == 200
    kept = MAIL | {"smtp_password": None}
    # Same server, other details changed: the saved password stays.
    r = admin_client.put("/api/settings/alerts", json=kept | {"smtp_from_name": "Family"})
    assert r.status_code == 200 and r.json()["smtp_password_set"] is True
    # Another server, or another login, needs the password typed again.
    for change in ({"smtp_host": "mail.elsewhere.test"}, {"smtp_username": "other"}, {"smtp_port": 25}):
        r = admin_client.put("/api/settings/alerts", json=kept | change)
        assert r.status_code == 422 and "password again" in r.json()["detail"], change
    assert admin_client.get("/api/settings/alerts").json()["smtp_host"] == "smtp.example.test"
    r = admin_client.put("/api/settings/alerts", json=MAIL | {"smtp_host": "mail.elsewhere.test"})
    assert r.status_code == 200
    # Never in the clear.
    r = admin_client.put("/api/settings/alerts", json=MAIL | {"smtp_security": "none"})
    assert r.status_code == 422
    r = admin_client.put(
        "/api/settings/alerts",
        json=MAIL | {"smtp_security": "none", "smtp_password": "", "smtp_username": None},
    )
    assert r.status_code == 200, r.text


# --- the wrong-password limit ---------------------------------------------------------


def test_strangers_cant_lock_the_family_out(app, admin_client):
    for i in range(20):
        c = client_for(app, f"203.0.113.{i}")
        r = c.post("/api/auth/login", json={"username": ADMIN["username"], "password": "wrong password"})
        assert r.status_code == 401
    # Sign-in from outside is closed for now...
    r = client_for(app, "198.51.100.7").post("/api/auth/login", json=ADMIN)
    assert r.status_code == 429
    # ...but not at home, and not for people already signed in.
    assert client_for(app, "192.168.1.77").post("/api/auth/login", json=ADMIN).status_code == 200
    r = admin_client.post(
        "/api/auth/password",
        json={"current_password": ADMIN["password"], "new_password": "a brand new password"},
    )
    assert r.status_code == 200, r.text


def test_ipv6_counts_per_network():
    assert bucket("2001:db8:1:2::5") == bucket("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"
    assert bucket("::ffff:192.168.1.5") == "192.168.1.5"
    assert bucket("unknown") == "unknown"
    t = LoginThrottle(max_per_client=2)
    t.failed("2001:db8:1:2::5")
    t.failed("2001:db8:1:2::6")
    assert t.retry_after("2001:db8:1:2::7") > 0
    assert t.retry_after("2001:db8:1:3::7") == 0


def test_home_means_the_home_ranges_only():
    for ip in ("192.168.1.5", "10.0.0.2", "172.17.0.1", "127.0.0.1", "::1", "fd00::5", "::ffff:192.168.1.5"):
        assert auth.is_home_address(ip), ip
    for ip in ("8.8.8.8", "2002:c0a8:105::1", "2001:0:4136::1", "192.0.2.1", "2001:db8::1", "unknown"):
        assert not auth.is_home_address(ip), ip


def test_the_proxy_without_a_visitor_address_isnt_home(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", "172.16.0.0/12")

    def req(host, headers=None):
        return SimpleNamespace(client=SimpleNamespace(host=host), headers=headers or {})

    assert auth.client_ip(req("172.17.0.1")) == "unknown"
    assert auth.client_ip(req("172.17.0.1", {"x-forwarded-for": "203.0.113.5"})) == "172.17.0.1"
    assert auth.client_ip(req("192.168.1.50")) == "192.168.1.50"
    assert auth.client_ip(req("127.0.0.1")) == "127.0.0.1"


def test_home_needs_a_plain_home_address():
    def req(visitor, headers=None, peer=None, trusted=False):
        return SimpleNamespace(
            client=SimpleNamespace(host=visitor),
            headers=headers or {},
            scope={auth.PEER: (peer or visitor, trusted)},
        )

    assert auth.from_home(req("192.168.1.50"))
    assert not auth.from_home(req("8.8.8.8"))
    # Forwarded headers from an address that isn't trusted: not home, so
    # these sign-ins count toward the everyone-wide limit.
    assert not auth.from_home(req("192.168.1.50", {"x-forwarded-for": "192.168.1.9"}))
    assert not auth.from_home(req("172.18.0.5", {"forwarded": "for=10.0.0.4"}))
    # A Docker address counts as home, except for making the first admin.
    assert auth.from_home(req("172.18.0.5"))
    assert not auth.from_home(req("172.18.0.5"), first_admin=True)
    assert not auth.from_home(req("::ffff:172.18.0.5"), first_admin=True)
    # Through a trusted proxy, the visitor's own address decides.
    through = {"x-forwarded-for": "192.168.1.9"}
    assert auth.from_home(req("192.168.1.9", through, peer="172.18.0.5", trusted=True), first_admin=True)
    assert not auth.from_home(req("8.8.8.8", through, peer="172.18.0.5", trusted=True))


# --- test alerts ----------------------------------------------------------------------


def test_test_alerts_are_capped(app, admin_client):
    make_user(admin_client, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    for _ in range(10):
        assert kid.post("/api/account/alerts/test").status_code == 200
    assert kid.post("/api/account/alerts/test").status_code == 429
    # Someone else's count is their own.
    assert admin_client.post("/api/account/alerts/test").status_code == 200
