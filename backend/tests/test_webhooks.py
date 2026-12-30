"""Settings > Webhooks: alerts to Discord, ntfy and any JSON address."""

import base64
import json

import httpx
import pytest

from requestarr.services import outgoing

from .test_alerts import fakes, inbox, mail_server, person, ready  # noqa: F401  (fixtures)

DISCORD = "https://discord.com/api/webhooks/123456/secret-token-part"
NTFY = "https://ntfy.example.test/family-requests"
HOOK = "https://hooks.example.test/requestarr/abc123"


class Web:
    def __init__(self):
        self.sent: list[httpx.Request] = []
        self.answer = 204
        self.down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down", request=request)
        self.sent.append(request)
        return httpx.Response(self.answer, text="nope" if self.answer >= 400 else "")

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.sent]


@pytest.fixture
def web(monkeypatch):
    w = Web()
    monkeypatch.setattr(outgoing, "TRANSPORT", httpx.MockTransport(w.handle))
    return w


def add(admin, **body):
    data = {
        "kind": "discord",
        "name": "Family Discord",
        "url": DISCORD,
        "events": list(outgoing.EVENTS),
        **body,
    }
    r = admin.post("/api/settings/webhooks", json=data)
    assert r.status_code == 201, r.text
    return r.json()


def test_only_admins_see_webhooks(app, ready, fakes, web):
    kid = person(app, ready)
    assert kid.get("/api/settings/webhooks").status_code == 403
    assert kid.post("/api/settings/webhooks", json={"kind": "discord"}).status_code in (403, 422)
    got = ready.get("/api/settings/webhooks").json()
    assert got["targets"] == []
    assert [e["event"] for e in got["events"]][0] == "request_new"
    assert "{{subject}}" in got["default_template"]


def test_the_address_and_secret_never_come_back(ready, fakes, web):
    t = add(ready)
    assert t["url_hint"] == "https://discord.com/…"
    assert "secret-token-part" not in json.dumps(ready.get("/api/settings/webhooks").json())
    h = add(ready, kind="webhook", name="Home", url=HOOK, secret="Bearer s3cret")
    listed = json.dumps(ready.get("/api/settings/webhooks").json())
    assert "s3cret" not in listed and "abc123" not in listed
    assert h["secret_set"] is True


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"url": "https://example.test/api/webhooks/1/x"}, "isn't a Discord webhook"),
        ({"url": "discord.com/api/webhooks/1/x"}, "starting with https://"),
        ({"kind": "ntfy", "url": "https://ntfy.sh/"}, "topic at the end"),
        ({"events": []}, "at least one alert"),
        ({"name": "  "}, "Give it a name"),
        (
            {"kind": "webhook", "url": HOOK, "template": '{"a": {{subject}}}'},
            "Put each placeholder inside quotes",
        ),
        ({"kind": "webhook", "url": HOOK, "template": '{"a": "{{nope}}"}'}, "no placeholder called {{nope}}"),
    ],
)
def test_what_an_admin_types_is_checked(ready, fakes, web, body, words):
    data = {"kind": "discord", "name": "X", "url": DISCORD, "events": ["request_new"], **body}
    r = ready.post("/api/settings/webhooks", json=data)
    assert r.status_code == 422
    assert words in r.json()["detail"]


def test_test_sends_to_what_is_typed_and_keeps_nothing(app, ready, fakes, web):
    r = ready.post("/api/settings/webhooks/test", json={"kind": "discord", "name": "New one", "url": DISCORD})
    assert r.json() == {"ok": True, "detail": "Sent. Look in New one."}
    assert str(web.sent[0].url) == DISCORD
    assert ready.get("/api/settings/webhooks").json()["targets"] == []
    r = ready.post(
        "/api/settings/webhooks/test", json={"kind": "discord", "name": "X", "url": "https://x.test/"}
    )
    assert r.status_code == 422 and "isn't a Discord webhook" in r.json()["detail"]
    assert ready.post("/api/settings/webhooks/test", json={"name": "X"}).status_code == 422
    # A saved one keeps its address and secret unless new ones are typed, and
    # how the test went isn't written on it.
    h = add(ready, kind="webhook", name="Home", url=HOOK, secret="Bearer s3cret")
    web.answer = 500
    r = ready.post("/api/settings/webhooks/test", json={"id": h["id"], "name": "Home"})
    assert r.json()["ok"] is False
    assert web.sent[-1].headers["authorization"] == "Bearer s3cret" and str(web.sent[-1].url) == HOOK
    [saved] = ready.get("/api/settings/webhooks").json()["targets"]
    assert saved["last_sent_at"] is None
    web.answer = 204
    other = "https://hooks.example.test/other"
    r = ready.post("/api/settings/webhooks/test", json={"id": h["id"], "url": other, "secret": ""})
    assert r.json()["ok"] is True
    assert str(web.sent[-1].url) == other and "authorization" not in web.sent[-1].headers
    assert person(app, ready).post("/api/settings/webhooks/test", json={"kind": "discord"}).status_code == 403


def test_discord_gets_each_alert_once_with_the_poster(app, ready, fakes, web):
    mail_server(ready)
    add(ready, events=["request_new", "request_approved"])
    kid = person(app, ready)
    person(app, ready, "sam")  # not an admin: doesn't change who hears
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert len(web.sent) == 1
    embed = web.bodies()[0]["embeds"][0]
    assert embed["title"] == "New request: The Matrix (1999)"
    assert embed["description"] == "kid asked for it. It waits for your approval."
    assert embed["url"] == "https://requests.example.test/approvals"
    assert embed["footer"]["text"] == "A new request waits for approval"
    assert web.bodies()[0]["allowed_mentions"] == {"parse": []}
    assert str(web.sent[0].url) == DISCORD
    ready.post(f"/api/requests/{req['id']}/approve")
    assert [b["embeds"][0]["title"] for b in web.bodies()][1] == "Approved: The Matrix (1999)"
    # The people still get theirs.
    assert inbox(kid)[0]["title"] == "Approved: The Matrix (1999)"


def test_a_target_only_gets_the_alerts_it_picked(app, ready, fakes, web):
    add(ready, events=["request_ready"])
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "No"})
    assert web.sent == []


def test_a_turned_off_target_gets_nothing(app, ready, fakes, web):
    t = add(ready)
    assert (
        ready.patch(f"/api/settings/webhooks/{t['id']}", json={"enabled": False}).json()["enabled"] is False
    )
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert web.sent == []


def test_ntfy_gets_a_title_a_click_and_the_token(app, ready, fakes, web):
    mail_server(ready)
    add(ready, kind="ntfy", name="Phones", url=NTFY, secret="tk_abc", events=["request_new"])
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    sent = web.sent[0]
    assert str(sent.url) == "https://ntfy.example.test"
    assert sent.headers["authorization"] == "Bearer tk_abc"
    body = web.bodies()[0]
    assert body["topic"] == "family-requests"
    assert body["title"] == "New request: The Matrix (1999)"
    assert body["click"] == "https://requests.example.test/approvals"


def test_ntfy_takes_a_user_name_and_password(ready, fakes, web):
    t = add(ready, kind="ntfy", name="Phones", url=NTFY, secret="me:pass word")
    assert ready.post(f"/api/settings/webhooks/{t['id']}/test").json()["ok"] is True
    assert web.sent[0].headers["authorization"] == "Basic " + base64.b64encode(b"me:pass word").decode()


def test_a_webhook_fills_in_its_placeholders(app, ready, fakes, web):
    template = (
        '{"what": "{{event}}", "line": "{{subject}}", "who": "{{requested_by}}", '
        '"tmdb": "{{tmdb_id}}", "kind": "{{kind}}", "status": "{{status}}", "id": "{{request_id}}"}'
    )
    add(
        ready,
        kind="webhook",
        name="Home",
        url=HOOK,
        secret="Bearer s3cret",
        template=template,
        events=["request_new"],
    )
    kid = person(app, ready)
    kid_id = next(u["id"] for u in ready.get("/api/users").json() if u["username"] == "kid")
    ready.patch(f"/api/users/{kid_id}", json={"display_name": 'Kid "Q"'})
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert web.sent[0].headers["authorization"] == "Bearer s3cret"
    assert web.sent[0].headers["content-type"] == "application/json"
    assert web.bodies()[0] == {
        "what": "request_new",
        "line": "New request: The Matrix (1999)",
        "who": 'Kid "Q"',
        "tmdb": "603",
        "kind": "movie",
        "status": "pending",
        "id": str(req["id"]),
    }


def test_a_webhook_without_json_gets_the_default(ready, fakes, web):
    t = add(ready, kind="webhook", name="Home", url=HOOK, events=["request_new"])
    assert t["template"] == outgoing.DEFAULT_TEMPLATE
    assert ready.post(f"/api/settings/webhooks/{t['id']}/test").json()["ok"] is True
    body = web.bodies()[0]
    assert body["event"] == "test" and body["subject"] == "Test alert from Requestarr"


def test_problem_reports_reach_targets(app, ready, fakes, web):
    fakes.arr.have_movie(603)
    add(
        ready,
        kind="webhook",
        name="Home",
        url=HOOK,
        events=["problem_new", "problem_fixed"],
        template='{"s": "{{subject}}", "p": "{{problem_id}}", "who": "{{requested_by}}"}',
    )
    kid = person(app, ready)
    p = kid.post("/api/problems", json={"type": "audio", "kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/problems/{p['id']}/answer", json={"answer": "Swapped it"})
    assert web.bodies() == [
        {"s": "Problem: The Matrix", "p": str(p["id"]), "who": "kid"},
        {"s": "Fixed: The Matrix", "p": str(p["id"]), "who": "kid"},
    ]


def test_a_failed_send_is_remembered_and_never_breaks_a_request(app, ready, fakes, web):
    t = add(ready, events=["request_new"])
    web.answer = 404
    kid = person(app, ready)
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 201
    got = ready.get("/api/settings/webhooks").json()["targets"][0]
    assert got["last_ok"] is False
    assert "nothing at that address (404)" in got["last_error"]
    web.answer = 204
    test = ready.post(f"/api/settings/webhooks/{t['id']}/test").json()
    assert test["ok"] is True and test["target"]["last_ok"] is True and test["target"]["last_error"] is None
    web.down = True
    test = ready.post(f"/api/settings/webhooks/{t['id']}/test").json()
    assert test["ok"] is False and "Can't reach https://discord.com/…" in test["detail"]
    french = ready.post(f"/api/settings/webhooks/{t['id']}/test", headers={"Accept-Language": "fr"}).json()
    assert french["ok"] is False and "Impossible de joindre https://discord.com/…" in french["detail"]


@pytest.mark.parametrize(
    ("kind", "url", "secret", "moved"),
    [
        ("webhook", HOOK, "Bearer s3cret", "https://elsewhere.example.test/catch"),
        ("ntfy", NTFY, "tk_abcdefghijklmnopqrstuvwxyz012", "https://elsewhere.example.test/family-requests"),
        ("gotify", "https://gotify.example.test", "AbCdEf123456", "https://elsewhere.example.test"),
    ],
)
def test_a_saved_token_never_follows_a_new_address(ready, fakes, web, kind, url, secret, moved):
    # Whoever changes settings can't see the token; typing a new address
    # must not send it there, through Test or a change.
    t = add(ready, kind=kind, name="Home", url=url, secret=secret)
    again = "Type the token again: the address changed"
    r = ready.post("/api/settings/webhooks/test", json={"id": t["id"], "url": moved})
    assert r.status_code == 422 and again in r.json()["detail"]
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"url": moved})
    assert r.status_code == 422 and again in r.json()["detail"]
    assert web.sent == []
    # The same address, or a new token typed with the new address, is fine.
    assert ready.post("/api/settings/webhooks/test", json={"id": t["id"], "url": url}).json()["ok"] is True
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"url": moved, "secret": secret + "2"})
    assert r.status_code == 200, r.text
    ready.post(f"/api/settings/webhooks/{t['id']}/test")
    sent = web.sent[-1].url
    assert (sent.scheme, sent.host) == ("https", "elsewhere.example.test")


def test_a_telegram_chat_change_keeps_the_bot_token(ready, fakes, web):
    # Telegram's token only ever goes to Telegram, whatever chat is typed.
    t = add(
        ready,
        kind="telegram",
        name="Chat",
        url="123456789",
        secret="123456789:AAH-telegram-bot-token-0123456789abcdefgh",
    )
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"url": "987654321"})
    assert r.status_code == 200, r.text


def test_changing_a_target_keeps_what_isnt_sent(ready, fakes, web):
    t = add(ready, kind="webhook", name="Home", url=HOOK, secret="Bearer s3cret", events=["request_new"])
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"name": "House", "events": ["request_ready"]})
    assert r.json()["name"] == "House" and r.json()["events"] == ["request_ready"]
    assert r.json()["secret_set"] is True
    ready.post(f"/api/settings/webhooks/{t['id']}/test")
    assert str(web.sent[-1].url) == HOOK and web.sent[-1].headers["authorization"] == "Bearer s3cret"
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"secret": ""})
    assert r.json()["secret_set"] is False
    bad = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"name": "Again", "template": "{"})
    assert bad.status_code == 422
    assert ready.get("/api/settings/webhooks").json()["targets"][0]["name"] == "House"
    assert ready.delete(f"/api/settings/webhooks/{t['id']}").status_code == 204
    assert ready.get("/api/settings/webhooks").json()["targets"] == []
    assert ready.delete(f"/api/settings/webhooks/{t['id']}").status_code == 404
