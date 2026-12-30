"""Each sign-in is kept on the server. Signing out ends it there, so a copy
of the cookie (or an app's token) stops working at once, and a browser's
cookie sent as an app token is never renewed."""

import base64
import hashlib
import hmac
import sqlite3
import threading
import time
from datetime import timedelta

from sqlalchemy import func, select, update

from requestarr import sessions
from requestarr.api import requests as requests_api
from requestarr.auth import COOKIE
from requestarr.config import settings
from requestarr.db import SessionLocal
from requestarr.models import PushDevice, SignIn, User, WebPushSub, utcnow
from requestarr.services import jobs, push, webpush

from .conftest import ADMIN, client_for, make_user, sign_in
from .test_proxy_sign_in import PROXY, proxied, turn_on  # noqa: F401

FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"


def _copy_of(c) -> object:
    """Another browser holding a copy of this one's cookie."""
    other = client_for(c.app)
    other.cookies.set(COOKIE, c.cookies.get(COOKIE))
    return other


def _app_sign_in(app, username, password, **extra) -> str:
    r = client_for(app).post(
        "/api/auth/login", json={"username": username, "password": password, "want_token": True, **extra}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rows(username: str) -> list[SignIn]:
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == username))
        return list(db.scalars(select(SignIn).where(SignIn.user_id == uid).order_by(SignIn.id)))


def test_signing_out_ends_the_sign_in_for_a_copy_of_the_cookie_too(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    phone_browser = sign_in(app, "kid", "first password 1")
    copy = _copy_of(laptop)
    assert copy.get("/api/requests").status_code == 200
    assert len(_rows("kid")) == 2

    assert laptop.post("/api/auth/logout").status_code == 200
    # Ended on the server: the copy is refused, not only the laptop's cookie gone.
    assert copy.get("/api/requests").status_code == 401
    assert laptop.get("/api/requests").status_code == 401
    # The other browser is still signed in.
    assert phone_browser.get("/api/requests").status_code == 200
    assert len(_rows("kid")) == 1


def test_an_app_signing_out_ends_its_token(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    token = _app_sign_in(app, "kid", "first password 1")
    c = client_for(app)
    assert c.get("/api/requests", headers=_bearer(token)).status_code == 200
    assert c.post("/api/auth/logout", headers=_bearer(token)).status_code == 200
    assert c.get("/api/requests", headers=_bearer(token)).status_code == 401


def test_a_browser_cookie_sent_as_an_app_token_is_never_renewed(app, admin_client):
    cookie = admin_client.cookies.get(COOKIE)
    thief = client_for(app)
    # It still works as it is (it's a good sign-in) ...
    status = thief.get("/api/auth/status", headers=_bearer(cookie))
    assert status.status_code == 200 and status.json()["user"]["username"] == ADMIN["username"]
    # ... but gets no fresh token, so it runs out 30 days after its sign-in,
    # and a sign-out ends it.
    assert "token" not in status.json()
    with SessionLocal() as db:
        data = sessions.read_token(db, cookie)
        assert sessions.read_token(db, cookie, now=data.issued + sessions.MAX_AGE + 1) is None
    assert admin_client.post("/api/auth/logout").status_code == 200
    assert thief.get("/api/requests", headers=_bearer(cookie)).status_code == 401


def test_a_password_change_by_a_copied_cookie_gives_a_cookie_not_an_app_token(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    r = client_for(app).post(
        "/api/auth/password",
        json={"current_password": "first password 1", "new_password": "my own password 2"},
        headers=_bearer(kid.cookies.get(COOKIE)),
    )
    assert r.status_code == 200
    assert "token" not in r.json()
    assert [s.kind for s in _rows("kid")] == ["web"]


def test_an_app_token_is_renewed_and_its_sign_in_noted(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    token = _app_sign_in(app, "kid", "first password 1", device="Pixel 8 <b>")
    [row] = _rows("kid")
    assert row.kind == "app" and row.label == "Pixel 8 b"
    with SessionLocal() as db:
        db.execute(
            update(SignIn).where(SignIn.id == row.id).values(last_seen_at=utcnow() - timedelta(days=9))
        )
        db.commit()
    c = client_for(app)
    fresh = c.get("/api/auth/status", headers=_bearer(token)).json()["token"]
    with SessionLocal() as db:
        old, new = sessions.read_token(db, token), sessions.read_token(db, fresh)
        assert new.sid == old.sid and new.issued >= old.issued
    [again] = _rows("kid")
    assert again.id == row.id and utcnow() - again.last_seen_at < timedelta(minutes=1)
    assert c.get("/api/requests", headers=_bearer(fresh)).status_code == 200


def test_tokens_from_before_the_update_count_for_nothing(app, admin_client):
    """0.9.0's tokens (user:epoch:issued, no sign-in id) are refused, even
    with a good signature: everyone signs in once more."""
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == ADMIN["username"]))
        payload = f"{user.id}:{user.session_epoch}:{int(utcnow().timestamp())}"
        secret = sessions._secret(db)
    b64 = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    old = f"{b64}.{hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()}"
    c = client_for(app)
    c.cookies.set(COOKIE, old)
    assert c.get("/api/requests").status_code == 401
    assert client_for(app).get("/api/requests", headers=_bearer(old)).status_code == 401


def test_a_well_signed_token_for_an_ended_sign_in_is_refused(app, admin_client):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == ADMIN["username"]))
        made_up = sessions.make_token(db, user.id, user.session_epoch, "not-a-sign-in")
    c = client_for(app)
    c.cookies.set(COOKIE, made_up)
    assert c.get("/api/requests").status_code == 401


def test_a_new_password_ends_every_other_sign_in(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    here = sign_in(app, "kid", "first password 1")
    there = sign_in(app, "kid", "first password 1")
    token = _app_sign_in(app, "kid", "first password 1")
    r = here.post(
        "/api/auth/password",
        json={"current_password": "first password 1", "new_password": "my own password 2"},
    )
    assert r.status_code == 200
    assert here.get("/api/requests").status_code == 200
    assert there.get("/api/requests").status_code == 401
    assert client_for(app).get("/api/requests", headers=_bearer(token)).status_code == 401
    assert len(_rows("kid")) == 1


def test_an_admin_reset_or_turning_off_ends_every_sign_in(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    sign_in(app, "kid", "first password 1")
    _app_sign_in(app, "kid", "first password 1")
    assert (
        admin_client.post(f"/api/users/{kid_id}/password", json={"password": "a new password 3"}).status_code
        == 200
    )
    assert _rows("kid") == []
    sign_in(app, "kid", "a new password 3")
    assert admin_client.patch(f"/api/users/{kid_id}", json={"is_active": False}).status_code == 200
    assert _rows("kid") == []


def test_a_browser_sign_in_keeps_only_the_browser_and_system(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    c = client_for(app, "192.168.1.77")
    r = c.post(
        "/api/auth/login",
        json={"username": "kid", "password": "first password 1"},
        headers={"User-Agent": FIREFOX},
    )
    assert r.status_code == 200
    [row] = _rows("kid")
    assert row.kind == "web" and row.label == "Firefox · Windows"
    # Only a hash of the sign-in's id is kept, never the token or the address.
    with SessionLocal() as db:
        data = sessions.read_token(db, c.cookies.get(COOKIE))
    assert row.sid_hash == hashlib.sha256(data.sid.encode()).hexdigest() and data.sid not in row.sid_hash
    assert "192.168" not in row.label


def test_old_sign_ins_are_cleared_and_a_profile_keeps_at_most_thirty(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    first = sign_in(app, "kid", "first password 1")
    _app_sign_in(app, "kid", "first password 1")
    with SessionLocal() as db:
        long_ago = utcnow() - timedelta(days=31)
        db.execute(update(SignIn).values(created_at=long_ago, last_seen_at=long_ago))
        db.commit()
    for _ in range(sessions.MAX_PER_PROFILE + 2):
        sign_in(app, "kid", "first password 1")
    rows = _rows("kid")
    assert len(rows) == sessions.MAX_PER_PROFILE
    assert all(utcnow() - r.created_at < timedelta(days=1) for r in rows)
    assert first.get("/api/requests").status_code == 401


def test_removing_a_profile_removes_its_sign_ins(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    sign_in(app, "kid", "first password 1")
    assert admin_client.delete(f"/api/users/{kid_id}").status_code in (200, 204)
    with SessionLocal() as db:
        assert db.scalars(select(SignIn).where(SignIn.user_id == kid_id)).all() == []


def test_a_restore_keeps_who_is_signed_in_now(app, admin_client):
    """A sign-in ended after the backup doesn't come back with it, and one
    made after it isn't lost."""
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    lost_phone = sign_in(app, "kid", "first password 1")
    copy = _copy_of(lost_phone)
    name = admin_client.post("/api/settings/backups").json()["name"]
    assert lost_phone.post("/api/auth/logout").status_code == 200
    later = sign_in(app, "kid", "first password 1")
    r = admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True})
    assert r.status_code == 200, r.text
    assert copy.get("/api/requests").status_code == 401
    assert later.get("/api/requests").status_code == 200
    assert admin_client.get("/api/requests").status_code == 200


def _age(**values) -> None:
    with SessionLocal() as db:
        db.execute(update(SignIn).values(**values))
        db.commit()


def test_a_busy_database_never_holds_up_the_page(app, admin_client):
    """Noting "last used" waits at most a moment for a busy database, then
    leaves it for later, and an app is still renewed."""
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    token = _app_sign_in(app, "kid", "first password 1")
    before = utcnow() - timedelta(hours=1)
    _age(last_seen_at=before)
    hold = sqlite3.connect(settings.db_path, isolation_level=None)
    try:
        hold.execute("BEGIN IMMEDIATE")  # another writer holds the database
        started = time.monotonic()
        assert kid.get("/api/requests").status_code == 200
        r = client_for(app).get("/api/auth/status", headers=_bearer(token))
        assert r.status_code == 200 and r.json()["token"]
        assert time.monotonic() - started < 2
    finally:
        hold.execute("ROLLBACK")
        hold.close()
    # Not tried again on the next page straight away, so a busy spell
    # doesn't slow every page; nothing was half-written.
    started = time.monotonic()
    assert kid.get("/api/requests").status_code == 200
    rows = _rows("kid")
    assert all(abs(r.last_seen_at - before) < timedelta(seconds=1) for r in rows)
    # Once quiet, a renewal notes the app as used again.
    assert client_for(app).get("/api/auth/status", headers=_bearer(token)).json()["token"]
    app_row = next(r for r in _rows("kid") if r.kind == "app")
    assert utcnow() - app_row.last_seen_at < timedelta(minutes=1)


def test_an_app_runs_out_by_last_use_and_a_browser_by_when_it_signed_in(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    sign_in(app, "kid", "first password 1")
    _app_sign_in(app, "kid", "first password 1")
    # Both signed in 40 days ago; both used yesterday.
    _age(created_at=utcnow() - timedelta(days=40), last_seen_at=utcnow() - timedelta(days=1))
    with SessionLocal() as db:
        assert sessions.clear_old(db) == 2  # kid's browser and the admin's
        db.commit()
    assert [r.kind for r in _rows("kid")] == ["app"]
    # The app unused for 31 days: the daily task clears it too.
    _age(last_seen_at=utcnow() - timedelta(days=31))
    assert "sign_ins" in jobs.JOBS
    jobs.JOBS["sign_ins"].run()
    assert _rows("kid") == []


def test_a_first_password_or_a_media_link_needs_a_fresh_sign_in(app, admin_client):
    """A copied cookie or token can't choose the first password of a profile
    made from a media sign-in, or link a media account, and so outlast the
    sign-in it came from."""
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    kid = sign_in(app, "kid", "first password 1")
    with SessionLocal() as db:  # as if made from a Plex, Jellyfin or Emby sign-in
        db.execute(update(User).where(User.id == kid_id).values(password_hash=""))
        db.commit()
    _age(created_at=utcnow() - timedelta(minutes=11))
    r = kid.post("/api/auth/password", json={"new_password": "a brand new one 2"})
    assert r.status_code == 403 and "10 minutes" in r.json()["detail"]
    r = kid.post("/api/account/media/jellyfin", json={"username": "kid", "password": "x"})
    assert r.status_code == 403
    assert kid.post("/api/auth/plex/start", json={"purpose": "link"}).status_code == 403
    assert kid.get("/api/requests").status_code == 200  # still signed in, only not fresh

    # Signed in just now, it's allowed.
    _age(created_at=utcnow())
    r = kid.post("/api/auth/password", json={"new_password": "a brand new one 2"})
    assert r.status_code == 200, r.text


def test_a_password_change_needs_no_fresh_sign_in_when_it_asks_the_old_one(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    _age(created_at=utcnow() - timedelta(days=2))
    r = kid.post(
        "/api/auth/password",
        json={"current_password": "first password 1", "new_password": "a brand new one 2"},
    )
    assert r.status_code == 200, r.text


def test_a_restore_keeps_a_sign_in_only_for_the_same_person(app, admin_client):
    """The backup's profile with that id is someone else (or the same
    person with another session number): the live sign-in isn't carried
    over to them."""
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    with SessionLocal() as db:
        kid_epoch = db.get(User, kid_id).session_epoch
    name = admin_client.post("/api/settings/backups").json()["name"]
    assert admin_client.delete(f"/api/users/{kid_id}").status_code in (200, 204)
    sam_id = make_user(admin_client, "sam", "first password 1", must_change_password=False)["id"]
    assert sam_id == kid_id  # SQLite gives the id out again
    with SessionLocal() as db:  # the worst case: the same session number too
        db.execute(update(User).where(User.id == sam_id).values(session_epoch=kid_epoch))
        db.commit()
    sam = sign_in(app, "sam", "first password 1")
    r = admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True})
    assert r.status_code == 200, r.text
    assert sam.get("/api/auth/status").json()["user"] is None
    assert _rows("kid") == []
    assert admin_client.get("/api/requests").status_code == 200


def test_export_my_data_lists_my_sign_ins_but_never_their_hash(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    _app_sign_in(app, "kid", "first password 1", device="Pixel 8")
    r = kid.get("/api/account/export")
    assert r.status_code == 200
    got = r.json()["sign_ins"]
    assert [(s["kind"], s["label"]) for s in got] == [("web", ""), ("app", "Pixel 8")]
    assert set(got[0]) == {"kind", "label", "signed_in_at", "last_used_at"}
    for row in _rows("kid"):
        assert row.sid_hash not in r.text


def test_where_youre_signed_in_lists_your_own_and_never_their_hash(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    make_user(admin_client, "sam", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    _app_sign_in(app, "kid", "first password 1", device="Pixel 8")
    sign_in(app, "sam", "first password 1")
    r = laptop.get("/api/auth/sign-ins")
    assert r.status_code == 200, r.text
    got = r.json()["sign_ins"]
    assert len(got) == 2  # kid's own, never sam's
    assert {(s["kind"], s["label"]) for s in got} == {("web", ""), ("app", "Pixel 8")}
    assert [s["current"] for s in got if s["kind"] == "web"] == [True]
    assert set(got[0]) == {"id", "kind", "label", "signed_in_at", "last_used_at", "current"}
    for row in _rows("kid"):
        assert row.sid_hash not in r.text


def test_signing_out_one_place_ends_only_that_one(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    token = _app_sign_in(app, "kid", "first password 1")
    phone = next(s for s in laptop.get("/api/auth/sign-ins").json()["sign_ins"] if s["kind"] == "app")
    r = laptop.delete(f"/api/auth/sign-ins/{phone['id']}")
    assert r.status_code == 200, r.text
    assert client_for(app).get("/api/requests", headers=_bearer(token)).status_code == 401
    assert laptop.get("/api/requests").status_code == 200
    # Already ended, someone else's, or a number too big to be one: not found, never a 500.
    r = laptop.delete(f"/api/auth/sign-ins/{phone['id']}")
    assert r.status_code == 404 and r.json()["detail"] == "That sign-in has already ended."
    boss = next(s for s in admin_client.get("/api/auth/sign-ins").json()["sign_ins"])
    assert laptop.delete(f"/api/auth/sign-ins/{boss['id']}").status_code == 404
    assert admin_client.get("/api/requests").status_code == 200
    assert laptop.delete(f"/api/auth/sign-ins/{10**20}").status_code == 422
    assert laptop.delete("/api/auth/sign-ins/0").status_code == 422


def test_signing_out_this_one_from_the_list_clears_its_cookie(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    copy = _copy_of(laptop)
    here = laptop.get("/api/auth/sign-ins").json()["sign_ins"][0]
    assert here["current"]
    r = laptop.delete(f"/api/auth/sign-ins/{here['id']}")
    assert r.status_code == 200
    assert COOKIE in r.headers.get("set-cookie", "")
    assert laptop.get("/api/auth/status").json()["user"] is None
    assert copy.get("/api/requests").status_code == 401


def test_signing_out_everywhere_keeps_the_password_and_stops_alerts(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    laptop = sign_in(app, "kid", "first password 1")
    other = sign_in(app, "kid", "first password 1")
    token = _app_sign_in(app, "kid", "first password 1")
    endpoint = "https://push.example.test/send/abc"
    with SessionLocal() as db:
        epoch = db.get(User, kid_id).session_epoch
        db.add(WebPushSub(user_id=kid_id, endpoint=endpoint, p256dh="k", auth="a", session_epoch=epoch))
        db.commit()
    assert other.post("/api/account/browser/check", json={"endpoint": endpoint}).json()["on"] is True

    r = laptop.post("/api/auth/logout-everywhere")
    assert r.status_code == 200, r.text
    assert laptop.get("/api/auth/status").json()["user"] is None
    assert other.get("/api/requests").status_code == 401
    assert client_for(app).get("/api/requests", headers=_bearer(token)).status_code == 401
    assert _rows("kid") == []
    # The same password still works, and the old browser's alerts stopped.
    again = sign_in(app, "kid", "first password 1")
    assert again.post("/api/account/browser/check", json={"endpoint": endpoint}).json()["on"] is False
    events = admin_client.get("/api/system/events").json()["events"]
    assert any(e["action"] == "account.sign_out_everywhere" for e in events)
    assert admin_client.get("/api/requests").status_code == 200


def test_an_admin_key_cant_see_or_end_sign_ins(app, admin_client):
    key = admin_client.post("/api/settings/apps", json={"name": "Script", "scope": "admin"}).json()["key"]
    script = client_for(app)
    headers = {"X-Api-Key": key}
    for r in (
        script.get("/api/auth/sign-ins", headers=headers),
        script.delete("/api/auth/sign-ins/1", headers=headers),
        script.post("/api/auth/logout-everywhere", headers=headers),
    ):
        assert r.status_code == 403 and "admin key" in r.json()["detail"]
    assert admin_client.get("/api/requests").status_code == 200


def test_signed_out_people_get_401(app):
    c = client_for(app)
    assert c.get("/api/auth/sign-ins").status_code == 401
    assert c.delete("/api/auth/sign-ins/1").status_code == 401
    assert c.post("/api/auth/logout-everywhere").status_code == 401


PHONE_A = "ExponentPushToken[phone-a-0001]"
PHONE_B = "ExponentPushToken[phone-b-0002]"
PHONE_C = "ExponentPushToken[phone-c-0003]"
OLD_BROWSER = "https://push.example.test/send/older-browser"


def _old_browser_alerts(user_id: int) -> None:
    """A browser that turned alerts on before sign-ins were kept."""
    with SessionLocal() as db:
        epoch = db.get(User, user_id).session_epoch
        db.add(WebPushSub(user_id=user_id, endpoint=OLD_BROWSER, p256dh="k", auth="a", session_epoch=epoch))
        db.commit()


def _alerts(user_id: int) -> tuple[set, set]:
    with SessionLocal() as db:
        phones = set(db.scalars(select(PushDevice.token).where(PushDevice.user_id == user_id)))
        browsers = set(db.scalars(select(WebPushSub.endpoint).where(WebPushSub.user_id == user_id)))
        return phones, browsers


def _phone_alerts_on(app, token: str, phone: str) -> None:
    """What the app does each time it opens, once alerts are allowed."""
    r = client_for(app).post(
        "/api/account/push", json={"token": phone, "platform": "ios"}, headers=_bearer(token)
    )
    assert r.status_code == 200, r.text


def test_signing_out_one_place_stops_its_alerts_and_never_anothers(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    sam_id = make_user(admin_client, "sam", "first password 1", must_change_password=False)["id"]
    laptop = sign_in(app, "kid", "first password 1")
    phone_a = _app_sign_in(app, "kid", "first password 1", device="iPhone")
    phone_b = _app_sign_in(app, "kid", "first password 1", device="Pixel 8")
    _phone_alerts_on(app, phone_a, PHONE_A)
    _phone_alerts_on(app, phone_b, PHONE_B)
    sams_phone = _app_sign_in(app, "sam", "first password 1")
    _phone_alerts_on(app, sams_phone, "ExponentPushToken[sams-phone-01]")

    # The older browser alerts belong to no sign-in until the website opens.
    _old_browser_alerts(kid_id)
    assert laptop.get("/api/auth/sign-ins").json()["older_alerts"] is True
    assert laptop.post("/api/account/browser/check", json={"endpoint": OLD_BROWSER}).json()["on"] is True
    listed = laptop.get("/api/auth/sign-ins").json()
    assert listed["older_alerts"] is False

    # Signing phone A out from the list stops phone A's alerts only.
    a = next(s for s in listed["sign_ins"] if s["label"] == "iPhone")
    assert laptop.delete(f"/api/auth/sign-ins/{a['id']}").status_code == 200
    assert _alerts(kid_id) == ({PHONE_B}, {OLD_BROWSER})
    assert client_for(app).get("/api/requests", headers=_bearer(phone_b)).status_code == 200

    # Nobody can end another person's sign-in, or touch their alerts.
    with SessionLocal() as db:
        sams = db.scalar(select(SignIn.id).where(SignIn.user_id == sam_id))
    assert laptop.delete(f"/api/auth/sign-ins/{sams}").status_code == 404
    assert _alerts(sam_id)[0] == {"ExponentPushToken[sams-phone-01]"}
    assert client_for(app).get("/api/requests", headers=_bearer(sams_phone)).status_code == 200

    # Signing the laptop out (Sign out) stops its browser's alerts, not phone B's.
    assert laptop.post("/api/auth/logout").status_code == 200
    assert _alerts(kid_id) == ({PHONE_B}, set())


def test_a_sign_in_that_runs_out_leaves_its_alerts(app, admin_client):
    """Only signing out stops alerts: a phone signed in on its own again
    after 30 days keeps getting them."""
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    phone = _app_sign_in(app, "kid", "first password 1")
    _phone_alerts_on(app, phone, PHONE_A)
    _age(created_at=utcnow() - timedelta(days=40), last_seen_at=utcnow() - timedelta(days=31))
    with SessionLocal() as db:
        sessions.clear_old(db)
        db.commit()
    assert _rows("kid") == []
    assert _alerts(kid_id)[0] == {PHONE_A}
    # It's an older alert now, until the phone opens Requestarr signed in again.
    laptop = sign_in(app, "kid", "first password 1")
    assert laptop.get("/api/auth/sign-ins").json()["older_alerts"] is True
    again = _app_sign_in(app, "kid", "first password 1")
    _phone_alerts_on(app, again, PHONE_A)
    assert laptop.get("/api/auth/sign-ins").json()["older_alerts"] is False


def test_a_held_live_question_ends_when_its_sign_in_ends(app, admin_client, monkeypatch):
    """An open page's live badges stop at once when that browser is signed
    out from another device, not at the end of the wait."""
    monkeypatch.setattr(requests_api, "LIVE_STEP", 0.02)
    monkeypatch.setattr(requests_api, "LIVE_CHECK", 0.1)
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    seen = laptop.get("/api/live").json()["version"]
    out = {}

    def hold():
        started = time.monotonic()
        r = laptop.get("/api/live", params={"since": seen, "wait": 20})
        out["status"], out["took"] = r.status_code, time.monotonic() - started

    held = threading.Thread(target=hold)
    held.start()
    time.sleep(0.3)
    phone = sign_in(app, "kid", "first password 1")
    there = next(s for s in phone.get("/api/auth/sign-ins").json()["sign_ins"] if not s["current"])
    assert phone.delete(f"/api/auth/sign-ins/{there['id']}").status_code == 200
    held.join(10)
    assert out["status"] == 401 and out["took"] < 5
    # Still signed in: a held question waits for its answer as before.
    started = time.monotonic()
    assert phone.get("/api/live", params={"since": seen, "wait": 1}).status_code == 200
    assert time.monotonic() - started >= 0.9


def _here(c) -> int:
    return next(s["id"] for s in c.get("/api/auth/sign-ins").json()["sign_ins"] if s["current"])


def test_signing_out_everywhere_stops_phone_alerts_until_the_phone_signs_in(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    laptop = sign_in(app, "kid", "first password 1")
    _phone_alerts_on(app, _app_sign_in(app, "kid", "first password 1"), PHONE_A)
    assert laptop.post("/api/auth/logout-everywhere").status_code == 200
    with SessionLocal() as db:
        assert push.tokens_for(db, db.get(User, kid_id)) == []
    # Signed in again, the app signs the phone up again by itself.
    _phone_alerts_on(app, _app_sign_in(app, "kid", "first password 1"), PHONE_A)
    with SessionLocal() as db:
        assert push.tokens_for(db, db.get(User, kid_id)) == [PHONE_A]


def test_a_sign_in_id_is_never_given_twice(app, admin_client):
    """A list left open still names the phone signed out meanwhile: its
    Sign out never ends the TV that signed in after."""
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    laptop = sign_in(app, "kid", "first password 1")
    phone = _app_sign_in(app, "kid", "first password 1", device="iPhone")
    stale = next(s for s in laptop.get("/api/auth/sign-ins").json()["sign_ins"] if s["label"] == "iPhone")
    with SessionLocal() as db:
        assert db.scalar(select(func.max(SignIn.id))) == stale["id"]
    assert client_for(app).post("/api/auth/logout", headers=_bearer(phone)).status_code == 200
    tv = _app_sign_in(app, "kid", "first password 1", device="Apple TV")
    assert laptop.delete(f"/api/auth/sign-ins/{stale['id']}").status_code == 404
    assert client_for(app).get("/api/requests", headers=_bearer(tv)).status_code == 200


def test_a_restore_keeps_alerts_as_they_were_just_before_and_ids_new(app, admin_client):
    kid_id = make_user(admin_client, "kid", "first password 1", must_change_password=False)["id"]
    _phone_alerts_on(app, _app_sign_in(app, "kid", "first password 1", device="iPhone"), PHONE_A)
    _phone_alerts_on(app, _app_sign_in(app, "kid", "first password 1", device="Pixel 8"), PHONE_B)
    _old_browser_alerts(kid_id)
    name = admin_client.post("/api/settings/backups").json()["name"]

    # After the backup:
    desk = sign_in(app, "kid", "first password 1")
    # the lost iPhone is signed out from the list;
    lost = next(s for s in desk.get("/api/auth/sign-ins").json()["sign_ins"] if s["label"] == "iPhone")
    assert desk.delete(f"/api/auth/sign-ins/{lost['id']}").status_code == 200
    # the older browser finds its sign-in, then signs out (its row had none in the backup);
    laptop = sign_in(app, "kid", "first password 1")
    assert laptop.post("/api/account/browser/check", json={"endpoint": OLD_BROWSER}).json()["on"] is True
    used = _here(laptop)
    assert laptop.post("/api/auth/logout").status_code == 200
    # a new phone turns alerts on;
    _phone_alerts_on(app, _app_sign_in(app, "kid", "first password 1", device="Pixel 9"), PHONE_C)
    # and the Pixel 8's sign-in runs out, which leaves its alerts on.
    with SessionLocal() as db:
        db.execute(
            update(SignIn).where(SignIn.label == "Pixel 8").values(last_seen_at=utcnow() - timedelta(days=31))
        )
        sessions.clear_old(db)
        db.commit()

    r = admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True})
    assert r.status_code == 200, r.text
    # Alerts are as they were just before: neither signed-out one comes back.
    assert _alerts(kid_id) == ({PHONE_B, PHONE_C}, set())
    # An id used after the backup is never given again.
    assert _here(sign_in(app, "kid", "first password 1")) > used


def test_a_reverse_proxy_sign_in_sees_the_others_and_signs_out_everywhere(app, admin_client, proxied):
    turn_on(admin_client, sign_out_url="https://auth.example.com/logout")
    with SessionLocal() as db:
        boss_id = db.scalar(select(User.id).where(User.username == ADMIN["username"]))
    phone = _app_sign_in(app, ADMIN["username"], ADMIN["password"], device="iPhone")
    _phone_alerts_on(app, phone, PHONE_A)
    _old_browser_alerts(boss_id)
    with client_for(app, PROXY) as c:
        here = {"Remote-User": ADMIN["username"]}
        listed = c.get("/api/auth/sign-ins", headers=here).json()
        # This browser isn't on the list; its own alerts never have a sign-in here.
        assert listed["proxy"] is True and listed["older_alerts"] is False
        assert "iPhone" in {s["label"] for s in listed["sign_ins"]}
        assert not any(s["current"] for s in listed["sign_ins"])
        r = c.post("/api/auth/logout-everywhere", headers=here)
        assert r.json() == {"ok": True, "sign_out_url": "https://auth.example.com/logout"}
    assert client_for(app).get("/api/requests", headers=_bearer(phone)).status_code == 401
    with SessionLocal() as db:
        boss = db.get(User, boss_id)
        assert push.tokens_for(db, boss) == []
        assert webpush.count(db, boss) == 0
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SignIn).where(SignIn.user_id == boss_id)) == 0
