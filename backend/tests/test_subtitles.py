"""Subtitles through Bazarr: connected on Settings, Connections; the
languages a movie and each episode have and lack; asking for one that's
missing, wrong or out of sync, approved like any request; and hearing when
it's in or that none was found. Nothing is ever deleted or blacklisted, and
a file Bazarr didn't make waits for an approver."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text

from requestarr import migrations
from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, User, utcnow
from requestarr.services import config, subtitles

from .conftest import make_user, sign_in
from .fake_bazarr import BAZARR_KEY, BAZARR_URL, EN, FR, MATRIX_EN, PILOT_EN, FakeBazarr, _sub
from .fake_tmdb import TMDB_KEY, FakeTmdb


@pytest.fixture
def bazarr(monkeypatch):
    fake = FakeBazarr()
    fake.tmdb = FakeTmdb()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport(fake.tmdb))
    return fake


def connect(admin):
    r = admin.put("/api/settings/services/bazarr", json={"url": BAZARR_URL, "api_key": BAZARR_KEY})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def ready(admin_client, bazarr):
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200, r.text
    connect(admin_client)
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def ask_movie(client, language="fr", problem="missing", tmdb_id=603, **extra):
    body = {"kind": "subtitles", "tmdb_id": tmdb_id, "subtitles": {"media": "movie", "language": language,
            "problem": problem}}  # fmt: skip
    return client.post("/api/requests", json=body | extra)


def ask_episode(client, season=1, episode=2, language="en", problem="missing"):
    body = {"kind": "subtitles", "tvdb_id": 81189, "subtitles": {"media": "episode", "season": season,
            "episode": episode, "language": language, "problem": problem}}  # fmt: skip
    return client.post("/api/requests", json=body)


def alerts(client):
    return client.get("/api/alerts").json()["alerts"]


def never_deleted(fake):
    assert not [c for c in fake.calls if c[0] == "DELETE" or c[1].endswith("/blacklist")]


def sent_minutes_ago(req_id, minutes):
    with SessionLocal() as db:
        req = db.get(MediaRequest, req_id)
        d = subtitles.details(req)
        d["sent"] = (utcnow() - timedelta(minutes=minutes)).isoformat()
        req.details = __import__("json").dumps(d)
        db.commit()


# --- connecting ----------------------------------------------------------------------------


def test_bazarr_connects_like_the_other_apps_and_its_key_stays_hidden(admin_client, bazarr):
    listed = admin_client.get("/api/settings/services").json()
    assert listed["bazarr"]["url"] in (None, "")
    r = admin_client.post("/api/settings/services/bazarr/test", json={"url": BAZARR_URL, "api_key": "wrong"})
    assert r.status_code == 502
    assert "turned down the API key" in r.json()["detail"]
    r = admin_client.post(
        "/api/settings/services/bazarr/test", json={"url": BAZARR_URL, "api_key": BAZARR_KEY}
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "1.5.3"
    saved = connect(admin_client)
    assert saved["url"] == BAZARR_URL
    assert saved["api_key_set"] is True
    assert BAZARR_KEY not in admin_client.get("/api/settings/services").text


def test_nothing_shows_while_bazarr_isnt_connected(admin_client, bazarr):
    r = admin_client.put("/api/settings/tmdb", json={"key": TMDB_KEY})
    assert r.status_code == 200
    assert "subtitles" not in admin_client.get("/api/auth/status").json()["kinds"]
    assert "subtitles" not in admin_client.get("/api/roles").json()["kinds"]
    assert admin_client.get("/api/subtitles/movie/603").json() == {}
    assert admin_client.get("/api/subtitles/tv/81189/season/1").json() == {}
    assert admin_client.get("/api/subtitles/languages").json() == []
    r = admin_client.post("/api/subtitles/requests", json={"ids": [1]})
    assert r.json() == {}
    r = ask_movie(admin_client)
    assert r.status_code == 503
    assert "connects Bazarr" in r.json()["detail"]
    assert bazarr.calls == []


# --- what's there --------------------------------------------------------------------------


def test_a_movie_page_shows_the_languages_there_and_missing(ready, bazarr):
    assert "subtitles" in ready.get("/api/auth/status").json()["kinds"]
    got = ready.get("/api/subtitles/movie/603").json()
    assert got["have"] == [
        {"code": "en", "name": "English", "file": True, "inside": False},
        {"code": "de", "name": "German", "file": False, "inside": True},
        {"code": "es", "name": "Spanish", "file": True, "inside": False},
    ]
    assert got["missing"] == [{"code": "fr", "name": "French"}]
    assert got["on_server"] is True
    # No file paths go to the page.
    assert "/movies/" not in ready.get("/api/subtitles/movie/603").text
    # A movie Bazarr doesn't have (not on the server): nothing.
    assert ready.get("/api/subtitles/movie/604").json() == {}
    langs = ready.get("/api/subtitles/languages").json()
    assert [lang["code"] for lang in langs] == ["en", "fr", "es", "de"]


def test_a_movie_with_no_subtitles_listed_can_still_be_asked_about(ready, bazarr):
    bazarr.movies[7]["subtitles"] = []
    bazarr.movies[7]["missing_subtitles"] = []
    got = ready.get("/api/subtitles/movie/603").json()
    assert got == {"on_server": True, "have": [], "missing": []}
    r = ask_movie(ready, language="es")
    assert r.status_code == 201, r.text


def test_browsing_titles_not_on_the_server_doesnt_reread_bazarrs_lists(ready, bazarr):
    ready.get("/api/subtitles/movie/603")
    with subtitles._lock:
        url, (_when, lists) = next(iter(subtitles._index.items()))
        subtitles._index[url] = (_when - 600, lists)
    before = len(bazarr.asked("GET", "/series"))
    for _ in range(3):
        assert ready.get("/api/subtitles/movie/604").json() == {}
        assert ready.get("/api/subtitles/tv/121361/season/1").json() == {}
    assert len(bazarr.asked("GET", "/series")) == before


def test_each_episode_shows_its_languages(ready, bazarr):
    got = ready.get("/api/subtitles/tv/81189/season/1").json()["episodes"]
    assert got["1"]["have"] == [{"code": "en", "name": "English", "file": True, "inside": False}]
    assert got["1"]["missing"] == [{"code": "fr", "name": "French"}]
    assert got["2"]["have"] == []
    assert [m["code"] for m in got["2"]["missing"]] == ["en", "fr"]
    assert ready.get("/api/subtitles/tv/81189/season/4").json() == {"episodes": {}}
    assert ready.get("/api/subtitles/tv/121361/season/1").json() == {}


def test_bazarr_down_shows_nothing_and_isnt_asked_again_for_a_while(ready, bazarr):
    bazarr.down = True
    assert ready.get("/api/subtitles/movie/603").json() == {}
    asked = len(bazarr.calls)
    assert ready.get("/api/subtitles/movie/603").json() == {}
    assert ready.get("/api/subtitles/tv/81189/season/1").json() == {}
    assert len(bazarr.calls) == asked
    # The movie page itself never waits on Bazarr.
    assert ready.get("/api/title/movie/603").status_code == 200


def test_slow_bazarr_shows_nothing(ready, bazarr):
    bazarr.slow = True
    assert ready.get("/api/subtitles/movie/603").json() == {}
    assert ready.get("/api/subtitles/tv/81189/season/1").json() == {}


def test_a_role_without_subtitles_sees_none(app, ready, bazarr):
    roles = ready.get("/api/roles").json()["roles"]
    user_role = next(r for r in roles if r["key"] == "user")
    kinds = [k for k in user_role["kinds"] if k != "subtitles"]
    r = ready.patch(f"/api/roles/{user_role['id']}", json={"kinds": kinds})
    assert r.status_code == 200, r.text
    kid = person(app, ready)
    assert "subtitles" not in kid.get("/api/auth/status").json()["kinds"]
    assert kid.get("/api/subtitles/movie/603").json() == {}
    r = ask_movie(kid)
    assert r.status_code == 403


# --- asking --------------------------------------------------------------------------------


def test_missing_subtitles_wait_then_bazarr_searches_and_the_asker_hears(app, ready, bazarr):
    kid = person(app, ready)
    r = ask_movie(kid)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "pending"
    assert req["kind"] == "subtitles"
    assert req["title"] == "The Matrix"
    assert req["note"] == "French subtitles, missing"
    assert req["subtitles"]["language"] == "fr"
    assert req["subtitles"]["problem"] == "missing"
    assert not bazarr.asked("PATCH", "/movies/subtitles")
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    sent = bazarr.asked("PATCH", "/movies/subtitles")
    assert sent == [{"language": ["fr"], "hi": ["False"], "forced": ["False"], "radarrid": ["7"]}]
    assert any("Bazarr is looking for them now" in a["body"] for a in alerts(kid))
    # Nothing came yet, and it was just sent: it keeps waiting.
    assert subtitles.check_now()["ready"] == 0
    bazarr.made("movie", 7, 1, FR, "/movies/The Matrix (1999)/The Matrix.fr.srt")
    assert subtitles.check_now()["ready"] == 1
    mine = kid.get("/api/requests").json()
    assert mine[0]["status"] == "available"
    ready_alert = next(a for a in alerts(kid) if a["title"].startswith("Ready"))
    assert ready_alert["title"] == "Ready: French subtitles for The Matrix"
    # The page shows them now.
    assert "fr" in [s["code"] for s in kid.get("/api/subtitles/movie/603").json()["have"]]
    never_deleted(bazarr)


def test_none_found_says_so_and_approving_again_tries_again(app, ready, bazarr):
    kid = person(app, ready)
    req = ask_movie(kid).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    # Bazarr still busy after 10 minutes: keep waiting.
    sent_minutes_ago(req["id"], 10)
    bazarr.busy_jobs = True
    assert subtitles.check_now() == {"checked": 1, "ready": 0, "none": 0}
    # Its queue is done and nothing came.
    bazarr.busy_jobs = False
    assert subtitles.check_now()["none"] == 1
    got = kid.get("/api/requests").json()[0]
    assert got["status"] == "failed"
    assert got["error"] == "Bazarr found no French subtitles."
    told = next(a for a in alerts(kid) if a["title"].startswith("No subtitles yet"))
    assert told["body"] == "Bazarr found no French subtitles."
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved"
    assert len(bazarr.asked("PATCH", "/movies/subtitles")) == 2
    # After six hours it's none found, however busy Bazarr is.
    sent_minutes_ago(req["id"], 7 * 60)
    bazarr.busy_jobs = True
    assert subtitles.check_now()["none"] == 1


def test_wrong_subtitles_get_another_from_another_site_and_nothing_is_deleted(app, ready, bazarr):
    r = ask_movie(ready, language="en", problem="wrong")
    assert r.status_code == 201, r.text
    req = r.json()
    # The admin's own, of a file Bazarr made: approved at once.
    assert req["status"] == "approved"
    assert req["subtitles"]["bazarr_made"] is True
    got = bazarr.asked("POST", "/providers/movies")
    # The wrong one came from OpenSubtitles: the best English from elsewhere.
    assert got == [
        {
            "radarrid": ["7"],
            "hi": "False",
            "forced": "False",
            "original_format": "False",
            "provider": "podnapisi",
            "subtitle": "cache-b",
        }
    ]
    bazarr.made("movie", 7, 2, {"name": "English", "code2": "en", "code3": "eng"}, MATRIX_EN)
    assert subtitles.check_now()["ready"] == 1
    never_deleted(bazarr)


def test_a_file_bazarr_didnt_make_waits_for_an_approver_even_an_admins(app, ready, bazarr):
    r = ask_movie(ready, language="es", problem="wrong")
    req = r.json()
    assert req["status"] == "pending"
    assert req["subtitles"]["bazarr_made"] is False
    assert not bazarr.asked("GET", "/providers/movies")
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved"
    # No other Spanish ones anywhere: none found at the next check.
    assert not bazarr.asked("POST", "/providers/movies")
    assert subtitles.check_now()["none"] == 1
    got = next(x for x in ready.get("/api/requests").json() if x["id"] == req["id"])
    assert got["status"] == "failed"
    assert got["error"] == "Bazarr found no other Spanish subtitles."
    never_deleted(bazarr)


def test_out_of_sync_subtitles_are_synced(app, ready, bazarr):
    kid = person(app, ready)
    req = ask_movie(kid, language="en", problem="sync").json()
    ready.post(f"/api/requests/{req['id']}/approve")
    sent = bazarr.asked("PATCH", "/subtitles")
    assert sent == [
        {
            "action": ["sync"],
            "language": ["en"],
            "path": [MATRIX_EN],
            "type": ["movie"],
            "id": ["7"],
            "hi": ["False"],
            "forced": ["False"],
        }
    ]
    bazarr.made("movie", 7, 5, {"name": "English", "code2": "en", "code3": "eng"}, MATRIX_EN)
    assert subtitles.check_now()["ready"] == 1
    note = next(a for a in alerts(kid) if a["title"].startswith("Ready"))
    assert "synced" in note["body"]
    never_deleted(bazarr)


def test_odd_asks_are_turned_down(ready, bazarr):
    # Inside the video: can't be synced.
    r = ask_movie(ready, language="de", problem="sync")
    assert r.status_code == 422
    assert "inside the video" in r.json()["detail"]
    # There already: not missing.
    r = ask_movie(ready, language="en", problem="missing")
    assert r.status_code == 409
    # Not there: nothing to fix.
    r = ask_movie(ready, language="fr", problem="wrong")
    assert r.status_code == 422
    # A language Bazarr doesn't know.
    r = ask_movie(ready, language="xx")
    assert r.status_code == 422
    # Not on the server.
    r = ask_movie(ready, tmdb_id=604)
    assert r.status_code == 404
    r = ready.post("/api/requests", json={"kind": "subtitles", "tmdb_id": 603})
    assert r.status_code == 422
    r = ready.post(
        "/api/requests",
        json={
            "kind": "subtitles",
            "tmdb_id": 603,
            "subtitles": {"media": "movie", "language": "fr<", "problem": "missing"},
        },
    )
    assert r.status_code == 422
    assert not bazarr.asked("PATCH", "/movies/subtitles")


def test_an_episode_is_asked_for_and_sent_with_its_ids(app, ready, bazarr):
    kid = person(app, ready)
    r = ask_episode(kid)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["title"] == "Breaking Bad"
    assert req["note"] == "Season 1, episode 2: English subtitles, missing"
    ready.post(f"/api/requests/{req['id']}/approve")
    sent = bazarr.asked("PATCH", "/episodes/subtitles")
    assert sent == [
        {"language": ["en"], "hi": ["False"], "forced": ["False"], "seriesid": ["3"], "episodeid": ["32"]}
    ]
    bazarr.made("episode", 32, 1, {"name": "English", "code2": "en", "code3": "eng"}, "/tv/x.en.srt")
    assert subtitles.check_now()["ready"] == 1
    title = next(a for a in alerts(kid) if a["title"].startswith("Ready"))["title"]
    assert title == "Ready: English subtitles for Breaking Bad, season 1 episode 2"


def test_a_wrong_episode_subtitle_made_by_bazarr(ready, bazarr):
    r = ask_episode(ready, episode=1, problem="wrong")
    assert r.json()["status"] == "approved"
    got = bazarr.asked("POST", "/providers/episodes")
    # Podnapisi made the wrong one: OpenSubtitles' instead.
    assert got[0]["subtitle"] == "cache-a"
    assert got[0]["seriesid"] == ["3"] and got[0]["episodeid"] == ["31"]
    assert PILOT_EN


def test_the_same_ask_joins_the_first(app, ready, bazarr):
    kid = person(app, ready)
    other = person(app, ready, "sis")
    first = ask_movie(kid).json()
    r = ask_movie(other)
    assert r.status_code in (200, 201), r.text
    assert r.json()["id"] == first["id"]
    r = ask_movie(kid)
    assert r.status_code == 409
    # The same language with another problem is its own request.
    synced = ask_movie(kid, language="en", problem="sync").json()
    wrong = ask_movie(other, language="en", problem="wrong").json()
    assert wrong["id"] != synced["id"]
    assert ask_movie(other, language="en", problem="sync").json()["id"] == synced["id"]


def test_a_wrong_one_waits_when_any_file_in_that_language_isnt_bazarrs(app, ready, bazarr):
    # Someone's own hearing-impaired English file next to Bazarr's English.
    bazarr.movies[7]["subtitles"].append(_sub(EN, "/movies/The Matrix (1999)/The Matrix.en.hi.srt", hi=True))
    bazarr.found.append({"provider": "addic7ed", "language": "en", "score": 99, "subtitle": "cache-hi",
                         "forced": "False", "hearing_impaired": "True", "original_format": "False"})  # fmt: skip
    req = ask_movie(ready, language="en", problem="wrong").json()
    assert req["status"] == "pending"
    assert req["subtitles"]["bazarr_made"] is False
    ready.post(f"/api/requests/{req['id']}/approve")
    # Only one of the same kind (not hearing impaired) replaces it.
    got = bazarr.asked("POST", "/providers/movies")
    assert [g["subtitle"] for g in got] == ["cache-b"]
    never_deleted(bazarr)


def test_an_uploaded_file_is_a_persons(ready, bazarr):
    bazarr.movie_history[7][0]["action"] = 4
    req = ask_movie(ready, language="en", problem="sync").json()
    assert req["status"] == "pending"
    assert req["subtitles"]["bazarr_made"] is False


def test_a_renamed_file_is_synced_where_it_is_now(app, ready, bazarr):
    kid = person(app, ready)
    req = ask_movie(kid, language="en", problem="sync").json()
    moved = "/movies/The Matrix (1999)/The Matrix 1080p.en.srt"
    bazarr.movies[7]["subtitles"][0]["path"] = moved
    ready.post(f"/api/requests/{req['id']}/approve")
    assert bazarr.asked("PATCH", "/subtitles")[0]["path"] == [moved]
    # Gone altogether: a sync can't be sent, and says why.
    req2 = ask_movie(kid, language="es", problem="sync").json()
    bazarr.movies[7]["subtitles"] = [s for s in bazarr.movies[7]["subtitles"] if s["code2"] != "es"]
    r = ready.post(f"/api/requests/{req2['id']}/approve")
    assert r.json()["status"] == "failed"
    assert "isn't there any more" in r.json()["error"]


def test_an_older_bazarr_that_works_before_answering(app, ready, bazarr):
    kid = person(app, ready)
    bazarr.no_jobs = True
    # Not in time: it's working on it, and its history says what came.
    bazarr.queue_answer = "slow"
    req = ask_movie(kid).json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved"
    bazarr.made("movie", 7, 1, FR, "/movies/The Matrix (1999)/The Matrix.fr.srt")
    assert subtitles.check_now()["ready"] == 1
    # None found at once: the asker hears so at the next check.
    bazarr.queue_answer = "none"
    req = ask_episode(kid).json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved"
    assert subtitles.check_now()["none"] == 1
    told = next(a for a in alerts(kid) if a["title"].startswith("No subtitles yet"))
    assert told["body"] == "Bazarr found no English subtitles."
    # Admins' alert targets count it with ready ones.
    from requestarr.services import outgoing

    assert outgoing.SAME_AS["subtitles_not_found"] == "request_ready"


def test_one_title_bazarr_cant_read_doesnt_stop_the_others(app, ready, bazarr):
    kid = person(app, ready)
    movie = ask_movie(kid).json()
    episode = ask_episode(kid).json()
    ready.post(f"/api/requests/{movie['id']}/approve")
    ready.post(f"/api/requests/{episode['id']}/approve")
    bazarr.history_broken.add(7)
    bazarr.made("episode", 32, 1, EN, "/tv/x.en.srt")
    assert subtitles.check_now() == {"checked": 2, "ready": 1, "none": 0}
    # It ends after six hours all the same.
    sent_minutes_ago(movie["id"], 7 * 60)
    assert subtitles.check_now()["none"] == 1
    got = next(x for x in kid.get("/api/requests").json() if x["id"] == movie["id"])
    assert got["status"] == "failed"


def test_export_my_data_has_no_file_paths(app, ready, bazarr):
    kid = person(app, ready)
    ask_movie(kid, language="en", problem="sync")
    data = kid.get("/api/account/export").text
    assert "/movies/" not in data
    assert '"problem": "sync"' in data or '"problem":"sync"' in data


def test_my_requests_shows_the_languages_of_movies_and_shows_there(app, ready, bazarr):
    kid = person(app, ready)
    with SessionLocal() as db:
        kid_id = db.scalar(select(User.id).where(User.username == "kid"))
        boss_id = db.scalar(select(User.id).where(User.username == "Boss"))
        movie = MediaRequest(user_id=kid_id, kind="movie", title="The Matrix", tmdb_id=603, imdb_id="tt0133093",
                             status="available", units=1)  # fmt: skip
        show = MediaRequest(user_id=kid_id, kind="tv", title="Breaking Bad", tmdb_id=1396, tvdb_id=81189,
                            status="available", units=1)  # fmt: skip
        theirs = MediaRequest(user_id=boss_id, kind="movie", title="The Matrix", tmdb_id=603, imdb_id="tt0133093",
                              status="available", units=1)  # fmt: skip
        db.add_all([movie, show, theirs])
        db.commit()
        ids = [movie.id, show.id, theirs.id]
    got = kid.post("/api/subtitles/requests", json={"ids": ids}).json()
    assert set(got) == {str(ids[0]), str(ids[1])}
    assert [s["code"] for s in got[str(ids[0])]["have"]] == ["en", "de", "es"]
    shown = got[str(ids[1])]
    assert shown["episodes"] == 2
    assert shown["have"] == [{"code": "en", "name": "English", "episodes": 1}]
    assert shown["missing"] == [
        {"code": "en", "name": "English", "episodes": 1},
        {"code": "fr", "name": "French", "episodes": 2},
    ]
    # Someone who sees everyone's: all three.
    assert len(ready.post("/api/subtitles/requests", json={"ids": ids}).json()) == 3


def test_limits_count_subtitles_on_their_own(app, ready, bazarr):
    roles = ready.get("/api/roles").json()["roles"]
    user_role = next(r for r in roles if r["key"] == "user")
    r = ready.patch(f"/api/roles/{user_role['id']}", json={"limits": {"subtitles": 0}})
    assert r.status_code == 200, r.text
    kid = person(app, ready)
    r = ask_movie(kid)
    assert r.status_code == 429
    assert "subtitles" in r.json()["detail"]


# --- the database --------------------------------------------------------------------------


def test_step_29_gives_subtitles_to_roles_that_ask_for_better_copies():
    from sqlalchemy import create_engine

    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE roles (id INTEGER PRIMARY KEY, kinds TEXT, auto_kinds TEXT, can_better INTEGER,"
                " limit_movie INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, limit_movie INTEGER)"))
        conn.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(text("INSERT INTO settings VALUES ('limit_default_movie', '5')"))
        conn.execute(
            text(
                "INSERT INTO roles VALUES (1, 'movie,tv,book', 'movie', 1, 3), (2, 'book', NULL, 1, NULL),"
                " (3, 'movie', NULL, 0, 2)"
            )
        )
        conn.execute(text("INSERT INTO users VALUES (1, 4), (2, NULL)"))
        migrations.step_29_subtitles(conn)
        migrations.step_29_subtitles(conn)
        roles = conn.execute(text("SELECT kinds, auto_kinds, limit_subtitles FROM roles ORDER BY id")).all()
        users = conn.execute(text("SELECT limit_subtitles FROM users ORDER BY id")).all()
        default = conn.execute(text("SELECT value FROM settings WHERE key = 'limit_default_subtitles'")).all()
    assert [tuple(d) for d in default] == [("5",)]
    assert [tuple(r) for r in roles] == [
        ("movie,tv,book,subtitles", "movie", 3),
        ("book", None, None),
        ("movie", None, 2),
    ]
    assert [tuple(u) for u in users] == [(4,), (None,)]
