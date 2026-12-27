from requestarr import logbuffer
from requestarr.main import reset_password

from .conftest import client_for, make_user, sign_in


def test_health_is_open(client):
    r = client.get("/api/system/health")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"


def test_unknown_api_path_is_404(client):
    assert client.get("/api/nothing-here").status_code == 404


def test_logs_are_for_admins_and_hide_secrets(app, admin_client):
    client_for(app).post("/api/auth/login", json={"username": "Boss", "password": "wrong wrong"})
    import logging

    logging.getLogger("requestarr.test").warning("token=abc123secret password=hunter22")
    r = admin_client.get("/api/system/logs", params={"q": "Wrong user name"})
    assert r.status_code == 200
    assert any("Wrong user name" in e["message"] for e in r.json()["entries"])
    text = str(admin_client.get("/api/system/logs").json()["entries"])
    assert "abc123secret" not in text and "hunter22" not in text
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    assert kid.get("/api/system/logs").status_code == 403
    assert admin_client.get("/api/system/logs", params={"level": "LOUD"}).status_code == 400
    assert admin_client.delete("/api/system/logs").status_code == 200
    assert len(logbuffer.buffer) == 0


def test_reset_password_from_the_host(app, admin_client, capsys):
    assert reset_password("nobody") == 1
    assert reset_password("boss") == 0
    out = capsys.readouterr().out
    temp = out.split("Temporary password for boss: ")[1].split()[0]
    c = sign_in(app, "Boss", temp)
    assert c.get("/api/auth/status").json()["user"]["must_change_password"] is True
    assert admin_client.get("/api/system/status").status_code == 401  # old session ended
