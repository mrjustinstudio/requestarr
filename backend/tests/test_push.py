"""Phone alerts: the app signs its phone up, alerts reach it through Expo."""

import json
import logging

import httpx
import pytest

from requestarr.config import settings
from requestarr.services import alerts, config, push

from .conftest import ADMIN, make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, FakeArr

PHONE = "ExponentPushToken[kid-phone-0001]"
TABLET = "ExponentPushToken[kid-tablet-002]"


class FakeExpo:
    def __init__(self):
        self.sent: list[dict] = []
        self.gone: set[str] = set()
        self.down = False
        self.auth: str | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == push.PUSH_URL
        if self.down:
            return httpx.Response(503)
        messages = json.loads(request.content)
        self.sent.extend(messages)
        self.auth = request.headers.get("authorization")
        data = [
            {"status": "error", "message": "gone", "details": {"error": "DeviceNotRegistered"}}
            if m["to"] in self.gone
            else {"status": "ok", "id": "ticket"}
            for m in messages
        ]
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def expo(monkeypatch):
    fake, arr = FakeExpo(), FakeArr()

    def route(request):
        return fake.handle(request) if request.url.host == "exp.host" else arr.handle(request)

    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(route))
    monkeypatch.setattr(alerts, "SYNC", True)
    fake.arr = arr
    return fake


@pytest.fixture
def ready(admin_client, expo):
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/movies", "quality_profile_id": 7},
    )
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid"):
    make_user(admin, name, f"{name} password 1", must_change_password=False)
    return sign_in(app, name, f"{name} password 1")


def test_a_signed_up_phone_gets_the_alerts(app, ready, expo):
    kid = person(app, ready)
    out = kid.post("/api/account/push", json={"token": PHONE, "platform": "ios"}).json()
    assert out["push_devices"] == 1
    assert out["push_events"] == sorted(c["event"] for c in out["choices"])
    ready.post("/api/account/push", json={"token": "ExpoPushToken[boss-phone-01]", "platform": "android"})

    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    [to_admin] = expo.sent
    assert to_admin["to"] == "ExpoPushToken[boss-phone-01]"
    assert to_admin["title"] == "New request: The Matrix (1999)"
    assert to_admin["data"] == {"link": "/approvals"}
    assert to_admin["channelId"] == "alerts"

    ready.post(f"/api/requests/{req['id']}/approve")
    msg = expo.sent[-1]
    assert (msg["to"], msg["title"], msg["data"]) == (
        PHONE,
        "Approved: The Matrix (1999)",
        {"link": "/requests"},
    )
    assert msg["body"] == "It's being looked for now."


def test_each_person_picks_their_phone_alerts(app, ready, expo):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    r = kid.put("/api/account/alerts", json={"push_events": ["request_ready"]})
    assert r.json()["push_events"] == ["request_ready"]
    assert r.json()["email_events"] == sorted(c["event"] for c in r.json()["choices"])  # email untouched
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    assert [m["to"] for m in expo.sent] == []  # approved isn't picked; the admin has no phone
    r = kid.put("/api/account/alerts", json={"push_events": ["request_new"]})
    assert r.status_code == 422  # admin-only alert


def test_sign_out_and_moving_phones(app, ready, expo):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    kid.post("/api/account/push", json={"token": PHONE})
    kid.post("/api/account/push", json={"token": TABLET})
    assert kid.get("/api/account/alerts").json()["push_devices"] == 2
    # Someone else can't sign off kid's phone, and a forget is quiet either way.
    assert sam.post("/api/account/push/forget", json={"token": PHONE}).status_code == 204
    assert kid.get("/api/account/alerts").json()["push_devices"] == 2
    assert kid.post("/api/account/push/forget", json={"token": TABLET}).status_code == 204
    assert kid.get("/api/account/alerts").json()["push_devices"] == 1
    # Sam signs in on kid's phone: it moves to sam.
    sam.post("/api/account/push", json={"token": PHONE})
    assert kid.get("/api/account/alerts").json()["push_devices"] == 0
    assert sam.get("/api/account/alerts").json()["push_devices"] == 1


def test_expos_access_token_goes_along_when_set(app, ready, expo, monkeypatch):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    kid.post("/api/account/alerts/test")
    assert expo.auth is None
    monkeypatch.setattr(settings, "expo_access_token", "expo-test-access")
    kid.post("/api/account/alerts/test")
    assert expo.auth == "Bearer expo-test-access"


def test_a_password_change_stops_alerts_until_the_app_signs_in_again(app, ready, expo):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    r = kid.post(
        "/api/auth/password", json={"current_password": "kid password 1", "new_password": "kid password 2"}
    )
    assert r.status_code == 200, r.text
    assert kid.post("/api/account/alerts/test").json()["push"] == "off"
    kid.post("/api/account/push", json={"token": PHONE})  # the app signs up again with its new session
    assert kid.post("/api/account/alerts/test").json()["push"] == "sent"


def test_phones_without_the_app_are_dropped(app, ready, expo):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    kid.post("/api/account/push", json={"token": TABLET})
    expo.gone = {TABLET}
    assert kid.post("/api/account/alerts/test").json()["push"] == "sent"
    assert kid.get("/api/account/alerts").json()["push_devices"] == 1
    expo.down = True
    out = kid.post("/api/account/alerts/test").json()
    assert out["push"] == "Expo's push service said no (503)."


def test_a_broken_push_service_never_breaks_a_request(app, ready, expo):
    kid = person(app, ready)
    ready.post("/api/account/push", json={"token": "ExpoPushToken[boss-phone-01]"})
    expo.down = True
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 201


@pytest.mark.parametrize(
    "token", ["", "hello", "ExponentPushToken[]", "ExponentPushToken[a b c d e f g h]", "x" * 300]
)
def test_only_expo_tokens_are_taken(app, ready, expo, token):
    kid = person(app, ready)
    assert kid.post("/api/account/push", json={"token": token}).status_code == 422


def test_ten_phones_at_most(app, ready, expo):
    kid = person(app, ready)
    for n in range(12):
        kid.post("/api/account/push", json={"token": f"ExpoPushToken[kid-phone-{n:04d}]"})
    assert kid.get("/api/account/alerts").json()["push_devices"] == push.MAX_DEVICES


def test_deleting_a_profile_removes_its_phones(app, ready, expo):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    r = kid.post("/api/account/delete", json={"password": "kid password 1"})
    assert r.status_code in (200, 204), r.text
    from requestarr.db import SessionLocal
    from requestarr.models import PushDevice

    with SessionLocal() as db:
        assert db.query(PushDevice).count() == 0


def test_tokens_stay_out_of_the_log(app, ready, expo, caplog):
    caplog.set_level(logging.DEBUG)
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    kid.post("/api/account/alerts/test")
    kid.post("/api/account/push/forget", json={"token": PHONE})
    assert "kid-phone-0001" not in caplog.text
    assert ADMIN["password"] not in caplog.text
