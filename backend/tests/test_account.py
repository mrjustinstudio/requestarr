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
    assert "Delete your profile on My account" in r.text and "TMDB" in r.text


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
