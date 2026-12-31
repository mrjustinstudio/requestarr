"""No longer needed and Ready to free up (services/freeing.py): anyone says
a movie, show or season on the server can go; an admin frees it (Radarr or
Sonarr unmonitor it, then delete its files) or keeps it. Radarr, Sonarr and
TMDB are fakes."""

import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from requestarr.db import SessionLocal
from requestarr.models import KIND_MOVIE, KIND_TV, Alert, FreeUp, FreeUpAsk, MediaRequest, Watch, utcnow
from requestarr.services import discover, freeing

from . import test_titles
from .conftest import make_user, sign_in
from .test_saving_twice import at_once

fakes = test_titles.fakes
ready = test_titles.ready
page = test_titles.page


def person(app, admin, name="kid"):
    make_user(admin, name, f"{name} password 1", must_change_password=False)
    return sign_in(app, name, f"{name} password 1")


def requested(kid, body, status="available") -> int:
    """A request of kid's, as it stands once it's there."""
    r = kid.post("/api/requests", json=body)
    assert r.status_code in (200, 201), r.text
    rid = r.json()["id"]
    with SessionLocal() as db:
        db.get(MediaRequest, rid).status = status
        db.commit()
    return rid


def movie_on_server(fakes, tmdb_id=603, size=4_000_000_000):
    m = next((m for m in fakes.arr.radarr_library.values() if m["tmdbId"] == tmdb_id), None)
    m = m or fakes.arr.have_movie(tmdb_id, has_file=False)
    fakes.arr.give_movie_file(m, "Movie.mkv")
    m["sizeOnDisk"] = size
    discover.clear_caches()
    return m


def show_on_server(fakes, seasons=(1, 2)):
    show = next((s for s in fakes.arr.sonarr_library.values() if s["tvdbId"] == 81189), None)
    show = show or fakes.arr.have_show(81189, {})
    for s in show["seasons"]:
        n = s["seasonNumber"]
        if n in seasons:
            s["monitored"] = True
            s["statistics"] = {"totalEpisodeCount": 3, "episodeFileCount": 3, "percentOfEpisodes": 100.0,
                               "sizeOnDisk": 3_000_000}  # fmt: skip
            fakes.arr.give_episodes(show, n, 3)
    show["statistics"] = {"episodeFileCount": 3 * len(seasons), "sizeOnDisk": 3_000_000 * len(seasons)}
    discover.clear_caches()
    return show


def watched(user_id, kind, item, *, season=0, episode=0, finished=True, days=40, progress=100):
    with SessionLocal() as db:
        db.add(Watch(user_id=user_id, media_kind=kind, item=item, season=season, episode=episode,
                     finished=finished, progress=progress, watched_at=utcnow() - timedelta(days=days),
                     tmdb_id=603 if kind == KIND_MOVIE else 1396,
                     tvdb_id=81189 if kind == KIND_TV else None))  # fmt: skip
        db.commit()


def mark(client, body, code=201) -> dict:
    r = client.post("/api/free-ups", json=body)
    assert r.status_code == code, r.text
    return r.json()


def status_of(rid) -> str:
    with SessionLocal() as db:
        return db.get(MediaRequest, rid).status


def listed(admin) -> dict:
    r = admin.get("/api/free-ups")
    assert r.status_code == 200, r.text
    return r.json()


def alerts_for(user_id) -> list[str]:
    with SessionLocal() as db:
        return [a.title for a in db.query(Alert).filter(Alert.user_id == user_id).order_by(Alert.id)]


# --- saying it's no longer needed -------------------------------------------------------


def test_a_movie_on_the_server_can_be_marked_and_unmarked(app, ready, fakes):
    kid = person(app, ready)
    rid = requested(kid, {"kind": "movie", "tmdb_id": 603})
    movie_on_server(fakes)
    assert page(kid, "movie", 603)["free_up"] == {"can": True, "mine": None}
    mine = [r for r in kid.get("/api/requests/mine").json()["requests"] if r["id"] == rid][0]
    assert mine["free_up"] == {"can": True, "mine": None}

    got = mark(kid, {"kind": "movie", "tmdb_id": 603})
    assert got["label"] == "The Matrix (1999)"
    assert page(kid, "movie", 603)["free_up"]["mine"] == got["id"]
    # Saying it twice changes nothing; the admins heard once.
    assert mark(kid, {"kind": "movie", "tmdb_id": 603})["id"] == got["id"]
    assert alerts_for(1).count("No longer needed: The Matrix (1999)") == 1

    entry = listed(ready)["waiting"][0]
    assert entry["size"] == 4_000_000_000 and entry["requested_by"] == ["kid"]
    assert [a["name"] for a in entry["asked_by"]] == ["kid"]

    assert kid.delete(f"/api/free-ups/{got['id']}/mine").status_code == 204
    assert listed(ready)["waiting"] == []
    assert page(kid, "movie", 603)["free_up"]["mine"] is None
    assert status_of(rid) == "available"


def test_two_people_saying_it_at_once_share_one_free_up(app, ready, fakes, monkeypatch):
    """They take turns (saving.Turns): the second joins the first one's."""
    kid, sam = person(app, ready), person(app, ready, "sam")
    movie_on_server(fakes)
    real = freeing._on_server

    def slow(*args, **kwargs):  # without turns, both would look before either saved one
        out = real(*args, **kwargs)
        time.sleep(0.3)
        return out

    monkeypatch.setattr(freeing, "_on_server", slow)
    body = {"kind": "movie", "tmdb_id": 603}
    out = at_once(lambda: kid.post("/api/free-ups", json=body), lambda: sam.post("/api/free-ups", json=body))
    assert [r.status_code for r in out] == [201, 201], [r.text for r in out]
    assert out[0].json()["id"] == out[1].json()["id"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(FreeUp.id))) == 1
        assert db.scalar(select(func.count(FreeUpAsk.id))) == 2


def test_only_what_is_on_the_server_can_be_marked(app, ready, fakes):
    kid = person(app, ready)
    mark(kid, {"kind": "movie", "tmdb_id": 604}, 409)
    movie_on_server(fakes)
    mark(kid, {"kind": "movie", "tmdb_id": 603, "season": 1}, 400)
    show_on_server(fakes, seasons=(1,))
    mark(kid, {"kind": "tv", "tvdb_id": 81189, "season": 2}, 409)
    assert (
        mark(kid, {"kind": "tv", "tvdb_id": 81189, "season": 1})["label"] == "Breaking Bad (2008), Season 1"
    )
    tv = page(kid, "tv", 1396)
    by_number = {s["number"]: s["free_up"] for s in tv["seasons"]}
    assert by_number[1]["can"] and by_number[1]["mine"] and not by_number[2]["can"]
    assert tv["free_up"] == {"can": True, "mine": None}


def test_only_admins_see_and_decide_the_list(app, ready, fakes):
    kid = person(app, ready)
    movie_on_server(fakes)
    row = mark(kid, {"kind": "movie", "tmdb_id": 603})
    assert kid.get("/api/free-ups").status_code == 403
    assert kid.post(f"/api/free-ups/{row['id']}/free").status_code == 403
    assert kid.put("/api/free-ups/settings", json={"suggest": False}).status_code == 403


# --- freeing up ------------------------------------------------------------------------


def test_freeing_a_movie_unmonitors_then_deletes_and_ends_requests(app, ready, fakes):
    kid = person(app, ready)
    rid = requested(kid, {"kind": "movie", "tmdb_id": 603})
    m = movie_on_server(fakes)
    row = mark(kid, {"kind": "movie", "tmdb_id": 603})
    fakes.arr.calls.clear()
    r = ready.post(f"/api/free-ups/{row['id']}/free")
    assert r.status_code == 200, r.text
    assert r.json() == {"id": row["id"], "status": "freed", "size": 4_000_000_000}
    order = [(method, path) for app_, method, path, _ in fakes.arr.calls if method in ("PUT", "DELETE")]
    assert order == [("PUT", f"/movie/{m['id']}"), ("DELETE", f"/moviefile/{m['id'] * 100}")]
    now = fakes.arr.radarr_library[m["id"]]
    assert now["monitored"] is False and not now["hasFile"]
    assert status_of(rid) == "freed"
    assert "Freed up: The Matrix (1999)" in alerts_for(2)
    done = listed(ready)
    assert done["waiting"] == [] and done["done"][0]["status"] == "freed" and done["done"][0]["by"] == "Boss"
    # Gone from the server, so it can be asked for again.
    discover.clear_caches()
    assert page(kid, "movie", 603)["state"] == "none"
    again = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603})
    assert again.status_code == 201, again.text


def test_freeing_one_season_leaves_the_rest(app, ready, fakes):
    kid = person(app, ready)
    one = requested(kid, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    two = requested(kid, {"kind": "tv", "tvdb_id": 81189, "seasons": [2]})
    show = show_on_server(fakes, seasons=(1, 2))
    row = mark(kid, {"kind": "tv", "tvdb_id": 81189, "season": 1})
    assert listed(ready)["waiting"][0]["size"] == 3_000_000
    r = ready.post(f"/api/free-ups/{row['id']}/free")
    assert r.status_code == 200, r.text
    seasons = {s["seasonNumber"]: s["monitored"] for s in fakes.arr.sonarr_library[show["id"]]["seasons"]}
    assert seasons[1] is False and seasons[2] is True
    eps = fakes.arr.episodes[show["id"]]
    assert {e["seasonNumber"] for e in eps if not e["monitored"]} == {1}
    assert {f["seasonNumber"] for f in fakes.arr.episode_files[show["id"]]} == {2}
    assert (status_of(one), status_of(two)) == ("freed", "available")


def test_a_whole_show_with_an_older_sonarr_deletes_file_by_file(app, ready, fakes):
    kid = person(app, ready)
    rid = requested(kid, {"kind": "tv", "tvdb_id": 81189, "seasons": [1, 2]})
    show = show_on_server(fakes, seasons=(1, 2))
    fakes.arr.no_bulk_delete = True
    row = mark(kid, {"kind": "tv", "tvdb_id": 81189})
    assert ready.post(f"/api/free-ups/{row['id']}/free").status_code == 200
    assert fakes.arr.episode_files[show["id"]] == []
    assert fakes.arr.sonarr_library[show["id"]]["monitored"] is False
    deletes = [p for a, m, p, _ in fakes.arr.calls if m == "DELETE"]
    assert deletes[0] == "/episodefile/bulk" and len(deletes) == 7
    assert status_of(rid) == "freed"


def test_keeping_takes_it_off_the_list(app, ready, fakes):
    kid = person(app, ready)
    m = movie_on_server(fakes)
    row = mark(kid, {"kind": "movie", "tmdb_id": 603})
    r = ready.post(f"/api/free-ups/{row['id']}/keep")
    assert r.status_code == 200 and r.json()["status"] == "kept"
    assert listed(ready)["waiting"] == [] and fakes.arr.radarr_library[m["id"]]["hasFile"]
    assert ready.post(f"/api/free-ups/{row['id']}/free").status_code == 409


def test_when_radarr_says_no_it_stays_waiting(app, ready, fakes):
    kid = person(app, ready)
    m = movie_on_server(fakes)
    row = mark(kid, {"kind": "movie", "tmdb_id": 603})
    fakes.arr.radarr_library.pop(m["id"])
    r = ready.post(f"/api/free-ups/{row['id']}/free")
    assert r.status_code == 502
    entry = listed(ready)["waiting"][0]
    assert "doesn't have that movie" in entry["error"]


def test_the_list_warns_when_a_recycling_bin_isnt_set(ready, fakes):
    assert listed(ready)["warnings"] == []
    fakes.arr.recycle_bin["sonarr"] = ""
    (warning,) = listed(ready)["warnings"]
    assert warning.startswith("Sonarr's Recycling Bin isn't set")


def test_who_watched_shows_on_the_list(app, ready, fakes):
    kid = person(app, ready)
    person(app, ready, "sam")
    requested(kid, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    show_on_server(fakes, seasons=(1,))
    for e in (1, 2, 3):
        watched(2, KIND_TV, "tvdb:81189", season=1, episode=e)
    watched(3, KIND_TV, "tvdb:81189", season=1, episode=1, finished=False, progress=30, days=1)
    mark(kid, {"kind": "tv", "tvdb_id": 81189, "season": 1})
    seen = {w["name"]: (w["state"], w["episodes"], w["of"]) for w in listed(ready)["waiting"][0]["watched"]}
    assert seen == {"kid": ("watched", 3, 3), "sam": ("partway", 0, 3)}


# --- suggestions -----------------------------------------------------------------------


def test_suggests_what_only_its_one_asker_watched_long_ago(app, ready, fakes):
    kid = person(app, ready)
    requested(kid, {"kind": "movie", "tmdb_id": 603})
    movie_on_server(fakes)
    watched(2, KIND_MOVIE, "tmdb:603")
    (s,) = listed(ready)["suggested"]
    assert (s["title"], s["suggested"], s["size"], s["requested_by"]) == (
        "The Matrix",
        True,
        4_000_000_000,
        ["kid"],
    )
    # Turned off: none.
    assert ready.put("/api/free-ups/settings", json={"suggest": False}).json() == {"suggest": False}
    assert listed(ready)["suggested"] == [] and listed(ready)["suggest"] is False


@pytest.mark.parametrize("why", ["recent", "someone else", "partway"])
def test_doesnt_suggest_what_others_watch_or_was_watched_lately(app, ready, fakes, why):
    kid = person(app, ready)
    person(app, ready, "sam")
    requested(kid, {"kind": "movie", "tmdb_id": 603})
    movie_on_server(fakes)
    watched(2, KIND_MOVIE, "tmdb:603", days=10 if why == "recent" else 40)
    if why == "someone else":
        watched(3, KIND_MOVIE, "tmdb:603")
    if why == "partway":
        with SessionLocal() as db:
            db.query(Watch).update({"finished": False, "progress": 50})
            db.commit()
    assert listed(ready)["suggested"] == []


def test_a_suggestion_can_be_freed_or_kept(app, ready, fakes):
    kid = person(app, ready)
    rid = requested(kid, {"kind": "movie", "tmdb_id": 603})
    movie_on_server(fakes)
    watched(2, KIND_MOVIE, "tmdb:603")
    r = ready.post("/api/free-ups/suggested", json={"kind": "movie", "tmdb_id": 603, "action": "keep"})
    assert r.status_code == 200 and r.json()["status"] == "kept"
    assert listed(ready)["suggested"] == []
    with SessionLocal() as db:
        db.query(freeing.FreeUp).delete()
        db.commit()
    r = ready.post("/api/free-ups/suggested", json={"kind": "movie", "tmdb_id": 603, "action": "free"})
    assert r.status_code == 200 and r.json()["status"] == "freed"
    assert status_of(rid) == "freed"
