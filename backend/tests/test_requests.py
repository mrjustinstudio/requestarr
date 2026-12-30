import pytest

from requestarr.services import config

from .conftest import client_for, make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, SONARR_KEY, SONARR_URL, FakeArr


@pytest.fixture
def arr(monkeypatch):
    fake = FakeArr()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    return fake


def connect(admin, service="radarr", **extra):
    url, key = (RADARR_URL, RADARR_KEY) if service == "radarr" else (SONARR_URL, SONARR_KEY)
    body = {
        "url": url,
        "api_key": key,
        "root_folder": "/movies" if service == "radarr" else "/tv",
        "quality_profile_id": 7,
        **extra,
    }
    r = admin.put(f"/api/settings/services/{service}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def ready(admin_client, arr):
    connect(admin_client, "radarr")
    connect(admin_client, "sonarr")
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


# --- connecting Radarr and Sonarr ---------------------------------------------


def test_testing_a_connection_lists_folders_and_profiles(admin_client, arr):
    r = admin_client.post(
        "/api/settings/services/radarr/test", json={"url": RADARR_URL + "/", "api_key": RADARR_KEY}
    )
    assert r.status_code == 200, r.text
    assert r.json()["root_folders"] == [{"path": "/movies", "free_space": 10}]
    assert [p["name"] for p in r.json()["quality_profiles"]] == ["HD-1080p", "Space saver"]


@pytest.mark.parametrize(
    ("body", "status", "words"),
    [
        ({"url": RADARR_URL, "api_key": "wrong"}, 502, "turned down the API key"),
        ({"url": "ftp://radarr.test", "api_key": RADARR_KEY}, 422, "http://"),
        ({"url": "http://user:pw@radarr.test:7878", "api_key": RADARR_KEY}, 422, "Leave user names"),
        ({"url": "http://nowhere.test:7878", "api_key": RADARR_KEY}, 502, "Can't reach Radarr"),
        ({"url": SONARR_URL, "api_key": SONARR_KEY}, 502, "is Sonarr, not Radarr"),
        ({"url": RADARR_URL}, 422, "Paste Radarr's API key"),
    ],
)
def test_bad_connections_say_why(admin_client, arr, body, status, words):
    r = admin_client.post("/api/settings/services/radarr/test", json=body)
    assert r.status_code == status
    assert words in r.json()["detail"]


def test_saved_connection_never_shows_the_key(admin_client, arr):
    saved = connect(admin_client)
    assert saved == {
        "url": RADARR_URL,
        "root_folder": "/movies",
        "quality_profile_id": 7,
        "quality_profile_name": "Space saver",
        "minimum_availability": "released",
        "tags": [],
        "tag_requester": False,
        "anime_root_folder": None,
        "anime_quality_profile_id": None,
        "anime_quality_profile_name": None,
        "anime_tags": [],
        "api_key_set": True,
        "ready": True,
        "id": 1,
        "name": "Radarr",
        "service": "radarr",
        "is_4k": False,
        "is_default": True,
    }
    every = admin_client.get("/api/settings/services").json()
    assert every["sonarr"]["ready"] is False
    assert RADARR_KEY not in admin_client.get("/api/settings/services").text
    # Re-saving without the key keeps it, as long as the address stays the same.
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "root_folder": "/movies", "quality_profile_id": 4},
    )
    assert r.status_code == 200 and r.json()["quality_profile_id"] == 4
    # The profile's name is kept too, for the Settings page to show.
    assert r.json()["quality_profile_name"] == "HD-1080p"
    # A new address needs the key typed again, so it's never sent somewhere new.
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": "http://other.test:7878", "root_folder": "/movies", "quality_profile_id": 4},
    )
    assert r.status_code == 422 and "paste the API key again" in r.json()["detail"]
    assert not any("other.test" in c[2] for c in arr.calls)


def test_saving_checks_the_folder_and_profile(admin_client, arr):
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/nope", "quality_profile_id": 7},
    )
    assert r.status_code == 422 and "no root folder /nope" in r.json()["detail"]
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/movies", "quality_profile_id": 99},
    )
    assert r.status_code == 422


def test_only_admins_touch_connections(app, admin_client, arr):
    kid = person(app, admin_client)
    assert kid.get("/api/settings/services").status_code == 403
    assert (
        kid.post(
            "/api/settings/services/radarr/test", json={"url": RADARR_URL, "api_key": RADARR_KEY}
        ).status_code
        == 403
    )


# --- searching -------------------------------------------------------------------


def test_search_before_radarr_is_connected(admin_client, arr):
    r = admin_client.get("/api/search", params={"kind": "movie", "q": "matrix"})
    assert r.status_code == 503 and "connects Radarr" in r.json()["detail"]


def test_movie_search_shows_whats_on_the_server(app, ready, arr):
    arr.have_movie(603)
    arr.have_movie(604, has_file=False)
    kid = person(app, ready)
    r = kid.get("/api/search", params={"kind": "movie", "q": "matrix"})
    assert r.status_code == 200, r.text
    by_id = {m["tmdb_id"]: m for m in r.json()}
    assert by_id[603]["state"] == "available" and by_id[603]["poster"] == "https://img.test/603.jpg"
    assert by_id[604]["state"] == "requested"
    assert by_id[605]["state"] == "none"


def test_tv_search_shows_each_season(app, ready, arr):
    arr.have_show(81189, {1: True})
    kid = person(app, ready)
    shows = {s["tvdb_id"]: s for s in kid.get("/api/search", params={"kind": "tv", "q": "breaking"}).json()}
    seasons = {s["number"]: s["state"] for s in shows[81189]["seasons"]}
    assert seasons == {1: "available", 2: "none", 3: "none"}  # no specials
    assert shows[81189]["state"] == "none"


# --- requesting, approving, declining ----------------------------------------------


def test_a_movie_request_waits_for_approval_then_goes_to_radarr(app, ready, arr):
    kid = person(app, ready)
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "pending" and req["title"] == "The Matrix" and req["user"] == "kid"
    assert arr.posts("radarr", "/movie") == []

    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["decided_by"] == "Boss"
    [added] = arr.posts("radarr", "/movie")
    assert added["tmdbId"] == 603 and added["rootFolderPath"] == "/movies" and added["qualityProfileId"] == 7
    assert added["minimumAvailability"] == "released" and added["addOptions"] == {"searchForMovie": True}
    # Approving twice does nothing more.
    assert ready.post(f"/api/requests/{req['id']}/approve").status_code == 409


def test_auto_approved_profiles_and_admins_go_straight_through(app, ready, arr):
    teen = person(app, ready, "teen", auto_approve=True)
    assert teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()["status"] == "approved"
    assert ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()["status"] == "approved"
    assert len(arr.posts("radarr", "/movie")) == 2


def test_a_movie_in_radarr_without_a_file_is_searched_again(app, ready, arr):
    m = arr.have_movie(605, has_file=False, monitored=False)
    r = ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 605})
    assert r.json()["status"] == "approved"
    assert arr.posts("radarr", "/movie") == []
    assert arr.radarr_library[m["id"]]["monitored"] is True
    assert ("radarr", {"name": "MoviesSearch", "movieIds": [m["id"]]}) in arr.commands


@pytest.mark.parametrize(
    ("setup", "words"),
    [("have", "already on the server"), ("asked", "already requested. It's on your My requests")],
)
def test_no_requests_for_what_is_there_or_asked_for(app, ready, arr, setup, words):
    kid = person(app, ready)
    if setup == "have":
        arr.have_movie(603)
    else:
        assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 201
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 409 and words in r.json()["detail"]


def test_limits_stop_requests(app, ready, arr):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"movie": 1}})
    kid = person(app, ready)
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 201
    r = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604})
    assert r.status_code == 429 and "used your 1 movie" in r.json()["detail"]


def test_declined_requests_say_why_and_free_up_the_limit(app, ready, arr):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"movie": 1}})
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    r = ready.post(f"/api/requests/{req['id']}/decline", json={"reason": "  Already on the shelf  "})
    assert r.json()["status"] == "declined" and r.json()["decline_reason"] == "Already on the shelf"
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201
    # Asking again is no longer a duplicate; only the limit stops it now.
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).status_code == 429


def test_tv_requests_leave_out_complete_seasons_and_count_seasons(app, ready, arr):
    arr.have_show(81189, {1: True})
    kid = person(app, ready)
    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1, 2, 3]})
    assert r.status_code == 201, r.text
    assert r.json()["seasons"] == [2, 3]
    assert kid.get("/api/requests/limits").json()[1]["used"] == 2
    # Season 2 is now asked for, season 1 is there.
    r = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [1, 2]})
    assert r.status_code == 409
    assert kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [9]}).status_code == 422
    assert kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": []}).status_code == 422


def test_approving_a_show_in_sonarr_watches_the_new_seasons(app, ready, arr):
    show = arr.have_show(81189, {1: True})
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [3]}).json()
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    monitored = {s["seasonNumber"]: s["monitored"] for s in arr.sonarr_library[show["id"]]["seasons"]}
    assert monitored[3] is True and monitored[2] is False
    assert ("sonarr", {"name": "SeasonSearch", "seriesId": show["id"], "seasonNumber": 3}) in arr.commands
    assert arr.posts("sonarr", "/series") == []
    # Never /series?tvdbId=: Sonarr works out every show's statistics for it
    # (21 s on a 1,000-show library).
    assert not [q for app_, path, q in arr.queries if app_ == "sonarr" and path == "/series" and q]


def test_approving_a_new_show_adds_only_the_asked_seasons(app, ready, arr):
    r = ready.post("/api/requests", json={"kind": "tv", "tvdb_id": 121361, "seasons": [2]})
    assert r.json()["status"] == "approved", r.text
    [added] = arr.posts("sonarr", "/series")
    assert added["rootFolderPath"] == "/tv" and added["qualityProfileId"] == 7
    assert [(s["seasonNumber"], s["monitored"]) for s in added["seasons"]] == [(1, False), (2, True)]
    assert added["addOptions"]["searchForMissingEpisodes"] is True


def test_anime_goes_to_its_own_folder_and_profile(app, ready, arr):
    # Without anime settings, anime goes with the other TV.
    ready.post("/api/requests", json={"kind": "tv", "tvdb_id": 267440, "seasons": [1]})
    [first] = arr.posts("sonarr", "/series")
    assert (first["rootFolderPath"], first["qualityProfileId"], first["seriesType"]) == ("/tv", 7, "anime")
    arr.sonarr_library.clear()
    arr.calls.clear()

    saved = connect(ready, "sonarr", anime_root_folder="/anime", anime_quality_profile_id=4)
    assert (saved["anime_root_folder"], saved["anime_quality_profile_id"]) == ("/anime", 4)
    assert (saved["quality_profile_name"], saved["anime_quality_profile_name"]) == ("Space saver", "HD-1080p")
    ready.post("/api/requests", json={"kind": "tv", "tvdb_id": 267440, "seasons": [2]})
    ready.post("/api/requests", json={"kind": "tv", "tvdb_id": 121361, "seasons": [1]})
    anime, other = arr.posts("sonarr", "/series")
    assert (anime["rootFolderPath"], anime["qualityProfileId"], anime["seriesType"]) == ("/anime", 4, "anime")
    assert (other["rootFolderPath"], other["qualityProfileId"], other["seriesType"]) == ("/tv", 7, "standard")


@pytest.mark.parametrize(
    ("extra", "words"),
    [
        ({"anime_root_folder": "/anime"}, "both a folder and a quality profile"),
        ({"anime_quality_profile_id": 4}, "both a folder and a quality profile"),
        ({"anime_root_folder": "/nope", "anime_quality_profile_id": 4}, "no root folder /nope"),
        ({"anime_root_folder": "/anime", "anime_quality_profile_id": 99}, "no such quality profile"),
    ],
)
def test_anime_settings_are_checked(admin_client, arr, extra, words):
    r = admin_client.put(
        "/api/settings/services/sonarr",
        json={
            "url": SONARR_URL,
            "api_key": SONARR_KEY,
            "root_folder": "/tv",
            "quality_profile_id": 7,
            **extra,
        },
    )
    assert r.status_code == 422 and words in r.json()["detail"]


def test_a_failed_send_is_kept_and_can_be_retried(app, ready, arr):
    kid = person(app, ready)
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    arr.down = True
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "failed" and "Can't reach Radarr" in r.json()["error"]
    arr.down = False
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved" and r.json()["error"] is None


def test_people_see_and_cancel_only_their_own(app, ready, arr):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    mine = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    theirs = teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).json()
    assert [r["id"] for r in kid.get("/api/requests").json()] == [mine["id"]]
    assert kid.get(f"/api/requests/{theirs['id']}").status_code == 404
    assert kid.delete(f"/api/requests/{theirs['id']}").status_code == 404
    assert {r["id"] for r in ready.get("/api/requests").json()} == {mine["id"], theirs["id"]}
    assert ready.get("/api/requests", params={"mine": True}).json() == []
    assert ready.get("/api/requests", params={"status": "pending"}).status_code == 200
    assert kid.post(f"/api/requests/{mine['id']}/approve").status_code == 403
    ready.post(f"/api/requests/{theirs['id']}/approve")
    assert teen.delete(f"/api/requests/{theirs['id']}").status_code == 409
    assert kid.delete(f"/api/requests/{mine['id']}").status_code == 204
    assert kid.get("/api/requests").json() == []


# --- asking for what someone else asked for -------------------------------------


def test_asking_for_what_someone_asked_for_joins_their_request(app, ready, arr):
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {"movie": 1}})
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    pal = person(app, ready, "pal")
    first = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    assert teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201

    # The teen's one movie is used, but joining costs nothing.
    r = teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 201, r.text
    joined = r.json()
    assert joined["id"] == first["id"] and joined["joined"] is True
    # Nobody but admins sees who else asked.
    assert joined["user"] is None and joined["user_id"] is None and "followers" not in joined
    assert teen.get("/api/requests/limits").json()[0]["used"] == 1
    assert len(arr.posts("radarr", "/movie")) == 0

    mine = {r["id"]: r for r in teen.get("/api/requests").json()}
    assert mine[first["id"]]["following"] is True and mine[first["id"]]["user"] is None
    assert teen.get(f"/api/requests/{first['id']}").status_code == 200
    [own] = kid.get("/api/requests").json()
    assert own["following"] is False and own["user"] == "kid" and "followers" not in own
    assert ready.get("/api/requests", params={"status": "pending"}).json()[-1]["followers"] == ["teen"]

    # Search says it's yours, or that you can ask too; never who asked.
    def search(client):
        [hit] = [
            m
            for m in client.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
            if m["tmdb_id"] == 603
        ]
        return hit["state"], hit["mine"], hit["joinable"]

    assert search(kid) == ("requested", True, False)
    assert search(teen) == ("requested", True, False)
    assert search(pal) == ("requested", False, True)

    # Asking again is turned away, and says where it is.
    r = teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert r.status_code == 409 and "on your My requests" in r.json()["detail"]

    # Approving sends it once.
    ready.post(f"/api/requests/{first['id']}/approve")
    assert len(arr.posts("radarr", "/movie")) == 1

    # Stop following: gone from the teen's list, the request stays.
    assert teen.delete(f"/api/requests/{first['id']}/follow").status_code == 204
    assert first["id"] not in {r["id"] for r in teen.get("/api/requests").json()}
    assert teen.get(f"/api/requests/{first['id']}").status_code == 404
    assert teen.delete(f"/api/requests/{first['id']}/follow").status_code == 404
    assert kid.get(f"/api/requests/{first['id']}").status_code == 200


def test_cancelling_a_request_others_asked_for_hands_it_on(app, ready, arr):
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    pal = person(app, ready, "pal")
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    teen.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    pal.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert kid.delete(f"/api/requests/{req['id']}").status_code == 204
    assert kid.get("/api/requests").json() == []
    [now] = teen.get("/api/requests").json()
    assert now["id"] == req["id"] and now["user"] == "teen" and now["following"] is False
    assert pal.get("/api/requests").json()[0]["following"] is True
    assert ready.get(f"/api/requests/{req['id']}").json()["followers"] == ["pal"]
    # With nobody else waiting, cancelling removes it.
    assert pal.delete(f"/api/requests/{req['id']}/follow").status_code == 204
    assert teen.delete(f"/api/requests/{req['id']}").status_code == 204
    assert ready.get(f"/api/requests/{req['id']}").status_code == 404


def test_asking_for_seasons_someone_asked_for_joins_and_asks_for_the_rest(app, ready, arr):
    arr.have_show(81189, {1: True})
    kid = person(app, ready, "kid")
    teen = person(app, ready, "teen")
    first = kid.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]}).json()
    r = teen.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2, 3]})
    assert r.status_code == 201, r.text
    assert r.json()["seasons"] == [3] and r.json()["joined"] is False
    assert teen.get("/api/requests/limits").json()[1]["used"] == 1
    lists = {r["id"]: r["following"] for r in teen.get("/api/requests").json()}
    assert lists == {first["id"]: True, r.json()["id"]: False}
    # Only season 2 again: nothing new, already yours.
    assert (
        teen.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]}).status_code == 409
    )
    show = teen.get("/api/search/tv/81189").json()
    by = {s["number"]: (s["state"], s["mine"], s["joinable"]) for s in show["seasons"]}
    assert (
        by[1][0] == "available"
        and by[2] == ("requested", True, False)
        and by[3] == ("requested", True, False)
    )
    pal = person(app, ready, "pal")
    show = pal.get("/api/search/tv/81189").json()
    assert {s["number"]: s["joinable"] for s in show["seasons"]} == {1: False, 2: True, 3: True}
    # Joining only season 2 is a join of the kid's request.
    r = pal.post("/api/requests", json={"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    assert r.status_code == 201 and r.json()["id"] == first["id"] and r.json()["joined"] is True


def test_keys_never_reach_the_logs_or_pages(app, ready, arr):
    kid = person(app, ready)
    kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    arr.down = True
    ready.post("/api/requests", json={"kind": "movie", "tmdb_id": 604})
    logs = ready.get("/api/system/logs").text
    assert RADARR_KEY not in logs and SONARR_KEY not in logs
    for page in ("/api/requests", "/api/settings/services"):
        assert RADARR_KEY not in ready.get(page).text


# --- My requests: filter and sort -------------------------------------------------


def test_my_requests_filter_sort_and_count_on_the_server(app, ready):
    from datetime import UTC, datetime, timedelta

    from requestarr.db import SessionLocal
    from requestarr.models import MediaRequest, RequestFollower

    kid = person(app, ready, "kid")
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    teen_id = make_user(ready, "teen")["id"]
    start = datetime(2026, 12, 1, tzinfo=UTC)
    rows = [
        # title, kind, status, whose, days after the start
        ("dune", "movie", "pending", kid_id, 0),
        ("Alien", "movie", "available", kid_id, 1),
        ("Bluey", "tv", "downloading", kid_id, 2),
        ("Cars", "movie", "failed", kid_id, 3),
        ("Emma", "book", "declined", kid_id, 4),
        ("Frozen", "movie", "approved", teen_id, 5),  # the kid asked for it too
        ("Gone", "game", "pending", teen_id, 6),  # not the kid's
    ]
    with SessionLocal() as db:
        made = {}
        for title, kind, status, whose, day in rows:
            when = start + timedelta(days=day)
            r = MediaRequest(user_id=whose, kind=kind, title=title, status=status, created_at=when)
            db.add(r)
            db.flush()
            made[title] = r.id
        db.add(RequestFollower(request_id=made["Frozen"], user_id=kid_id))
        db.commit()

    def titles(**params):
        out = kid.get("/api/requests/mine", params=params)
        assert out.status_code == 200, out.text
        body = out.json()
        return [r["title"] for r in body["requests"]], body["total"], body["all"], body["kinds"]

    # Everything that's the kid's or joined, newest first; only the kinds they have.
    assert titles() == (["Frozen", "Emma", "Cars", "Bluey", "Alien", "dune"], 6, 6, ["movie", "tv", "book"])
    assert titles(sort="old")[0] == ["dune", "Alien", "Bluey", "Cars", "Emma", "Frozen"]
    # A to Z ignores capitals.
    assert titles(sort="title")[0] == ["Alien", "Bluey", "Cars", "dune", "Emma", "Frozen"]
    assert titles(show="waiting")[:3] == (["dune"], 1, 6)
    # On its way: approved, downloading, and a send that failed (waits for a retry).
    assert titles(show="on_way")[:2] == (["Frozen", "Cars", "Bluey"], 3)
    assert titles(show="ready")[0] == ["Alien"]
    assert titles(show="declined")[0] == ["Emma"]
    assert titles(kind="movie", sort="title")[:3] == (["Alien", "Cars", "dune", "Frozen"], 4, 6)
    assert titles(kind="movie", show="on_way")[0] == ["Frozen", "Cars"]
    assert titles(kind="game")[:2] == ([], 0)
    # A page at a time; the total still counts every match.
    assert titles(sort="old", limit=2, offset=2)[:2] == (["Bluey", "Cars"], 6)
    # Nobody sees who else asked for one they only joined.
    joined = [r for r in kid.get("/api/requests/mine").json()["requests"] if r["title"] == "Frozen"][0]
    assert joined["following"] is True and joined["user"] is None
    # Admins get only their own here, too.
    assert ready.get("/api/requests/mine").json() == {"requests": [], "total": 0, "all": 0, "kinds": []}
    for bad in ({"show": "lost"}, {"kind": "song"}, {"sort": "size"}, {"limit": 0}, {"offset": -1}):
        assert kid.get("/api/requests/mine", params=bad).status_code == 422
    assert client_for(app).get("/api/requests/mine").status_code == 401
