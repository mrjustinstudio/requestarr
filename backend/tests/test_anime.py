"""Anime (services/anime.py): Radarr's and Sonarr's own anime folder, profile
and tags, for titles TVDB's genre or TMDB's keyword calls anime (or that are
Japanese animation), and a Sonarr rule's series type."""

import pytest

from requestarr.services import arr, discover, routing, tmdb

from . import fake_arr, fake_tmdb, test_servers
from .test_routing import approve, rule, second, tag_labels
from .test_servers import RADARR_4K_URL, by_name, person, server_body

# The server tests' fixtures: fake Radarr, Sonarr and TMDB, all connected.
fakes = test_servers.fakes
ready = test_servers.ready

ANIME = [{"id": 210024, "name": "anime"}]


def save(admin, service, status=200, **extra) -> dict:
    r = admin.put(f"/api/settings/services/{service}", json=server_body(service, api_key=None, **extra))
    assert r.status_code == status, r.text
    return r.json()


def send(kid, admin, **body) -> dict:
    """Someone asks, an admin approves: it goes to Radarr or Sonarr."""
    r = kid.post("/api/requests", json=body)
    assert r.status_code == 201, r.text
    return approve(admin, r.json()["id"])


@pytest.fixture
def anime_movie(monkeypatch):
    """The Matrix Reloaded (604), under TMDB's anime keyword."""
    monkeypatch.setitem(fake_tmdb.KEYWORDS, 604, ANIME)


def test_radarr_sends_anime_to_its_own_folder_profile_and_tags(app, ready, fakes, anime_movie):
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    saved = save(
        ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4, anime_tags=["Anime"]
    )
    assert (saved["anime_root_folder"], saved["anime_quality_profile_id"], saved["anime_tags"]) == (
        "/anime-movies",
        4,
        ["anime"],
    )
    assert saved["anime_quality_profile_name"] == "HD-1080p"
    kid = person(app, ready)
    send(kid, ready, kind="movie", tmdb_id=604)
    send(kid, ready, kind="movie", tmdb_id=603)
    anime, other = fakes.arr.posts("radarr", "/movie")
    assert (anime["tmdbId"], anime["rootFolderPath"], anime["qualityProfileId"]) == (604, "/anime-movies", 4)
    assert tag_labels(fakes.arr, "radarr", anime["tags"]) == ["anime"]
    assert (other["tmdbId"], other["rootFolderPath"], other["qualityProfileId"]) == (603, "/movies", 7)
    assert tag_labels(fakes.arr, "radarr", other.get("tags", [])) == []


def test_an_admins_pick_wins_over_the_anime_folder_or_profile_each_on_its_own(
    app, ready, fakes, monkeypatch, anime_movie
):
    # 605 isn't in the fake TMDB: Radarr's own genres make it anime.
    japanese = {"genres": ["Animation"], "originalLanguage": {"id": 8, "name": "Japanese"}}
    monkeypatch.setitem(fake_arr.MOVIES, 605, fake_arr.MOVIES[605] | japanese)
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    save(ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4, anime_tags=["anime"])
    kid = person(app, ready)
    for tmdb_id, pick in ((604, {"quality_profile_id": 7}), (605, {"root_folder": "/movies"})):
        req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": tmdb_id}).json()
        r = ready.patch(f"/api/requests/{req['id']}", json=pick)
        assert r.status_code == 200, r.text
        approve(ready, req["id"])
    profile_picked, folder_picked = fakes.arr.posts("radarr", "/movie")
    assert (profile_picked["rootFolderPath"], profile_picked["qualityProfileId"]) == ("/anime-movies", 7)
    assert (folder_picked["rootFolderPath"], folder_picked["qualityProfileId"]) == ("/movies", 4)
    for sent in (profile_picked, folder_picked):
        assert tag_labels(fakes.arr, "radarr", sent["tags"]) == ["anime"], "still anime: the tags go"


def test_settings_choice_on_a_waiting_request_counts_anime(app, ready, fakes, anime_movie):
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    save(ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4, anime_tags=["anime"])
    req = person(app, ready).post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert (choices["default_root_folder"], choices["default_quality_profile_id"]) == ("/anime-movies", 4)
    assert (choices["tags"], choices["anime"]) == (["anime"], True)


def test_settings_choice_leaves_out_the_requests_own_pick_and_a_failed_lookup(
    app, ready, fakes, monkeypatch, anime_movie
):
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    save(ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4, anime_tags=["anime"])
    req = person(app, ready).post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()
    assert ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 7}).status_code == 200

    def down(_self, _tmdb_id):
        raise arr.ArrUnreachable("Radarr's metadata server didn't answer.")

    monkeypatch.setattr(arr.Radarr, "lookup_tmdb", down)
    choices = ready.get(f"/api/requests/{req['id']}/edit").json()
    assert choices["quality_profile_id"] == 7, "the admin's own pick"
    assert (choices["default_root_folder"], choices["default_quality_profile_id"]) == ("/anime-movies", 4)
    assert choices["anime"] is True, "TMDB's keyword alone, with Radarr's lookup down"


def test_a_managers_save_doesnt_wait_on_a_lookup(app, ready, fakes, monkeypatch):
    req = person(app, ready).post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    looked = []

    def lookup(_self, tmdb_id):
        looked.append(tmdb_id)
        return {}

    monkeypatch.setattr(arr.Radarr, "lookup_tmdb", lookup)
    r = ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 4, "root_folder": "/movies"})
    assert r.status_code == 200, r.text
    assert looked == [], "profiles and folders only"


def test_a_show_isnt_checked_for_anime_without_anime_settings(app, ready, fakes):
    # Breaking Bad has TMDB's anime keyword in the fake; TVDB doesn't call it anime.
    req = (
        person(app, ready).post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1]}).json()
    )
    fakes.tmdb.calls.clear()
    approve(ready, req["id"])
    (sent,) = fakes.arr.posts("sonarr", "/series")
    assert sent["seriesType"] == "standard", "nothing anime set up: as before"
    assert not [p for p in fakes.tmdb.calls if p.startswith(("/tv/", "/find/"))], "TMDB isn't asked"


def test_telling_anime_never_stops_a_send(app, ready, fakes, monkeypatch, anime_movie):
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    save(ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4, anime_tags=["anime"])
    req = person(app, ready).post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()

    def odd(*_args, **_kwargs):
        raise AttributeError("an answer of an odd shape")

    monkeypatch.setattr(routing, "facts", odd)
    approve(ready, req["id"])
    (sent,) = fakes.arr.posts("radarr", "/movie")
    assert (sent["rootFolderPath"], sent["qualityProfileId"]) == ("/movies", 7), "sent as a usual movie"
    assert tag_labels(fakes.arr, "radarr", sent.get("tags", [])) == []


def test_radarrs_own_genres_tell_anime_without_a_tmdb_key(app, ready, fakes, monkeypatch):
    japanese = {"genres": ["Animation", "Fantasy"], "originalLanguage": {"id": 8, "name": "Japanese"}}
    monkeypatch.setitem(fake_arr.MOVIES, 605, fake_arr.MOVIES[605] | japanese)
    save(ready, "radarr", anime_tags=["anime"])
    kid = person(app, ready)
    reqs = [kid.post("/api/requests", json={"kind": "movie", "tmdb_id": n}).json() for n in (605, 603)]
    monkeypatch.setattr(tmdb, "get_key", lambda _db: None)
    for req in reqs:
        approve(ready, req["id"])
    anime, other = fakes.arr.posts("radarr", "/movie")
    assert tag_labels(fakes.arr, "radarr", anime["tags"]) == ["anime"]
    assert tag_labels(fakes.arr, "radarr", other.get("tags", [])) == []


def test_a_rules_series_type_decides_the_anime_folder(app, ready, fakes):
    # A show nobody calls anime, and a rule without TMDB conditions: only the
    # rule's series type makes it anime.
    fakes.uhd.extra_folders["sonarr"] = ["/anime"]
    anime_server = second(
        ready,
        "sonarr",
        "Sonarr anime",
        anime_root_folder="/anime",
        anime_quality_profile_id=4,
        anime_tags=["anime"],
    )
    rule(ready, name="Anime", server_id=anime_server["id"], series_type="anime")
    kid = person(app, ready)
    send(kid, ready, kind="tv", tvdb_id=121361, seasons=[1])
    (sent,) = fakes.uhd.posts("sonarr", "/series")
    assert (sent["seriesType"], sent["rootFolderPath"], sent["qualityProfileId"]) == ("anime", "/anime", 4)
    assert tag_labels(fakes.uhd, "sonarr", sent["tags"]) == ["anime"]


def test_a_standard_rule_keeps_a_tvdb_anime_show_out_of_the_anime_folder(app, ready, fakes):
    fakes.uhd.extra_folders["sonarr"] = ["/anime"]
    plain = second(
        ready,
        "sonarr",
        "Sonarr plain",
        anime_root_folder="/anime",
        anime_quality_profile_id=4,
        anime_tags=["anime"],
    )
    rule(ready, name="Plain", server_id=plain["id"], series_type="standard")
    send(person(app, ready), ready, kind="tv", tvdb_id=267440, seasons=[1])  # TVDB: Anime
    (sent,) = fakes.uhd.posts("sonarr", "/series")
    assert (sent["seriesType"], sent["rootFolderPath"], sent["qualityProfileId"]) == ("standard", "/tv", 7)
    assert tag_labels(fakes.uhd, "sonarr", sent.get("tags", [])) == []


def test_a_left_out_anime_folder_is_kept(ready, fakes):
    fakes.arr.extra_folders["radarr"] = ["/anime-movies"]
    save(ready, "radarr", anime_root_folder="/anime-movies", anime_quality_profile_id=4)
    kept = save(ready, "radarr")  # an older page, or a script, without the anime fields
    assert (kept["anime_root_folder"], kept["anime_quality_profile_id"]) == ("/anime-movies", 4)
    cleared = save(ready, "radarr", anime_root_folder=None, anime_quality_profile_id=None)
    assert (cleared["anime_root_folder"], cleared["anime_quality_profile_id"]) == (None, None)


def test_a_left_out_anime_folder_is_kept_on_sonarr_and_another_server(ready, fakes):
    fakes.arr.extra_folders["sonarr"] = ["/anime"]
    save(ready, "sonarr", anime_root_folder="/anime", anime_quality_profile_id=4)
    kept = save(ready, "sonarr")
    assert (kept["anime_root_folder"], kept["anime_quality_profile_id"]) == ("/anime", 4)
    fakes.uhd.extra_folders["radarr"] = ["/anime-movies"]
    other = second(
        ready, "radarr", "Radarr two", anime_root_folder="/anime-movies", anime_quality_profile_id=4
    )
    body = server_body("radarr", False, api_key=None, name="Radarr two", is_4k=False, url=RADARR_4K_URL)
    r = ready.put(f"/api/settings/servers/{other['id']}", json=body)
    assert r.status_code == 200, r.text
    again = by_name(r.json(), "radarr")["Radarr two"]
    assert (again["anime_root_folder"], again["anime_quality_profile_id"]) == ("/anime-movies", 4)


def test_the_refresh_asks_for_popular_anime_only_with_anime_settings(ready, fakes):
    discover.refresh()
    assert not [p for p in fakes.tmdb.calls if p.startswith("/discover/")]
    save(ready, "sonarr", anime_tags=["anime"])
    discover.refresh()
    assert [p for p in fakes.tmdb.calls if p.startswith("/discover/")] == ["/discover/tv"]


@pytest.mark.parametrize(("language", "tags"), [("ja", ["anime"]), ("en", [])])
def test_japanese_animation_counts_as_anime(app, ready, fakes, monkeypatch, language, tags):
    details = fake_tmdb.MOVIE_DETAILS[604] | {"genres": [{"id": 16, "name": "Animation"}]}
    monkeypatch.setitem(fake_tmdb.MOVIE_DETAILS, 604, details)
    monkeypatch.setitem(fake_tmdb.ORIGINAL_LANGUAGE, 604, language)
    save(ready, "radarr", anime_tags=["anime"])
    send(person(app, ready), ready, kind="movie", tmdb_id=604)
    (sent,) = fakes.arr.posts("radarr", "/movie")
    assert tag_labels(fakes.arr, "radarr", sent.get("tags", [])) == tags
    assert sent["rootFolderPath"] == "/movies", "no anime folder set: the usual one"


def test_a_show_tmdb_calls_anime_is_added_as_anime(app, ready, fakes):
    save(ready, "sonarr", anime_tags=["anime"])
    kid = person(app, ready)
    send(kid, ready, kind="tv", tvdb_id=81189, seasons=[1])  # TMDB's anime keyword (in the fake)
    send(kid, ready, kind="tv", tvdb_id=121361, seasons=[1])  # not anime
    anime, other = fakes.arr.posts("sonarr", "/series")
    assert (anime["tvdbId"], anime["seriesType"]) == (81189, "anime")
    assert tag_labels(fakes.arr, "sonarr", anime["tags"]) == ["anime"]
    assert (other["tvdbId"], other["seriesType"]) == (121361, "standard")
    assert tag_labels(fakes.arr, "sonarr", other.get("tags", [])) == []


def test_a_sonarr_rule_picks_the_series_type(app, ready, fakes):
    other = second(ready, "sonarr", "Sonarr daily")
    listing = rule(ready, name="Daily", server_id=other["id"], keywords=ANIME, series_type="daily")
    assert listing["rules"][-1]["series_type"] == "daily"
    send(person(app, ready), ready, kind="tv", tvdb_id=81189, seasons=[1])
    (sent,) = fakes.uhd.posts("sonarr", "/series")
    assert sent["seriesType"] == "daily", "the rule's type wins over TMDB's anime keyword"

    radarr = second(ready, "radarr", "Radarr two")
    bad = rule(ready, status=422, name="Movies", server_id=radarr["id"], series_type="anime")
    assert "Only a Sonarr rule can pick a series type" in bad["detail"]
    bad = rule(ready, status=422, name="Weekly", server_id=other["id"], series_type="weekly")
    assert "standard, anime or daily" in bad["detail"]


@pytest.mark.parametrize(
    ("service", "extra", "words"),
    [
        (
            "radarr",
            {"anime_root_folder": "/nope", "anime_quality_profile_id": 4},
            "Radarr has no root folder /nope",
        ),
        (
            "radarr",
            {"anime_root_folder": "/movies", "anime_quality_profile_id": 99},
            "Radarr has no such quality",
        ),
        ("radarr", {"anime_root_folder": "/movies"}, "both a folder and a quality profile"),
        ("sonarr", {"anime_tags": ["a/b"]}, "letters, numbers and dashes"),
        ("radarr", {"anime_tags": [f"t{n}" for n in range(11)]}, ""),
    ],
)
def test_anime_settings_are_checked(ready, fakes, service, extra, words):
    r = ready.put(f"/api/settings/services/{service}", json=server_body(service, api_key=None, **extra))
    assert r.status_code == 422, r.text
    assert words in str(r.json()["detail"])


def test_anime_tags_left_out_are_kept_and_an_empty_list_clears_them(ready, fakes):
    save(ready, "sonarr", anime_tags=["anime"])
    assert save(ready, "sonarr")["anime_tags"] == ["anime"]
    assert save(ready, "sonarr", anime_tags=[])["anime_tags"] == []


def test_popular_anime_rows_show_for_a_server_with_anime_settings(app, ready, fakes, anime_movie):
    def anime_rows(kind):
        r = ready.get("/api/discover", params={"kind": kind, "row": "anime"})
        assert r.status_code == 200, r.text
        return r.json()["rows"]

    assert anime_rows("movie") == [] and anime_rows("tv") == [], "no anime settings: no anime rows"
    assert not [p for p in fakes.tmdb.calls if p.startswith("/discover")]
    save(ready, "radarr", anime_tags=["anime"])
    save(ready, "sonarr", anime_tags=["anime"])
    [movies] = anime_rows("movie")
    assert (movies["id"], movies["title"]) == ("anime-movie", "Popular anime movies")
    assert [i["tmdb_id"] for i in movies["items"]] == [604]
    [shows] = anime_rows("tv")
    assert (shows["id"], shows["title"]) == ("anime-tv", "Popular anime")
    assert [i["tvdb_id"] for i in shows["items"]] == [81189]
    asked = [q for p, q in fakes.tmdb.queries if p == "/discover/movie"]
    assert asked[0]["with_keywords"] == "210024" and asked[0]["sort_by"] == "popularity.desc"
    # Every row at once (no row=) has them in their place.
    ids = [r["id"] for r in ready.get("/api/discover").json()["rows"]]
    assert ids == ["trending-movie", "popular-movie", "anime-movie", "trending-tv", "popular-tv", "anime-tv"]


def test_popular_anime_shows_for_another_server_with_anime_settings(app, ready, fakes, anime_movie):
    # The default Radarr does nothing with anime; a second one a rule sends anime to does.
    second(ready, "radarr", "Radarr anime", anime_tags=["anime"])
    r = ready.get("/api/discover", params={"kind": "movie", "row": "anime"})
    assert [row["id"] for row in r.json()["rows"]] == ["anime-movie"]
