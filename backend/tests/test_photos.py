"""Cast photos when TMDB has none (services/photos.py): the title's own
Plex item, then Wikidata by TMDB person number and its Commons picture,
with the credit Commons needs. Plex, Wikidata and Commons are fakes."""

import httpx
import pytest

from requestarr.services import library, media, photos

from . import fake_tmdb, test_titles
from .conftest import client_for, make_user, sign_in
from .test_library import Libraries
from .test_media import OWNER, SERVER, _plex
from .test_titles import page

# The title page's fixtures, shared (assigned, so tests can take them by name).
fakes = test_titles.fakes
ready = test_titles.ready

FISHBURNE, MOSS = 2975, 530


class Wiki:
    """Wikidata and Commons: entities by Q number, files with credits."""

    def __init__(self):
        self.entities: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.calls: list[str] = []
        self.down = False

    def person(self, qid: str, tmdb_ids: list[int], picture: str | None, name: str = "Someone") -> None:
        claims = {
            "P4985": [{"mainsnak": {"datavalue": {"value": str(i)}}, "rank": "normal"} for i in tmdb_ids]
        }
        if picture:
            claims["P18"] = [{"mainsnak": {"datavalue": {"value": picture}}, "rank": "normal"}]
        self.entities[qid] = {"id": qid, "labels": {"en": {"value": name}}, "claims": claims}

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"].startswith("Requestarr/")
        params = request.url.params
        self.calls.append(f"{request.url.host} {params.get('action')} {params.get('list') or ''}".strip())
        if self.down:
            return httpx.Response(503)
        if request.url.host == "www.wikidata.org" and params["action"] == "query":
            wanted = {
                part.split("=", 1)[1]
                for part in params["srsearch"].split("|")
                if part.startswith("haswbstatement:P4985=")
            }
            assert wanted, "always by TMDB number, never by name"
            hits = [
                {"title": q}
                for q, e in self.entities.items()
                if wanted & {c["mainsnak"]["datavalue"]["value"] for c in e["claims"].get("P4985", [])}
            ]
            return httpx.Response(200, json={"query": {"search": hits}})
        if request.url.host == "www.wikidata.org" and params["action"] == "wbgetentities":
            ids = params["ids"].split("|")
            return httpx.Response(
                200, json={"entities": {q: self.entities[q] for q in ids if q in self.entities}}
            )
        if request.url.host == "commons.wikimedia.org":
            titles = params["titles"].split("|")
            normalized, pages = [], {}
            for n, t in enumerate(titles):
                name = t.removeprefix("File:")
                spelled = "File:" + name.replace("_", " ")
                if spelled != t:
                    normalized.append({"from": t, "to": spelled})
                f = self.files.get(name.replace("_", " "))
                pages[str(-n - 1) if f is None else str(n + 1)] = (
                    {"title": spelled, "missing": ""}
                    if f is None
                    else {
                        "title": spelled,
                        "imageinfo": [
                            {
                                "thumburl": f"https://upload.wikimedia.org/thumb/{name}/400px.jpg?utm_source=x",
                                "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{name}",
                                "extmetadata": {
                                    "Artist": {"value": f["artist"]},
                                    "LicenseShortName": {"value": f["license"]},
                                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
                                },
                            }
                        ],
                    }
                )
            return httpx.Response(200, json={"query": {"normalized": normalized, "pages": pages}})
        return httpx.Response(404)


@pytest.fixture
def wiki(monkeypatch):
    w = Wiki()
    monkeypatch.setattr(photos, "TRANSPORT", httpx.MockTransport(w.handle))
    return w


class PlexCast(Libraries):
    """The Plex fake, plus each item's cast (/library/metadata/{key})."""

    def __init__(self):
        super().__init__()
        self.roles: dict[str, list[dict]] = {}

    def _plex_server(self, request, path):
        if path.startswith("/library/metadata/"):
            if request.headers.get("x-plex-token") not in ("server-token", OWNER):
                return httpx.Response(401)
            key = path.rsplit("/", 1)[1]
            return httpx.Response(
                200,
                json={"MediaContainer": {"Metadata": [{"ratingKey": key, "Role": self.roles.get(key, [])}]}},
            )
        return super()._plex_server(request, path)


@pytest.fixture
def plex(ready, monkeypatch):
    f = PlexCast()
    monkeypatch.setattr(media, "TRANSPORT", httpx.MockTransport(f.handle))
    r = _plex(ready, f, OWNER, purpose="connect")
    assert r.status_code == 200, r.text
    assert ready.put("/api/settings/media/plex", json={"machine_id": SERVER}).status_code == 200
    library.scan_all()
    return f


def cast_of(item: dict) -> dict[int, dict]:
    return {c["id"]: c for c in item["cast"]}


def test_tmdb_photos_say_so_and_others_stay_empty(app, ready, wiki):
    item = page(ready, "movie", 603)
    cast = cast_of(item)
    assert cast[6384]["photo"].endswith("/k.jpg") and cast[6384]["photo_from"] == "tmdb"
    # Not on Plex, and Wikidata knows neither: no photo, nothing made up.
    assert cast[FISHBURNE]["photo"] is None and cast[FISHBURNE]["photo_from"] is None
    assert item["photo_badges"] is True


def test_plex_fills_in_by_name_within_that_title(app, ready, plex, wiki):
    plex.roles["101"] = [
        {"tag": "Laurence  Fishburne", "role": "Morpheus", "thumb": "https://metadata-static.plex.tv/f.jpg"},
        # A photo on the Plex server itself would need its key: never used.
        {"tag": "Carrie-Anne Moss", "role": "Trinity", "thumb": "/library/metadata/101/moss.jpg"},
    ]
    wiki.person("Q1", [MOSS], "Carrie-Anne Moss 2012.jpg")
    wiki.files["Carrie-Anne Moss 2012.jpg"] = {
        "artist": '<a href="//x">Jane Photo</a>',
        "license": "CC BY-SA 4.0",
    }
    cast = cast_of(page(ready, "movie", 603))
    assert cast[FISHBURNE]["photo"] == "https://metadata-static.plex.tv/f.jpg"
    assert cast[FISHBURNE]["photo_from"] == "plex"
    # Moss falls through to Wikimedia, by her TMDB number.
    assert cast[MOSS]["photo"] == "https://upload.wikimedia.org/thumb/Carrie-Anne Moss 2012.jpg/400px.jpg"
    assert cast[MOSS]["photo_from"] == "wikimedia"
    assert cast[6384]["photo_from"] == "tmdb"


def test_wikidata_is_matched_by_tmdb_number_never_by_name(app, ready, wiki):
    # Someone with the same name but another TMDB number isn't used.
    wiki.person("Q7", [99999], "Other.jpg", name="Laurence Fishburne")
    wiki.files["Other.jpg"] = {"artist": "A", "license": "CC0"}
    # Two entries claiming one number: neither is trusted.
    wiki.person("Q8", [MOSS], "One.jpg")
    wiki.person("Q9", [MOSS], "Two.jpg")
    wiki.files["One.jpg"] = wiki.files["Two.jpg"] = {"artist": "B", "license": "CC0"}
    cast = cast_of(page(ready, "movie", 603))
    assert cast[FISHBURNE]["photo"] is None
    assert cast[MOSS]["photo"] is None


def test_answers_are_kept(app, ready, wiki):
    wiki.person("Q1", [MOSS], "Moss.jpg")
    wiki.files["Moss.jpg"] = {"artist": "B", "license": "CC0"}
    first = cast_of(page(ready, "movie", 603))
    assert first[MOSS]["photo_from"] == "wikimedia"
    asked = len(wiki.calls)
    again = cast_of(page(ready, "movie", 603))
    assert again[MOSS]["photo"] == first[MOSS]["photo"]
    assert len(wiki.calls) == asked, "found and not-found answers are both kept"


def test_a_down_wikidata_rests(app, ready, wiki):
    wiki.down = True
    item = page(ready, "movie", 603)
    assert cast_of(item)[MOSS]["photo"] is None, "the page still shows"
    asked = len(wiki.calls)
    page(ready, "movie", 603)
    assert len(wiki.calls) == asked, "Wikimedia rests after failing"


def test_a_person_page_credits_a_commons_photo(app, ready, wiki, monkeypatch):
    person = {**fake_tmdb.PEOPLE[6384], "id": MOSS, "name": "Carrie-Anne Moss", "profile_path": None}
    monkeypatch.setitem(fake_tmdb.PEOPLE, MOSS, person)
    wiki.person("Q1", [MOSS], "Carrie-Anne Moss 2012.jpg")
    wiki.files["Carrie-Anne Moss 2012.jpg"] = {
        "artist": '<a href="//x">Jane &amp; Co</a>',
        "license": "CC BY-SA 4.0",
    }
    r = ready.get(f"/api/person/{MOSS}")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["photo_from"] == "wikimedia"
    assert out["photo"].startswith("https://upload.wikimedia.org/")
    assert out["photo_credit"] == {
        "by": "Jane & Co",
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0",
        "url": "https://commons.wikimedia.org/wiki/File:Carrie-Anne Moss 2012.jpg",
    }
    keanu = ready.get("/api/person/6384").json()
    assert keanu["photo_from"] == "tmdb" and keanu["photo_credit"] is None


def test_the_badge_switch_is_for_admins(app, ready, wiki):
    make_user(ready, "kid", "first password 1", must_change_password=False)
    user_client = sign_in(app, "kid", "first password 1")
    assert ready.get("/api/settings/photos").json() == {"badges": True}
    assert user_client.put("/api/settings/photos", json={"badges": False}).status_code == 403
    r = ready.put("/api/settings/photos", json={"badges": False})
    assert r.status_code == 200 and r.json() == {"badges": False}
    assert page(ready, "movie", 603)["photo_badges"] is False
    assert page(user_client, "movie", 603)["photo_badges"] is False
    with client_for(app) as anon:
        assert anon.get("/api/settings/photos").status_code == 401
