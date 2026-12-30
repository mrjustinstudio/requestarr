"""Get a better copy: asking for a new copy of a movie, or of some of a
show's episodes, that's on the server already (services/better.py)."""

from datetime import timedelta

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, utcnow

from .test_tracking import check, fakes, now, person, ready  # noqa: F401  (fixtures)


def inbox(client) -> list[str]:
    return [a["title"] for a in client.get("/api/alerts").json()["alerts"]]


def better(client, body, code=201):
    r = client.post("/api/requests/better", json=body)
    assert r.status_code == code, r.text
    return r.json()


def problems(client) -> list[dict]:
    return client.get("/api/problems").json()


def search_card(client, term="matrix", tmdb_id=603) -> dict:
    r = client.get("/api/search", params={"kind": "movie", "q": term})
    assert r.status_code == 200, r.text
    return next(x for x in r.json() if x["tmdb_id"] == tmdb_id)


def german_matrix(fakes):
    movie = fakes.arr.have_movie(603)
    fakes.arr.give_movie_file(movie, "The.Matrix.1999.GERMAN.mkv")
    fakes.arr.imported("radarr", "dl-1", "The.Matrix.1999.GERMAN.1080p", movieId=movie["id"])
    return movie


def test_a_better_copy_of_a_movie_waits_for_approval_then_replaces_it(app, ready, fakes):
    movie = german_matrix(fakes)
    kid = person(app, ready)
    choices = kid.get("/api/requests/better").json()
    assert [r["type"] for r in choices["reasons"]] == ["quality", "audio", "subtitles", "wrong", "other"]
    assert (choices["per_day"], choices["used"], choices["left"]) == (3, 0, 3)

    req = better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "audio", "note": "It's in German"})
    assert req["status"] == "pending"
    assert req["redo"] == {"type": "audio", "label": "Wrong language", "note": "It's in German"}
    assert movie["hasFile"], "nothing happens before an admin says yes"
    assert "Better copy asked: The Matrix (1999)" in inbox(ready)
    report = problems(kid)[0]
    assert (report["type"], report["status"], report["request_id"]) == ("audio", "open", req["id"])
    assert kid.get("/api/requests/better").json()["left"] == 2

    # Once is enough, and nobody can join it.
    assert (
        "already been asked for"
        in better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "quality"}, 409)["detail"]
    )
    card = search_card(kid)
    assert card["badge"]["stage"] == "available", "a better copy waiting doesn't change the badge"
    other = person(app, ready, "sis")
    assert search_card(other)["joinable"] is False

    waiting = ready.get("/api/requests", params={"status": "pending"}).json()
    assert [r["redo"]["label"] for r in waiting] == ["Wrong language"]

    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert movie["hasFile"] is False, "the German copy is deleted"
    assert fakes.arr.posts("radarr", "/history/failed/1") == [{}], "and its release blocklisted"
    assert ("radarr", {"name": "MoviesSearch", "movieIds": [movie["id"]]}) in fakes.arr.commands
    assert "Approved: a better copy of The Matrix (1999)" in inbox(kid)
    assert problems(kid)[0]["status"] == "working"
    assert search_card(kid)["badge"]["stage"] == "searching"
    assert search_card(other)["badge"]["stage"] == "searching"
    assert search_card(other)["joinable"] is False

    check(ready)
    assert kid.get(f"/api/requests/{req['id']}").json()["badge"]["stage"] == "searching"
    fakes.arr.queue = [
        {
            "app": "radarr",
            "movieId": movie["id"],
            "size": 100,
            "sizeleft": 25,
            "timeleft": "00:10:00",
            "status": "downloading",
            "trackedDownloadState": "downloading",
        }
    ]
    check(ready)
    mine = kid.get(f"/api/requests/{req['id']}").json()
    assert (mine["status"], mine["badge"]["stage"], mine["badge"]["percent"]) == (
        "downloading",
        "downloading",
        75,
    )
    assert "Found a better copy: The Matrix (1999)" in inbox(kid)

    fakes.arr.queue = []
    fakes.arr.give_movie_file(movie, "The.Matrix.1999.1080p.English.mkv", added=now())
    got = check(ready)
    assert got["ready"] == 1 and got["fixed"] == 1
    assert kid.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    assert inbox(kid)[0] == "New copy ready: The Matrix (1999)"
    assert not any(t.startswith("Fixed:") for t in inbox(kid)), "the report closes quietly"
    report = problems(kid)[0]
    assert (report["status"], report["answer"]) == ("resolved", "A new copy is on the server.")


def test_a_profile_that_auto_approves_tv_replaces_episodes_at_once(app, ready, fakes):
    show = fakes.arr.have_show(81189, {1: True, 2: False})
    eps = fakes.arr.give_episodes(show, 1, 3)
    teen = person(app, ready, "teen", auto_approve_kinds=["tv"])

    body = {"kind": "tv", "tvdb_id": 81189, "season": 1, "reason": "subtitles"}
    assert better(teen, body | {"episodes": [9]}, 422)["detail"] == "Season 1 has no episode 9."
    assert better(teen, {k: v for k, v in body.items() if k != "season"}, 422)["detail"] == "Pick a season."

    req = better(teen, body | {"episodes": [2]})
    assert req["status"] == "approved"
    assert req["episodes"] == [{"season": 1, "episodes": [2]}]
    assert ("sonarr", {"name": "EpisodeSearch", "episodeIds": [eps[1]["id"]]}) in fakes.arr.commands
    assert [f["relativePath"] for f in fakes.arr.episode_files[show["id"]]] == ["S01E01.mkv", "S01E03.mkv"]
    report = problems(teen)[0]
    assert (report["episodes"], report["where"]) == ([2], "Season 1, episode 2")
    taken = better(teen, body | {"episodes": [1, 2]}, 409)
    assert taken["detail"] == "A better copy of Breaking Bad has already been asked for."
    fakes.arr.give_episodes(show, 2, 2, files=False)
    assert better(teen, body | {"season": 2, "episodes": [1]}, 422)["detail"] == (
        "Episode 1 isn't on the server, so there's nothing to replace."
    )
    assert (
        better(teen, body | {"season": 2}, 404)["detail"] == "Season 2 has nothing on the server to replace."
    )

    # Another episode's download isn't this one's.
    fakes.arr.queue = [
        {
            "app": "sonarr",
            "seriesId": show["id"],
            "seasonNumber": 1,
            "episodeId": eps[0]["id"],
            "episode": {"id": eps[0]["id"], "seasonNumber": 1, "episodeNumber": 1},
            "size": 10,
            "sizeleft": 5,
            "trackedDownloadState": "downloading",
        }
    ]
    check(ready)
    assert teen.get(f"/api/requests/{req['id']}").json()["badge"]["stage"] == "searching"

    fakes.arr.queue = []
    e = fakes.arr.episodes[show["id"]][1]
    e.update(hasFile=True, episodeFileId=e["id"] + 50)
    fakes.arr.episode_files[show["id"]].append(
        {"id": e["id"] + 50, "relativePath": "new.mkv", "dateAdded": now()}
    )
    check(ready)
    assert teen.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    assert inbox(teen)[0] == "New copy ready: Breaking Bad, S1: E2"


def test_a_whole_season_means_every_episode_there(app, ready, fakes):
    show = fakes.arr.have_show(81189, {1: True})
    fakes.arr.give_episodes(show, 1, 2)
    req = better(ready, {"kind": "tv", "tvdb_id": 81189, "season": 1, "reason": "quality"})
    assert req["status"] == "approved", "admins approve their own"
    assert req["episodes"] == [{"season": 1, "episodes": [1, 2]}]
    assert fakes.arr.episode_files[show["id"]] == []
    nothing = better(ready, {"kind": "tv", "tvdb_id": 121361, "season": 1, "reason": "quality"}, 404)
    assert nothing["detail"] == "That isn't on the server, so there's nothing to replace."


def test_nothing_to_replace(app, ready, fakes):
    fakes.arr.have_movie(604, has_file=False)
    kid = person(app, ready)
    for tmdb in (603, 604):
        r = better(kid, {"kind": "movie", "tmdb_id": tmdb, "reason": "quality"}, 404)
        assert r["detail"] == "That isn't on the server, so there's nothing to replace."
    assert better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "other"}, 422)["detail"] == (
        "Say a few words about what's wrong."
    )
    assert kid.post("/api/requests/better", json={"kind": "book", "reason": "quality"}).status_code == 422
    assert problems(kid) == [] and kid.get("/api/requests/better").json()["used"] == 0


def test_how_many_a_day(app, ready, fakes):
    for tmdb in (603, 604, 605):
        fakes.arr.have_movie(tmdb)
    r = ready.put("/api/settings/limits", json={"days": 7, "defaults": {}, "better_per_day": 1})
    assert r.status_code == 200 and r.json()["better_per_day"] == 1
    kid = person(app, ready)
    better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "quality"})
    no = better(kid, {"kind": "movie", "tmdb_id": 604, "reason": "quality"}, 429)
    assert no["detail"].startswith("You've asked for your 1 better copy for today. You can ask again ")
    assert kid.get("/api/requests/better").json()["left"] == 0
    better(ready, {"kind": "movie", "tmdb_id": 604, "reason": "quality"})
    better(ready, {"kind": "movie", "tmdb_id": 605, "reason": "quality"})
    assert ready.get("/api/requests/better").json()["left"] is None, "admins have no limit"

    ready.put("/api/settings/limits", json={"days": 7, "defaults": {}, "better_per_day": 0})
    sis = person(app, ready, "sis")
    off = better(sis, {"kind": "movie", "tmdb_id": 605, "reason": "quality"}, 403)
    assert off["detail"] == "Asking for better copies is turned off. Report a problem instead."
    # Leaving it out of a save keeps it.
    ready.put("/api/settings/limits", json={"days": 7, "defaults": {}})
    assert ready.get("/api/settings/limits").json()["better_per_day"] == 0


def test_better_copies_use_none_of_the_request_limit(app, ready, fakes):
    german_matrix(fakes)
    kid = person(app, ready, limits={"movie": 1})
    better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "audio"})
    movies = next(x for x in kid.get("/api/requests/limits").json() if x["kind"] == "movie")
    assert movies["used"] == 0
    assert kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 604}).status_code == 201


def test_declining_or_cancelling_closes_the_report(app, ready, fakes):
    german_matrix(fakes)
    fakes.arr.have_movie(604)
    kid = person(app, ready)
    one = better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "audio"})
    two = better(kid, {"kind": "movie", "tmdb_id": 604, "reason": "quality"})
    r = ready.post(f"/api/requests/{one['id']}/decline", json={"reason": "That's the only copy there is."})
    assert r.status_code == 200, r.text
    assert "Declined: a better copy of The Matrix (1999)" in inbox(kid)
    assert kid.delete(f"/api/requests/{two['id']}").status_code == 204
    closed = {p["title"]: (p["status"], p["answer"]) for p in problems(kid)}
    assert closed == {
        "The Matrix": ("wontfix", "That's the only copy there is."),
        "The Matrix Reloaded": ("wontfix", "The better copy was cancelled."),
    }
    assert ready.get(f"/api/requests/{one['id']}/edit").status_code in (403, 409)
    # Declined ones still count toward the day, so asking again and again
    # can't get round it.
    assert kid.get("/api/requests/better").json()["used"] == 1


def test_nothing_found_after_an_hour_says_so_once(app, ready, fakes):
    german_matrix(fakes)
    kid = person(app, ready, auto_approve_kinds=["movie"])
    req = better(kid, {"kind": "movie", "tmdb_id": 603, "reason": "audio"})
    assert req["status"] == "approved"
    check(ready)
    assert inbox(kid) == []
    with SessionLocal() as db:
        db.get(MediaRequest, req["id"]).sent_at = utcnow() - timedelta(hours=2)
        db.commit()
    check(ready)
    check(ready)
    assert inbox(kid) == ["Nothing found yet: The Matrix (1999)"]
    history = problems(ready)[0]["history"]
    assert history[-1]["note"] == "Nothing found yet. Radarr keeps looking."


def test_webhooks_and_alert_choices_know_the_new_alerts(app, ready, fakes):
    events = [e["event"] for e in ready.get("/api/settings/webhooks").json()["events"]]
    assert {"better_new", "better_ready"} <= set(events)
    kid = person(app, ready)
    mine = [c["event"] for c in kid.get("/api/account/alerts").json()["choices"]]
    assert "better_ready" in mine and "better_new" not in mine
