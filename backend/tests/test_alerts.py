"""Step 7: alerts in Requestarr and by email."""

import smtplib
import socket

import httpx
import pytest

from requestarr.services import alerts, config, tracking

from .conftest import make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, FakeArr


class FakeSMTP:
    sent: list = []
    fail_login = False
    unknown_host = False

    def __init__(self, host, port, timeout=None, context=None):
        if FakeSMTP.unknown_host:
            raise socket.gaierror(11001, "getaddrinfo failed")
        self.host, self.port = host, port
        self.ssl = context is not None
        self.tls = False
        self.user = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"no")
        self.user = user

    def send_message(self, msg):
        FakeSMTP.sent.append((self, msg))


class Fakes:
    def __init__(self):
        self.arr = FakeArr()


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.arr.handle))
    monkeypatch.setattr(alerts, "SYNC", True)
    monkeypatch.setattr(alerts, "SMTP", FakeSMTP)
    monkeypatch.setattr(alerts, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent = []
    FakeSMTP.fail_login = False
    FakeSMTP.unknown_host = False
    return f


@pytest.fixture
def ready(admin_client, fakes):
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/movies", "quality_profile_id": 7},
    )
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid"):
    make_user(admin, name, f"{name} password 1", must_change_password=False)
    return sign_in(app, name, f"{name} password 1")


def inbox(client) -> list[dict]:
    return client.get("/api/alerts").json()["alerts"]


def mail_server(admin, **extra):
    body = {
        "public_url": "https://requests.example.test/",
        "smtp_provider": "other",
        "smtp_host": "smtp.example.test",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "smtp_username": "sender",
        "smtp_password": "app-password-1234",
        "smtp_from": "requests@example.test",
        "smtp_from_name": "Family Requests",
        **extra,
    }
    r = admin.put("/api/settings/alerts", json=body)
    assert r.status_code == 200, r.text
    return r.json()


# --- the inbox ----------------------------------------------------------------------


def test_a_request_alerts_admins_then_the_person(app, ready, fakes):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    other = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()
    assert inbox(kid) == []
    new = inbox(ready)
    assert [a["title"] for a in new] == [
        "New request: The Matrix Reloaded (2003)",
        "New request: The Matrix (1999)",
    ]
    assert new[0]["body"] == "kid asked for it. It waits for your approval."
    assert new[0]["link"] == "/approvals" and new[0]["read"] is False
    assert ready.get("/api/alerts/count").json() == {"unread": 2}

    ready.post(f"/api/requests/{req['id']}/approve")
    ready.post(f"/api/requests/{other['id']}/decline", json={"reason": "Not this one"})
    # Export my data: the admin's alerts name kid, so only their titles go in
    # the admin's file; kid's own alerts keep their words.
    boss_file = ready.get("/api/account/export")
    assert "kid asked" not in boss_file.text
    assert {a["title"]: a["words"] for a in boss_file.json()["alerts"]} == {
        "New request: The Matrix Reloaded (2003)": None,
        "New request: The Matrix (1999)": None,
    }
    kid_file = kid.get("/api/account/export").json()
    assert {a["words"] for a in kid_file["alerts"]} >= {"It's being looked for now.", "Not this one"}
    got = {a["title"]: a["body"] for a in inbox(kid)}
    assert got == {
        "Approved: The Matrix (1999)": "It's being looked for now.",
        "Declined: The Matrix Reloaded (2003)": "Not this one",
    }

    first = inbox(kid)[0]["id"]
    assert kid.post("/api/alerts/read", json={"ids": [first]}).json() == {"unread": 1}
    # Someone else's alerts can't be touched.
    assert ready.post("/api/alerts/read", json={"ids": [first]}).json() == {"unread": 2}
    assert kid.post("/api/alerts/read", json={}).json() == {"unread": 0}


def test_clear_all_deletes_only_your_own_alerts(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604})
    assert len(inbox(ready)) == 2
    # The kid has none, so clearing theirs leaves the admin's alone.
    assert kid.post("/api/alerts/clear").json() == {"cleared": 0, "unread": 0}
    assert ready.get("/api/alerts/count").json() == {"unread": 2}
    assert ready.post("/api/alerts/clear").json() == {"cleared": 2, "unread": 0}
    assert inbox(ready) == []
    assert ready.get("/api/alerts/count").json() == {"unread": 0}
    # New alerts still arrive afterwards.
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 605})
    assert len(inbox(ready)) == 1


def test_your_own_requests_dont_alert_you(ready, fakes):
    ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert inbox(ready) == []


def test_found_and_ready(app, ready, fakes):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    radarr_id = next(iter(fakes.arr.radarr_library))
    fakes.arr.queue.append({"app": "radarr", "movieId": radarr_id})
    tracking.check_now("radarr")
    fakes.arr.queue.clear()
    fakes.arr.radarr_library[radarr_id]["hasFile"] = True
    tracking.check_now("radarr")
    got = [(a["title"], a["body"]) for a in inbox(kid)][:2]
    assert got == [
        ("Ready: The Matrix (1999)", "It's ready to watch."),
        ("Found: The Matrix (1999)", "It's on its way."),
    ]


def test_everyone_who_asked_hears_approved_found_and_ready(app, ready, fakes):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()["joined"] is True
    # Joining doesn't tell the admins again.
    assert [a["title"] for a in inbox(ready)] == ["New request: The Matrix (1999)"]
    ready.post(f"/api/requests/{req['id']}/approve")
    radarr_id = next(iter(fakes.arr.radarr_library))
    fakes.arr.queue.append({"app": "radarr", "movieId": radarr_id})
    tracking.check_now("radarr")
    fakes.arr.queue.clear()
    fakes.arr.radarr_library[radarr_id]["hasFile"] = True
    tracking.check_now("radarr")
    want = ["Ready: The Matrix (1999)", "Found: The Matrix (1999)", "Approved: The Matrix (1999)"]
    assert [a["title"] for a in inbox(kid)] == want
    assert [a["title"] for a in inbox(teen)] == want


def test_an_admin_who_joined_isnt_told_of_their_own_decision(app, ready, fakes):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "Not now"})
    assert [a["title"] for a in inbox(teen)] == ["Declined: The Matrix (1999)"]
    assert [a["title"] for a in inbox(kid)] == ["Declined: The Matrix (1999)"]
    assert "Declined: The Matrix (1999)" not in [a["title"] for a in inbox(ready)]


def test_a_title_removed_from_radarr_alerts_only_admins(app, ready, fakes):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    heard = len(inbox(kid))
    fakes.arr.radarr_library.clear()
    tracking.check_now("radarr")
    newest = inbox(ready)[0]
    assert (newest["title"], newest["body"], newest["link"]) == (
        "Removed: The Matrix (1999)",
        "Removed from Radarr. Send it again or close it on Approvals.",
        "/approvals",
    )
    assert len(inbox(kid)) == heard
    # Closing it tells them why.
    ready.post(f"/api/requests/{req['id']}/decline", json={})
    assert (inbox(kid)[0]["title"], inbox(kid)[0]["body"]) == (
        "Declined: The Matrix (1999)",
        "Removed from Radarr.",
    )


def test_a_failed_send_alerts_admins(app, ready, fakes):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    fakes.arr.down = True
    ready.post(f"/api/requests/{req['id']}/approve")
    assert inbox(ready)[0]["title"] == "Couldn't send The Matrix (1999)"
    assert "Can't reach Radarr" in inbox(ready)[0]["body"]
    assert inbox(kid) == []


def test_problem_reports_alert_both_ways(app, ready, fakes):
    fakes.arr.have_movie(603)
    kid = person(app, ready)
    p = kid.post(
        "/api/problems", json={"type": "audio", "kind": "movie", "tmdb_id": 603, "note": "German"}
    ).json()
    assert (inbox(ready)[0]["title"], inbox(ready)[0]["body"]) == (
        "Problem: The Matrix",
        "kid: Wrong language. German",
    )
    ready.post(f"/api/problems/{p['id']}/answer", json={"answer": "Swapped it"})
    assert (inbox(kid)[0]["title"], inbox(kid)[0]["body"]) == ("Fixed: The Matrix", "Swapped it")


def test_in_progress_and_cant_fix_reach_the_person(app, ready, fakes):
    fakes.arr.have_movie(603)
    mail_server(ready)
    kid = person(app, ready)
    # "My problem report" covers In progress and Can't fix too.
    kid.put(
        "/api/account/alerts",
        json={"email": "kid@example.test", "email_alerts": True, "email_events": ["problem_fixed"]},
    )
    p = kid.post("/api/problems", json={"type": "subtitles", "kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/problems/{p['id']}/status", json={"status": "working", "note": "Looking for subtitles"})
    assert (inbox(kid)[0]["title"], inbox(kid)[0]["body"]) == (
        "In progress: The Matrix",
        "Looking for subtitles",
    )
    ready.post(f"/api/problems/{p['id']}/status", json={"status": "wontfix", "note": "None exist yet"})
    assert (inbox(kid)[0]["title"], inbox(kid)[0]["body"]) == ("Can't fix: The Matrix", "None exist yet")
    assert [m["Subject"] for _, m in FakeSMTP.sent] == [
        "Requestarr: In progress: The Matrix",
        "Requestarr: Can't fix: The Matrix",
    ]
    # Reopening tells nobody.
    ready.post(f"/api/problems/{p['id']}/status", json={"status": "open"})
    assert len(inbox(kid)) == 2
    # Turning the choice off stops all three by email; the inbox still gets them.
    kid.put(
        "/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True, "email_events": []}
    )
    ready.post(f"/api/problems/{p['id']}/status", json={"status": "working", "note": "Trying again"})
    assert len(FakeSMTP.sent) == 2
    assert inbox(kid)[0]["title"] == "In progress: The Matrix"


# --- email -----------------------------------------------------------------------


def test_mail_settings_keep_the_password_secret(app, admin_client, fakes):
    out = mail_server(admin_client)
    assert out["smtp_password_set"] is True and out["email_ready"] is True
    assert "app-password-1234" not in admin_client.get("/api/settings/alerts").text
    assert out["public_url"] == "https://requests.example.test"
    assert {p["id"] for p in out["providers"]} >= {"gmail", "outlook", "icloud", "yahoo", "other"}
    # Saving again without a password keeps it.
    out = mail_server(admin_client, smtp_password=None)
    assert out["smtp_password_set"] is True
    kid = person(app, admin_client)
    assert kid.get("/api/settings/alerts").status_code == 403
    # Forgetting it stops email.
    out = admin_client.delete("/api/settings/alerts").json()
    assert (out["email_ready"], out["smtp_password_set"], out["smtp_from"]) == (False, False, None)
    assert out["public_url"] == "https://requests.example.test"


def test_a_provider_fills_in_the_server(admin_client, fakes):
    out = mail_server(
        admin_client,
        smtp_provider="gmail",
        smtp_host="ignored.example.test",
        smtp_port=25,
        smtp_username="ignored",
        smtp_from="requests@example.com",
    )
    got = (out["smtp_host"], out["smtp_port"], out["smtp_security"], out["smtp_username"])
    assert got == ("smtp.gmail.com", 587, "starttls", "requests@example.com")
    out = mail_server(admin_client, smtp_provider="resend", smtp_from="alerts@example.test")
    got = (out["smtp_host"], out["smtp_port"], out["smtp_security"], out["smtp_username"])
    assert got == ("smtp.resend.com", 465, "ssl", "resend")
    out = mail_server(admin_client, smtp_provider="brevo", smtp_username="9a1b2c@smtp-brevo.com")
    assert (out["smtp_host"], out["smtp_username"]) == ("smtp-relay.brevo.com", "9a1b2c@smtp-brevo.com")


@pytest.mark.parametrize(
    ("extra", "words"),
    [
        ({"smtp_from": None}, "Add the address emails are sent from"),
        ({"smtp_from": "not an address"}, "doesn't look like an email address"),
        ({"public_url": "requests.example.test"}, "starts with http"),
        ({"smtp_provider": "carrier-pigeon"}, "Pick a mail provider"),
        ({"smtp_provider": "outlook"}, "Microsoft's own sign-in"),
        ({"smtp_host": " "}, "Add the mail server's name"),
        ({"smtp_provider": "brevo", "smtp_username": None}, "Add the SMTP login Brevo"),
    ],
)
def test_mail_settings_are_checked(admin_client, fakes, extra, words):
    body = {
        "smtp_provider": "other",
        "smtp_host": "smtp.example.test",
        "smtp_from": "requests@example.test",
        **extra,
    }
    r = admin_client.put("/api/settings/alerts", json=body)
    assert r.status_code == 422 and words in r.json()["detail"]


def test_email_reaches_the_person(app, ready, fakes):
    mail_server(ready)
    kid = person(app, ready)
    r = kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    out = r.json()
    assert (out["email"], out["email_alerts"], out["email_ready"]) == ("kid@example.test", True, True)
    # Everyone gets their own alerts to pick from; admin ones only for admins.
    assert [c["event"] for c in out["choices"]] == [
        "request_approved",
        "request_declined",
        "request_downloading",
        "request_ready",
        "problem_fixed",
        "better_ready",
        "request_freed",
    ]
    assert out["email_events"] == sorted(c["event"] for c in out["choices"])
    admin_choices = ready.get("/api/account/alerts").json()["choices"]
    assert "request_new" in [c["event"] for c in admin_choices]

    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    [(server, msg)] = FakeSMTP.sent
    assert (server.host, server.port, server.tls, server.user) == ("smtp.example.test", 587, True, "sender")
    assert msg["To"] == "kid@example.test"
    assert msg["From"] == "Family Requests <requests@example.test>"
    assert msg["Subject"] == "Requestarr: Approved: The Matrix (1999)"
    assert "https://requests.example.test/requests" in msg.get_content()


def test_each_person_picks_which_alerts_to_email(app, ready, fakes):
    mail_server(ready)
    kid = person(app, ready)
    r = kid.put(
        "/api/account/alerts",
        json={"email": "kid@example.test", "email_alerts": True, "email_events": ["request_ready"]},
    )
    assert r.json()["email_events"] == ["request_ready"]
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    assert FakeSMTP.sent == []  # approved isn't picked
    assert inbox(kid)[0]["title"] == "Approved: The Matrix (1999)"  # the inbox still gets it
    radarr_id = next(iter(fakes.arr.radarr_library))
    fakes.arr.radarr_library[radarr_id]["hasFile"] = True
    tracking.check_now("radarr")
    [(_, msg)] = FakeSMTP.sent
    assert msg["Subject"] == "Requestarr: Ready: The Matrix (1999)"
    # Leaving the list out keeps the choice; an empty list turns them all off.
    r = kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    assert r.json()["email_events"] == ["request_ready"]
    r = kid.put(
        "/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True, "email_events": []}
    )
    assert r.json()["email_events"] == []


def test_ssl_providers_connect_with_ssl(app, ready, fakes):
    mail_server(ready, smtp_provider="yahoo", smtp_from="family@yahoo.com")
    ready.put("/api/account/alerts", json={"email": "me@example.test", "email_alerts": True})
    assert ready.post("/api/settings/alerts/test", json={}).json() == {"sent": True}
    [(server, msg)] = FakeSMTP.sent
    assert (server.host, server.port, server.ssl, server.tls) == ("smtp.mail.yahoo.com", 465, True, False)
    assert msg["To"] == "me@example.test"


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"email": "nope", "email_alerts": False}, "doesn't look like an email address"),
        ({"email_alerts": True}, "Add your email address"),
        ({"email": "kid@example.test", "email_events": ["request_new"]}, "Pick alerts from the list"),
    ],
)
def test_alert_choices_are_checked(app, admin_client, fakes, body, words):
    kid = person(app, admin_client)
    r = kid.put("/api/account/alerts", json=body)
    assert r.status_code == 422 and words in r.json()["detail"]


def test_test_alerts_say_how_each_went(app, ready, fakes):
    kid = person(app, ready)
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    assert kid.post("/api/account/alerts/test").json() == {
        "inbox": "sent",
        "email": "The mail account isn't set up yet (Settings, Email).",
        "push": "off",
        "browser": "off",
    }
    mail_server(ready)
    FakeSMTP.fail_login = True
    out = kid.post("/api/account/alerts/test").json()
    assert out["email"].startswith("The mail server turned down the user name or password.")
    german = kid.post("/api/account/alerts/test", headers={"Accept-Language": "de"}).json()
    assert german["email"].startswith("Der Mailserver hat den Benutzernamen oder das Passwort abgelehnt.")
    FakeSMTP.fail_login = False
    assert kid.post("/api/account/alerts/test").json() == {
        "inbox": "sent",
        "email": "sent",
        "push": "off",
        "browser": "off",
    }
    assert inbox(kid)[0]["title"] == "Test alert"


def test_a_members_test_email_doesnt_name_the_mail_server(app, ready, fakes):
    # The mail server, its port and the sender address are for those who set
    # mail up: a member gets a plain line, the admin the whole reason.
    mail_server(ready)
    FakeSMTP.unknown_host = True
    kid = person(app, ready)
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    out = kid.post("/api/account/alerts/test").json()
    assert out["email"] == "The email didn't go out. An admin can see why in the log."
    assert "smtp.example.test" not in str(out)
    ready.put("/api/account/alerts", json={"email": "boss@example.test", "email_alerts": True})
    out = ready.post("/api/account/alerts/test").json()
    assert out["email"] == "Can't find the mail server smtp.example.test. Check its name."


def test_the_admin_test_email(app, ready, fakes):
    mail_server(ready)
    r = ready.post("/api/settings/alerts/test", json={})
    assert r.status_code == 422 and "Type the address" in r.json()["detail"]
    assert ready.post("/api/settings/alerts/test", json={"to": "me@example.test"}).json() == {"sent": True}
    FakeSMTP.unknown_host = True
    r = ready.post("/api/settings/alerts/test", json={"to": "me@example.test"})
    assert r.status_code == 502
    assert r.json()["detail"] == "Can't find the mail server smtp.example.test. Check its name."
    kid = person(app, ready)
    assert kid.post("/api/settings/alerts/test", json={"to": "me@example.test"}).status_code == 403


def test_the_test_email_can_try_what_is_typed_first(app, ready, fakes):
    mail_server(ready)
    typed = {
        "smtp_provider": "other",
        "smtp_host": "mail.other.test",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "smtp_username": "other",
        "smtp_password": "other-password",
        "smtp_from": "family@other.test",
    }
    r = ready.post("/api/settings/alerts/test", json={"to": "me@example.test", "settings": typed})
    assert r.json() == {"sent": True}
    [(server, msg)] = FakeSMTP.sent
    assert (server.host, server.port, server.ssl) == ("mail.other.test", 465, True)
    assert msg["From"].endswith("<family@other.test>")
    # Nothing typed was kept.
    assert ready.get("/api/settings/alerts").json()["smtp_host"] == "smtp.example.test"
    # The saved password only goes to the server it was typed for.
    r = ready.post(
        "/api/settings/alerts/test",
        json={"to": "me@example.test", "settings": {**typed, "smtp_password": None}},
    )
    assert r.status_code == 422 and "Type the password again" in r.json()["detail"]
    # What's missing is said the way Save says it.
    r = ready.post(
        "/api/settings/alerts/test", json={"to": "me@example.test", "settings": {**typed, "smtp_from": ""}}
    )
    assert r.status_code == 422 and "Add the address emails are sent from" in r.json()["detail"]


def test_a_broken_mail_server_never_breaks_a_request(app, ready, fakes):
    mail_server(ready)
    FakeSMTP.fail_login = True
    kid = person(app, ready)
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    assert inbox(kid)[0]["title"] == "Approved: The Matrix (1999)"


def test_times_go_out_marked_utc(app, ready, fakes):
    # SQLite keeps no time zone. Without the UTC mark, an app read 20:25 UTC
    # as 20:25 its own time, hours off.
    from datetime import UTC, datetime

    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    when = inbox(ready)[0]["created_at"]
    assert when.endswith(("+00:00", "Z"))
    assert abs((datetime.now(UTC) - datetime.fromisoformat(when)).total_seconds()) < 60
    mine = kid.get("/api/requests").json()
    rows = mine if isinstance(mine, list) else mine.get("items", mine.get("requests", []))
    row = next(r for r in rows if r["id"] == req["id"])
    assert row["created_at"].endswith(("+00:00", "Z"))
