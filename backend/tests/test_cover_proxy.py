"""Pictures through Requestarr (services/cover_proxy.py, GET /api/covers),
one test or more for each rule there. Copied from Bindarr's, with NAT64
added. Fake sites and fake name lookups only: nothing here leaves this
machine."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import os
import socket

import httpx
import pytest

from requestarr.config import settings
from requestarr.main import create_app
from requestarr.services import cover_proxy

from .conftest import ADMIN, client_for, make_user, sign_in

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 100
AVIF = b"\x00\x00\x00\x1cftypavif" + b"x" * 100
PUBLIC = "93.184.215.14"  # a public address (made-up use)
SITE = "covers.example.org"


@pytest.fixture(autouse=True)
def _reset():
    cover_proxy.clear_cache()
    yield
    cover_proxy.clear_cache()


@pytest.fixture
def c(admin_client):
    """Signed in as the admin; any signed-in person may look."""
    return admin_client


def _names(monkeypatch, table: dict[str, list[str]]):
    """Name lookups answer from `table` (and an address written as numbers is
    itself); anything else doesn't resolve. Counts the lookups."""
    looked = []

    def fake(host, port, *a, **kw):
        looked.append(host)
        try:
            ips = [str(ipaddress.ip_address(host))]
        except ValueError:
            if host not in table:
                raise socket.gaierror("no such name") from None
            ips = table[host]
        fam = lambda ip: socket.AF_INET6 if ":" in ip else socket.AF_INET  # noqa: E731
        return [(fam(ip), socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]

    monkeypatch.setattr(cover_proxy.socket, "getaddrinfo", fake)
    return looked


def _site(monkeypatch, handler):
    calls = []

    async def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        answer = handler(request)
        return await answer if asyncio.iscoroutine(answer) else answer

    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(wrapped)
        return real(*a, **kw)

    monkeypatch.setattr(cover_proxy.httpx, "AsyncClient", client)
    return calls


def _png(request):
    return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})


def _get(c, url, **kw):
    return c.get("/api/covers", params={"url": url}, **kw)


# ---- what comes back -------------------------------------------------------------


def test_a_picture_comes_through_requestarr(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, _png)
    r = _get(c, f"https://{SITE}/b/1-M.jpg?x=1")
    assert r.status_code == 200
    assert r.content == PNG and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    assert "default-src 'none'" in r.headers["content-security-policy"]


def test_a_second_look_comes_from_the_cache(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    for _ in range(3):
        assert _get(c, f"http://{SITE}/1.png").status_code == 200
    assert len(calls) == 1


def test_under_a_url_base_too(monkeypatch):
    monkeypatch.setattr(settings, "url_base", "/requestarr")
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, _png)
    with client_for(create_app()) as under:
        assert under.post("/requestarr/api/auth/setup", json=ADMIN).status_code == 200
        r = under.get("/requestarr/api/covers", params={"url": f"https://{SITE}/1.png"})
    assert r.status_code == 200 and r.content == PNG


# ---- rule 1: signed in, GET, http(s) on the usual ports, no name or password -----


def test_signed_out_gets_nothing_and_only_get_is_allowed(app, c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    with client_for(app) as nobody:
        assert _get(nobody, f"https://{SITE}/1.jpg").status_code == 401
    assert calls == []
    r = c.post("/api/covers", params={"url": f"https://{SITE}/1.jpg"})
    assert r.status_code == 405
    assert calls == []


def test_someone_who_isnt_an_admin_may_look(app, c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, _png)
    make_user(c, "kid", "first password 1", must_change_password=False)
    assert _get(sign_in(app, "kid", "first password 1"), f"https://{SITE}/1.png").status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "ftp://covers.example.org/1.png",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "https://name:secret@covers.example.org/1.png",
        "https://name@covers.example.org/1.png",
        "https://covers.example.org:22/1.png",
        "https://covers.example.org:9696/api",
        "http://covers.example.org:443/1.png",
        "not a web address",
    ],
)
def test_only_web_addresses_are_fetched(c, monkeypatch, url):
    looked = _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    r = _get(c, url)
    assert r.status_code == 400
    assert r.json()["detail"] == "No picture."
    assert calls == [] and looked == []


# ---- rule 2: public addresses only, looked up once, connected to as checked ------


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.10",
        "172.16.0.2",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fd00::5",
        "::ffff:192.168.1.10",
        "::ffff:127.0.0.1",
        "2002:c0a8:010a::1",
        "224.0.0.1",
        # NAT64 (RFC 6052): 127.0.0.1, 192.168.1.10 and 169.254.169.254 inside.
        "64:ff9b::7f00:1",
        "64:ff9b::c0a8:10a",
        "64:ff9b::a9fe:a9fe",
        # The same inside the old IPv4-compatible form and IPv4-translated.
        "::7f00:1",
        "::c0a8:10a",
        "::a9fe:a9fe",
        "::ffff:0:7f00:1",
        "::ffff:0:c0a8:10a",
        # Site-local, withdrawn but maybe still used inside a network.
        "fec0::1",
    ],
)
def test_a_name_that_points_at_home_is_refused(c, monkeypatch, ip):
    _names(monkeypatch, {"nas.example.org": [ip]})
    calls = _site(monkeypatch, _png)
    r = _get(c, "http://nas.example.org/1.png")
    assert r.status_code == 400 and r.json()["detail"] == "No picture."
    assert calls == []


def test_a_name_with_one_private_address_is_refused(c, monkeypatch):
    _names(monkeypatch, {"mixed.example.org": [PUBLIC, "192.168.1.10"]})
    calls = _site(monkeypatch, _png)
    assert _get(c, "http://mixed.example.org/1.png").status_code == 400
    assert calls == []


def test_an_address_written_as_numbers_is_checked_too(c, monkeypatch):
    _names(monkeypatch, {})
    calls = _site(monkeypatch, _png)
    assert _get(c, "http://127.0.0.1:8080/x.png").status_code == 400
    assert _get(c, "http://[::1]/x.png").status_code == 400
    assert _get(c, "http://[::ffff:10.0.0.1]/x.png").status_code == 400
    assert calls == []


def test_it_connects_to_the_address_it_checked(c, monkeypatch):
    looked = _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    assert _get(c, f"https://{SITE}/b/1.jpg?x=1").status_code == 200
    assert looked == [SITE]  # once
    sent = calls[0]
    assert sent.url.host == PUBLIC and sent.url.path == "/b/1.jpg" and sent.url.query == b"x=1"
    assert sent.headers["host"] == SITE
    assert sent.extensions["sni_hostname"] == SITE


def test_a_private_address_an_admin_saved_is_allowed(monkeypatch):
    _names(monkeypatch, {"books.lan": ["192.168.1.20"]})
    calls = _site(monkeypatch, _png)
    kind, data = asyncio.run(cover_proxy.fetch("http://books.lan:8080/c.png", allow={("books.lan", 8080)}))
    assert kind == "image/png" and calls[0].url.host == "192.168.1.20"
    # Only exactly that host and port.
    cover_proxy.clear_cache()
    for url in ("http://books.lan/c.png", "http://other.lan:8080/c.png"):
        with pytest.raises((cover_proxy.CoverRefused, cover_proxy.CoverUnavailable)):
            asyncio.run(cover_proxy.fetch(url, allow={("books.lan", 8080)}))


# ---- rule 3: at most five redirects, each checked again --------------------------


def test_a_redirect_to_this_machine_is_refused(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(
        monkeypatch, lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1/secret.png"})
    )
    assert _get(c, f"https://{SITE}/1.png").status_code == 400
    assert len(calls) == 1


def test_a_redirect_to_a_name_at_home_is_refused(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC], "nas.example.org": ["192.168.1.10"]})
    calls = _site(
        monkeypatch, lambda r: httpx.Response(302, headers={"location": "http://nas.example.org/x.png"})
    )
    assert _get(c, f"https://{SITE}/1.png").status_code == 400
    assert len(calls) == 1


def test_a_redirect_to_another_public_site_is_followed(c, monkeypatch):
    _names(monkeypatch, {"a.example.org": [PUBLIC], "b.example.org": ["93.184.215.15"]})

    def handler(request):
        if request.headers["host"] == "a.example.org":
            return httpx.Response(301, headers={"location": "https://b.example.org/real.png"})
        return _png(request)

    calls = _site(monkeypatch, handler)
    assert _get(c, "https://a.example.org/1.png").content == PNG
    assert [r.headers["host"] for r in calls] == ["a.example.org", "b.example.org"]


def test_a_redirect_to_an_address_that_cant_be_sent_is_no_picture(c, monkeypatch):
    # httpx itself turns it down (a broken answer from the site): 502, never 500.
    _names(monkeypatch, {SITE: [PUBLIC]})

    def handler(request):
        return httpx.Response(302, headers={"location": "/a\x01b.png"})

    calls = _site(monkeypatch, handler)
    r = _get(c, f"https://{SITE}/1.png")
    assert r.status_code == 502 and r.json()["detail"] == "No picture."
    assert len(calls) == 1


def test_endless_redirects_stop(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, lambda r: httpx.Response(302, headers={"location": "/again"}))
    assert _get(c, f"https://{SITE}/1.png").status_code == 502
    assert len(calls) == cover_proxy.MAX_REDIRECTS + 1


# ---- rule 4: nothing of Bindarr's goes along --------------------------------------


def test_no_cookies_or_keys_go_along(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC], "b.example.org": ["93.184.215.15"]})

    def handler(request):
        if request.headers["host"] == SITE:
            return httpx.Response(
                302, headers={"location": "https://b.example.org/2.png", "set-cookie": "s=1"}
            )
        return _png(request)

    calls = _site(monkeypatch, handler)
    assert c.cookies  # the admin's own sign-in, which goes to Requestarr only
    r = _get(c, f"https://{SITE}/1.png")
    assert r.status_code == 200
    for sent in calls:
        names = {k.lower() for k in sent.headers}
        assert not names & {"cookie", "authorization", "x-api-key"}
        assert sent.headers["user-agent"] == cover_proxy.USER_AGENT


# ---- rule 5: a picture by its bytes, never SVG -------------------------------------


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (AVIF, "image/avif"),
        (b"GIF89a" + b"x" * 20, "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"x" * 20, "image/webp"),
    ],
)
def test_the_kind_comes_from_the_bytes_not_the_label(c, monkeypatch, body, kind):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, lambda r: httpx.Response(200, content=body, headers={"content-type": "text/html"}))
    r = _get(c, f"https://{SITE}/1")
    assert r.status_code == 200 and r.headers["content-type"] == kind


@pytest.mark.parametrize(
    "body",
    [
        b"<script>alert(1)</script>",
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b"<?xml version='1.0'?><svg/>",
        b"",
    ],
)
def test_anything_else_is_refused_whatever_its_label(c, monkeypatch, body):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, lambda r: httpx.Response(200, content=body, headers={"content-type": "image/png"}))
    r = _get(c, f"https://{SITE}/1.png")
    assert r.status_code == 502 and r.json()["detail"] == "No picture."


# ---- rule 6: 10 MB, stopped while reading; time; at once; cache size --------------


def test_a_huge_picture_stops_while_reading(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    monkeypatch.setattr(cover_proxy, "MAX_BYTES", 1000)
    sent = []

    async def endless():
        yield PNG
        while True:
            sent.append(1)
            yield b"x" * 400

    _site(
        monkeypatch, lambda r: httpx.Response(200, content=endless(), headers={"content-type": "image/png"})
    )
    assert _get(c, f"https://{SITE}/1.png").status_code == 502
    assert len(sent) <= 4


def test_a_size_said_up_front_is_refused_before_reading(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(
        monkeypatch,
        lambda r: httpx.Response(200, content=PNG, headers={"content-length": str(11 * 1024 * 1024)}),
    )
    assert _get(c, f"https://{SITE}/1.png").status_code == 502


def test_ten_megabytes_is_the_limit():
    assert cover_proxy.MAX_BYTES == 10 * 1024 * 1024


def test_a_slow_site_stops_at_the_time_limit(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    monkeypatch.setattr(cover_proxy, "TOTAL_SECONDS", 0.3)

    async def slow(request):
        await asyncio.sleep(5)
        return _png(request)

    _site(monkeypatch, slow)
    assert _get(c, f"https://{SITE}/1.png").status_code == 502


def test_only_a_few_at_once(monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    monkeypatch.setattr(cover_proxy, "AT_ONCE", 2)
    now = [0, 0]

    async def handler(request):
        now[0] += 1
        now[1] = max(now[1], now[0])
        await asyncio.sleep(0.05)
        now[0] -= 1
        return _png(request)

    _site(monkeypatch, handler)

    async def many():
        await asyncio.gather(*(cover_proxy.fetch(f"https://{SITE}/{i}.png") for i in range(6)))

    asyncio.run(many())
    assert now[1] == 2


def test_the_cache_stays_within_its_size(monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    monkeypatch.setattr(cover_proxy, "CACHE_BYTES", 8 * len(PNG) * 3)
    _site(monkeypatch, _png)

    async def many():
        for i in range(40):
            await cover_proxy.fetch(f"https://{SITE}/{i}.png")

    asyncio.run(many())
    assert cover_proxy._cache_size <= cover_proxy.CACHE_BYTES
    assert 0 < len(cover_proxy._cache) < 40


# ---- rule 8: nothing about what's at an address -----------------------------------


def test_every_failure_says_the_same(c, monkeypatch):
    _names(monkeypatch, {SITE: [PUBLIC]})
    _site(monkeypatch, lambda r: httpx.Response(404, text="secret admin page"))
    a = _get(c, f"https://{SITE}/1.jpg")
    b = _get(c, "https://nowhere.example.org/1.jpg")
    d = _get(c, "http://127.0.0.1/1.jpg")
    assert {a.json()["detail"], b.json()["detail"], d.json()["detail"]} == {"No picture."}
    assert "secret" not in a.text


def test_the_pages_load_pictures_only_from_requestarr(app):
    with client_for(app) as nobody:
        h = nobody.get("/api/auth/status").headers  # the privacy page has its own policy now
    img = next(d for d in h["content-security-policy"].split("; ") if d.startswith("img-src"))
    assert img == "img-src 'self' data: blob:"
    # Other sites' content stays out of the page's process (ZAP 90004).
    assert h["cross-origin-embedder-policy"] == "credentialless"
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cross-origin-resource-policy"] == "same-origin"


@pytest.mark.parametrize("ip", ["64:ff9b::5db8:d70e", "::ffff:0:5db8:d70e"])
def test_a_public_address_inside_ipv6_is_fetched(c, monkeypatch, ip):
    _names(monkeypatch, {SITE: [ip]})  # 93.184.215.14 inside
    calls = _site(monkeypatch, _png)
    assert _get(c, f"https://{SITE}/1.png").status_code == 200
    assert calls[0].url.host == ip


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("bücher.example", "xn--bcher-kva.example"),
        # As browsers write it (IDNA 2008), not strasse.de, another site.
        ("straße.de", "xn--strae-oqa.de"),
    ],
)
def test_a_name_beyond_ascii_goes_in_its_ascii_form(c, monkeypatch, name, written):
    # The Host header and TLS take ASCII only: it was a 500.
    _names(monkeypatch, {written: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    assert _get(c, f"https://{name}/1.png").status_code == 200
    assert calls[0].headers["host"] == written
    assert calls[0].extensions["sni_hostname"] == written


@pytest.mark.parametrize(
    "url",
    [
        "https://a..b/1.png",
        "https://" + "a" * 70 + ".example/1.png",
        "https://\u2603.example/1.png",
        # Control characters can't be sent: these were a 500.
        "https://covers.example.org/a\x01b.png",
        "https://covers.example.org/a\tb.png",
        "https://covers.example.org/a\x7fb.png",
    ],
)
def test_an_address_that_cant_be_sent_is_refused(c, monkeypatch, url):
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    r = _get(c, url)
    assert r.status_code == 400 and r.json()["detail"] == "No picture."
    assert calls == []


def test_it_says_what_it_is(c, monkeypatch):
    # Wikimedia turns away clients that don't say what they are.
    _names(monkeypatch, {SITE: [PUBLIC]})
    calls = _site(monkeypatch, _png)
    assert _get(c, f"https://{SITE}/1.png").status_code == 200
    assert calls[0].headers["user-agent"].startswith("Requestarr/")
    assert "(https://requestarr.app)" in calls[0].headers["user-agent"]


# ---- rule 7: a big picture is made smaller ------------------------------------------


def _picture(size, mode="RGB", fmt="JPEG", **save) -> bytes:
    from PIL import Image

    # Noise, so it doesn't pack small.
    im = Image.frombytes(mode, size, os.urandom(size[0] * size[1] * len(mode)))
    out = io.BytesIO()
    im.save(out, fmt, **save)
    return out.getvalue()


def _serve(monkeypatch, data, kind="image/jpeg"):
    _names(monkeypatch, {SITE: [PUBLIC]})
    return _site(monkeypatch, lambda r: httpx.Response(200, content=data, headers={"content-type": kind}))


def test_a_big_poster_is_made_smaller(c, monkeypatch):
    from PIL import Image

    big = _picture((1000, 1500), quality=95)  # like TheTVDB's, only bigger
    assert len(big) > cover_proxy.SHRINK_OVER
    _serve(monkeypatch, big)
    r = _get(c, f"https://{SITE}/poster.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert len(r.content) < len(big)
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.size == (780, 1170)


def test_a_small_picture_goes_as_it_came(c, monkeypatch):
    small = _picture((120, 180), quality=80)
    assert len(small) <= cover_proxy.SHRINK_OVER
    _serve(monkeypatch, small)
    r = _get(c, f"https://{SITE}/poster.jpg")
    assert r.headers["content-type"] == "image/jpeg" and r.content == small


def test_a_big_picture_that_sees_through_keeps_it(c, monkeypatch):
    from PIL import Image

    logo = _picture((900, 900), mode="RGBA", fmt="PNG")
    _serve(monkeypatch, logo, "image/png")
    r = _get(c, f"https://{SITE}/logo.png")
    assert r.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.mode == "RGBA" and im.size == (780, 780)


def test_a_wide_backdrop_keeps_its_width(c, monkeypatch):
    from PIL import Image

    _serve(monkeypatch, _picture((780, 439), quality=100))
    r = _get(c, f"https://{SITE}/backdrop.jpg")
    assert r.headers["content-type"] == "image/webp"  # it was made again, not sent as it came
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.size == (780, 439)


def test_a_palette_picture_keeps_what_it_sees_through():
    from PIL import Image

    im = Image.frombytes("RGB", (900, 900), os.urandom(900 * 900 * 3)).quantize(256)
    out = io.BytesIO()
    im.save(out, "PNG", transparency=0)
    assert len(out.getvalue()) > cover_proxy.SHRINK_OVER
    kind, data = cover_proxy.shrink("image/png", out.getvalue())
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and small.mode == "RGBA" and small.size == (780, 780)


def test_a_turned_photo_comes_out_the_right_way_up():
    from PIL import Image

    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: turn 90 degrees to show it
    kind, data = cover_proxy.shrink("image/jpeg", _picture((1500, 1000), quality=95, exif=exif))
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and small.size == (780, 1170)
        assert small.getexif().get(0x0112) in (None, 1)


def test_an_rgb_picture_with_a_see_through_colour_keeps_it():
    from PIL import Image

    im = Image.frombytes("RGB", (900, 900), os.urandom(900 * 900 * 3))
    im.paste((0, 0, 0), (0, 0, 300, 300))  # the see-through colour, in one corner
    out = io.BytesIO()
    im.save(out, "PNG", transparency=(0, 0, 0))
    kind, data = cover_proxy.shrink("image/png", out.getvalue())
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and small.mode == "RGBA"
        assert small.getpixel((10, 10))[3] == 0 and small.getpixel((700, 700))[3] == 255


def test_a_big_turned_photo_decodes_smaller_and_comes_out_upright(monkeypatch):
    from PIL import Image

    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    Image.effect_noise((7000, 4700), 60).convert("RGB").save(out, "JPEG", quality=80, exif=exif)
    # 33 million pixels: only made smaller because a JPEG decodes at 1/4 here.
    assert 7000 * 4700 > cover_proxy.SHRINK_PIXELS
    decoded = []
    real = Image.Image.thumbnail
    monkeypatch.setattr(
        Image.Image, "thumbnail", lambda im, *a, **k: decoded.append(im.size) or real(im, *a, **k)
    )
    kind, data = cover_proxy.shrink("image/jpeg", out.getvalue())
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and small.size == (780, 1162)
    [(w, h)] = decoded
    assert (w, h) == (1175, 1750)  # upright, at 1/4, still bigger than what it ends up


def test_a_grey_pictures_profile_isnt_put_on_its_colour_copy():
    from PIL import Image, ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    out = io.BytesIO()
    Image.effect_noise((1000, 1500), 80).save(out, "JPEG", quality=95, icc_profile=profile)
    kind, data = cover_proxy.shrink("image/jpeg", out.getvalue())
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and "icc_profile" not in small.info


def test_its_colour_profile_goes_along():
    from PIL import Image, ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    kind, data = cover_proxy.shrink("image/jpeg", _picture((1000, 1500), quality=95, icc_profile=profile))
    with Image.open(io.BytesIO(data)) as small:
        assert kind == "image/webp" and small.info.get("icc_profile") == profile


def test_a_16_bit_grey_picture_goes_as_it_came():
    from PIL import Image

    im = Image.frombytes("I;16", (700, 700), os.urandom(700 * 700 * 2))
    out = io.BytesIO()
    im.save(out, "PNG")
    data = out.getvalue()
    assert len(data) > cover_proxy.SHRINK_OVER
    assert cover_proxy.shrink("image/png", data) == ("image/png", data)


def test_a_picture_that_breaks_while_it_loads_goes_as_it_came(c, monkeypatch):
    big = _picture((700, 700), fmt="PNG")
    # The second IDAT chunk's name damaged: it opens, then Pillow raises
    # SyntaxError ("broken PNG file") as it's read, which is no OSError.
    second = big.index(b"IDAT", big.index(b"IDAT") + 4)
    broken = big[:second] + b"ID!T" + big[second + 4 :]
    assert cover_proxy.shrink("image/png", broken) == ("image/png", broken)
    _serve(monkeypatch, broken, "image/png")
    r = _get(c, f"https://{SITE}/broken.png")
    assert r.status_code == 200 and r.content == broken


def test_a_picture_with_too_many_pixels_or_unreadable_goes_as_it_came(c, monkeypatch):
    big = _picture((1000, 1500), quality=95)
    monkeypatch.setattr(cover_proxy, "SHRINK_PIXELS", 1000)
    _serve(monkeypatch, big)
    assert _get(c, f"https://{SITE}/a.jpg").content == big
    # JPEG's first bytes, then nothing a JPEG reader can use.
    broken = JPEG + b"\x00" * (cover_proxy.SHRINK_OVER + 1)
    assert cover_proxy.shrink("image/jpeg", broken) == ("image/jpeg", broken)
