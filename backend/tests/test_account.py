"""Profile pictures, delete my profile, and the privacy page (for the App Store)."""

import io

from PIL import Image

from requestarr.services import avatars

from .conftest import ADMIN, client_for, make_user, sign_in


def test_people_can_delete_their_own_profile(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    r = kid.post("/api/account/delete", json={"password": "wrong one"})
    assert r.status_code == 400 and r.json()["detail"] == "That password isn't right."
    assert kid.post("/api/account/delete", json={"password": "first password 1"}).json() == {"ok": True}
    assert kid.get("/api/auth/status").json()["user"] is None
    assert [u["username"] for u in admin_client.get("/api/users").json()] == ["Boss"]
    # Gone for good: the old password no longer signs in.
    stranger = client_for(app)
    r = stranger.post("/api/auth/login", json={"username": "kid", "password": "first password 1"})
    assert r.status_code == 401


def test_the_only_admin_cant_delete_themself(admin_client):
    r = admin_client.post("/api/account/delete", json={"password": ADMIN["password"]})
    assert r.status_code == 409 and "only admin" in r.json()["detail"]


def test_signed_out_people_cant_delete_anything(client):
    assert client.post("/api/account/delete", json={"password": "x"}).status_code == 401


def test_the_privacy_page_is_open_to_everyone(client):
    r = client.get("/privacy")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Delete your account on My account" in r.text and "TMDB" in r.text
    # What the phone asks for, and when (the owner's permissions rule).
    assert "only when you tap Upload a photo" in r.text
    assert "only when you tap Turn on phone alerts" in r.text
    assert "never use the microphone, camera, location" in r.text


def test_the_privacy_page_comes_in_the_readers_language(client):
    r = client.get("/privacy", headers={"Accept-Language": "de-DE,de;q=0.9,en;q=0.5"})
    assert r.status_code == 200
    assert r.headers["content-language"] == "de" and "Accept-Language" in r.headers["vary"]
    assert '<html lang="de">' in r.text and "<h1>Datenschutz</h1>" in r.text
    assert "nur wenn du auf \u201eFoto hochladen\u201c tippst" in r.text
    assert "die englische Seite" in r.text  # the English page is the one that counts
    assert "Delete your account" not in r.text
    # Links to the others, each named in its own language; this one isn't a link.
    assert '<a href="?lang=en" hreflang="en" lang="en">English</a>' in r.text
    assert '<a href="?lang=pt-BR" hreflang="pt-BR" lang="pt-BR">Português (Brasil)</a>' in r.text
    assert 'href="?lang=de"' not in r.text


def test_the_privacy_page_can_be_asked_for_in_one_language(client):
    fr = client.get("/privacy?lang=fr", headers={"Accept-Language": "de"})
    assert fr.headers["content-language"] == "fr" and "<h1>Confidentialité</h1>" in fr.text
    en = client.get("/privacy?lang=en", headers={"Accept-Language": "de"})
    assert en.headers["content-language"] == "en" and "<h1>Privacy</h1>" in en.text
    assert "is the one that counts" not in en.text  # no note on the English page
    # Anything that isn't one of the five is ignored: the browser's language wins.
    for odd in ("../../etc/passwd", "xx", "de-DE", "<script>"):
        r = client.get("/privacy", params={"lang": odd}, headers={"Accept-Language": "es"})
        assert r.status_code == 200 and r.headers["content-language"] == "es", odd
        assert "<script>" not in r.text
    # A language with no words file shows English.
    assert client.get("/privacy", headers={"Accept-Language": "ja"}).headers["content-language"] == "en"


def test_every_language_of_the_privacy_page_keeps_its_numbers(client):
    from requestarr.services.alerts import KEEP_DAYS
    from requestarr.services.searches import KEEP as KEEP_SEARCHES

    for lang in ("en", "de", "es", "fr", "pt-BR"):
        page = client.get(f"/privacy?lang={lang}").text
        assert f" {KEEP_SEARCHES} " in page and f" {KEEP_DAYS} " in page, lang
        assert "{" not in page.split("</style>")[1], lang  # no placeholder left unfilled


def test_every_privacy_translation_keeps_the_english_placeholders():
    # KEEP_DAYS and the event log's days are both 90, so the page alone can't
    # tell one dropped for the other: check each piece's words.
    import re

    from requestarr import privacy
    from requestarr.services.words import say

    pieces = [privacy.TITLE, privacy.HEADING, privacy.INTRO, privacy.NOTE, privacy.OTHERS]
    for heading, points in privacy.SECTIONS:
        pieces += [heading, *points]
    for piece in pieces:
        wanted = sorted(re.findall(r"\{\w+\}", piece))
        for lang in ("de", "es", "fr", "pt-BR"):
            theirs = say(piece).text(lang)
            assert theirs != piece or not re.search("[a-z]{4}", piece), (lang, piece)  # translated
            assert sorted(re.findall(r"\{\w+\}", theirs)) == wanted, (lang, piece)


def test_a_language_tag_in_any_case_finds_its_page(client):
    # Tags don't care about case; the file names do on Linux.
    for header in ("pt-br", "PT-BR", "pt-BR,pt;q=0.9"):
        r = client.get("/privacy", headers={"Accept-Language": header})
        assert r.headers["content-language"] == "pt-BR", header
        assert '<html lang="pt-BR">' in r.text
        assert '<a href="?lang=pt-BR"' not in r.text  # its own isn't a link
    assert client.get("/privacy", headers={"Accept-Language": "DE"}).headers["content-language"] == "de"


# Profile pictures.


def _jpeg_with_gps(size=(400, 300)) -> bytes:
    im = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[0x8825] = {2: (37.0, 46.0, 30.0), 1: "N"}  # GPSInfo: where it was taken
    exif[0x010F] = "PhoneMaker"
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif)
    return out.getvalue()


def _me(client) -> dict:
    return client.get("/api/auth/status").json()["user"]


def test_picking_a_built_in_picture(app, admin_client):
    assert _me(admin_client)["avatar"] is None
    r = admin_client.put("/api/account/picture", json={"picture": "fox"})
    assert r.status_code == 200 and r.json()["avatar"] == {"picture": "fox"}
    assert _me(admin_client)["avatar"] == {"picture": "fox"}
    r = admin_client.put("/api/account/picture", json={"picture": "dragon"})
    assert r.status_code == 422 and r.json()["detail"] == "There's no such picture."
    assert admin_client.put("/api/account/picture", json={"picture": None}).json()["avatar"] is None


def test_uploading_a_photo(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    r = kid.post("/api/account/photo", content=_jpeg_with_gps(), headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 200
    url = r.json()["avatar"]["photo"]
    kid_id = r.json()["id"]
    assert url.startswith(f"/api/account/photo/{kid_id}?v=")
    got = kid.get(url)
    assert got.status_code == 200 and got.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(got.content)) as im:
        # Square, small, and nothing hidden kept (no GPS, no maker).
        assert im.format == "WEBP" and im.size == (256, 256)
        assert not im.getexif()
    # Only the person and admins can see it.
    assert admin_client.get(url).status_code == 200
    make_user(admin_client, "other", "first password 2", must_change_password=False)
    other = sign_in(app, "other", "first password 2")
    assert other.get(url).status_code == 404
    # A built-in picture replaces it, and the photo is gone.
    kid.put("/api/account/picture", json={"picture": "owl"})
    assert not avatars.photo_path(kid_id).exists()
    assert kid.get(url).status_code == 404


def test_only_pictures_are_taken(admin_client):
    r = admin_client.post(
        "/api/account/photo", content=b"not a picture at all", headers={"Content-Type": "image/jpeg"}
    )
    assert r.status_code == 422 and "isn't a picture" in r.json()["detail"]
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    r = admin_client.post("/api/account/photo", content=gif.getvalue(), headers={"Content-Type": "image/gif"})
    assert r.status_code == 422 and r.json()["detail"] == "Use a JPEG, PNG or WebP picture."
    r = admin_client.post("/api/account/photo", content=b"", headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 422
    big = b"x" * (avatars.MAX_BYTES + 1)
    r = admin_client.post("/api/account/photo", content=big, headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 413
    assert _me(admin_client)["avatar"] is None


def test_a_deleted_profile_takes_its_photo(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    kid_id = kid.post(
        "/api/account/photo", content=_jpeg_with_gps(), headers={"Content-Type": "image/jpeg"}
    ).json()["id"]
    assert avatars.photo_path(kid_id).exists()
    kid.post("/api/account/delete", json={"password": "first password 1"})
    assert not avatars.photo_path(kid_id).exists()
    make_user(admin_client, "kid2", "first password 2", must_change_password=False)
    kid2 = sign_in(app, "kid2", "first password 2")
    kid2_id = kid2.post(
        "/api/account/photo", content=_jpeg_with_gps((300, 500)), headers={"Content-Type": "image/jpeg"}
    ).json()["id"]
    assert admin_client.delete(f"/api/users/{kid2_id}").status_code == 204
    assert not avatars.photo_path(kid2_id).exists()


def test_signed_out_people_cant_set_pictures(client):
    assert client.put("/api/account/picture", json={"picture": "fox"}).status_code == 401
    assert client.post("/api/account/photo", content=_jpeg_with_gps()).status_code == 401
    assert client.get("/api/account/photo/1").status_code == 401


# --- Export my data (STUDIO-GAPS.md, gap 8) -------------------------------------------


def test_export_my_data_holds_my_own_and_nothing_secret(app, admin_client):
    from sqlalchemy import select

    from requestarr.db import SessionLocal
    from requestarr.models import (
        Alert,
        AlertTarget,
        MediaLink,
        MediaRequest,
        PushDevice,
        RecentSearch,
        ServiceKey,
        User,
        WebPushSub,
    )

    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    make_user(admin_client, "zelda", "zelda password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    kid.put("/api/account/alerts", json={"email": "kid@example.test", "email_alerts": True})
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.username == "kid"))
        them = db.scalar(select(User).where(User.username == "zelda"))
        boss_id = db.scalar(select(User.id).where(User.username == "Boss"))
        hashed = me.password_hash
        db.add_all(
            [
                MediaRequest(user_id=me.id, kind="movie", title="The Matrix", year=1999, tmdb_id=603),
                MediaRequest(user_id=them.id, kind="movie", title="Zelda's Film", year=2001, tmdb_id=1),
                Alert(user_id=me.id, event="request_ready", title="The Matrix is ready", body="Play it"),
                Alert(user_id=them.id, event="request_ready", title="Zelda's alert", body="x"),
                # Zelda's request told the admins, by name.
                Alert(
                    user_id=boss_id,
                    event="request_new",
                    title="New request: Zelda's Film",
                    body="zelda asked for it. It waits for your approval.",
                ),  # fmt: skip
                PushDevice(user_id=me.id, token="ExponentPushToken[phone-token-123]", platform="ios"),
                WebPushSub(
                    user_id=me.id,
                    endpoint="https://push.example.test/browser-endpoint-456",
                    p256dh="browser-key-789",
                    auth="browser-auth-012",
                ),
                RecentSearch(user_id=me.id, kind="movie", words="matrix", key="movie:matrix", found=3),
                MediaLink(user_id=me.id, kind="plex", ref="plex-ref-345", name="kidplex"),
                ServiceKey(name="My dashboard", key_hash="f" * 64, prefix="rqk_pfx678", user_id=me.id),
                AlertTarget(
                    kind="ntfy",
                    name="My ntfy",
                    url="https://ntfy.example.test/secret-topic-901",
                    secret="nnnnnnnnnnnn",
                    events="request_ready",
                    user_id=me.id,
                ),  # fmt: skip
            ]
        )
        db.commit()

    r = kid.get("/api/account/export")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-disposition"].startswith('attachment; filename="requestarr-kid-')
    data = r.json()
    assert data["app"] == "Requestarr"
    assert data["profile"]["user_name"] == "kid" and data["profile"]["email"] == "kid@example.test"
    assert [x["title"] for x in data["requests"]] == ["The Matrix"]
    assert [(a["title"], a["words"]) for a in data["alerts"]] == [("The Matrix is ready", "Play it")]
    assert data["phones"][0]["platform"] == "ios" and len(data["browsers"]) == 1
    assert data["recent_searches"][0]["words"] == "matrix"
    assert data["linked_accounts"][0]["name"] == "kidplex"
    assert data["api_keys"][0]["name"] == "My dashboard" and data["alert_apps"][0]["name"] == "My ntfy"
    for never in (
        hashed,
        "zelda",
        "Zelda",
        "phone-token-123",
        "browser-endpoint-456",
        "browser-key-789",
        "browser-auth-012",
        "plex-ref-345",
        "f" * 64,
        "rqk_pfx678",
        "secret-topic-901",
        "nnnnnnnnnnnn",
    ):
        assert never not in r.text, never

    # An admin's file has the admin's own, not everyone's, and an alert about
    # someone else keeps only its title.
    r = admin_client.get("/api/account/export")
    boss = r.json()
    assert boss["profile"]["user_name"] == "Boss" and boss["requests"] == []
    assert [(a["title"], a["words"]) for a in boss["alerts"]] == [("New request: Zelda's Film", None)]
    assert "zelda asked" not in r.text
    # Signed out: nothing.
    assert client_for(app).get("/api/account/export").status_code == 401


def test_export_my_data_keeps_a_report_without_who_answered(app, admin_client):
    import json as _json

    from sqlalchemy import select

    from requestarr.db import SessionLocal
    from requestarr.models import Problem, User

    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.username == "kid"))
        boss = db.scalar(select(User).where(User.username == "Boss"))
        steps = [{"at": "2026-12-30T10:00:00+00:00", "status": "in_progress", "by": boss.id, "note": "On it"}]
        db.add(
            Problem(
                user_id=me.id, kind="movie", title="The Matrix", type="audio", note="No sound",
                status="in_progress", history=_json.dumps(steps),
            )
        )  # fmt: skip
        db.commit()
    report = kid.get("/api/account/export").json()["problem_reports"][0]
    assert report["your_words"] == "No sound"
    assert report["steps"] == [{"at": "2026-12-30T10:00:00+00:00", "status": "in_progress", "note": "On it"}]
