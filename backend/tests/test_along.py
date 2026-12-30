"""Watch as you go (services/along.py): a long show downloads a season or so
ahead of its requester's Plex watching. Sonarr is a fake; watch history is
put straight in the database, as the Plex reader would."""

from datetime import timedelta

import pytest

from requestarr.db import SessionLocal
from requestarr.models import KIND_TV, MEDIA_PLEX, FreeUp, MediaLink, MediaRequest, Watch, WatchAlong, utcnow
from requestarr.services import along

from . import test_tracking
from .conftest import make_user

fakes = test_tracking.fakes
ready = test_tracking.ready
arr_id = test_tracking.arr_id

LAW = 72368


@pytest.fixture
def plex_ok(monkeypatch):
    """Watch history is read from Plex, and every profile is linked."""
    monkeypatch.setattr(along, "available", lambda db, user: user is not None)


def ask(client, code=201, **body):
    r = client.post("/api/requests", json={"kind": "tv", "tvdb_id": LAW, "seasons": [], "along": True} | body)
    assert r.status_code == code, r.text
    return r.json()


def show(fakes, req) -> dict:
    return fakes.arr.sonarr_library[arr_id(req["id"])]


def files(fakes, req, have: dict[int, int], each: int = 3) -> None:
    """Sonarr has ``have[n]`` of ``each`` episodes of season n."""
    s = show(fakes, req)
    for season in s["seasons"]:
        n = season["seasonNumber"]
        got = have.get(n, 0)
        season["statistics"] = {"totalEpisodeCount": each, "episodeFileCount": got,
                                "percentOfEpisodes": 100.0 * got / each, "sizeOnDisk": got * 1_000_000}  # fmt: skip
        if got:
            fakes.arr.give_episodes(s, n, got)


def watched(user_id, season, episodes=range(1, 4), *, days=1, finished=True):
    with SessionLocal() as db:
        for e in episodes:
            db.add(Watch(user_id=user_id, media_kind=KIND_TV, item=f"tvdb:{LAW}", tvdb_id=LAW, season=season,
                         episode=e, finished=finished, progress=100 if finished else 40,
                         watched_at=utcnow() - timedelta(days=days)))  # fmt: skip
        db.commit()


def run() -> dict:
    with SessionLocal() as db:
        return along.run(db)


def row(client, req) -> dict:
    r = client.get(f"/api/requests/{req['id']}")
    assert r.status_code == 200, r.text
    return r.json()


def monitored(fakes, req) -> list[int]:
    return sorted(s["seasonNumber"] for s in show(fakes, req)["seasons"] if s.get("monitored"))


def searched(fakes) -> list[int]:
    return [b["seasonNumber"] for app, b in fakes.arr.commands if b.get("name") == "SeasonSearch"]


def plan() -> WatchAlong:
    with SessionLocal() as db:
        return db.scalars(db.query(WatchAlong).statement).one()


# --- asking --------------------------------------------------------------------------------


def test_it_needs_plex_and_a_long_show(app, ready, fakes, monkeypatch):
    r = ask(ready, 422)
    assert "your account linked to Plex" in r["detail"]
    monkeypatch.setattr(along, "available", lambda db, user: True)
    r = ask(ready, 422, tvdb_id=81189)
    assert r["detail"] == "Watch as you go is for shows with 4 or more seasons."


def test_whether_a_profile_can_ask_for_it(app, ready, fakes, monkeypatch):
    assert ready.get("/api/auth/status").json()["user"]["watch_along"] is False
    monkeypatch.setattr(along.media, "ready", lambda kind, cfg: True)
    assert ready.get("/api/auth/status").json()["user"]["watch_along"] is False
    with SessionLocal() as db:
        db.add(MediaLink(user_id=1, kind=MEDIA_PLEX, ref="5", name="BossPlex"))
        db.commit()
    assert ready.get("/api/auth/status").json()["user"]["watch_along"] is True
    ready.put("/api/settings/watching", json={"on": False})
    assert ready.get("/api/auth/status").json()["user"]["watch_along"] is False


def test_a_long_show_starts_with_two_seasons(ready, fakes, plex_ok):
    req = ask(ready)
    assert req["seasons"] == [1, 2] and req["status"] == "approved"
    assert monitored(fakes, req) == [1, 2]
    assert req["along"]["line"] == "Season 2 of 6 – next downloads when you finish Season 1"
    # Another season ahead in Settings: three to start.
    assert ready.put("/api/settings/along", json={"ahead": 2, "pause_weeks": 3}).json() == {
        "ahead": 2, "pause_weeks": 3, "auto_free": False,
    }  # fmt: skip
    with SessionLocal() as db:
        db.query(WatchAlong).delete()
        db.query(MediaRequest).delete()
        db.commit()
    fakes.arr.sonarr_library.clear()
    assert ask(ready)["seasons"] == [1, 2, 3]


def test_finishing_a_season_asks_for_the_next(ready, fakes, plex_ok):
    req = ask(ready)
    files(fakes, req, {1: 3, 2: 3})
    test_tracking.check(ready)
    assert row(ready, req)["status"] == "available"
    watched(1, 1, [1, 2])
    run()
    assert monitored(fakes, req) == [1, 2] and 3 not in searched(fakes)
    watched(1, 1, [3])
    assert run() == {"plans": 1, "changed": 1}
    assert monitored(fakes, req) == [1, 2, 3] and searched(fakes)[-1] == 3
    now = row(ready, req)
    assert now["status"] == "approved" and now["seasons"] == [1, 2, 3]
    assert now["along"]["line"] == "Season 3 of 6 – next downloads when you finish Season 2"
    # Season 1 waits on Ready to free up: nothing is deleted.
    (waiting,) = ready.get("/api/free-ups").json()["waiting"]
    assert (waiting["label"], waiting["reason"], waiting["asked_by"]) == (
        "Law & Order (1990), Season 1",
        "along",
        [],
    )
    assert len(fakes.arr.episode_files[show(fakes, req)["id"]]) == 6
    # Once is enough.
    run()
    assert len(ready.get("/api/free-ups").json()["waiting"]) == 1


def test_a_season_someone_else_is_watching_waits(app, ready, fakes, plex_ok):
    make_user(ready, "sam", "sam password 1", must_change_password=False)
    req = ask(ready)
    files(fakes, req, {1: 3, 2: 3})
    watched(1, 1)
    watched(2, 1, [1], finished=False)
    run()
    assert monitored(fakes, req) == [1, 2, 3]
    assert ready.get("/api/free-ups").json()["waiting"] == []
    watched(2, 1, [2, 3])
    with SessionLocal() as db:
        db.query(Watch).filter(Watch.user_id == 2).update({"finished": True})
        db.commit()
    run()
    assert len(ready.get("/api/free-ups").json()["waiting"]) == 1


def test_freeing_finished_seasons_without_asking(ready, fakes, plex_ok):
    ready.put("/api/settings/along", json={"ahead": 1, "pause_weeks": 3, "auto_free": True})
    req = ask(ready)
    files(fakes, req, {1: 3, 2: 3})
    watched(1, 1)
    run()
    s = show(fakes, req)
    assert {f["seasonNumber"] for f in fakes.arr.episode_files[s["id"]]} == {2}
    assert monitored(fakes, req) == [2, 3]
    with SessionLocal() as db:
        (freed,) = db.scalars(db.query(FreeUp).statement).all()
        assert (freed.status, freed.season, freed.decided_by_id) == ("freed", 1, None)
    now = row(ready, req)
    assert now["status"] == "approved" and now["seasons"] == [2, 3]


def test_an_admin_freeing_a_finished_season_keeps_it_going(ready, fakes, plex_ok):
    req = ask(ready)
    files(fakes, req, {1: 3, 2: 3})
    test_tracking.check(ready)
    watched(1, 1)
    run()
    (waiting,) = ready.get("/api/free-ups").json()["waiting"]
    assert ready.post(f"/api/free-ups/{waiting['id']}/free").status_code == 200
    now = row(ready, req)
    assert now["status"] != "freed" and now["seasons"] == [2, 3]


def test_it_pauses_without_plays_and_picks_up_again(ready, fakes, plex_ok):
    req = ask(ready)
    files(fakes, req, {1: 3})
    with SessionLocal() as db:
        db.query(WatchAlong).update({"created_at": utcnow() - timedelta(weeks=5)})
        db.commit()
    watched(1, 1, [1], days=30)
    assert run()["changed"] == 1
    # Season 2 never came: Sonarr stops looking for it.
    assert monitored(fakes, req) == [1]
    assert row(ready, req)["along"]["line"] == (
        "Season 2 of 6 – paused after 3 weeks without a play; playing Season 1 picks it up again"
    )
    assert row(ready, req)["along"]["paused"] is True
    fakes.arr.commands.clear()
    watched(1, 1, [2])
    run()
    assert monitored(fakes, req) == [1, 2] and searched(fakes) == [2]
    assert row(ready, req)["along"]["paused"] is False


def test_every_season_watched(ready, fakes, plex_ok):
    req = ask(ready)
    files(fakes, req, {n: 3 for n in range(1, 7)})
    for n in range(1, 7):
        watched(1, n)
    run()
    assert row(ready, req)["along"]["line"] == "Watch as you go: all 6 seasons watched"
    assert len(ready.get("/api/free-ups").json()["waiting"]) == 6


def test_declined_or_freed_requests_are_left_alone(app, ready, fakes, plex_ok):
    kid = test_tracking.person(app, ready)
    req = ask(kid)
    assert req["status"] == "pending" and req["along"]["through"] == 2
    watched(2, 1)
    assert run() == {"plans": 0, "changed": 0}


def test_settings_are_for_admins_and_in_range(app, ready, fakes):
    assert ready.get("/api/settings/along").json() == {"ahead": 1, "pause_weeks": 3, "auto_free": False}
    assert ready.put("/api/settings/along", json={"ahead": 4, "pause_weeks": 3}).status_code == 422
    kid = test_tracking.person(app, ready)
    assert kid.get("/api/settings/along").status_code == 403


def test_other_requests_carry_no_plan(ready, fakes):
    req = test_tracking.ask(ready, {"kind": "tv", "tvdb_id": 81189, "seasons": [1]})
    assert req["along"] is None
