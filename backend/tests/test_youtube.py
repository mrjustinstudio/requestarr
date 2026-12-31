"""YouTube channels, by hand: turned on under Settings, asked for by address
or name, approved without sending anything anywhere, and marked done once
someone added the channel (in Pinchflat, say)."""

import unicodedata
from urllib.parse import quote

import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import youtube

from .conftest import make_user, sign_in

PINCHFLAT = "http://pinchflat.test:8945"
HARBOR = "https://www.youtube.com/@HarborTalk"


def switch(admin, on, pinchflat=PINCHFLAT):
    r = admin.put("/api/settings/youtube", json={"on": on, "pinchflat": pinchflat})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def ready(admin_client):
    switch(admin_client, True)
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask(client, link=HARBOR, name=None, **extra):
    body = {"kind": "youtube", **({"link": link} if link else {}), **({"name": name} if name else {})}
    return client.post("/api/requests", json=body | extra)


def alerts(client):
    return client.get("/api/alerts").json()["alerts"]


# --- the address ---------------------------------------------------------------------------


def test_channel_addresses_are_checked_and_tidied():
    good = {
        "https://www.youtube.com/@HarborTalk": "@harbortalk",
        "youtube.com/@harbortalk/videos": "@harbortalk",
        "https://m.youtube.com/@harbor.talk?si=shared": "@harbor.talk",
        "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv": "channel/UCabcdefghijklmnopqrstuv",
        "http://youtube.com/c/HarborTalk/": "c/harbortalk",
        "https://www.youtube.com/user/harbor": "user/harbor",
    }
    for link, found in good.items():
        assert youtube.channel(link) == found, link
    bad = [
        "https://youtu.be/abc",
        "https://www.youtube.com/watch?v=abcdefghijk",
        "https://example.org/@harbortalk",
        "https://www.youtube.com.example.org/@harbortalk",
        "https://user@www.youtube.com/@harbortalk",
        "https://www.youtube.com:8080/@harbortalk",
        "https://www.youtube.com/@ab",
        "https://www.youtube.com/@harbortalk/videos/more",
        "https://www.youtube.com/@harbortalk/elsewhere",
        "https://www.youtube.com/channel/UCshort",
        "javascript:alert(1)",
        "ftp://www.youtube.com/@harbortalk",
        "https://www.youtube.com/@harbor talk",
        "",
        None,
    ]
    for link in bad:
        assert youtube.channel(link) is None, link
    assert youtube.address("@harbortalk") == "https://www.youtube.com/@harbortalk"


# Handles in other alphabets, as a browser copies them (percent-encoded) and as typed.
HARBOR_JA = "@\u30cf\u30fc\u30d0\u30fc\u30c8\u30fc\u30af"  # katakana
HARBOR_JA_LINK = "https://www.youtube.com/" + quote(HARBOR_JA, safe="@")
KOREAN = "@\ud56d\uad6c\uc774\uc57c\uae30"
ARABIC = "@\u0645\u064e\u0631\u0652\u0641\u0623"  # with its vowel marks
CYRILLIC = "@\u0413\u0430\u0432\u0430\u043d\u044c"
HINDI = "@\u092c\u0902\u0926\u0930\u0917\u093e\u0939"  # with vowel signs


def test_handles_in_any_alphabet():
    for handle in (HARBOR_JA, KOREAN, ARABIC, CYRILLIC, HINDI):
        encoded = "https://www.youtube.com/" + quote(handle, safe="@")
        assert youtube.channel(encoded) == unicodedata.normalize("NFC", handle.casefold()), handle
        # Typed as it shows, the same channel.
        assert youtube.channel("youtube.com/" + handle + "/videos") == youtube.channel(encoded)
        # The link is percent-encoded again, as written.
        assert youtube.address(youtube.shown(encoded)) == encoded
    # Capitals in other scripts are the same channel; the link keeps them.
    assert youtube.channel(
        "https://www.youtube.com/@\u0413\u0410\u0412\u0410\u041d\u042c"
    ) == youtube.channel("https://www.youtube.com/" + quote(CYRILLIC, safe="@"))
    # NFC: an accent typed apart is the same letter.
    assert youtube.channel("youtube.com/@Cafe\u0301Bar") == youtube.channel("youtube.com/@Caf%C3%A9bar")
    assert youtube.shown("youtube.com/@Cafe\u0301Bar") == "@Caf\u00e9Bar"
    # Straße and STRASSE compare the same; the link stays as written.
    assert (
        youtube.channel("youtube.com/@Stra%C3%9Fe") == youtube.channel("youtube.com/@STRASSE") == "@strasse"
    )
    assert (
        youtube.address(youtube.shown("youtube.com/@Stra%C3%9Fe")) == "https://www.youtube.com/@Stra%C3%9Fe"
    )
    # Middle dots, dots, dashes and underscores; c/ names in any script too.
    assert youtube.channel("youtube.com/@Harbor%C2%B7Talk_1.2-3") == "@harbor\u00b7talk_1.2-3"
    assert youtube.channel("youtube.com/c/%E6%97%A5%E6%9C%AC") == "c/\u65e5\u672c"
    # Thirty letters at most, three at least, counted as letters, not bytes.
    assert youtube.channel("youtube.com/" + quote("@" + "\u30cf" * 30, safe="@"))
    assert youtube.channel("youtube.com/" + quote("@" + "\u30cf" * 31, safe="@")) is None
    assert youtube.channel("youtube.com/" + quote("@\u30cf\u30cf", safe="@")) is None


def test_long_handles_in_other_alphabets_round_trip():
    # Encoded, a 30-letter katakana handle with a tab and a share tail is
    # over 300 characters; it's still a channel.
    long_ja = "https://www.youtube.com/" + quote("@" + "\u30cf" * 30, safe="@") + "/videos?si=abc"
    assert len(long_ja) > 300 and youtube.channel(long_ja) == "@" + "\u30cf" * 30
    # The stored link reads back the same: a 100-letter c/ name, a handle of
    # 30 four-byte letters (CJK Extension B), Cyrillic.
    for written in ("c/" + "\u65e5" * 100, "@" + "\U00020000" * 30, "c/" + "\u0416" * 100):
        link = youtube.address(written)
        assert youtube.shown(link) == written, written
        assert youtube.shown(link + "/videos?si=abc") == written
    # Well within what's read.
    assert len(youtube.address("c/" + "\u65e5" * 100)) < youtube.LINK_MAX


def test_invisible_letters_are_refused():
    for odd in (
        "\ufe0f",  # variation selector
        "\U000e0100",
        "\u180b",  # Mongolian
        "\u034f",  # grapheme joiner
        "\u17b4",  # Khmer
        "\u3164",  # Hangul filler
        "\uffa0",
        "\u115f",
        "\u200d",  # zero width joiner
        "\u200c",
        "\u2060",  # word joiner
        "\ufeff",
        "\u00ad",  # soft hyphen
    ):
        assert youtube.channel("youtube.com/@harbortalk" + odd) is None, hex(ord(odd))
        assert youtube.channel("youtube.com/" + quote("@harbor" + odd + "talk", safe="@")) is None, hex(
            ord(odd)
        )
    assert youtube.channel("youtube.com/@\u3164\u3164\u3164") is None
    # An accent on punctuation, or first, isn't a letter's.
    assert youtube.channel("youtube.com/@harbor.\u0301talk") is None
    assert youtube.channel("youtube.com/@\u0301harbortalk") is None
    # Accents on letters and digits are fine.
    assert youtube.channel("youtube.com/@harbo\u0301r1\u0301") == unicodedata.normalize(
        "NFC", "@harbo\u0301r1\u0301"
    )


def test_odd_handles_are_refused_after_decoding():
    bad = [
        "https://www.youtube.com/@%E3%83",  # cut-off UTF-8
        "https://www.youtube.com/@%FF%FEab",  # not UTF-8
        "https://www.youtube.com/@ab%2Fcd",  # a slash
        "https://www.youtube.com/@ab%40cd",  # another @
        "https://www.youtube.com/@ab%2541cd",  # decoded only once: % stays
        "https://www.youtube.com/@ab%20cd",  # a space
        "https://www.youtube.com/@ab%00cd",  # control
        "https://www.youtube.com/@ab%0Acd",
        "https://www.youtube.com/@ab%E2%80%AEcd",  # right-to-left override
        "https://www.youtube.com/@ab%E2%80%8Fcd",  # right-to-left mark
        "https://www.youtube.com/@ab%E2%81%A6cd",  # isolate
        "https://www.youtube.com/@ab%E2%80%8Bcd",  # zero width space
        "https://www.youtube.com/@ab%F0%9F%98%80cd",  # emoji
        "https://www.youtube.com/@ab%3Ccd",  # <
        "https://www.youtube.com/@...",  # no letters
        "https://www.youtube.com/@%CC%81%CC%81%CC%81",  # accents alone
        "https://www.youtube.com/@ab\u202ecd",  # the same typed raw
        "https://www.youtube.com/@ab/cd",
        "https://www.youtube.com/user/%E6%97%A5%E6%9C%AC",  # user/ names are the old ASCII ones
        "https://www.youtube.com/channel/UC%41bcdefghijklmnopqrstu",
    ]
    for link in bad:
        assert youtube.channel(link) is None, link


def test_a_channel_in_another_alphabet_is_asked_for_and_joined_either_way(app, ready):
    kid = person(app, ready)
    r = ask(kid, HARBOR_JA_LINK)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["title"] == HARBOR_JA
    assert req["channel"] == HARBOR_JA_LINK
    # Typed as it shows, by someone else: the same request.
    sam = person(app, ready, "sam")
    again = ask(sam, "youtube.com/" + HARBOR_JA)
    assert again.json()["id"] == req["id"], again.text
    with SessionLocal() as db:
        row = db.get(MediaRequest, req["id"])
        assert row.foreign_id == unicodedata.normalize("NFC", HARBOR_JA.casefold())
        assert len(row.foreign_id) <= youtube.ID_MAX
    # Long, encoded and with a tab, through the API too.
    long_link = "https://www.youtube.com/" + quote("@" + "\u30cf" * 30, safe="@") + "/videos?si=abc"
    tall = ask(kid, long_link)
    assert tall.status_code == 201, tall.text
    assert tall.json()["channel"] == "https://www.youtube.com/" + quote("@" + "\u30cf" * 30, safe="@")
    # A long name alone still fits.
    long = ask(kid, None, "Harbor " * 28).json()
    with SessionLocal() as db:
        assert len(db.get(MediaRequest, long["id"]).foreign_id) <= youtube.ID_MAX


# --- offered only once turned on -----------------------------------------------------------


def test_youtube_is_offered_only_once_turned_on(app, admin_client):
    kid = person(app, admin_client)
    # Off unless turned on: like a kind that isn't set up.
    assert admin_client.get("/api/settings/youtube").json() == {"on": False, "pinchflat": ""}
    r = ask(kid)
    assert r.status_code == 503
    assert "Settings" in r.json()["detail"]
    assert "youtube" not in admin_client.get("/api/auth/status").json()["kinds"]
    assert "youtube" not in admin_client.get("/api/roles").json()["kinds"]
    # Pinchflat's address alone doesn't turn it on.
    switch(admin_client, False)
    assert "youtube" not in admin_client.get("/api/auth/status").json()["kinds"]
    # On, with no Pinchflat address: fine.
    assert switch(admin_client, True, "") == {"on": True, "pinchflat": ""}
    assert "youtube" in admin_client.get("/api/auth/status").json()["kinds"]
    assert "youtube" in admin_client.get("/api/roles").json()["kinds"]
    assert ask(kid).status_code == 201
    # Only a web address, tidied.
    r = admin_client.put("/api/settings/youtube", json={"on": True, "pinchflat": "javascript:alert(1)"})
    assert r.status_code == 422
    assert switch(admin_client, True, " http://pinchflat.test:8945/ ")["pinchflat"] == PINCHFLAT
    # Only those who change settings see or change it.
    assert kid.get("/api/settings/youtube").status_code == 403
    assert kid.put("/api/settings/youtube", json={"on": False}).status_code == 403


def test_no_pinchflat_address_means_no_open_pinchflat_link(app, admin_client):
    switch(admin_client, True, "")
    kid = person(app, admin_client)
    req = ask(kid).json()
    out = admin_client.post(f"/api/requests/{req['id']}/approve").json()
    assert out["status"] == "approved" and out["pinchflat"] is None


def test_turning_it_off_keeps_requests_already_made(app, ready):
    kid = person(app, ready)
    waiting = ask(kid, HARBOR, "Harbor Talk").json()
    added = ask(kid, "https://www.youtube.com/@GardenHour").json()
    ready.post(f"/api/requests/{added['id']}/approve")
    switch(ready, False)
    # No new asks.
    assert ask(kid, "https://www.youtube.com/@BayNews").status_code == 503
    # The ones made stay, can still be approved, declined and marked done.
    mine = kid.get("/api/requests/mine").json()["requests"]
    assert {r["id"] for r in mine} >= {waiting["id"], added["id"]}
    assert ready.post(f"/api/requests/{waiting['id']}/approve").json()["status"] == "approved"
    assert ready.post(f"/api/requests/{added['id']}/done").json()["status"] == "available"
    listed = ready.get("/api/requests", params={"kind": "youtube", "status": "approved"}).json()
    assert [r["id"] for r in listed] == [waiting["id"]]


# --- asking ------------------------------------------------------------------------------------


def test_asking_by_address_keeps_the_tidied_address_and_others_join(app, ready):
    kid = person(app, ready)
    r = ask(kid, "youtube.com/@HarborTalk/videos", "Harbor Talk")
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["kind"], req["title"], req["status"]) == ("youtube", "Harbor Talk", "pending")
    # As written (any capitals open the channel), the tab dropped.
    assert req["channel"] == "https://www.youtube.com/@HarborTalk"
    assert req["note"] == "YouTube channel"
    # The same channel, however it's written, joins it.
    sam = person(app, ready, "sam")
    again = ask(sam, "https://m.youtube.com/@harbortalk")
    assert again.status_code in (200, 201), again.text
    assert again.json()["id"] == req["id"] and again.json()["following"] is True
    # A request saved lowercased (as before handles kept their capitals) is
    # the same channel too.
    with SessionLocal() as db:
        row = db.get(MediaRequest, req["id"])
        assert row.foreign_id == "@harbortalk"
    # Asking twice yourself says it's yours already.
    mine = ask(kid, HARBOR)
    assert mine.status_code == 409 and "My requests" in mine.json()["detail"]
    # Admins hear it waits.
    assert any("Harbor Talk" in a["title"] for a in alerts(ready))


def test_by_name_alone_and_by_address_alone(app, ready):
    kid = person(app, ready)
    named = ask(kid, None, "  Harbor   Talk  ")
    assert named.status_code == 201, named.text
    assert (named.json()["title"], named.json()["channel"]) == ("Harbor Talk", None)
    # The same name joins (other capitals too).
    sam = person(app, ready, "sam")
    assert ask(sam, None, "harbor talk").json()["id"] == named.json()["id"]
    # An address alone: its handle stands for the name.
    linked = ask(kid, "https://www.youtube.com/@GardenHour").json()
    assert linked["title"] == "@GardenHour"
    assert ask(kid, "https://www.youtube.com/c/GardenShow").json()["title"] == "GardenShow"


def test_odd_addresses_and_empty_asks_are_refused(app, ready):
    kid = person(app, ready)
    for link in (
        "https://youtu.be/abc",
        "https://example.org/@harbortalk",
        "https://www.youtube.com/watch?v=x",
    ):
        r = ask(kid, link, "Harbor Talk")
        assert r.status_code == 422, link
        assert "YouTube channel's address" in r.json()["detail"]
    r = ask(kid, None, None)
    assert r.status_code == 422 and "address" in r.json()["detail"]
    assert ask(kid, None, "!!!").status_code == 422
    assert ask(kid, HARBOR, provider="itunes").status_code == 422


def test_a_role_without_youtube_cant_ask(app, ready):
    role = ready.post("/api/roles", json={"name": "Films", "kinds": ["movie"]}).json()
    kid = person(app, ready, role_id=role["id"])
    r = ask(kid)
    assert r.status_code == 403


def test_a_channel_counts_as_one(app, ready):
    kid = person(app, ready, limits={"youtube": 1})
    assert ask(kid, HARBOR).status_code == 201
    r = ask(kid, "https://www.youtube.com/@GardenHour")
    assert r.status_code == 429
    assert "YouTube channel" in r.json()["detail"]


# --- approving and marking done ----------------------------------------------------------------


def test_approving_sends_nothing_and_mark_done_makes_it_ready(app, ready):
    kid = person(app, ready)
    req = ask(kid, HARBOR, "Harbor Talk").json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "approved" and out["error"] is None
    # Admins see where to add it.
    assert out["pinchflat"] == PINCHFLAT
    assert (
        ready.get("/api/requests", params={"kind": "youtube", "status": "approved"}).json()[0]["id"]
        == req["id"]
    )
    # The person hears it's added by hand next, and doesn't see the Pinchflat address.
    assert any("by hand" in (a["body"] or "") for a in alerts(kid))
    assert kid.get(f"/api/requests/{req['id']}").json()["pinchflat"] is None
    # Only approvers mark it done.
    assert kid.post(f"/api/requests/{req['id']}/done").status_code == 403
    done = ready.post(f"/api/requests/{req['id']}/done")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "available"
    assert any(a["title"].startswith("Ready") and "Harbor Talk" in a["title"] for a in alerts(kid))
    # Once only.
    assert ready.post(f"/api/requests/{req['id']}/done").status_code == 409


def test_only_approved_youtube_requests_are_marked_done(app, ready):
    kid = person(app, ready)
    waiting = ask(kid).json()
    r = ready.post(f"/api/requests/{waiting['id']}/done")
    assert r.status_code == 409 and "approved" in r.json()["detail"]
    other = ready.post("/api/requests", json={"kind": "magazine", "name": "Harbor Weekly"})
    if other.status_code == 201:
        assert ready.post(f"/api/requests/{other.json()['id']}/done").status_code == 409
    assert ready.post("/api/requests/999999/done").status_code == 404


def test_auto_approved_still_tells_admins_to_add_it(app, ready):
    role = ready.post(
        "/api/roles", json={"name": "Trusted", "kinds": ["movie", "youtube"], "auto_kinds": ["youtube"]}
    ).json()
    kid = person(app, ready, role_id=role["id"])
    req = ask(kid, HARBOR, "Harbor Talk").json()
    assert req["status"] == "approved"
    titles = [a["title"] for a in alerts(ready)]
    assert any(t == "Add the YouTube channel Harbor Talk" for t in titles), titles
    # And the person isn't told an admin approved it (they did, in effect).
    assert not any(a["title"].startswith("Approved") for a in alerts(kid))


def test_youtube_channels_cant_be_reported(app, ready):
    kid = person(app, ready)
    req = ask(kid).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    ready.post(f"/api/requests/{req['id']}/done")
    r = kid.post(
        "/api/problems",
        json={
            "kind": "youtube",
            "provider": "youtube",
            "foreign_id": "@harbortalk",
            "type": "other",
            "note": "x",
        },
    )
    assert r.status_code == 422
    # Nor by the request.
    r = kid.post("/api/problems", json={"request_id": req["id"], "type": "other", "note": "x"})
    assert r.status_code == 422, r.text
    assert "YouTube channels" in r.json()["detail"]


def test_no_server_profile_folder_or_4k_for_channels(app, ready):
    for extra in ({"server_id": 1}, {"quality_profile_id": 1}, {"root_folder": "/x"}, {"four_k": True}):
        r = ask(ready, HARBOR, **extra)
        assert r.status_code in (403, 422), (extra, r.text)
    # Nothing was asked for.
    assert ready.get("/api/requests", params={"kind": "youtube"}).json() == []


def test_an_approved_channel_can_still_be_declined(app, ready):
    kid = person(app, ready)
    req = ask(kid, None, "Harbor Tlak").json()
    ready.post(f"/api/requests/{req['id']}/approve")
    r = ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "No channel by that name."})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["decline_reason"]) == ("declined", "No channel by that name.")
    assert any("No channel by that name." in (a["body"] or "") for a in alerts(kid))
    # Marked done, it can't be declined any more.
    done = ask(kid, HARBOR).json()
    ready.post(f"/api/requests/{done['id']}/approve")
    ready.post(f"/api/requests/{done['id']}/done")
    assert ready.post(f"/api/requests/{done['id']}/decline", json={"reason": "x"}).status_code == 409


def test_turning_it_off_alone_keeps_the_pinchflat_address(admin_client):
    switch(admin_client, True)
    r = admin_client.put("/api/settings/youtube", json={"on": False})
    assert r.json() == {"on": False, "pinchflat": PINCHFLAT}
    # Blank clears it.
    assert switch(admin_client, False, "") == {"on": False, "pinchflat": ""}
