"""Settings > Webhooks: Telegram, Pushover, Gotify, Slack (or Mattermost)
and Pushbullet, each in its own format, with its token kept hidden."""

import json

import httpx
import pytest

from requestarr.services import outgoing

from . import test_alerts, test_webhooks
from .test_alerts import mail_server, person

# Fixtures from there, by name.
fakes, ready, web = test_alerts.fakes, test_alerts.ready, test_webhooks.web

BOT = "123456789:AAH-telegram-bot-token-0123456789abcdefgh"
APP = "azGDORePK8gMaC0QOYAMyEEuzJnyUi"
USER = "uQiRzpo4DXghDmr9QzzfQu27cmVRsG"
GOTIFY = "https://gotify.example.test"
SLACK = "https://hooks.slack.com/services/T000/B000/slack-secret-part"
BULLET = "o.pushbullet-access-token-1234"


def add(admin, **body):
    data = {"name": "Alerts", "events": list(outgoing.EVENTS), **body}
    r = admin.post("/api/settings/webhooks", json=data)
    assert r.status_code == 201, r.text
    return r.json()


def new_request(app, ready):
    mail_server(ready)  # the website address, for links
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 201


def test_telegram_gets_html_with_a_link(app, ready, fakes, web):
    t = add(ready, kind="telegram", url="-1001234567890", secret=BOT, events=["request_new"])
    assert t["url_hint"] == "chat …7890" and t["secret_set"] is True
    new_request(app, ready)
    sent = web.sent[0]
    assert str(sent.url) == f"https://api.telegram.org/bot{BOT}/sendMessage"
    body = json.loads(sent.content)
    assert body["chat_id"] == "-1001234567890" and body["parse_mode"] == "HTML"
    assert body["text"].startswith("<b>New request: The Matrix (1999)</b>\nkid asked for it.")
    assert body["text"].endswith('<a href="https://requests.example.test/approvals">Open in Requestarr</a>')
    assert body["link_preview_options"] == {"is_disabled": True}


def test_pushover_gets_the_user_key_and_the_app_token(app, ready, fakes, web):
    t = add(ready, kind="pushover", url=USER, secret=APP, events=["request_new"])
    assert t["url_hint"] == "user key …" + USER[-4:]
    new_request(app, ready)
    sent = web.sent[0]
    assert str(sent.url) == outgoing.PUSHOVER_API
    body = json.loads(sent.content)
    assert (body["token"], body["user"]) == (APP, USER)
    assert body["title"] == "New request: The Matrix (1999)"
    assert (
        body["url"] == "https://requests.example.test/approvals" and body["url_title"] == "Open in Requestarr"
    )


def test_gotify_gets_its_token_in_a_header(app, ready, fakes, web):
    add(ready, kind="gotify", url=f"{GOTIFY}/", secret="gggggggggggg", events=["request_new"])
    new_request(app, ready)
    sent = web.sent[0]
    assert str(sent.url) == f"{GOTIFY}/message"
    assert sent.headers["x-gotify-key"] == "gggggggggggg"
    body = json.loads(sent.content)
    assert body["priority"] == 5 and body["title"] == "New request: The Matrix (1999)"
    assert body["extras"]["client::notification"]["click"]["url"] == "https://requests.example.test/approvals"


def test_slack_gets_text_with_a_link(app, ready, fakes, web):
    t = add(ready, kind="slack", url=SLACK, events=["request_new"])
    assert t["url_hint"] == "https://hooks.slack.com/…"
    new_request(app, ready)
    body = web.bodies()[0]
    assert body["text"].startswith("*New request: The Matrix (1999)*\n")
    assert body["text"].endswith("\n<https://requests.example.test/approvals|Open in Requestarr>")
    assert body["unfurl_links"] is False


def test_slack_text_is_escaped():
    t = outgoing.AlertTarget(kind="slack", url=SLACK)
    _, _, raw = outgoing.payload(t, {"subject": "Tom & Jerry <1940>", "message": "a > b"})
    assert json.loads(raw)["text"] == "*Tom &amp; Jerry &lt;1940&gt;*\na &gt; b"


def test_mattermost_works_as_slack(ready, fakes, web):
    add(ready, kind="slack", url="https://chat.example.test/hooks/abc123")
    assert (
        ready.get("/api/settings/webhooks").json()["targets"][0]["url_hint"] == "https://chat.example.test/…"
    )


def test_pushbullet_gets_a_link_and_an_optional_channel(app, ready, fakes, web):
    t = add(ready, kind="pushbullet", secret=BULLET, events=["request_new"])
    assert t["url_hint"] == "your devices"
    add(
        ready, kind="pushbullet", name="Channel", url="family-requests", secret=BULLET, events=["request_new"]
    )
    new_request(app, ready)
    mine, channel = web.sent
    assert str(mine.url) == outgoing.PUSHBULLET_API and mine.headers["access-token"] == BULLET
    body = json.loads(mine.content)
    assert body["type"] == "link" and body["url"] == "https://requests.example.test/approvals"
    assert "channel_tag" not in body
    assert json.loads(channel.content)["channel_tag"] == "family-requests"


def test_tokens_never_come_back(ready, fakes, web):
    add(ready, kind="telegram", url="@family_requests", secret=BOT)
    add(ready, kind="pushover", url=USER, secret=APP)
    add(ready, kind="gotify", url=GOTIFY, secret="gggggggggggg")
    add(ready, kind="slack", url=SLACK)
    add(ready, kind="pushbullet", secret=BULLET)
    listed = json.dumps(ready.get("/api/settings/webhooks").json())
    for secret in (BOT, APP, "gggggggggggg", "slack-secret-part", BULLET, USER):
        assert secret not in listed
    assert "chat @family_requests" in listed


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"kind": "telegram", "url": "-100123", "secret": None}, "bot's token from BotFather"),
        (
            {"kind": "telegram", "url": "-100123", "secret": "not a token"},
            "doesn't look like a Telegram token",
        ),
        ({"kind": "telegram", "url": "family chat", "secret": BOT}, "chat's ID"),
        ({"kind": "pushover", "url": "short", "secret": APP}, "user key"),
        ({"kind": "pushover", "url": USER}, "API token"),
        ({"kind": "gotify", "url": GOTIFY}, "Gotify's Apps page"),
        ({"kind": "gotify", "url": "gotify.local", "secret": "gggggggggggg"}, "starting with https://"),
        ({"kind": "slack", "url": "http://hooks.slack.com/services/x"}, "start with https://"),
        ({"kind": "slack", "url": "https://hooks.slack.com/other/x"}, "isn't a Slack webhook"),
        ({"kind": "pushbullet", "url": "no spaces"}, "channel's tag"),
        ({"kind": "pushbullet"}, "access token"),
    ],
)
def test_what_an_admin_types_is_checked(ready, fakes, web, body, words):
    r = ready.post("/api/settings/webhooks", json={"name": "X", "events": ["request_new"], **body})
    assert r.status_code == 422
    assert words in r.json()["detail"]


def test_a_needed_token_cant_be_removed(ready, fakes, web):
    t = add(ready, kind="telegram", url="-1001234567890", secret=BOT)
    r = ready.patch(f"/api/settings/webhooks/{t['id']}", json={"secret": ""})
    assert r.status_code == 422 and "BotFather" in r.json()["detail"]


def test_the_services_own_reasons_are_shown(ready, fakes, web, monkeypatch):
    t = add(ready, kind="telegram", url="-1001234567890", secret=BOT)

    def answer(request):
        return httpx.Response(
            400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
        )

    monkeypatch.setattr(outgoing, "TRANSPORT", httpx.MockTransport(answer))
    out = ready.post(f"/api/settings/webhooks/{t['id']}/test").json()
    assert out["ok"] is False and out["detail"] == "Telegram answered 400: Bad Request: chat not found"
    # A Telegram address holds the token: it never shows in a problem.
    monkeypatch.setattr(
        outgoing, "TRANSPORT", httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")))
    )
    out = ready.post(f"/api/settings/webhooks/{t['id']}/test").json()
    assert BOT not in out["detail"] and "https://api.telegram.org/…" in out["detail"]
    p = add(ready, kind="pushover", url=USER, secret=APP)
    monkeypatch.setattr(
        outgoing,
        "TRANSPORT",
        httpx.MockTransport(
            lambda r: httpx.Response(400, json={"status": 0, "errors": ["user key is invalid"]})
        ),
    )
    assert (
        ready.post(f"/api/settings/webhooks/{p['id']}/test").json()["detail"]
        == "Pushover answered 400: user key is invalid"
    )
