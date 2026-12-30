"""No request body over 1 MB is read, signed in or not, except the photo
and backup uploads, which keep their own limits."""

from __future__ import annotations

from requestarr.services import avatars

from .conftest import ADMIN


def _big(n: int) -> bytes:
    return b'{"username": "nobody", "password": "' + b"x" * n + b'"}'


JSON = {"content-type": "application/json"}


def test_no_request_body_over_a_megabyte_is_read_before_sign_in(client):
    """Anyone who reaches the server could send a body of any size, before
    signing in (or before the first admin is made), and the server read it
    all into memory."""
    for path in ("/api/auth/setup", "/api/auth/login"):
        r = client.post(path, content=_big(1024 * 1024 + 10), headers=JSON)
        assert r.status_code == 413, (path, r.status_code)

    # Sent in pieces, with no length given beforehand: the same.
    def pieces():
        for _ in range(40):
            yield b"x" * 65536

    r = client.post("/api/auth/login", content=pieces(), headers=JSON)
    assert r.status_code == 413

    # Everyday requests are far smaller and go through as before.
    r = client.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 200, r.text


def test_signed_in_routes_have_the_limit_too(admin_client):
    r = admin_client.put("/api/settings/limits", content=_big(1024 * 1024 + 10), headers=JSON)
    assert r.status_code == 413


def test_the_uploads_keep_their_own_limits(admin_client):
    """A photo and a backup can be bigger than 1 MB; each still reaches its
    own route, which says in its own words what's wrong with it."""
    two_mb = b"x" * (2 * 1024 * 1024)
    r = admin_client.post("/api/account/photo", content=two_mb, headers={"content-type": "image/jpeg"})
    assert r.status_code == 422, r.text
    r = admin_client.post(
        "/api/settings/backups/upload", content=two_mb, headers={"content-type": "application/zip"}
    )
    assert r.status_code == 422, r.text


def test_past_a_photos_own_limit_the_route_says_so(admin_client):
    big = b"x" * (avatars.MAX_BYTES + 1)
    r = admin_client.post("/api/account/photo", content=big, headers={"content-type": "image/jpeg"})
    assert r.status_code == 413
    assert r.json()["detail"] == "That picture is too big. Use one under 10 MB."
    # Far past it too: still its own words, not the server's plain "Content Too Large".
    huge = b"x" * (15 * 1024 * 1024)
    r = admin_client.post("/api/account/photo", content=huge, headers={"content-type": "image/jpeg"})
    assert r.status_code == 413
    assert r.json()["detail"] == "That picture is too big. Use one under 10 MB."


def test_a_big_webhook_still_starts_its_check(admin_client):
    """What Radarr or Sonarr sends a webhook is never read, and a whole-series
    import from Sonarr can be over 1 MB."""
    hook = admin_client.get("/api/settings/tracking").json()["hooks"]["sonarr"]
    r = admin_client.post(hook, content=b"{" + b" " * (2 * 1024 * 1024) + b"}", headers=JSON)
    assert r.status_code == 202, r.status_code
