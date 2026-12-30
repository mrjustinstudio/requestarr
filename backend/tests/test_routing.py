"""Tags and rules for where requests go (services/routing.py,
api/routing.py): each server's tags and the asker's tag, and rules by
genre, language, keyword, profile or role that pick the server, profile,
folder and more tags."""

import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest, RoutingRule
from requestarr.services import routing

from . import test_servers
from .test_servers import (
    RADARR_4K_URL,
    SONARR_4K_URL,
    add_server,
    ask,
    by_name,
    person,
    role_with_4k,
    server_body,
)

# The server tests' fixtures: fake Radarr, Sonarr and TMDB, all connected.
fakes = test_servers.fakes
ready = test_servers.ready


def servers(admin) -> dict:
    return admin.get("/api/settings/servers").json()


def tag_labels(fake, app: str, ids: list[int]) -> list[str]:
    names = {t["id"]: t["label"] for t in fake.tags[app]}
    return [names[i] for i in ids]


def second(admin, service="radarr", name="Radarr anime", **extra) -> dict:
    """Another HD server, on the other fake (the 4K one's address)."""
    url = RADARR_4K_URL if service == "radarr" else SONARR_4K_URL
    listing = add_server(admin, service, name, four_k=False, url=url, **extra)
    return by_name(listing, service)[name]


def rule(admin, status=201, **body) -> dict:
    r = admin.post("/api/settings/routing", json={"name": "Rule", **body})
    assert r.status_code == status, r.text
    return r.json()


def approve(admin, request_id) -> dict:
    r = admin.post(f"/api/requests/{request_id}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved", r.json()
    return r.json()


# --- tags -------------------------------------------------------------------------------


def test_clean_tags():
    assert routing.clean_tags("Family, kids room,family,") == ["family", "kids-room"]
    assert routing.clean_tags(["4K_HDR"]) == ["4k-hdr"]
    for bad in ("a/b", "x" * 41, "emoji-🙂"):
        with pytest.raises(routing.RoutingError):
            routing.clean_tags([bad])
    with pytest.raises(routing.RoutingError):
        routing.clean_tags([f"t{n}" for n in range(11)])


def test_a_servers_tags_and_the_askers_tag_go_with_a_request(app, ready, fakes):
    radarr = servers(ready)["radarr"][0]
    body = server_body("radarr", api_key=None, tags=["Family", "kids room"], tag_requester=True)
    r = ready.put("/api/settings/services/radarr", json=body)
    assert r.status_code == 200, r.text
    radarr = servers(ready)["radarr"][0]
    assert (radarr["tags"], radarr["tag_requester"]) == (["family", "kids-room"], True)
    r = ready.put("/api/settings/services/radarr", json=server_body("radarr", api_key=None, tags=["a/b"]))
    assert r.status_code == 422 and "letters, numbers and dashes" in r.json()["detail"]
    kid = person(app, ready, "Kid Two")
    req = ask(kid, kind="movie", tmdb_id=603)
    approve(ready, req["id"])
    (sent,) = fakes.arr.posts("radarr", "/movie")
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    assert tag_labels(fakes.arr, "radarr", sent["tags"]) == ["family", "kids-room", f"{kid_id}-kid-two"]
    # A tag Radarr has already is used, not made again.
    fakes.arr.tags["radarr"] = [{"id": 9, "label": "family"}]
    req = ask(kid, kind="movie", tmdb_id=604)
    approve(ready, req["id"])
    assert fakes.arr.posts("radarr", "/movie")[-1]["tags"][0] == 9
    # Leaving tags out of a save keeps them.
    r = ready.put("/api/settings/services/radarr", json=server_body("radarr", api_key=None))
    assert servers(ready)["radarr"][0]["tags"] == ["family", "kids-room"]


def test_a_title_radarr_has_already_gets_the_tags_too(app, ready, fakes):
    fakes.arr.have_movie(603, has_file=False, monitored=True)
    r = ready.put(
        "/api/settings/services/radarr", json=server_body("radarr", api_key=None, tags=["requested"])
    )
    assert r.status_code == 200, r.text
    req = ask(person(app, ready), kind="movie", tmdb_id=603)
    approve(ready, req["id"])
    assert fakes.arr.posts("radarr", "/movie") == []
    (movie,) = fakes.arr.radarr_library.values()
    assert tag_labels(fakes.arr, "radarr", movie["tags"]) == ["requested"]


def test_sonarr_tags_for_seasons_and_single_episodes(app, ready, fakes):
    r = ready.put(
        "/api/settings/services/sonarr", json=server_body("sonarr", api_key=None, tags=["tv-night"])
    )
    assert r.status_code == 200, r.text
    kid = person(app, ready)
    req = ask(kid, kind="tv", tvdb_id=81189, seasons=[1])
    approve(ready, req["id"])
    (sent,) = fakes.arr.posts("sonarr", "/series")
    assert tag_labels(fakes.arr, "sonarr", sent["tags"]) == ["tv-night"]


# --- rules ------------------------------------------------------------------------------


def test_a_genre_rule_sends_a_movie_to_another_radarr(app, ready, fakes):
    other = second(ready)
    made = rule(
        ready,
        name="Sci-fi",
        server_id=other["id"],
        genres=[878],
        quality_profile_id=4,
        root_folder="/movies",
        tags=["Sci-Fi"],
    )
    (saved,) = made["rules"]
    assert (saved["quality_profile_name"], saved["tags"], saved["on"]) == ("HD-1080p", ["sci-fi"], True)
    kid = person(app, ready)
    matrix = ask(kid, kind="movie", tmdb_id=603)  # Action, Science Fiction
    reloaded = ask(kid, kind="movie", tmdb_id=604)  # no genres
    # A waiting request says where it will go, and why.
    choices = ready.get(f"/api/requests/{matrix['id']}/edit").json()
    assert (choices["server"], choices["rule"], choices["default_quality_profile_id"]) == (
        "Radarr anime",
        "Sci-fi",
        4,
    )
    assert ready.get(f"/api/requests/{reloaded['id']}/edit").json()["rule"] is None
    approve(ready, matrix["id"])
    approve(ready, reloaded["id"])
    (sent,) = fakes.uhd.posts("radarr", "/movie")
    assert (sent["tmdbId"], sent["qualityProfileId"], sent["rootFolderPath"]) == (603, 4, "/movies")
    assert tag_labels(fakes.uhd, "radarr", sent["tags"]) == ["sci-fi"]
    assert [m["tmdbId"] for m in fakes.arr.posts("radarr", "/movie")] == [604]
    with SessionLocal() as db:
        assert db.get(MediaRequest, matrix["id"]).server_id == other["id"]


def test_an_admins_pick_wins_over_the_rules(app, ready, fakes):
    other = second(ready)
    rule(ready, server_id=other["id"], genres=[878], quality_profile_id=4)
    req = ask(person(app, ready), kind="movie", tmdb_id=603)
    r = ready.patch(f"/api/requests/{req['id']}", json={"quality_profile_id": 7})
    assert r.status_code == 200, r.text
    approve(ready, req["id"])
    (sent,) = fakes.uhd.posts("radarr", "/movie")
    assert sent["qualityProfileId"] == 7, "the server is the rule's, the profile the admin's"


def test_keyword_and_language_rules_for_shows(app, ready, fakes):
    other = second(ready, "sonarr", "Sonarr anime")
    assert ready.get("/api/settings/routing/keywords", params={"q": "anime"}).json()[0] == {
        "id": 210024,
        "name": "anime",
    }
    rule(ready, name="Japanese", server_id=other["id"], languages=["ja"])
    rule(
        ready,
        name="Anime",
        server_id=other["id"],
        keywords=[{"id": 210024, "name": "anime"}],
        root_folder="/anime",
    )
    kid = person(app, ready)
    bad = ask(kid, kind="tv", tvdb_id=81189, seasons=[1])  # keyword "anime" in the fake, English
    got = ask(kid, kind="tv", tvdb_id=121361, seasons=[1])  # neither
    assert ready.get(f"/api/requests/{bad['id']}/edit").json()["rule"] == "Anime"
    approve(ready, bad["id"])
    approve(ready, got["id"])
    (sent,) = fakes.uhd.posts("sonarr", "/series")
    assert (sent["tvdbId"], sent["rootFolderPath"]) == (81189, "/anime")
    assert [s["tvdbId"] for s in fakes.arr.posts("sonarr", "/series")] == [121361]


def test_who_asked_rules_and_the_first_match_wins(app, ready, fakes):
    other = second(ready)
    fans = role_with_4k(ready)
    fan = person(app, ready, "fan", role_id=fans)
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    rule(ready, name="Fans", server_id=other["id"], role_ids=[fans])
    listing = rule(
        ready, name="Kid to default", server_id=servers(ready)["radarr"][0]["id"], user_ids=[kid_id]
    )
    assert [r["name"] for r in listing["rules"]] == ["Fans", "Kid to default"]
    a = ask(fan, kind="movie", tmdb_id=603)
    b = ask(kid, kind="movie", tmdb_id=604)
    assert ready.get(f"/api/requests/{a['id']}/edit").json()["server"] == "Radarr anime"
    assert ready.get(f"/api/requests/{b['id']}/edit").json()["rule"] == "Kid to default"
    # An everyone rule above them takes everything; turned off, it's skipped.
    everyone = rule(ready, name="Everyone", server_id=other["id"])["rules"][-1]
    for _ in range(2):
        ready.post(f"/api/settings/routing/{everyone['id']}/move", json={"by": -1})
    order = ready.get("/api/settings/routing").json()["rules"]
    assert [r["name"] for r in order] == ["Everyone", "Fans", "Kid to default"]
    assert ready.get(f"/api/requests/{b['id']}/edit").json()["rule"] == "Everyone"
    r = ready.put(
        f"/api/settings/routing/{everyone['id']}",
        json={"name": "Everyone", "server_id": other["id"], "on": False},
    )
    assert r.status_code == 200, r.text
    assert ready.get(f"/api/requests/{b['id']}/edit").json()["rule"] == "Kid to default"


def test_a_removed_role_or_profile_leaves_the_rules_that_named_it(app, ready, fakes):
    other = second(ready)
    spare = ready.post("/api/roles", json={"name": "Spare"}).json()
    roles = ready.get("/api/roles").json()["roles"]
    spare_id = next(r["id"] for r in roles if r["name"] == "Spare")
    user_role = next(r["id"] for r in roles if r["key"] == "user")
    kid = person(app, ready)
    kid_id = kid.get("/api/auth/status").json()["user"]["id"]
    both = rule(ready, name="Both", server_id=other["id"], role_ids=[spare_id, user_role])["rules"][-1]
    only = rule(ready, name="Only spare", server_id=other["id"], role_ids=[spare_id])["rules"][-1]
    kid_rule = rule(ready, name="Kid", server_id=other["id"], user_ids=[kid_id])["rules"][-1]
    assert spare and ready.delete(f"/api/roles/{spare_id}").status_code == 204
    assert ready.delete(f"/api/users/{kid_id}").status_code == 204
    after = {r["name"]: r for r in ready.get("/api/settings/routing").json()["rules"]}
    assert after["Both"]["role_ids"] == [user_role] and after["Both"]["on"] is True
    # Named only the removed ones: still matches nobody, so it's off, not everyone's.
    assert after["Only spare"]["role_ids"] == [] and after["Only spare"]["on"] is False
    assert after["Kid"]["user_ids"] == [] and after["Kid"]["on"] is False
    # And each can be saved again as it is.
    for r in (both, only, kid_rule):
        shown = after[r["name"]]
        body = {k: shown[k] for k in ("name", "server_id", "role_ids", "user_ids", "on")}
        put = ready.put(f"/api/settings/routing/{r['id']}", json=body)
        assert put.status_code == 200, put.text
    # System > Events says which rules went off.
    events = ready.get("/api/system/events").json()["events"]
    off = sorted(e["target"] for e in events if e["action"] == "rule.turn_off")
    assert off == ["Kid", "Only spare"]


def test_deleting_your_own_profile_leaves_the_rules_that_named_you(app, ready, fakes):
    other = second(ready)
    fan = person(app, ready, "fan")
    fan_id = fan.get("/api/auth/status").json()["user"]["id"]
    rule(ready, name="Fan", server_id=other["id"], user_ids=[fan_id])
    assert fan.post("/api/account/delete", json={"password": "fan password 1"}).json() == {"ok": True}
    (shown,) = ready.get("/api/settings/routing").json()["rules"]
    assert shown["user_ids"] == [] and shown["on"] is False


def test_a_4k_rule_only_takes_4k_requests(app, ready, fakes):
    add_server(ready, "radarr", "Radarr 4K")
    uhd = by_name(servers(ready), "radarr")["Radarr 4K"]
    rule(ready, name="4K tags", server_id=uhd["id"], tags=["uhd"])
    fan = person(app, ready, "fan", role_id=role_with_4k(ready))
    hd = ask(fan, kind="movie", tmdb_id=603)
    four_k = ask(fan, kind="movie", tmdb_id=603, four_k=True)
    assert ready.get(f"/api/requests/{hd['id']}/edit").json()["rule"] is None
    assert ready.get(f"/api/requests/{four_k['id']}/edit").json()["rule"] == "4K tags"
    approve(ready, four_k["id"])
    (sent,) = fakes.uhd.posts("radarr", "/movie")
    assert tag_labels(fakes.uhd, "radarr", sent["tags"]) == ["uhd"]


def test_without_tmdb_content_rules_are_skipped(app, ready, fakes, monkeypatch):
    other = second(ready)
    rule(ready, server_id=other["id"], genres=[878])
    req = ask(person(app, ready), kind="movie", tmdb_id=603)
    real = fakes.tmdb.handle

    def down(request):
        if "keywords" in request.url.params.get("append_to_response", ""):
            raise __import__("httpx").ConnectError("down", request=request)
        return real(request)

    monkeypatch.setattr(fakes.tmdb, "handle", down)
    approve(ready, req["id"])
    assert [m["tmdbId"] for m in fakes.arr.posts("radarr", "/movie")] == [603], "the default server took it"


def test_rule_checks_and_who_can_change_them(app, ready, fakes):
    other = second(ready)
    rule(ready, 422, name=" ", server_id=other["id"])
    rule(ready, 422, server_id=999)
    rule(ready, 422, server_id=other["id"], quality_profile_id=99)
    rule(ready, 422, server_id=other["id"], root_folder="/nope")
    rule(ready, 422, server_id=other["id"], languages=["english"])
    rule(ready, 422, server_id=other["id"], user_ids=[999])
    page = ready.get("/api/settings/routing").json()
    assert {g["name"] for g in page["genres"]["movie"]} >= {"Action", "Science Fiction"}
    assert "ja" in page["languages"] and page["rules"] == []
    assert {s["name"] for s in page["servers"]} >= {"Radarr", "Radarr anime", "Sonarr"}
    opts = ready.get(f"/api/settings/routing/servers/{other['id']}/options").json()
    assert opts["root_folders"] == ["/movies"] and {p["id"] for p in opts["quality_profiles"]} == {4, 7}
    kid = person(app, ready)
    assert kid.get("/api/settings/routing").status_code == 403
    assert kid.post("/api/settings/routing", json={"name": "x", "server_id": other["id"]}).status_code == 403
    # Removing the server removes its rules.
    made = rule(ready, server_id=other["id"])["rules"][0]
    assert ready.delete(f"/api/settings/servers/{other['id']}").status_code == 200
    with SessionLocal() as db:
        assert db.get(RoutingRule, made["id"]) is None
    assert ready.delete(f"/api/settings/routing/{made['id']}").status_code == 404


def test_requester_tag():
    class U:
        id = 7
        username = "Mom Smith!"

    assert routing.requester_tag(U()) == "7-mom-smith"
    U.username = "日本"
    assert routing.requester_tag(U()) == "7"
    assert routing.requester_tag(None) is None
