"""Whether each connected app answered lately (services/reach.py): the
Connected pill on Settings, Connections (GET /api/settings/reach) and the
System, Status check for an app that's down (services/health.py)."""

import threading

import httpx
import pytest

from requestarr.db import SessionLocal
from requestarr.models import ArrServer
from requestarr.services import config, health, reach
from requestarr.services.arr import ArrError, ArrUnreachable

from .conftest import make_user, sign_in
from .fake_apps import ARCADARR_KEY, ARCADARR_URL, BINDARR_KEY, BINDARR_URL, FakeApps
from .fake_arr import RADARR_KEY, RADARR_URL, FakeArr

TAG = reach.tag("a key")


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(reach, "_now", lambda: now[0])
    return now


@pytest.fixture
def arr(monkeypatch):
    """A Radarr and Sonarr (FakeArr), and a Bindarr and Arcadarr (FakeApps).
    ``fake.paths`` lists every path asked; ``fake.answer`` (a function)
    can stand in for Radarr's answers."""
    fake = FakeArr()
    apps = FakeApps()
    fake.paths = []
    fake.answer = None

    def handle(request: httpx.Request) -> httpx.Response:
        fake.paths.append(request.url.path)
        if request.url.host in ("bindarr.test", "arcadarr.test"):
            return apps.handle(request)
        if fake.answer and request.url.host == "radarr.test":
            return fake.answer(request)
        return fake.handle(request)

    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(handle))
    fake.apps = apps
    return fake


@pytest.fixture
def radarr(admin_client, arr):
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/movies", "quality_profile_id": 7},
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def pill(admin_client, server_id):
    return admin_client.get("/api/settings/reach").json()["servers"][str(server_id)]


def test_an_answer_counts_as_connected_for_a_few_minutes(clock):
    assert reach.state("radarr", "http://r.test", TAG)["state"] == "unknown"
    reach.answered("radarr", "http://r.test/", TAG)
    assert reach.state("radarr", "http://r.test", TAG) == {"state": "ok", "since": None, "why": None}
    assert not reach.due("radarr", "http://r.test", TAG)
    clock[0] += reach.FRESH + 1
    assert reach.state("radarr", "http://r.test", TAG)["state"] == "unknown"
    assert reach.due("radarr", "http://r.test", TAG)


def test_a_failure_keeps_when_it_started_until_the_app_answers(clock):
    reach.failed("sonarr", "http://s.test", TAG, reach.UNREACHABLE)
    first = reach.state("sonarr", "http://s.test", TAG)
    assert first["state"] == "down" and first["why"] == reach.UNREACHABLE and first["since"]
    # Asked again well within the Connections page's minute.
    assert reach.RETRY < 60
    assert not reach.due("sonarr", "http://s.test", TAG)
    clock[0] += reach.RETRY
    assert reach.due("sonarr", "http://s.test", TAG)
    reach.failed("sonarr", "http://s.test", TAG, reach.KEY)
    again = reach.state("sonarr", "http://s.test", TAG)
    assert again["since"] == first["since"] and again["why"] == reach.KEY
    reach.answered("sonarr", "http://s.test", TAG)
    assert reach.state("sonarr", "http://s.test", TAG)["state"] == "ok"


def test_an_old_failure_stops_counting_where_nobody_asks(clock):
    reach.failed("lidarr", "http://l.test", TAG, reach.UNREACHABLE)
    clock[0] += reach.STALE + 1
    assert reach.state("lidarr", "http://l.test", TAG)["state"] == "down"
    assert reach.state("lidarr", "http://l.test", TAG, stale=reach.STALE)["state"] == "unknown"


def test_each_key_has_its_own_record():
    reach.failed("radarr", "http://r.test", reach.tag("typed wrong"), reach.KEY)
    reach.answered("radarr", "http://r.test", reach.tag("saved"))
    assert reach.state("radarr", "http://r.test", reach.tag("saved"))["state"] == "ok"
    assert reach.state("radarr", "http://r.test", reach.tag("typed wrong"))["state"] == "down"
    # The fingerprint isn't the key.
    assert "saved" not in reach.tag("saved")


def test_it_keeps_a_few_hundred_records_at_most():
    for n in range(reach.KEEP + 20):
        reach.answered("radarr", f"http://r{n}.test", TAG)
    assert len(reach._seen) == reach.KEEP


def test_the_pill_says_connected_after_an_answer(admin_client, radarr, arr):
    reach.clear()
    r = admin_client.get("/api/settings/reach")
    assert r.status_code == 200, r.text
    assert r.json()["servers"][str(radarr)]["state"] == "ok"
    # Asked once; the answer is fresh for a few minutes.
    asked = len(arr.paths)
    assert pill(admin_client, radarr)["state"] == "ok"
    assert len(arr.paths) == asked
    # The key never leaves the server.
    assert RADARR_KEY not in r.text
    assert reach.tag(RADARR_KEY) not in r.text


def test_the_pill_turns_red_when_the_app_is_down(admin_client, radarr, arr):
    reach.clear()
    arr.down = True
    out = pill(admin_client, radarr)
    assert out["state"] == "down" and out["why"] == reach.UNREACHABLE and out["since"]
    # It comes back on its own once the app answers again.
    arr.down = False
    reach.clear()
    assert pill(admin_client, radarr)["state"] == "ok"


def test_a_turned_down_key_says_so(admin_client, radarr, arr):
    reach.clear()
    with SessionLocal() as db:
        db.get(ArrServer, radarr).api_key = "an old key"
        db.commit()
    out = pill(admin_client, radarr)
    assert out["state"] == "down" and out["why"] == reach.KEY


@pytest.mark.parametrize(
    "answer",
    [
        # http to https, or a sign-in page in front of Radarr (never followed).
        lambda r: httpx.Response(302, headers={"Location": "https://login.test/"}),
        # A proxy that wants its own sign-in.
        lambda r: httpx.Response(403, text="<html>Forbidden</html>"),
        # A web page where Radarr should be.
        lambda r: httpx.Response(200, text="<html>Welcome</html>"),
        # A wrong URL base.
        lambda r: httpx.Response(404, text="<html>Not found</html>"),
        # A wrong URL base on a proxy that answers with JSON, or nothing.
        lambda r: httpx.Response(404, json={"error": "no route"}),
        lambda r: httpx.Response(404),
        # Some other app's JSON.
        lambda r: httpx.Response(200, json={"name": "not radarr"}),
        # Sonarr where Radarr should be.
        lambda r: httpx.Response(200, json={"appName": "Sonarr", "version": "4.0.0"}),
    ],
    ids=[
        "redirect",
        "proxy-403",
        "web-page",
        "wrong-base",
        "wrong-base-json",
        "wrong-base-empty",
        "other-json",
        "sonarr-there",
    ],
)
def test_something_else_at_the_address_is_never_connected(admin_client, radarr, arr, answer):
    reach.clear()
    arr.answer = answer
    out = pill(admin_client, radarr)
    assert out["state"] == "down" and out["why"] == reach.ADDRESS


def test_a_server_error_says_so(admin_client, radarr, arr):
    reach.clear()
    arr.answer = lambda r: httpx.Response(500, json={"message": "database is locked"})
    out = pill(admin_client, radarr)
    assert out["state"] == "down" and out["why"] == reach.ERROR


def test_the_apps_own_error_about_something_further_on_says_nothing(radarr, arr):
    # Radarr's lookup when its metadata server is down; Bindarr with no
    # ComicVine key answers the same way. The app is there, so a green
    # pill stays green, and a red one stays red: the ping decides.
    tag = reach.tag(RADARR_KEY)
    arr.answer = lambda r: httpx.Response(
        503, json={"message": "Search for 'x' failed. Unable to communicate with RadarrAPI."}
    )
    for before in ("ok", "down"):
        reach.clear()
        if before == "ok":
            reach.answered("radarr", RADARR_URL, tag)
        else:
            reach.failed("radarr", RADARR_URL, tag, reach.ERROR)
        with config.client("radarr", RADARR_URL, RADARR_KEY) as c, pytest.raises(ArrError) as e:
            c.get("/movie/lookup", term="x")
        assert e.value.status == 503
        assert reach.state("radarr", RADARR_URL, tag)["state"] == before


def test_a_proxy_giving_up_on_a_slow_search_says_nothing(radarr, arr):
    tag = reach.tag(RADARR_KEY)
    reach.clear()
    reach.answered("radarr", RADARR_URL, tag)
    for status in (504, 408):
        arr.answer = lambda r, status=status: httpx.Response(status, text="<html>Gateway Timeout</html>")
        with config.client("radarr", RADARR_URL, RADARR_KEY) as c, pytest.raises(ArrError):
            c.get("/release", movieId=1)
        assert reach.state("radarr", RADARR_URL, tag)["state"] == "ok"


def test_a_key_turned_down_for_the_check_says_so(admin_client, radarr, arr):
    # The app's own 403: the key works, but not for this.
    reach.clear()
    arr.answer = lambda r: httpx.Response(403, json={"message": "Not allowed"})
    out = pill(admin_client, radarr)
    assert out["state"] == "down" and out["why"] == reach.KEY


def test_the_wrong_app_at_the_address_keeps_when_it_started(admin_client, radarr, arr, clock):
    # Sonarr where Radarr should be, asked each minute: still "since" the
    # first time, never green in between, and Radarr calls that Sonarr
    # answers some way don't turn it green either. Only a good ping does.
    tag = reach.tag(RADARR_KEY)
    reach.clear()
    arr.answer = lambda r: httpx.Response(200, json={"appName": "Sonarr", "version": "4.0.0"})
    first = pill(admin_client, radarr)
    assert first["why"] == reach.ADDRESS
    with config.client("radarr", RADARR_URL, RADARR_KEY) as c:
        c.get("/system/status")
    assert reach.state("radarr", RADARR_URL, tag)["why"] == reach.ADDRESS
    clock[0] += reach.RETRY + 1
    again = pill(admin_client, radarr)
    assert again["since"] == first["since"] and again["why"] == reach.ADDRESS
    arr.answer = None
    clock[0] += reach.RETRY + 1
    assert pill(admin_client, radarr)["state"] == "ok"


def test_a_check_that_cannot_start_leaves_nobody_waiting(admin_client, radarr, arr, monkeypatch):
    reach.clear()
    with SessionLocal() as db:
        found = reach.apps(db)

    class NoThreads:
        def __init__(self, *a, **k):
            raise RuntimeError("can't start new thread")

    pool = reach.ThreadPoolExecutor
    monkeypatch.setattr(reach, "ThreadPoolExecutor", NoThreads)
    with pytest.raises(RuntimeError):
        reach.check(found)
    assert not reach._asking
    monkeypatch.setattr(reach, "ThreadPoolExecutor", pool)
    reach.check(found)
    assert reach.listing(found)["servers"][str(radarr)]["state"] == "ok"


def test_a_check_whose_client_fails_still_lets_the_others_go(admin_client, radarr, arr, monkeypatch):
    reach.clear()
    with SessionLocal() as db:
        found = reach.apps(db)

    def broken(*a, **k):
        raise ValueError("no such app")

    monkeypatch.setattr(config, "client", broken)
    reach.check(found)
    assert not reach._asking
    assert reach.listing(found)["servers"][str(radarr)]["state"] == "unknown"


def test_a_second_page_stops_waiting_after_a_while(admin_client, radarr, arr, monkeypatch):
    reach.clear()
    with SessionLocal() as db:
        found = reach.apps(db)
    monkeypatch.setattr(reach, "WAIT", 0.1)
    # Another page's ask that never finishes.
    stuck = threading.Event()
    for a in found:
        reach._asking[reach._key(a["app"], a["url"], a["tag"])] = stuck
    asked = len(arr.paths)
    done = threading.Thread(target=reach.check, args=(found,))
    done.start()
    done.join(2)
    assert not done.is_alive()
    assert len(arr.paths) == asked, "it was left to the other ask"
    reach.clear()
    assert stuck.is_set()


def test_a_proxys_error_page_is_an_error(radarr, arr):
    reach.clear()
    arr.answer = lambda r: httpx.Response(502, text="<html>502 Bad Gateway</html>")
    with config.client("radarr", RADARR_URL, RADARR_KEY) as c, pytest.raises(ArrError):
        c.get("/movie")
    assert reach.state("radarr", RADARR_URL, reach.tag(RADARR_KEY))["why"] == reach.ERROR


def test_a_slow_search_isnt_cant_reach_but_a_slow_check_is(radarr, arr):
    def slow(request):
        raise httpx.ReadTimeout("slow indexers", request=request)

    reach.clear()
    arr.answer = slow
    tag = reach.tag(RADARR_KEY)
    with config.client("radarr", RADARR_URL, RADARR_KEY) as c:
        with pytest.raises(ArrUnreachable):
            c.get("/release", movieId=1)
        assert reach.state("radarr", RADARR_URL, tag)["state"] == "unknown"
        with pytest.raises(ArrUnreachable):
            c.ping()
    assert reach.state("radarr", RADARR_URL, tag)["why"] == reach.UNREACHABLE


def test_the_app_saying_it_has_no_such_title_still_counts(radarr, arr):
    reach.clear()
    arr.answer = lambda r: httpx.Response(404, json={"message": "NotFound"})
    with config.client("radarr", RADARR_URL, RADARR_KEY) as c, pytest.raises(ArrError):
        c.get("/movie/99999")
    assert reach.state("radarr", RADARR_URL, reach.tag(RADARR_KEY))["state"] == "ok"


def test_testing_another_key_leaves_the_saved_card_alone(admin_client, radarr, arr):
    reach.clear()
    assert pill(admin_client, radarr)["state"] == "ok"
    # A wrong key typed in the edit window and tested, then Cancel.
    r = admin_client.post(
        "/api/settings/services/radarr/test", json={"url": RADARR_URL, "api_key": "typed wrong"}
    )
    assert r.status_code >= 400
    assert pill(admin_client, radarr)["state"] == "ok"
    before = admin_client.get("/api/system/badge").json()["problems"]
    assert before == health.badge()["problems"]
    assert not [c for c in health.checks() if c["key"].startswith("reach:")]


def test_everyday_calls_keep_the_pill_up_to_date(admin_client, radarr, arr):
    reach.clear()
    arr.down = True
    with config.client("radarr", RADARR_URL, RADARR_KEY) as c, pytest.raises(ArrUnreachable):
        c.status()
    # Known already: the down app isn't asked again within RETRY.
    asked = len(arr.paths)
    assert pill(admin_client, radarr)["state"] == "down"
    assert len(arr.paths) == asked


def test_two_pages_at_once_ask_once_and_both_get_the_answer(admin_client, radarr, arr):
    reach.clear()
    with SessionLocal() as db:
        found = reach.apps(db)
    started, go = threading.Event(), threading.Event()
    pings = []

    def slow(request):
        if request.url.path.endswith("/system/status"):
            pings.append(1)
            started.set()
            go.wait(5)
        return FakeArr().handle(request)

    arr.answer = slow
    first = threading.Thread(target=reach.check, args=(found,))
    first.start()
    assert started.wait(5)
    # The second page's ask waits for the first one's answer.
    second = threading.Thread(target=reach.check, args=(found,))
    second.start()
    second.join(0.2)
    assert second.is_alive()
    go.set()
    first.join(5)
    second.join(5)
    assert not second.is_alive()
    assert len(pings) == 1
    assert reach.listing(found)["servers"][str(radarr)]["state"] == "ok"


def test_bindarr_and_arcadarr_have_pills_too(admin_client, arr):
    for app, url, key in (("bindarr", BINDARR_URL, BINDARR_KEY), ("arcadarr", ARCADARR_URL, ARCADARR_KEY)):
        r = admin_client.put(f"/api/settings/services/{app}", json={"url": url, "api_key": key})
        assert r.status_code == 200, r.text
    reach.clear()
    out = admin_client.get("/api/settings/reach").json()
    assert out["bindarr"]["state"] == "ok" and out["arcadarr"]["state"] == "ok"
    # The pings need the key (their status pages don't).
    asked = {p for p in arr.paths}
    assert "/api/wanted" in asked and "/api/platforms" in asked


def test_bindarrs_open_status_page_never_clears_a_turned_down_key(admin_client, arr):
    r = admin_client.put("/api/settings/services/bindarr", json={"url": BINDARR_URL, "api_key": BINDARR_KEY})
    assert r.status_code == 200, r.text
    reach.clear()
    with config.client("bindarr", BINDARR_URL, "an old key") as c:
        with pytest.raises(ArrError):
            c.ping()
        first = reach.state("bindarr", BINDARR_URL, reach.tag("an old key"))
        assert first["why"] == reach.KEY
        c.status()  # answers without a key
    assert reach.state("bindarr", BINDARR_URL, reach.tag("an old key")) == first


def test_only_people_who_can_change_settings_see_it(app, admin_client, radarr):
    make_user(admin_client, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.get("/api/settings/reach").status_code == 403


def test_nothing_set_up_is_nothing_to_reach(admin_client):
    assert admin_client.get("/api/settings/reach").json() == {"servers": {}}
    assert not [c for c in health.checks(deep=True) if c["key"].startswith("reach")]


def test_status_says_which_app_is_down_and_the_count_counts_it(admin_client, radarr, arr):
    reach.clear()
    checks = {c["key"]: c for c in admin_client.get("/api/system/info").json()["checks"]}
    assert checks["reach"]["ok"]
    before = admin_client.get("/api/system/badge").json()["problems"]
    arr.down = True
    reach.clear()
    checks = {c["key"]: c for c in admin_client.get("/api/system/info").json()["checks"]}
    down = checks[f"reach:radarr:{radarr}"]
    assert not down["ok"] and down["fix"] == "connections" and down["since"]
    assert down["detail"] == "Can't reach Radarr."
    assert "reach" not in checks
    assert admin_client.get("/api/system/badge").json()["problems"] == before + 1


def test_status_claims_nothing_while_it_is_still_asking(admin_client, radarr, arr, monkeypatch):
    reach.clear()
    monkeypatch.setattr(reach, "check_soon", lambda found: None)
    checks = [c["key"] for c in admin_client.get("/api/system/info").json()["checks"]]
    assert not [k for k in checks if k.startswith("reach")]


def test_the_sidebar_count_never_asks_the_apps(admin_client, radarr, arr):
    reach.clear()
    asked = len(arr.paths)
    admin_client.get("/api/system/badge")
    assert len(arr.paths) == asked


def test_the_sidebar_count_forgets_a_failure_nobody_checked(admin_client, radarr, arr, clock):
    reach.clear()
    arr.down = True
    pill(admin_client, radarr)
    assert any(c["key"].startswith("reach:") for c in health.checks())
    clock[0] += reach.STALE + 1
    assert not any(c["key"].startswith("reach:") for c in health.checks())


def test_server_names_say_which_app(admin_client):
    assert health._app_name({"app": "radarr", "name": "Radarr 4K"}) == "Radarr 4K"
    assert health._app_name({"app": "radarr", "name": "Anime"}) == "Radarr (Anime)"
    assert health._app_name({"app": "sonarr", "name": None}) == "Sonarr"
    assert health._app_name({"app": "bindarr", "name": "Bindarr"}) == "Bindarr"
