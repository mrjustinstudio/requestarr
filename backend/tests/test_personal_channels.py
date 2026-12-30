"""Each person's own alert channels (My account): Telegram through the
server's bot, Pushover, Pushbullet, ntfy topics and Discord mentions."""

import json

import httpx
import pytest

from requestarr.services import outgoing

from . import test_alerts
from .test_alerts import mail_server, person

fakes, ready = test_alerts.fakes, test_alerts.ready

BOT = "123456789:AAH-telegram-bot-token-0123456789abcdefgh"
APP = "azGDORePK8gMaC0QOYAMyEEuzJnyUi"
MINE = "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5"
USER = "uQiRzpo4DXghDmr9QzzfQu27cmVRsG"
BULLET = "o.pushbullet-access-token-1234"
DISCORD = "https://discord.com/api/webhooks/123456/secret-token-part"


class Web:
    def __init__(self):
        self.sent: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getMe"):
            if BOT not in str(request.url):
                return httpx.Response(401, json={"ok": False})
            return httpx.Response(200, json={"ok": True, "result": {"username": "family_requests_bot"}})
        self.sent.append(request)
        return httpx.Response(200, json={"ok": True})

    def to(self, host: str) -> list[dict]:
        return [json.loads(r.content) for r in self.sent if r.url.host == host]


@pytest.fixture
def web(monkeypatch):
    w = Web()
    monkeypatch.setattr(outgoing, "TRANSPORT", httpx.MockTransport(w.handle))
    return w


def add(client, **body):
    r = client.post("/api/account/channels", json={"events": ["request_approved", "request_ready"], **body})
    assert r.status_code == 201, r.text
    return r.json()


def kinds(client) -> list[str]:
    return [k["kind"] for k in client.get("/api/account/alerts").json()["channel_kinds"]]


def approve_a_request(app, ready, kid, tmdb_id=603):
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": tmdb_id})
    assert r.status_code == 201, r.text
    ready.post(f"/api/requests/{r.json()['id']}/approve")


def test_telegram_needs_the_servers_bot(app, ready, fakes, web):
    kid = person(app, ready)
    assert "telegram" not in kinds(kid)
    r = ready.put(
        "/api/settings/webhooks/personal",
        json={"telegram_token": "123456789:AAwrong-token-000000000000000000"},
    )
    assert r.status_code == 422 and "doesn't know that bot token" in r.json()["detail"]
    r = ready.put("/api/settings/webhooks/personal", json={"telegram_token": BOT})
    assert r.json()["telegram_set"] is True and r.json()["telegram_name"] == "@family_requests_bot"
    assert BOT not in json.dumps(ready.get("/api/settings/webhooks").json())
    got = kid.get("/api/account/alerts").json()["channel_kinds"]
    telegram = next(k for k in got if k["kind"] == "telegram")
    assert "@family_requests_bot" in telegram["help"]

    mail_server(ready)
    c = add(kid, kind="telegram", url="123456789")
    assert c["url_hint"] == "ID …6789" and c["secret_set"] is False
    approve_a_request(app, ready, kid)
    [msg] = web.to("api.telegram.org")
    assert msg["chat_id"] == "123456789"
    assert msg["text"].startswith("<b>Approved: The Matrix (1999)</b>")
    assert f"/bot{BOT}/sendMessage" in str(web.sent[-1].url)


def test_pushover_uses_the_persons_token_or_the_servers(app, ready, fakes, web):
    kid = person(app, ready)
    r = kid.post("/api/account/channels", json={"kind": "pushover", "url": USER, "events": ["request_ready"]})
    assert r.status_code == 422 and "API token" in r.json()["detail"], "no server token: bring your own"
    own = add(kid, kind="pushover", url=USER, secret=MINE)
    assert own["secret_set"] is True
    ready.put("/api/settings/webhooks/personal", json={"pushover_token": APP})
    sam = person(app, ready, "sam")
    add(sam, kind="pushover", url=USER)
    approve_a_request(app, ready, kid)
    approve_a_request(app, ready, sam, 604)
    tokens = [m["token"] for m in web.to("api.pushover.net")]
    assert tokens == [MINE, APP]


def test_pushbullet_and_ntfy(app, ready, fakes, web):
    kid = person(app, ready)
    add(kid, kind="pushbullet", secret=BULLET)
    c = add(kid, kind="ntfy", url="kid-requests-7f3k")
    assert c["url_hint"] == "https://ntfy.sh/…"
    approve_a_request(app, ready, kid)
    assert web.to("api.pushbullet.com")[0]["title"] == "Approved: The Matrix (1999)"
    assert web.to("ntfy.sh")[0]["topic"] == "kid-requests-7f3k"
    # The admin picks the ntfy server; people only pick a topic.
    ready.put("/api/settings/webhooks/personal", json={"ntfy_server": "https://ntfy.example.test"})
    add(kid, kind="ntfy", url="https://evil.test/other-topic")
    approve_a_request(app, ready, kid, 604)
    assert web.to("ntfy.example.test")[0]["topic"] == "other-topic"


def test_discord_mentions_ride_on_the_servers_discord(app, ready, fakes, web):
    kid = person(app, ready)
    assert "discord" not in kinds(kid), "no Discord channel set up yet"
    r = ready.post(
        "/api/settings/webhooks",
        json={"kind": "discord", "name": "Family", "url": DISCORD, "events": list(outgoing.EVENTS)},
    )
    assert r.status_code == 201
    assert "discord" in kinds(kid)
    add(kid, kind="discord", url="123456789012345678", events=["request_approved"])
    sam = person(app, ready, "sam")
    approve_a_request(app, ready, kid)
    approve_a_request(app, ready, sam, 604)
    bodies = web.to("discord.com")
    approved = [b for b in bodies if b["embeds"][0]["title"].startswith("Approved")]
    assert approved[0]["content"] == "<@123456789012345678>"
    assert approved[0]["allowed_mentions"] == {"parse": [], "users": ["123456789012345678"]}
    assert "content" not in approved[1], "sam asked for no mention"
    news = [b for b in bodies if b["embeds"][0]["title"].startswith("New request")]
    assert all("content" not in b for b in news), "only the alerts kid gets"


def test_only_the_alerts_ticked_and_only_on(app, ready, fakes, web):
    kid = person(app, ready)
    c = add(kid, kind="pushbullet", secret=BULLET, events=["request_ready"])
    approve_a_request(app, ready, kid)
    assert web.sent == []
    kid.patch(f"/api/account/channels/{c['id']}", json={"events": ["request_approved"], "enabled": False})
    approve_a_request(app, ready, kid, 604)
    assert web.sent == []
    kid.patch(f"/api/account/channels/{c['id']}", json={"enabled": True})
    approve_a_request(app, ready, kid, 605)
    assert len(web.sent) == 1


def test_an_admin_can_turn_them_off(app, ready, fakes, web):
    kid = person(app, ready)
    add(kid, kind="pushbullet", secret=BULLET)
    ready.put("/api/settings/webhooks/personal", json={"on": False})
    assert kinds(kid) == []
    approve_a_request(app, ready, kid)
    assert web.sent == []
    r = kid.post(
        "/api/account/channels", json={"kind": "pushbullet", "secret": BULLET, "events": ["request_ready"]}
    )
    assert r.status_code == 422


def test_channels_are_their_owners_alone(app, ready, fakes, web):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    c = add(kid, kind="pushbullet", secret=BULLET)
    assert sam.patch(f"/api/account/channels/{c['id']}", json={"enabled": False}).status_code == 404
    assert sam.delete(f"/api/account/channels/{c['id']}").status_code == 404
    assert sam.get("/api/account/alerts").json()["channels"] == []
    # Admins don't see them, and can't change them as webhooks.
    listed = ready.get("/api/settings/webhooks").json()
    assert listed["targets"] == [] and BULLET not in json.dumps(listed)
    assert ready.patch(f"/api/settings/webhooks/{c['id']}", json={"enabled": False}).status_code == 404
    assert ready.post(f"/api/settings/webhooks/{c['id']}/test").status_code == 404
    assert BULLET not in json.dumps(kid.get("/api/account/alerts").json())
    assert kid.delete(f"/api/account/channels/{c['id']}").status_code == 204


def test_a_test_send_says_how_it_went(app, ready, fakes, web):
    kid = person(app, ready)
    c = add(kid, kind="pushbullet", secret=BULLET)
    out = kid.post(f"/api/account/channels/{c['id']}/test").json()
    assert out["ok"] is True and out["detail"] == "Sent. Look in Pushbullet."
    assert out["channel"]["last_ok"] is True and out["channel"]["last_sent_at"]
    assert web.to("api.pushbullet.com")[0]["title"] == "Test alert from Requestarr"


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"kind": "gotify", "url": "http://192.168.1.1"}, "isn't set up on this server"),
        ({"kind": "webhook", "url": "http://192.168.1.1"}, "isn't set up on this server"),
        ({"kind": "pushbullet"}, "access token"),
        ({"kind": "ntfy", "url": "not a topic!"}, "A topic is letters"),
        ({"kind": "pushover", "url": "short", "secret": MINE}, "user key"),
        ({"kind": "pushbullet", "secret": BULLET, "events": ["request_new"]}, "at least one alert"),
    ],
)
def test_what_people_type_is_checked(app, ready, fakes, web, body, words):
    kid = person(app, ready)
    r = kid.post("/api/account/channels", json={"events": ["request_ready"], **body})
    assert r.status_code == 422
    assert words in r.json()["detail"]


def test_ten_at_most(app, ready, fakes, web):
    kid = person(app, ready)
    for n in range(10):
        add(kid, kind="ntfy", url=f"kid-topic-{n}")
    r = kid.post(
        "/api/account/channels", json={"kind": "ntfy", "url": "one-more", "events": ["request_ready"]}
    )
    assert r.status_code == 422 and "10 already" in r.json()["detail"]


def test_deleting_a_profile_removes_its_channels(app, ready, fakes, web):
    from requestarr.db import SessionLocal
    from requestarr.models import AlertTarget

    kid = person(app, ready)
    add(kid, kind="pushbullet", secret=BULLET)
    r = kid.post("/api/account/delete", json={"password": "kid password 1"})
    assert r.status_code in (200, 204), r.text
    with SessionLocal() as db:
        assert db.query(AlertTarget).count() == 0
