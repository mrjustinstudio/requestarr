"""Episode requests: a season's episodes with their own badges, and asking
for single episodes (picked, missing this season, all missing), which
Sonarr watches and searches for one by one (services/episodes.py)."""

import httpx
import pytest

from requestarr.services import catalog, config, tracking

from .fake_apps import FakeApps
from .fake_arr import FakeArr
from .fake_tmdb import TMDB_KEY, FakeTmdb
from .test_tracking import check, person
from .test_tracking import ready as tracking_ready  # noqa: F401  (fixture)

BB = 81189  # Breaking Bad's TVDB number
BB_TMDB = 1396


class Fakes:
    def __init__(self):
        self.arr = FakeArr()
        self.apps = FakeApps()
        self.tmdb = FakeTmdb()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in ("radarr.test", "sonarr.test"):
            return self.arr.handle(request)
        if request.url.host == "api.themoviedb.org":
            return self.tmdb.handle(request)
        return self.apps.handle(request)


@pytest.fixture
def fakes(monkeypatch):
    f = Fakes()
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(f.handle))
    catalog.clear_caches()
    tracking._last.clear()
    return f


@pytest.fixture
def ready(tracking_ready):  # noqa: F811
    r = tracking_ready.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    return tracking_ready


def season(client, n=1, code=200, **params):
    r = client.get(f"/api/title/tvdb/{BB}/season/{n}", params=params)
    assert r.status_code == code, r.text
    return r.json()


def ask(client, body, code=201):
    r = client.post("/api/requests", json={"kind": "tv", "tvdb_id": BB, **body})
    assert r.status_code == code, r.text
    return r.json()


def approve(admin, req):
    r = admin.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    return r.json()


def badges(page) -> dict[int, str]:
    return {e["episode"]: e["badge"]["stage"] for e in page["episodes"]}


def inbox(client) -> list[str]:
    return [a["title"] for a in client.get("/api/alerts").json()["alerts"]]


def ep_id(show, season_no, n):
    return show["id"] * 1000 + season_no * 100 + n


def breaking_bad(fakes):
    """In Sonarr: season 1 has 7 episodes. 1-3 are there, 4 is downloading,
    5 is watched (Sonarr looks for it), 6 is out but nobody wants it, and 7
    isn't out yet. Season 2 is all there."""
    show = fakes.arr.have_show(BB, {2: True})
    fakes.arr.give_episodes(show, 1, 7, files=False, monitored=False)
    fakes.arr.give_episodes(show, 2, 3)
    eps = {e["episodeNumber"]: e for e in fakes.arr.episodes[show["id"]] if e["seasonNumber"] == 1}
    for n in (1, 2, 3):
        eps[n].update(hasFile=True, monitored=True)
    eps[5]["monitored"] = True
    eps[7]["airDateUtc"] = "2099-01-01T02:00:00Z"
    fakes.arr.queue.append(
        {
            "app": "sonarr",
            "seriesId": show["id"],
            "seasonNumber": 1,
            "episodeId": ep_id(show, 1, 4),
            "size": 100,
            "sizeleft": 25,
            "timeleft": "00:10:00",
            "status": "downloading",
        }
    )
    return show


def sonarr_calls(fakes, method, path):
    return [b for a, m, p, b in fakes.arr.calls if a == "sonarr" and m == method and p == path]


# --- a season's episodes ------------------------------------------------------------


def test_a_season_shows_each_episode_with_its_own_badge(app, ready, fakes):
    breaking_bad(fakes)
    kid = person(app, ready)
    page = season(kid)
    assert page["in_library"] is True
    assert badges(page) == {
        1: "available",
        2: "available",
        3: "available",
        4: "downloading",
        5: "searching",
        6: "missing",
        7: "unreleased",
    }
    by_n = {e["episode"]: e for e in page["episodes"]}
    assert by_n[1]["title"] == "Episode 1" and by_n[1]["air_date"] == "2020-01-01"
    assert by_n[4]["badge"]["percent"] == 75
    assert by_n[7]["badge"]["release"] == "2099-01-01"
    assert [n for n, e in by_n.items() if e["free"]] == [4, 5, 6, 7]
    # Out, not on the server and nobody asked: 4, 5 and 6.
    assert page["missing"] == 3


def test_a_show_sonarr_lacks_lists_its_episodes_from_tmdb(app, ready, fakes):
    fakes.tmdb.unaired.add((BB_TMDB, 3, 13))
    kid = person(app, ready)
    page = season(kid, 3)
    assert page["in_library"] is False
    assert len(page["episodes"]) == 13
    assert page["episodes"][0]["title"] == "Chapter 1"
    assert set(badges(page).values()) == {"missing", "unreleased"}
    assert badges(page)[13] == "unreleased"
    assert page["missing"] == 12
    # The TMDB number saves looking it up.
    assert season(kid, 3, tmdb_id=BB_TMDB)["missing"] == 12
    assert season(kid, 9, code=404)["detail"] == "TMDB doesn't list that season."


# --- asking for episodes ------------------------------------------------------------


def test_picked_episodes_wait_for_approval_then_only_they_are_watched_and_searched(app, ready, fakes):
    show = breaking_bad(fakes)
    kid = person(app, ready)
    req = ask(kid, {"episodes": {"1": [6]}})
    assert req["status"] == "pending"
    assert req["seasons"] == [1]
    assert req["episodes"] == [{"season": 1, "episodes": [6]}]
    assert req["episodes_missing"] is False
    assert "New request: Breaking Bad, S1: E6" in inbox(ready)
    page = season(kid)
    six = next(e for e in page["episodes"] if e["episode"] == 6)
    assert (six["badge"]["stage"], six["mine"], six["free"]) == ("pending", True, False)
    assert page["missing"] == 2
    assert not sonarr_calls(fakes, "PUT", "/episode/monitor"), "nothing happens before approval"

    approve(ready, req)
    assert not sonarr_calls(fakes, "POST", "/series"), "Sonarr has the show already"
    assert sonarr_calls(fakes, "PUT", "/episode/monitor") == [
        {"episodeIds": [ep_id(show, 1, 6)], "monitored": True}
    ]
    assert ("sonarr", {"name": "EpisodeSearch", "episodeIds": [ep_id(show, 1, 6)]}) in fakes.arr.commands
    assert not [c for a, c in fakes.arr.commands if c["name"] == "SeasonSearch"]
    assert badges(season(kid))[6] == "searching"


def test_missing_this_season_asks_for_every_aired_episode_without_a_file(app, ready, fakes):
    show = breaking_bad(fakes)
    kid = person(app, ready)
    req = ask(kid, {"missing": 1})
    assert req["episodes"] == [{"season": 1, "episodes": [4, 5, 6]}]
    assert req["episodes_missing"] is True
    assert "New request: Breaking Bad, S1: 3 missing episodes" in inbox(ready)
    approve(ready, req)
    ids = [ep_id(show, 1, n) for n in (4, 5, 6)]
    assert sonarr_calls(fakes, "PUT", "/episode/monitor")[-1]["episodeIds"] == ids
    assert ("sonarr", {"name": "EpisodeSearch", "episodeIds": ids}) in fakes.arr.commands

    # Nothing left to ask for: everything out is on the server or asked for.
    assert (
        ask(kid, {"missing": 2}, 400)["detail"]
        == "Every episode of season 2 that's out is on the server already."
    )


def test_all_missing_episodes_adds_a_new_show_with_only_those_watched(app, ready, fakes):
    fakes.tmdb.unaired.add((BB_TMDB, 3, 13))
    fakes.arr.episodes_on_add[BB] = {1: 7, 2: 13, 3: 13}
    req = ask(ready, {"missing": "all"})  # an admin's: approved at once
    assert req["status"] == "approved"
    assert req["seasons"] == [1, 2, 3]
    assert req["episodes"] == [
        {"season": 1, "episodes": list(range(1, 8))},
        {"season": 2, "episodes": list(range(1, 14))},
        {"season": 3, "episodes": list(range(1, 13))},
    ]
    added = sonarr_calls(fakes, "POST", "/series")[0]
    assert added["addOptions"]["monitor"] == "none"
    assert added["addOptions"]["searchForMissingEpisodes"] is False
    assert not any(s["monitored"] for s in added["seasons"])
    watched = sonarr_calls(fakes, "PUT", "/episode/monitor")[0]["episodeIds"]
    assert len(watched) == 32
    show = next(iter(fakes.arr.sonarr_library.values()))
    assert ep_id(show, 3, 13) not in watched and ep_id(show, 0, 1) not in watched
    search = [c for a, c in fakes.arr.commands if c["name"] == "EpisodeSearch"]
    assert len(search) == 1 and len(search[0]["episodeIds"]) == 32


def test_episodes_sonarr_lists_late_are_watched_on_the_next_check(app, ready, fakes):
    req = ask(ready, {"episodes": {"1": [2, 3]}})
    assert req["status"] == "approved"
    assert not sonarr_calls(fakes, "PUT", "/episode/monitor"), "Sonarr has no episodes for it yet"
    show = next(iter(fakes.arr.sonarr_library.values()))
    fakes.arr.give_episodes(show, 1, 7, files=False, monitored=False)
    check(ready)
    ids = [ep_id(show, 1, 2), ep_id(show, 1, 3)]
    assert sonarr_calls(fakes, "PUT", "/episode/monitor") == [{"episodeIds": ids, "monitored": True}]
    assert ("sonarr", {"name": "EpisodeSearch", "episodeIds": ids}) in fakes.arr.commands
    # Once: watched now, so the next check leaves them be.
    check(ready)
    assert len(sonarr_calls(fakes, "PUT", "/episode/monitor")) == 1


def test_episodes_someone_asked_for_are_joined_not_asked_twice(app, ready, fakes):
    breaking_bad(fakes)
    kid = person(app, ready)
    teen = person(app, ready, "teen")
    first = ask(kid, {"episodes": {"1": [6]}})
    # Only 6, which kid asked for: teen joins kid's request.
    joined = ask(teen, {"episodes": {"1": [6]}})
    assert joined["id"] == first["id"]
    # 4, 5 and 6: a new request for 4 and 5, and teen follows kid's for 6.
    second = ask(teen, {"missing": 1})
    assert second["episodes"] == [{"season": 1, "episodes": [4, 5]}]
    page = season(teen)
    assert all(e["mine"] for e in page["episodes"] if e["episode"] in (4, 5, 6))


def test_a_whole_season_is_not_swallowed_by_a_request_for_some_episodes(app, ready, fakes):
    breaking_bad(fakes)
    kid = person(app, ready)
    teen = person(app, ready, "teen")
    ask(kid, {"episodes": {"1": [6]}})
    whole = ask(teen, {"seasons": [1]})
    assert whole["seasons"] == [1] and whole["episodes"] == []
    # An episode of a season someone asked for whole joins that request.
    kid_again = ask(kid, {"episodes": {"1": [5]}})
    assert kid_again["id"] == whole["id"]


def test_picking_episodes_that_are_there_or_do_not_exist(app, ready, fakes):
    breaking_bad(fakes)
    kid = person(app, ready)
    assert ask(kid, {"episodes": {"1": [2]}}, 400)["detail"] == (
        "Season 1, episode 2 of Breaking Bad is already on the server."
    )
    assert ask(kid, {"episodes": {"1": [40]}}, 422)["detail"] == "Season 1 of Breaking Bad has no episode 40."
    assert ask(kid, {"missing": 9}, 422)["detail"] == "Breaking Bad has no season 9."
    assert ask(kid, {"episodes": {}}, 422)


def test_each_season_of_episodes_counts_toward_the_tv_limit(app, ready, fakes):
    show = breaking_bad(fakes)
    fakes.arr.give_episodes(show, 3, 4, files=False, monitored=False)
    r = ready.put("/api/settings/limits", json={"days": 7, "defaults": {"tv": 2}})
    assert r.status_code == 200, r.text
    kid = person(app, ready)
    req = ask(kid, {"episodes": {"1": [6], "3": [1, 2]}})
    tv = next(x for x in kid.get("/api/requests/limits").json() if x["kind"] == "tv")
    assert tv["used"] == 2
    assert req["seasons"] == [1, 3]
    assert "used your 2 TV seasons" in ask(kid, {"episodes": {"3": [3]}}, 429)["detail"]


def test_a_waiting_episode_request_can_change_its_episodes(app, ready, fakes):
    breaking_bad(fakes)
    kid = person(app, ready)
    teen = person(app, ready, "teen")
    req = ask(kid, {"missing": 1})
    other = ask(teen, {"episodes": {"1": [7]}})
    assert other["status"] == "pending"

    choices = kid.get(f"/api/requests/{req['id']}/edit").json()
    assert choices["seasons"] is None
    rows = {e["episode"]: e for e in choices["episodes"][0]["episodes"]}
    assert [n for n, e in rows.items() if e["chosen"]] == [4, 5, 6]
    assert [n for n, e in rows.items() if e["free"]] == [4, 5, 6], "1-3 are there, teen asked for 7"

    r = kid.patch(f"/api/requests/{req['id']}", json={"episodes": {"1": [5]}})
    assert r.status_code == 200, r.text
    assert r.json()["episodes"] == [{"season": 1, "episodes": [5]}]
    assert r.json()["episodes_missing"] is False, "picked by hand now"
    assert badges(season(kid))[6] == "missing"

    for body, code, words in (
        ({"episodes": {"1": [7]}}, 409, "someone else asked for it"),
        ({"episodes": {"1": [2]}}, 409, "on the server"),
        ({"episodes": {"2": [1]}}, 422, "Season 2 isn't in this request"),
        ({"seasons": [1, 2]}, 422, "change its episodes instead"),
    ):
        r = kid.patch(f"/api/requests/{req['id']}", json=body)
        assert r.status_code == code, r.text
        assert words in r.json()["detail"]


# --- following them -----------------------------------------------------------------


def test_an_episode_request_is_ready_when_every_episode_has_its_file(app, ready, fakes):
    show = breaking_bad(fakes)
    fakes.arr.queue.clear()
    kid = person(app, ready)
    req = approve(ready, ask(kid, {"episodes": {"1": [5, 6]}}))
    check(ready)
    mine = kid.get(f"/api/requests/{req['id']}").json()
    assert (mine["status"], mine["badge"]["stage"]) == ("approved", "searching")

    # One is downloading: only its own queue item counts.
    fakes.arr.queue.append(
        {
            "app": "sonarr",
            "seriesId": show["id"],
            "seasonNumber": 1,
            "episodeId": ep_id(show, 1, 4),
            "size": 10,
        }
    )
    fakes.arr.queue.append(
        {
            "app": "sonarr",
            "seriesId": show["id"],
            "seasonNumber": 1,
            "episodeId": ep_id(show, 1, 5),
            "size": 100,
            "sizeleft": 50,
            "timeleft": "00:05:00",
            "status": "downloading",
        }
    )
    check(ready)
    mine = kid.get(f"/api/requests/{req['id']}").json()
    assert (mine["status"], mine["badge"]["stage"]) == ("downloading", "downloading")
    assert mine["badge"]["episode"] == [1, 2]

    fakes.arr.queue.clear()
    eps = {e["episodeNumber"]: e for e in fakes.arr.episodes[show["id"]] if e["seasonNumber"] == 1}
    eps[5]["hasFile"] = True
    check(ready)
    mine = kid.get(f"/api/requests/{req['id']}").json()
    assert (mine["badge"]["stage"], mine["badge"]["note"]) == ("partial", "1 of 2 episodes")

    eps[6]["hasFile"] = True
    check(ready)
    assert kid.get(f"/api/requests/{req['id']}").json()["status"] == "available"


def test_an_episode_request_for_episodes_not_out_yet_says_when(app, ready, fakes):
    show = breaking_bad(fakes)
    kid = person(app, ready)
    req = approve(ready, ask(kid, {"episodes": {"1": [7]}}))
    assert sonarr_calls(fakes, "PUT", "/episode/monitor")[-1]["episodeIds"] == [ep_id(show, 1, 7)]
    assert not [c for a, c in fakes.arr.commands if c["name"] == "EpisodeSearch"], "nothing to search for yet"
    check(ready)
    badge = kid.get(f"/api/requests/{req['id']}").json()["badge"]
    assert (badge["stage"], badge["release"]) == ("unreleased", "2099-01-01")
