"""Language and country: TMDB's titles in each person's language, Popular
rows by country, and Where to watch (services/regional.py)."""

from requestarr.services import discover, regional

from . import test_titles
from .test_discover import person, rows

fakes, ready, page = test_titles.fakes, test_titles.ready, test_titles.page


def spanish(client, region=None):
    r = client.put("/api/account/place", json={"language": "es-ES", "region": region})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_person_picks_their_own_language_and_country(app, ready):
    kid = person(app, ready)
    got = kid.get("/api/account/place").json()
    assert got["language"] is None and got["region"] is None
    assert got["server"] == {"language": "en-US", "region": "US"}
    assert "pt-BR" in got["languages"] and "DE" in got["regions"]
    me = spanish(kid, "de")
    assert me["language"] == "es-ES" and me["region"] == "DE"
    assert me["place"] == {"language": "es-ES", "region": "DE"}
    assert kid.get("/api/auth/status").json()["user"]["place"] == {"language": "es-ES", "region": "DE"}
    # Back to the server's.
    me = kid.put("/api/account/place", json={"language": None, "region": ""}).json()
    assert me["language"] is None and me["place"] == {"language": "en-US", "region": "US"}


def test_only_known_languages_and_countries(app, ready):
    kid = person(app, ready)
    r = kid.put("/api/account/place", json={"language": "xx-XX"})
    assert r.status_code == 422 and "language" in r.json()["detail"]
    r = kid.put("/api/account/place", json={"region": "ZZ"})
    assert r.status_code == 422 and "country" in r.json()["detail"]


def test_titles_come_in_each_persons_language(app, ready, fakes):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    spanish(kid)
    assert page(kid, "movie", 603)["title"] == "Matrix"
    assert page(kid, "movie", 603)["overview"].startswith("Un hacker")
    assert page(sam, "movie", 603)["title"] == "The Matrix"
    langs = [q.get("language") for p, q in fakes.tmdb.queries if p == "/movie/603"]
    assert langs == ["es-ES", "en-US"], "each language is fetched once, then kept"
    asked = next(q for p, q in fakes.tmdb.queries if p == "/movie/603")
    assert asked["include_video_language"] == "es,en,null"
    assert "watch/providers" in asked["append_to_response"]


def test_where_to_watch_follows_the_country(app, ready, fakes):
    kid = person(app, ready)
    us = page(kid, "movie", 603)["where_to_watch"]
    assert us["region"] == "US"
    assert us["link"] == "https://www.themoviedb.org/movie/603-the-matrix/watch?locale=US"
    assert [s["name"] for s in us["stream"]] == ["Netflix", "Max"], "TMDB's order"
    assert us["stream"][0]["logo"] == "https://image.tmdb.org/t/p/w92/nf.jpg"
    assert [s["name"] for s in us["rent"]] == ["Apple TV"] and us["buy"] == []
    kid.put("/api/account/place", json={"region": "DE"})
    de = page(kid, "movie", 603)["where_to_watch"]
    assert [s["name"] for s in de["stream"]] == ["Netflix"]
    assert de["link"] is None, "only TMDB's own links"
    kid.put("/api/account/place", json={"region": "JP"})
    assert page(kid, "movie", 603)["where_to_watch"] is None
    assert "watch" not in page(kid, "movie", 603)


def test_popular_follows_the_country_and_titles_the_language(app, ready, fakes):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    spanish(kid, "DE")
    mine = rows(kid)
    assert [i["tmdb_id"] for i in mine["popular-movie"]["items"]] == [604]
    trending = {i["tmdb_id"]: i["title"] for i in mine["trending-movie"]["items"]}
    assert trending[603] == "Matrix"
    theirs = rows(sam)
    assert [i["tmdb_id"] for i in theirs["popular-movie"]["items"]] == [605, 604, 603]
    popular = [q for p, q in fakes.tmdb.queries if p == "/movie/popular"]
    assert {q.get("region") for q in popular} == {"DE", "US"}
    trending_q = [q for p, q in fakes.tmdb.queries if p == "/trending/movie/week"]
    assert all("region" not in q for q in trending_q), "Trending is worldwide"


def test_the_server_default_is_everyones_until_they_pick(app, ready, fakes):
    kid = person(app, ready)
    r = ready.put("/api/settings/tmdb/place", json={"language": "es-ES", "region": "MX"})
    assert r.status_code == 200, r.text
    assert r.json()["language"] == "es-ES" and r.json()["region"] == "MX"
    assert ready.get("/api/settings/tmdb").json()["region"] == "MX"
    assert page(kid, "movie", 603)["title"] == "Matrix"
    assert kid.put("/api/settings/tmdb/place", json={"region": "US"}).status_code == 403
    r = ready.put("/api/settings/tmdb/place", json={"language": "klingon"})
    assert r.status_code == 422


def test_the_refresh_renews_rows_for_each_place_in_use(app, ready, fakes):
    kid = person(app, ready)
    spanish(kid, "DE")
    discover.clear_caches(tmdb_rows_only=True)
    fakes.tmdb.queries.clear()
    discover.refresh()
    popular = {q.get("region") for p, q in fakes.tmdb.queries if p == "/movie/popular"}
    assert popular == {"US", "DE"}


def test_places_in_use_put_the_servers_first():
    a = regional.Place("es-ES", "DE")
    assert a.tag == "es-ES:DE" and not a.is_default
    assert regional.US.is_default
