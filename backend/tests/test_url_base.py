"""Serving Requestarr under a sub-path (REQUESTARR_URL_BASE), behind a
reverse proxy that passes the whole path on."""

import json

import pytest
from pydantic import ValidationError

from requestarr import healthcheck, main
from requestarr.config import Settings, settings
from requestarr.main import create_app

from .conftest import ADMIN, client_for

INDEX = """<!doctype html>
<html lang="en">
  <head>
    <script src="./theme-init.js"></script>
    <link rel="manifest" href="./manifest.webmanifest" />
    <script type="module" crossorigin src="./assets/index-abc.js"></script>
  </head>
  <body><div id="root"></div></body>
</html>
"""


@pytest.fixture
def built(tmp_path, monkeypatch):
    """A stand-in for the website's build, as `npm run build` writes it."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(INDEX, encoding="utf-8")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log('hi')", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def under(built, monkeypatch):
    monkeypatch.setattr(settings, "url_base", "/requestarr")
    with client_for(create_app()) as c:
        yield c


@pytest.mark.parametrize(
    ("typed", "clean"),
    [
        ("", ""),
        ("/", ""),
        ("requestarr", "/requestarr"),
        ("/requestarr/", "/requestarr"),
        (" /apps//requestarr ", "/apps/requestarr"),
        ("/re-quest_arr.v2~", "/re-quest_arr.v2~"),
    ],
)
def test_url_base_is_tidied(typed, clean):
    assert Settings(url_base=typed).url_base == clean


@pytest.mark.parametrize("typed", ["/req uest", "/a/../b", "/req?x=1", "https://example.com/req", "/req#top"])
def test_odd_url_bases_are_refused(typed):
    with pytest.raises(ValidationError, match="REQUESTARR_URL_BASE"):
        Settings(url_base=typed)


def test_at_the_root_by_default(built):
    assert settings.url_base == ""
    with client_for(create_app()) as c:
        page = c.get("/")
        assert page.status_code == 200
        assert 'src="/assets/index-abc.js"' in page.text
        assert 'href="/manifest.webmanifest"' in page.text
        assert '<meta name="requestarr-base" content="" />' in page.text
        assert page.headers["cache-control"] == "no-cache"
        # A deep page gets the same index, with files that still load.
        deep = c.get("/title/movie/603")
        assert deep.text == page.text
        assert c.get("/assets/index-abc.js").text == "console.log('hi')"
        assert c.get("/api/auth/status").status_code == 200
        # At the root, a base in the address is just a page of the website.
        assert c.get("/requestarr/api/auth/status").headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("odd", ["/a%00b", "/%00", "/favicon.svg%00", "/assets%00/x"])
def test_an_address_with_a_nul_is_not_found(built, odd):
    # A NUL can't be in a file's name; looking one up mustn't be a 500.
    with client_for(create_app()) as c:
        r = c.get(odd)
    assert r.status_code == 404
    assert '<div id="root">' not in r.text


def test_only_the_websites_own_files_are_served(built):
    (built.parent / "secret.txt").write_text("not for the web", encoding="utf-8")
    with client_for(create_app()) as c:
        for path in (
            "/../secret.txt",
            "/%2e%2e/secret.txt",
            "/assets/%2e%2e/%2e%2e/secret.txt",
            "/..%2fsecret.txt",
        ):
            r = c.get(path)
            assert "not for the web" not in r.text, path


def test_everything_moves_under_the_base(under):
    page = under.get("/requestarr/")
    assert page.status_code == 200
    assert 'src="/requestarr/assets/index-abc.js"' in page.text
    assert 'src="/requestarr/theme-init.js"' in page.text
    assert 'href="/requestarr/manifest.webmanifest"' in page.text
    assert '<meta name="requestarr-base" content="/requestarr" />' in page.text
    assert under.get("/requestarr/title/movie/603").text == page.text
    assert under.get("/requestarr/index.html").text == page.text
    assert under.get("/requestarr/assets/index-abc.js").text == "console.log('hi')"
    assert under.get("/requestarr/favicon.svg").text == "<svg/>"
    assert under.get("/requestarr/privacy").status_code == 200
    status = under.get("/requestarr/api/auth/status")
    assert status.status_code == 200
    assert status.json()["setup_needed"] is True
    assert status.headers["cache-control"] == "no-store"
    # An unknown API path is still an API 404, not the website.
    assert under.get("/requestarr/api/nothing-here").status_code == 404


def test_outside_the_base_is_not_requestarr(under):
    for path in (
        "/api/auth/status",
        "/assets/index-abc.js",
        "/privacy",
        "/requestarrx/",
        "/other/requestarr/",
    ):
        r = under.get(path, follow_redirects=False)
        assert r.status_code == 404, path


def test_the_bare_address_goes_to_the_base(under):
    for path, where in (
        ("/", "/requestarr/"),
        ("/requestarr", "/requestarr/"),
        ("/?x=1", "/requestarr/?x=1"),
    ):
        r = under.get(path, follow_redirects=False)
        assert r.status_code == 307, path
        assert r.headers["location"] == where


def test_the_sign_in_cookie_stays_under_the_base(under):
    r = under.post("/requestarr/api/auth/setup", json=ADMIN)
    assert r.status_code == 200, r.text
    cookies = r.headers.get_list("set-cookie")
    # The new cookie under the base, and any from the root days removed.
    assert any("Path=/requestarr" in c and "Max-Age=0" not in c for c in cookies)
    assert any("Path=/;" in c and "Max-Age=0" in c for c in cookies)
    me = under.get("/requestarr/api/auth/status").json()
    assert me["user"]["username"] == "Boss"
    out = under.post("/requestarr/api/auth/logout")
    assert out.status_code in (200, 204)
    gone = out.headers.get_list("set-cookie")
    assert any("Path=/requestarr" in c and "Max-Age=0" in c for c in gone)
    assert any("Path=/;" in c and "Max-Age=0" in c for c in gone)


def test_at_the_root_only_one_cookie_is_set(built):
    with client_for(create_app()) as c:
        r = c.post("/api/auth/setup", json=ADMIN)
        cookies = r.headers.get_list("set-cookie")
        assert len(cookies) == 1
        assert "Path=/" in cookies[0]


def test_other_sites_are_still_turned_down_under_the_base(under):
    assert under.post("/requestarr/api/auth/setup", json=ADMIN).status_code == 200
    r = under.post("/requestarr/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert "another site" in r.json()["detail"]


def test_the_health_check_asks_under_the_base(monkeypatch):
    assert healthcheck.url() == f"http://127.0.0.1:{settings.port}/api/system/health"
    monkeypatch.setattr(settings, "url_base", "/requestarr")
    monkeypatch.setattr(settings, "port", 8080)
    assert healthcheck.url() == "http://127.0.0.1:8080/requestarr/api/system/health"


def test_the_health_check_answers(under, monkeypatch):
    assert under.get("/requestarr/api/system/health").status_code == 200

    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    asked = []
    monkeypatch.setattr(
        healthcheck.urllib.request, "urlopen", lambda url, timeout: asked.append(url) or Answer()
    )
    assert healthcheck.main() == 0
    assert asked == [healthcheck.url()]

    def down(url, timeout):
        raise OSError("refused")

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", down)
    assert healthcheck.main() == 1


@pytest.mark.parametrize("base", ["", "/requestarr"])
def test_the_websites_scripts_go_out_compressed_and_nothing_else(built, monkeypatch, base):
    script = "const words = " + repr(["Discover", "Requests"] * 400) + ";\n"
    (built / "assets" / "index-big.js").write_bytes(script.encode())
    (built / "index.html").write_bytes((INDEX + "<!-- " + "x" * 4000 + " -->").encode())
    monkeypatch.setattr(settings, "url_base", base)
    gzip = {"Accept-Encoding": "gzip"}
    with client_for(create_app()) as c:
        r = c.get(f"{base}/assets/index-big.js", headers=gzip)
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip"
        assert r.text == script
        # A browser that doesn't ask gets it as it is.
        assert (
            "content-encoding"
            not in c.get(f"{base}/assets/index-big.js", headers={"Accept-Encoding": "identity"}).headers
        )
        # The page itself and API answers can carry private text: never compressed.
        page = c.get(f"{base}/", headers=gzip)
        assert page.status_code == 200 and "content-encoding" not in page.headers
        api = c.get(f"{base}/api/auth/status", headers=gzip)
        assert api.status_code == 200 and "content-encoding" not in api.headers


# What `npm run build` writes to build-manifest.json, cut down: the main file,
# two admin pages that load when opened, and a part they share.
MANIFEST = {
    "index.html": {
        "file": "assets/index-abc.js",
        "isEntry": True,
        "dynamicImports": ["src/pages/Settings.jsx", "src/pages/System.jsx"],
    },
    "src/pages/Settings.jsx": {
        "file": "assets/Settings-def.js",
        "isDynamicEntry": True,
        "imports": ["index.html", "_SectionTabs-ghi.js"],
    },
    "src/pages/System.jsx": {
        "file": "assets/System-jkl.js",
        "isDynamicEntry": True,
        "imports": ["index.html", "_SectionTabs-ghi.js"],
    },
    "_SectionTabs-ghi.js": {"file": "assets/SectionTabs-ghi.js", "name": "SectionTabs"},
}


def preloads(text):
    return [line.strip() for line in text.splitlines() if "modulepreload" in line]


def test_an_admin_page_opened_by_its_address_names_its_own_code(built):
    (built / "build-manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    with client_for(create_app()) as c:
        # Fetched alongside the main file, not after it; the main file isn't
        # named twice.
        assert preloads(c.get("/settings/connections").text) == [
            '<link rel="modulepreload" crossorigin href="/assets/Settings-def.js" />',
            '<link rel="modulepreload" crossorigin href="/assets/SectionTabs-ghi.js" />',
        ]
        assert preloads(c.get("/settings").text)[0].endswith('href="/assets/Settings-def.js" />')
        assert preloads(c.get("/system/status").text)[0].endswith('href="/assets/System-jkl.js" />')
        # Other pages, and an admin page this build doesn't have, name nothing.
        for plain in ("/", "/title/movie/603", "/users", "/settingsx", "/constructor", "/index.html"):
            assert preloads(c.get(plain).text) == [], plain
        # The page still has everything else.
        page = c.get("/settings/connections").text
        assert 'src="/assets/index-abc.js"' in page
        assert '<meta name="requestarr-base" content="" />' in page


def test_an_admin_pages_code_comes_from_the_base(under, built):
    (built / "build-manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    assert preloads(under.get("/requestarr/settings/general").text) == [
        '<link rel="modulepreload" crossorigin href="/requestarr/assets/Settings-def.js" />',
        '<link rel="modulepreload" crossorigin href="/requestarr/assets/SectionTabs-ghi.js" />',
    ]
    assert preloads(under.get("/requestarr/").text) == []


@pytest.mark.parametrize(
    "odd",
    [
        "{not json",
        "[]",
        json.dumps({"src/pages/Settings.jsx": "assets/Settings-def.js"}),
        json.dumps({"src/pages/Settings.jsx": {"file": "../secret.js"}}),
        json.dumps({"src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": ["nowhere"]}}),
        json.dumps({"src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": None}}),
        json.dumps({"src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": 5}}),
        json.dumps(
            {"src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": [["x"], {"y": 1}]}}
        ),
        json.dumps(
            {
                "src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": ["_up"]},
                "_up": {"file": "assets/../up.js"},
            }
        ),
        json.dumps(
            {
                "src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": ["_odd"]},
                "_odd": {"file": 'assets/a"b.js'},
            }
        ),
        # Nested too deep for the JSON reader.
        "[" * 100000 + "]" * 100000,
    ],
)
def test_an_odd_manifest_changes_nothing_else(built, odd):
    (built / "build-manifest.json").write_text(odd, encoding="utf-8")
    with client_for(create_app()) as c:
        page = c.get("/settings/connections")
    assert page.status_code == 200
    assert 'src="/assets/index-abc.js"' in page.text
    assert all('href="/assets/Settings-def.js"' in line for line in preloads(page.text))


def test_a_shared_part_that_needs_another_is_named_too_once(built):
    manifest = {
        "src/pages/Settings.jsx": {"file": "assets/Settings-def.js", "imports": ["index.html", "_a", "_b"]},
        "_a": {"file": "assets/a-1.js", "imports": ["_c", "_b"]},
        "_b": {"file": "assets/b-2.js", "imports": ["_a"]},
        "_c": {"file": "assets/c-3.js", "imports": ["index.html"]},
        "index.html": {"file": "assets/index-abc.js", "isEntry": True},
    }
    (built / "build-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with client_for(create_app()) as c:
        names = [line.split('href="')[1].split('"')[0] for line in preloads(c.get("/settings").text)]
    assert names == ["/assets/Settings-def.js", "/assets/a-1.js", "/assets/b-2.js", "/assets/c-3.js"]
