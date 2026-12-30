"""Trailers: the /trailer page the phone app plays them in, YouTube's player
allowed in the website's pop-up, and "Send to my phone" for the Apple TV."""

import re

import httpx
import pytest

from requestarr.api import requests as requests_api
from requestarr.inline_style import style_hash
from requestarr.services import config, discover, titles

from .conftest import client_for
from .fake_tmdb import TMDB_KEY
from .test_discover import Fakes, connect, person, wait_for_reads
from .test_push import PHONE, FakeExpo

TRAILER = "vKQi3bBA1y8"  # The Matrix's official trailer in the fake TMDB


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    f.expo = FakeExpo()

    def route(request):
        return f.expo.handle(request) if request.url.host == "exp.host" else f.handle(request)

    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(route))
    monkeypatch.setattr(discover, "SYNC", True)
    discover.clear_caches()
    titles.clear_caches()
    yield f
    wait_for_reads()
    discover.clear_caches()
    titles.clear_caches()


@pytest.fixture
def ready(admin_client, fakes):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    return admin_client


# --- the page the phone app plays trailers in -------------------------------------------


def test_the_trailer_page_shows_youtubes_privacy_player(app):
    r = client_for(app).get(f"/trailer?v={TRAILER}")
    assert r.status_code == 200
    assert f"https://www.youtube-nocookie.com/embed/{TRAILER}?" in r.text
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in r.text
    csp = r.headers["content-security-policy"]
    assert "frame-src https://www.youtube-nocookie.com" in csp
    assert "default-src 'none'" in csp and "script-src" not in csp
    # YouTube's player needs to be told which site it's on.
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert r.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("video", ["", "abc", "<script>alert(1)</script>", "a" * 30, "abc def ghi"])
def test_the_trailer_page_only_takes_a_youtube_id(app, video):
    r = client_for(app).get("/trailer", params={"v": video})
    assert r.status_code in (404, 422)
    assert "<iframe" not in r.text and "<script>" not in r.text


def test_the_website_may_show_youtubes_player_and_nothing_else(app):
    csp = client_for(app).get("/api/auth/status").headers["content-security-policy"]
    assert "frame-src https://www.youtube-nocookie.com;" in csp
    assert "frame-ancestors 'none'" in csp and "default-src 'self'" in csp
    # Styles from its own files only, never style="..." written into a page.
    assert "style-src 'self';" in csp and "unsafe-inline" not in csp


@pytest.mark.parametrize("path", [f"/trailer?v={TRAILER}", "/trailer?v=abc", "/privacy", "/privacy?lang=de"])
def test_a_page_with_its_own_style_block_lets_in_only_that(app, path):
    r = client_for(app).get(path)
    csp = r.headers["content-security-policy"]
    assert "unsafe-inline" not in csp and "script-src" not in csp
    [css] = re.findall(r"<style>(.*?)</style>", r.text, re.S)
    styles = next(d for d in csp.split("; ") if d.startswith("style-src "))
    assert styles == f"style-src {style_hash(css)}"
    assert "img-src 'self'" in csp  # the tab icon
    assert "style=" not in r.text  # nothing the hash doesn't cover


def test_the_privacy_page_names_youtube(app):
    # Reviewed: a test reading the privacy page's words, not a check on an
    # address that decides anything.
    # codeql[py/incomplete-url-substring-sanitization]
    assert "youtube-nocookie.com" in client_for(app).get("/privacy").text


# --- Send to my phone ------------------------------------------------------------------


def test_a_trailer_is_sent_to_your_own_phone(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE, "platform": "ios"})
    r = kid.post("/api/title/movie/603/trailer/send")
    assert r.status_code == 200, r.text
    assert r.json() == {"sent": 1}
    [m] = fakes.expo.sent
    assert m["to"] == PHONE
    assert m["title"] == "Trailer: The Matrix"
    assert m["body"] == "Tap to watch it."
    # The phone app turns this into its trailer screen; no web address.
    assert m["data"] == {"link": "/trailer/movie/603"}


def test_nobody_elses_phone_gets_it(app, ready, fakes):
    kid = person(app, ready)
    other = person(app, ready, "sis")
    other.post("/api/account/push", json={"token": PHONE})
    r = kid.post("/api/title/movie/603/trailer/send")
    assert r.status_code == 409
    assert "Turn on phone alerts" in r.json()["detail"]
    assert fakes.expo.sent == []


def test_a_title_without_a_trailer_says_so(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    r = kid.post("/api/title/tv/1396/trailer/send")
    assert r.status_code == 404
    assert r.json()["detail"] == "TMDB has no trailer for this one."
    assert fakes.expo.sent == []


def test_only_movies_and_shows_known_to_tmdb(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    assert kid.post("/api/title/book/603/trailer/send").status_code == 422
    assert kid.post("/api/title/movie/999999/trailer/send").status_code == 404
    assert fakes.expo.sent == []


def test_ten_an_hour_at_most(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    for _ in range(requests_api.TRAILERS_PER_HOUR):
        assert kid.post("/api/title/movie/603/trailer/send").status_code == 200
    r = kid.post("/api/title/movie/603/trailer/send")
    assert r.status_code == 429
    assert len(fakes.expo.sent) == requests_api.TRAILERS_PER_HOUR


def test_expo_being_down_says_so(app, ready, fakes):
    kid = person(app, ready)
    kid.post("/api/account/push", json={"token": PHONE})
    fakes.expo.down = True
    r = kid.post("/api/title/movie/603/trailer/send")
    assert r.status_code == 502
    assert "Expo" in r.json()["detail"]


def test_sending_needs_a_profile(app, ready, fakes):
    assert client_for(app).post("/api/title/movie/603/trailer/send").status_code == 401
