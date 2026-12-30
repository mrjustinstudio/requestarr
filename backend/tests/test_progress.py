"""Item 6: status badges. Each request's stage, download progress from the
apps' queues, the live timer, and /api/live for open pages."""

import threading
import time
from datetime import UTC, datetime, timedelta

from requestarr.api import requests as requests_api
from requestarr.services import progress

from .test_tracking import arr_id, ask, check, fakes, person, ready, status  # noqa: F401


def badge(client, req) -> dict:
    return client.get(f"/api/requests/{req['id']}").json()["badge"]


def later(days=30) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- reading the apps --------------------------------------------------------------


def test_time_left_reads_radarrs_clock():
    assert progress.seconds("00:18:00") == 1080
    assert progress.seconds("1.02:00:30") == 93630
    assert progress.seconds(None) is None
    assert progress.seconds("soon") is None


def test_a_movie_download_has_a_percent_and_time_left():
    got = progress.arr_queue(
        [{"size": 1000, "sizeleft": 380, "timeleft": "00:18:00", "status": "downloading"}]
    )
    assert (got["stage"], int(got["percent"]), got["left"]) == ("downloading", 62, 1080)
    done = progress.arr_queue([{"size": 1000, "sizeleft": 0, "trackedDownloadState": "importPending"}])
    assert done["stage"] == "importing"
    stuck = progress.arr_queue([{"trackedDownloadState": "importBlocked"}])
    assert stuck["stage"] == "attention" and "admin" in stuck["note"]


def test_a_season_download_says_which_episode():
    got = progress.arr_queue([{"size": 100, "sizeleft": 50, "timeleft": "00:05:00"}], done=3, of=10)
    assert got["episode"] == [4, 10]
    assert int(got["percent"]) == 35


def test_bindarr_and_arcadarr_queues():
    got = progress.client_queue([{"progress": 0.4, "eta_seconds": 600}])
    assert (got["stage"], int(got["percent"]), got["left"]) == ("downloading", 40, 600)
    assert progress.client_queue([{"progress": 1.0, "completed": True}])["stage"] == "importing"


def test_not_out_yet_or_searching():
    soon = later()
    waiting = progress.movie_waiting(
        {"isAvailable": False, "digitalRelease": soon, "inCinemas": "2020-01-01"}
    )
    assert waiting == {"stage": "unreleased", "release": soon[:10]}
    assert progress.movie_waiting({"isAvailable": True})["stage"] == "searching"
    assert progress.show_waiting([{"nextAiring": soon}])["stage"] == "unreleased"
    assert progress.show_waiting([{"previousAiring": "2020-01-01T00:00:00Z"}])["stage"] == "searching"
    assert progress.book_waiting({"published_date": soon[:10]})["stage"] == "unreleased"
    assert progress.book_waiting({"published_date": "1999-01-01"})["stage"] == "searching"


def test_the_most_telling_badge_wins():
    assert progress.pick([{"stage": "pending"}, {"stage": "downloading"}])["stage"] == "downloading"
    assert progress.pick([{"stage": "available"}]) is None
    assert progress.item_badge("available", [])["stage"] == "available"
    assert progress.item_badge("none", [], some_here=True)["stage"] == "partial"
    assert progress.item_badge("requested", [])["stage"] == "searching"
    assert progress.item_badge("none", []) is None


# --- requests ----------------------------------------------------------------------


def test_a_movie_goes_from_approved_to_on_the_server(ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    assert req["badge"]["stage"] == "approved", "nothing has asked Radarr yet"
    rid = arr_id(req["id"])

    check(ready)
    assert badge(ready, req)["stage"] == "searching"

    fakes.arr.radarr_library[rid]["isAvailable"] = False
    fakes.arr.radarr_library[rid]["digitalRelease"] = later()
    check(ready)
    assert badge(ready, req)["stage"] == "unreleased"
    assert badge(ready, req)["release"] == later()[:10]

    fakes.arr.radarr_library[rid]["isAvailable"] = True
    item = {"app": "radarr", "movieId": rid, "size": 1000, "sizeleft": 380, "timeleft": "00:18:00"}
    fakes.arr.queue.append(item)
    check(ready)
    got = badge(ready, req)
    assert (got["stage"], got["percent"], got["left"]) == ("downloading", 62, 1080)

    # The live timer reads the whole queue once and moves the bar.
    item["sizeleft"] = 100
    item["timeleft"] = "00:02:00"
    assert progress.tick() == 1
    got = badge(ready, req)
    assert (got["percent"], got["left"]) == (90, 120)

    item["trackedDownloadState"] = "importing"
    progress.tick()
    assert badge(ready, req)["stage"] == "importing"

    # It left the queue: the timer checks at once and finds the file.
    fakes.arr.queue.clear()
    fakes.arr.radarr_library[rid]["hasFile"] = True
    progress.tick()
    assert status(ready, req) == "available"
    assert badge(ready, req) | {"stage": "available"} == badge(ready, req)
    assert progress.get(req["id"]) is None


def test_the_live_timer_asks_nobody_when_nothing_downloads(ready, fakes):
    ask(ready, {"kind": "movie", "tmdb_id": 603})
    check(ready)
    before = len(fakes.arr.calls) + len(fakes.apps.calls)
    assert progress.tick() == 0
    assert len(fakes.arr.calls) + len(fakes.apps.calls) == before


def test_a_season_shows_its_episode(ready, fakes):
    req = ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    sid = arr_id(req["id"])
    show = fakes.arr.sonarr_library[sid]
    for season in show["seasons"]:
        if season["seasonNumber"] == 2:
            season["statistics"] = {"episodeCount": 10, "totalEpisodeCount": 10, "episodeFileCount": 3}
    fakes.arr.queue.append(
        {
            "app": "sonarr",
            "seriesId": sid,
            "seasonNumber": 2,
            "size": 100,
            "sizeleft": 50,
            "timeleft": "00:05:00",
        }
    )
    check(ready)
    got = badge(ready, req)
    assert (got["stage"], got["episode"], got["percent"]) == ("downloading", [4, 10], 35)

    # Nothing downloading, three episodes in: partly here.
    fakes.arr.queue.clear()
    check(ready)
    got = badge(ready, req)
    assert (got["stage"], got["note"]) == ("partial", "3 of 10 episodes")


def test_books_and_games_follow_bindarr_and_arcadarr(ready, fakes):
    book_req = ask(
        ready,
        {"kind": "book", "provider": "google_books", "foreign_id": "gb-1", "formats": ["ebook", "audiobook"]},
    )
    game_req = ask(ready, {"kind": "game", "provider": "igdb", "foreign_id": "1074", "platform": "n64"})
    book = fakes.apps.books[arr_id(book_req["id"])]
    game = fakes.apps.games[arr_id(game_req["id"])]
    check(ready)
    assert badge(ready, book_req)["stage"] == "searching"
    assert badge(ready, game_req)["stage"] == "searching"

    book["status"] = "downloading"
    game["status"] = "downloading"
    check(ready)
    assert badge(ready, book_req)["stage"] == "downloading"
    fakes.apps.book_queue.append(
        {"book_id": book["id"], "progress": 0.4, "eta_seconds": 600, "status": "grabbed"}
    )
    fakes.apps.game_queue.append(
        {"game_id": game["id"], "progress": 0.75, "eta_seconds": 30, "state": "downloading"}
    )
    assert progress.tick() == 2
    assert (badge(ready, book_req)["percent"], badge(ready, book_req)["left"]) == (40, 600)
    assert badge(ready, game_req)["percent"] == 75

    # The ebook came in, the audiobook didn't.
    fakes.apps.book_queue.clear()
    book.update(status=None, has_ebook=True)
    progress.tick()
    got = badge(ready, book_req)
    assert (got["stage"], got["note"]) == ("partial", "Ebook in, audiobook still coming")


def test_waiting_declined_and_failed_badges(app, ready, fakes):
    kid = person(app, ready)
    waiting = ask(kid, {"kind": "movie", "tmdb_id": 604})
    assert waiting["badge"]["stage"] == "pending"
    r = ready.post(f"/api/requests/{waiting['id']}/decline", json={"reason": "Not this one"})
    assert r.status_code == 200, r.text
    assert badge(kid, waiting)["stage"] == "declined"
    mine = kid.get("/api/requests/mine").json()["requests"]
    assert mine[0]["badge"]["stage"] == "declined"


def test_search_cards_carry_the_badge_and_the_requests_behind_it(ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    fakes.arr.queue.append(
        {"app": "radarr", "movieId": arr_id(req["id"]), "size": 10, "sizeleft": 5, "timeleft": "00:01:00"}
    )
    check(ready)
    found = ready.get("/api/search", params={"kind": "movie", "q": "matrix"}).json()
    card = next(m for m in found if m["tmdb_id"] == 603)
    assert card["badge"]["stage"] == "downloading" and card["badge"]["percent"] == 50
    assert card["request_ids"] == [req["id"]]
    other = next(m for m in found if m["tmdb_id"] != 603)
    assert other["badge"] is None and other["request_ids"] == []


def search(client, kind: str, q: str) -> dict:
    found = client.get("/api/search", params={"kind": kind, "q": q}).json()
    return {m["tmdb_id"] if kind == "movie" else m["tvdb_id"]: m for m in found}


def test_a_movie_on_the_server_says_available_in_search(ready, fakes):
    # Found on iPhone build 18: Radarr's lookup carries the library id but
    # not the file, so movies on the server said Searching and Requested.
    fakes.arr.have_movie(603)
    card = search(ready, "movie", "matrix")[603]
    assert card["state"] == "available"
    assert card["badge"]["stage"] == "available"
    assert card["request_ids"] == [] and "waiting" not in card


def test_search_says_searching_only_for_a_movie_radarr_is_looking_for(ready, fakes):
    fakes.arr.have_movie(603, has_file=False, monitored=False)  # in Radarr, not wanted
    fakes.arr.have_movie(604, has_file=False).update(isAvailable=True, status="released")
    day = later()
    fakes.arr.have_movie(605, has_file=False).update(
        isAvailable=False, status="announced", digitalRelease=day
    )
    found = search(ready, "movie", "matrix")
    # Nobody is looking for it: it can be asked for.
    assert found[603]["state"] == "none" and found[603]["badge"] is None
    assert found[604]["state"] == "requested" and found[604]["badge"]["stage"] == "searching"
    assert found[605]["state"] == "requested"
    assert found[605]["badge"]["release"] == day[:10]
    assert found[605]["badge"]["stage"] == "unreleased"


def test_search_reads_sonarrs_counts_for_shows(ready, fakes):
    fakes.arr.have_show(81189, {1: True, 2: True, 3: True})  # every season there
    titan = fakes.arr.have_show(267440, {})
    for s in titan["seasons"]:
        s["monitored"] = True  # aired, wanted, nothing in yet
        s["statistics"]["previousAiring"] = "2020-01-01T00:00:00Z"
    bad = search(ready, "tv", "breaking")[81189]
    assert bad["state"] == "available" and bad["badge"]["stage"] == "available"
    assert search(ready, "tv", "titan")[267440]["badge"]["stage"] == "searching"


def test_a_show_partly_there_or_not_out_yet(ready, fakes):
    fakes.arr.have_show(81189, {1: True})  # season 1 only
    titan = fakes.arr.have_show(267440, {})
    day = later()
    for s in titan["seasons"]:
        s["monitored"] = True
        s["statistics"]["nextAiring"] = day  # nothing aired yet
    assert search(ready, "tv", "breaking")[81189]["badge"]["stage"] == "partial"
    soon = search(ready, "tv", "titan")[267440]["badge"]
    assert soon["stage"] == "unreleased" and soon["release"] == day[:10]


def test_a_finished_download_shows_in_search_at_once(ready, fakes):
    movie = fakes.arr.have_movie(603, has_file=False)
    assert search(ready, "movie", "matrix")[603]["badge"]["stage"] == "searching"
    movie["hasFile"] = True
    hook = ready.get("/api/settings/tracking").json()["hooks"]["radarr"]
    assert ready.post(hook, json={"eventType": "Download", "movie": {"title": "x"}}).status_code == 202
    # The kept search answer is dropped, so it says so without waiting.
    assert search(ready, "movie", "matrix")[603]["badge"]["stage"] == "available"


# --- /api/live ---------------------------------------------------------------------


def test_live_answers_at_once_the_first_time(ready, fakes):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    r = ready.get("/api/live", params={"ids": f"{req['id']},99999,junk"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["version"] == progress.version()
    assert out["requests"] == {str(req["id"]): {"status": "approved", "badge": req["badge"], "play": None}}


def test_live_waits_for_a_change(ready, fakes, monkeypatch):
    req = ask(ready, {"kind": "movie", "tmdb_id": 603})
    monkeypatch.setattr(requests_api, "LIVE_STEP", 0.02)
    seen = ready.get("/api/live", params={"ids": req["id"]}).json()["version"]

    started = time.monotonic()
    quiet = ready.get("/api/live", params={"ids": req["id"], "since": seen, "wait": 1}).json()
    assert time.monotonic() - started >= 0.9 and quiet["version"] == seen

    threading.Timer(0.2, lambda: progress.note(req["id"], "searching")).start()
    started = time.monotonic()
    moved = ready.get("/api/live", params={"ids": req["id"], "since": seen, "wait": 5}).json()
    assert time.monotonic() - started < 3
    assert moved["version"] > seen
    assert moved["requests"][str(req["id"])]["badge"]["stage"] == "searching"


def test_live_needs_a_sign_in(client):
    assert client.get("/api/live").status_code == 401
