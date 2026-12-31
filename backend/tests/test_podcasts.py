"""Podcasts: from Apple's directory, through Audiobookshelf's own search.
What a request keeps is read from Audiobookshelf, never from the browser;
approving searches again and takes the feed address from that answer, then
adds the podcast with new episodes downloaded on their own and the newest
few at once."""

import json

import pytest

from requestarr.db import SessionLocal
from requestarr.models import MediaRequest
from requestarr.services import config, library, podcasts, reach, search_cache, tracking

from .conftest import make_user, sign_in
from .fake_audiobookshelf import ABS_KEY, ABS_URL, FEED_GARDEN, FEED_HARBOR, FEED_NIGHTS, FakeShelf


@pytest.fixture
def shelf(monkeypatch):
    fake = FakeShelf()
    monkeypatch.setattr(config, "TRANSPORT", fake.transport())
    # The first episodes are fetched at once, not on their own thread.
    monkeypatch.setattr(podcasts, "LATER", lambda work: work())
    search_cache.clear()
    podcasts.forget()
    return fake


SETUP = {"url": ABS_URL, "api_key": ABS_KEY, "library_id": "lib-pods", "folder_id": "fold-1"}


@pytest.fixture
def ready(admin_client, shelf):
    r = admin_client.put("/api/settings/services/audiobookshelf", json=SETUP)
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid", **extra):
    make_user(admin, name, f"{name} password 1", must_change_password=False, **extra)
    return sign_in(app, name, f"{name} password 1")


def find(client, q):
    search_cache.clear()
    return client.get("/api/search", params={"kind": "podcast", "q": q})


def ask(client, pid="1001", name="Harbor Talk", **extra):
    return client.post("/api/requests", json={"kind": "podcast", "foreign_id": pid, "name": name, **extra})


# --- the connection ------------------------------------------------------------------------


def test_testing_lists_the_podcast_libraries_and_their_folders(admin_client, shelf):
    r = admin_client.post(
        "/api/settings/services/audiobookshelf/test", json={"url": ABS_URL, "api_key": ABS_KEY}
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["version"] == "2.30.0"
    assert out["libraries"] == [
        {
            "id": "lib-pods",
            "name": "Podcasts",
            "folders": [{"id": "fold-1", "path": "/podcasts"}, {"id": "fold-2", "path": "/more/"}],
        }
    ]
    # The token goes as a Bearer token, never as an X-Api-Key.
    headers = [h for m, p, _, _, h in shelf.calls if p == "/api/me"]
    assert headers and all("x-api-key" not in h for h in headers)


def test_a_token_that_isnt_an_admins_is_refused(admin_client, shelf):
    shelf.user_type = "user"
    r = admin_client.post(
        "/api/settings/services/audiobookshelf/test", json={"url": ABS_URL, "api_key": ABS_KEY}
    )
    assert r.status_code == 502
    assert "admin" in r.json()["detail"]


def test_no_podcast_library_says_so(admin_client, shelf):
    shelf.libraries = [lib for lib in shelf.libraries if lib["mediaType"] != "podcast"]
    r = admin_client.post(
        "/api/settings/services/audiobookshelf/test", json={"url": ABS_URL, "api_key": ABS_KEY}
    )
    assert r.status_code == 502 and "no podcast library" in r.json()["detail"]


def test_a_wrong_token_or_address(admin_client, shelf):
    r = admin_client.post(
        "/api/settings/services/audiobookshelf/test", json={"url": ABS_URL, "api_key": "not it"}
    )
    assert r.status_code == 502 and "turned down" in r.json()["detail"]
    r = admin_client.post(
        "/api/settings/services/audiobookshelf/test",
        json={"url": "http://elsewhere.test", "api_key": ABS_KEY},
    )
    assert r.status_code == 502


def test_saving_needs_a_podcast_library_and_its_folder(admin_client, shelf):
    put = lambda body: admin_client.put("/api/settings/services/audiobookshelf", json=body)  # noqa: E731
    r = put({"url": ABS_URL, "api_key": ABS_KEY})
    assert (r.status_code, r.json()["detail"]) == (422, "Pick a podcast library and its folder.")
    r = put(SETUP | {"library_id": "lib-books", "folder_id": "fold-b"})
    assert (r.status_code, r.json()["detail"]) == (422, "Audiobookshelf has no such podcast library.")
    r = put(SETUP | {"folder_id": "fold-b"})
    assert (r.status_code, r.json()["detail"]) == (422, "That folder isn't in the podcast library.")
    assert put(SETUP | {"library_id": "../x"}).status_code == 422
    r = put(SETUP)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["ready"] is True and saved["api_key_set"] is True and "api_key" not in saved
    assert (saved["library_name"], saved["folder_path"], saved["keep_episodes"]) == (
        "Podcasts",
        "/podcasts",
        10,
    )
    # Episodes to keep: changed, then left out (kept as it is), 0 for all.
    assert put(SETUP | {"keep_episodes": 25}).json()["keep_episodes"] == 25
    assert put(SETUP | {"api_key": None}).json()["keep_episodes"] == 25
    assert put(SETUP | {"keep_episodes": 0}).json()["keep_episodes"] == 0
    assert put(SETUP | {"keep_episodes": 1001}).status_code == 422
    listed = admin_client.get("/api/settings/services").json()["audiobookshelf"]
    assert listed["ready"] is True and "api_key" not in listed


def test_it_has_no_webhook_but_is_followed_and_pinged(ready, shelf):
    info = ready.get("/api/settings/tracking").json()
    assert "audiobookshelf" not in info["hooks"] and "audiobookshelf" in info["apps"]
    token = info["hooks"]["bindarr"].split("token=")[1]
    assert ready.post(f"/api/hooks/audiobookshelf?token={token}").status_code == 404
    reach.clear()
    out = ready.get("/api/settings/reach").json()
    assert out["audiobookshelf"]["state"] == "ok"


# --- search --------------------------------------------------------------------------------


def test_podcasts_need_audiobookshelf(app, admin_client, shelf):
    r = find(admin_client, "harbor")
    assert r.status_code == 503 and "Podcasts can't be requested yet" in r.json()["detail"]


def test_search_goes_through_audiobookshelf_and_marks_whats_there(app, ready, shelf):
    shelf.shelve(1003, "Garden Hour", FEED_GARDEN, episodes=2)
    kid = person(app, ready)
    r = find(kid, "harbor")
    assert r.status_code == 200, r.text
    rows = r.json()
    # The one without a feed can't be added, so it isn't shown.
    assert [x["title"] for x in rows] == ["Harbor Talk", "Harbor Nights: After Dark"]
    talk, nights = rows
    assert talk["provider"] == "itunes" and talk["foreign_id"] == "1001"
    assert (talk["author"], talk["episodes"], talk["genres"]) == ("Bay Radio", 120, ["Society & Culture"])
    assert (
        talk["overview"] == "Talk from the harbor."
        and talk["poster"] == "https://covers.example.test/1001.jpg"
    )
    assert (talk["explicit"], nights["explicit"]) == (False, True)
    assert talk["state"] == "none" and talk["in_audiobookshelf"] is False
    assert "feedUrl" not in talk and "feed" not in str(talk)
    garden = find(kid, "garden").json()[0]
    assert (garden["state"], garden["have"], garden["in_audiobookshelf"]) == ("available", 2, True)
    # Asked in the server's country unless the person picked their own.
    assert shelf.searches()[0]["country"] == "us"
    assert kid.put("/api/account/place", json={"language": None, "region": "GB"}).status_code == 200
    find(kid, "garden")
    assert shelf.searches()[-1]["country"] == "gb"


def test_a_podcast_added_by_hand_without_apples_id_is_found_by_its_feed(app, ready, shelf):
    shelf.shelve(None, "Harbor Talk", FEED_HARBOR.replace("https://", "http://"), episodes=0)
    row = find(person(app, ready), "harbor talk").json()[0]
    assert (row["in_audiobookshelf"], row["state"]) == (True, "requested")


# --- asking --------------------------------------------------------------------------------


def test_asking_keeps_what_audiobookshelf_says_and_others_join(app, ready, shelf):
    kid = person(app, ready)
    r = ask(kid)
    assert r.status_code == 201, r.text
    req = r.json()
    assert (req["kind"], req["title"], req["status"]) == ("podcast", "Harbor Talk", "pending")
    assert req["note"] == "Podcast · new episodes"
    with SessionLocal() as db:
        row = db.get(MediaRequest, req["id"])
        assert (row.author, row.poster, row.provider, row.foreign_id) == (
            "Bay Radio",
            "https://covers.example.test/1001.jpg",
            "itunes",
            "1001",
        )
        assert "feeds.example.test" not in (row.details or "")
    other = person(app, ready, "sib")
    r = ask(other)
    assert r.status_code in (200, 201), r.text
    found = find(other, "harbor talk").json()[0]
    assert found["state"] == "requested"


def test_the_title_comes_from_audiobookshelf_not_the_browser(app, ready, shelf):
    kid = person(app, ready)
    find(kid, "harbor")  # found by "harbor": the words are remembered
    r = ask(kid, "1001", name="Something Else Entirely")
    assert r.status_code == 201, r.text
    assert r.json()["title"] == "Harbor Talk"


def test_odd_ids_and_unknown_podcasts_are_refused(app, ready, shelf):
    kid = person(app, ready)
    r = ask(kid, "abc")
    assert (r.status_code, r.json()["detail"]) == (422, "That isn't an Apple Podcasts number.")
    r = ask(kid, "9999", name="Harbor Talk")
    assert r.status_code == 404
    r = kid.post("/api/requests", json={"kind": "podcast", "foreign_id": "1001"})
    assert r.status_code == 422
    r = ask(kid, provider="comicvine")
    assert r.status_code == 422


def test_one_audiobookshelf_has_isnt_asked_for(app, ready, shelf):
    shelf.shelve(1003, "Garden Hour", FEED_GARDEN, episodes=3)
    shelf.shelve(1001, "Harbor Talk", FEED_HARBOR, episodes=0)
    kid = person(app, ready)
    r = ask(kid, "1003", name="Garden Hour")
    assert (r.status_code, r.json()["detail"]) == (409, "Garden Hour is on the server.")
    r = ask(kid, "1001")
    assert r.status_code == 409
    assert r.json()["detail"] == "Harbor Talk is already in Audiobookshelf: new episodes come on their own."


def test_a_role_without_podcasts_cant_search_or_ask(app, ready, shelf):
    r = ready.post("/api/roles", json={"name": "Kids", "kinds": ["movie", "music"]})
    assert r.status_code == 201, r.text
    kid = person(app, ready, role_id=r.json()["id"])
    assert find(kid, "harbor").status_code == 403
    r = ask(kid)
    assert (r.status_code, r.json()["detail"]) == (403, "Your account can't ask for podcasts.")


def test_a_podcast_counts_as_one(app, ready, shelf):
    kid = person(app, ready, limits={"podcast": 1})
    assert ask(kid).status_code == 201
    r = ask(kid, "1003", name="Garden Hour")
    assert r.status_code == 429, r.text
    assert "podcast" in r.json()["detail"]


# --- podcasts marked explicit --------------------------------------------------------------
# "Harbor Nights: After Dark" (1002) is marked explicit; "Harbor Talk" (1001) isn't.

NIGHTS = {"pid": "1002", "name": "Harbor Nights: After Dark"}


def hiding_role(admin, **extra) -> int:
    kinds = ["movie", "music", "podcast"]
    r = admin.post("/api/roles", json={"name": "Teens", "kinds": kinds, "hide_explicit": True, **extra})
    assert r.status_code == 201, r.text
    assert r.json()["hide_explicit"] is True
    return r.json()["id"]


def test_hiding_explicit_podcasts_is_a_role_option_off_by_default(app, ready, shelf):
    listed = ready.get("/api/roles").json()["roles"]
    assert [r["hide_explicit"] for r in listed] == [False, False]
    # A new role starts with it off, even when the User role has it on.
    user_role = next(r for r in listed if r["key"] == "user")
    assert ready.patch(f"/api/roles/{user_role['id']}", json={"hide_explicit": True}).json()["hide_explicit"]
    r = ready.post("/api/roles", json={"name": "Family"})
    assert r.status_code == 201 and r.json()["hide_explicit"] is False
    assert (
        ready.patch(f"/api/roles/{user_role['id']}", json={"hide_explicit": False}).json()["hide_explicit"]
        is False
    )


def test_a_hiding_role_doesnt_find_explicit_podcasts_but_admins_do(app, ready, shelf):
    teen = person(app, ready, "teen", role_id=hiding_role(ready))
    assert [x["title"] for x in find(teen, "harbor").json()] == ["Harbor Talk"]
    rows = find(ready, "harbor").json()
    assert [(x["title"], x["explicit"]) for x in rows] == [
        ("Harbor Talk", False),
        ("Harbor Nights: After Dark", True),
    ]
    # Someone with the User role sees it, marked.
    assert [x["explicit"] for x in find(person(app, ready), "harbor").json()] == [False, True]


def test_a_hiding_role_cant_ask_for_or_join_one_by_its_number(app, ready, shelf):
    teen = person(app, ready, "teen", role_id=hiding_role(ready))
    r = ask(teen, **NIGHTS)
    assert (r.status_code, r.json()["detail"]) == (
        403,
        "Your account can't ask for podcasts marked explicit.",
    )
    # Someone else asked for it: joining it is refused the same way.
    kid = person(app, ready)
    req = ask(kid, **NIGHTS).json()
    assert req["explicit"] is True
    r = ask(teen, **NIGHTS)
    assert r.status_code == 403
    assert ready.get(f"/api/requests/{req['id']}").json()["followers"] == []
    # Others are fine.
    assert ask(teen).status_code == 201


def test_asking_for_someone_uses_their_role(app, ready, shelf):
    teen = make_user(ready, "teen", "teen password 1", must_change_password=False, role_id=hiding_role(ready))
    r = ready.post("/api/requests", json={"kind": "podcast", "foreign_id": "1002", "name": NIGHTS["name"],
                                          "for_user_id": teen["id"]})  # fmt: skip
    assert r.status_code == 403
    assert r.json()["detail"] == "teen's role can't ask for that. Pick someone else, or change their role."
    # An admin is never limited by it, asking for themself.
    r = ask(ready, **NIGHTS)
    assert r.status_code == 201 and r.json()["explicit"] is True


def test_turned_on_later_the_requests_made_stay(app, ready, shelf):
    role_id = ready.post("/api/roles", json={"name": "Teens", "kinds": ["podcast"]}).json()["id"]
    teen = person(app, ready, "teen", role_id=role_id)
    req = ask(teen, **NIGHTS).json()
    assert ready.patch(f"/api/roles/{role_id}", json={"hide_explicit": True}).status_code == 200
    mine = teen.get("/api/requests/mine").json()["requests"]
    assert [r["id"] for r in mine] == [req["id"]] and mine[0]["explicit"] is True
    assert teen.get(f"/api/requests/{req['id']}").status_code == 200


def test_a_hiding_role_that_sees_everyones_doesnt_see_others_explicit_ones(app, ready, shelf):
    teen = person(app, ready, "teen", role_id=hiding_role(ready, see_others=True))
    kid = person(app, ready)
    nights = ask(kid, **NIGHTS).json()
    talk = ask(kid).json()
    assert [r["id"] for r in teen.get("/api/requests").json()] == [talk["id"]]
    everyone = teen.get("/api/requests/mine", params={"whose": "everyone"}).json()
    assert [r["id"] for r in everyone["requests"]] == [talk["id"]] and everyone["total"] == 1
    assert teen.get(f"/api/requests/{nights['id']}").status_code == 404
    # Admins see both.
    assert {r["id"] for r in ready.get("/api/requests").json()} == {nights["id"], talk["id"]}


def test_a_hiding_role_cant_report_an_explicit_podcast(app, ready, shelf):
    shelf.shelve(1002, NIGHTS["name"], FEED_NIGHTS, episodes=2, explicit=True)
    teen = person(app, ready, "teen", role_id=hiding_role(ready, report=True))
    body = {"type": "episodes", "kind": "podcast", "provider": "itunes", "foreign_id": "1002"}
    assert teen.post("/api/problems", json=body).status_code == 404
    assert person(app, ready).post("/api/problems", json=body).status_code == 201


# --- approving and following ---------------------------------------------------------------


def test_approving_adds_it_with_the_feed_from_audiobookshelfs_search(app, ready, shelf):
    kid = person(app, ready)
    req = ask(kid).json()
    # The feed moved since it was asked for: the new address is the one sent.
    moved = "https://feeds.example.test/harbor-talk-new.xml"
    shelf.directory[0]["feedUrl"] = moved
    shelf.feeds[moved] = shelf.feeds[FEED_HARBOR]
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    [body] = shelf.sent("POST", "/api/podcasts")
    assert (body["libraryId"], body["folderId"], body["path"]) == (
        "lib-pods",
        "fold-1",
        "/podcasts/Harbor Talk",
    )
    md = body["media"]["metadata"]
    assert (md["feedUrl"], md["itunesId"], md["title"], md["author"]) == (
        moved,
        "1001",
        "Harbor Talk",
        "Bay Radio",
    )
    assert body["media"]["autoDownloadEpisodes"] is True
    [settings] = [b for b in shelf.sent("PATCH", "/api/items/li-1/media")]
    assert settings == {"autoDownloadEpisodes": True, "maxEpisodesToKeep": 10, "maxNewEpisodesToDownload": 3}
    # The newest three, newest first.
    [episodes] = shelf.sent("POST", "/api/podcasts/li-1/download-episodes")
    assert [e["title"] for e in episodes] == ["Episode 5", "Episode 4", "Episode 3"]
    with SessionLocal() as db:
        assert db.get(MediaRequest, req["id"]).arr_id == 1001

    tracking.check_now("audiobookshelf")
    assert kid.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    alerts = kid.get("/api/alerts").json()["alerts"]
    assert any("Harbor Talk" in a["title"] for a in alerts)


def test_keeping_every_episode_still_gets_the_first_few(app, ready, shelf):
    assert (
        ready.put("/api/settings/services/audiobookshelf", json=SETUP | {"keep_episodes": 0}).status_code
        == 200
    )
    req = ask(person(app, ready)).json()
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    [settings] = shelf.sent("PATCH", "/api/items/li-1/media")
    assert settings["maxEpisodesToKeep"] == 0
    [episodes] = shelf.sent("POST", "/api/podcasts/li-1/download-episodes")
    assert len(episodes) == 3


def test_keeping_one_episode_gets_one(app, ready, shelf):
    ready.put("/api/settings/services/audiobookshelf", json=SETUP | {"keep_episodes": 1})
    req = ask(person(app, ready)).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    [episodes] = shelf.sent("POST", "/api/podcasts/li-1/download-episodes")
    assert [e["title"] for e in episodes] == ["Episode 5"]


def test_a_feed_audiobookshelf_cant_read_still_adds_the_podcast(app, ready, shelf):
    shelf.feeds.pop(FEED_HARBOR)
    req = ask(person(app, ready)).json()
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    assert shelf.sent("POST", "/api/podcasts") and not shelf.sent(
        "POST", "/api/podcasts/li-1/download-episodes"
    )
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "approved"


def test_one_added_by_hand_since_is_used_not_added_again(app, ready, shelf):
    req = ask(person(app, ready)).json()
    item = shelf.shelve(1001, "Harbor Talk", FEED_HARBOR, episodes=4)
    r = ready.post(f"/api/requests/{req['id']}/approve")
    assert r.json()["status"] == "approved", r.text
    assert shelf.sent("POST", "/api/podcasts") == []
    assert shelf.sent("PATCH", f"/api/items/{item}/media") == []
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"


def test_one_apple_no_longer_lists_fails_and_says_so(app, ready, shelf):
    req = ask(person(app, ready)).json()
    shelf.directory = shelf.directory[1:]
    r = ready.post(f"/api/requests/{req['id']}/approve")
    out = r.json()
    assert out["status"] == "failed", r.text
    assert "doesn't find it any more" in (out.get("error") or "")
    assert shelf.sent("POST", "/api/podcasts") == []


def test_a_folder_name_another_podcast_has_gets_apples_id_after_it(app, ready, shelf):
    shelf.shelve(None, "Harbor Talk", "https://feeds.example.test/another.xml")
    req = ask(person(app, ready)).json()
    out = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert out["status"] == "approved", out
    tried = [b["path"] for b in shelf.sent("POST", "/api/podcasts")]
    assert tried == ["/podcasts/Harbor Talk", "/podcasts/Harbor Talk (1001)"]


def test_both_folder_names_taken_fails_in_audiobookshelfs_words(app, ready, shelf):
    shelf.shelve(None, "Harbor Talk", "https://feeds.example.test/another.xml")
    shelf.shelve(None, "Harbor Talk (1001)", "https://feeds.example.test/a-third.xml")
    req = ask(person(app, ready)).json()
    out = ready.post(f"/api/requests/{req['id']}/approve").json()
    assert out["status"] == "failed" and "Podcast already exists" in (out.get("error") or "")


def test_the_library_folder_is_read_again_when_approving(app, ready, shelf):
    kid = person(app, ready)
    # Its path changed in Audiobookshelf since it was saved here.
    shelf.libraries[0]["folders"][0]["fullPath"] = "/podcasts-moved"
    req = ask(kid).json()
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    [body] = shelf.sent("POST", "/api/podcasts")
    assert body["path"] == "/podcasts-moved/Harbor Talk"
    # Taken out of Audiobookshelf: nothing is added, and it says what to do.
    shelf.libraries[0]["folders"] = shelf.libraries[0]["folders"][1:]
    other = ask(kid, "1003", "Garden Hour").json()
    out = ready.post(f"/api/requests/{other['id']}/approve").json()
    assert out["status"] == "failed" and "pick it again" in (out.get("error") or "")
    assert len(shelf.sent("POST", "/api/podcasts")) == 1


def test_with_no_episode_after_half_an_hour_the_first_are_asked_for_once_more(app, ready, shelf):
    # The feed can't be read at first: added, but nothing downloads.
    episodes = shelf.feeds.pop(FEED_HARBOR)
    req = ask(person(app, ready)).json()
    assert ready.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    assert shelf.sent("POST", "/api/podcasts/li-1/download-episodes") == []
    tracking.check_now("audiobookshelf")
    assert shelf.sent("POST", "/api/podcasts/li-1/download-episodes") == []
    # Half an hour on, with the feed back, the newest three are asked for.
    shelf.feeds[FEED_HARBOR] = episodes
    with SessionLocal() as db:
        row = db.get(MediaRequest, req["id"])
        info = json.loads(row.details)
        info["sent_at"] -= podcasts.RETRY_AFTER + 1
        row.details = json.dumps(info)
        db.commit()
    tracking.check_now("audiobookshelf")
    [again] = shelf.sent("POST", "/api/podcasts/li-1/download-episodes")
    assert [e["title"] for e in again] == ["Episode 5", "Episode 4", "Episode 3"]
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    # Only once.
    shelf.items["li-1"]["media"]["episodes"] = []
    tracking.check_now("audiobookshelf")
    assert len(shelf.sent("POST", "/api/podcasts/li-1/download-episodes")) == 1


def test_taken_out_of_audiobookshelf_is_removed_unless_added_again(app, ready, shelf):
    req = ask(person(app, ready)).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    shelf.items["li-1"]["media"]["episodes"] = []
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "approved"
    # Deleted and added again by hand: found by Apple's id.
    shelf.items.pop("li-1")
    again = shelf.shelve(1001, "Harbor Talk", FEED_HARBOR, episodes=1)
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    with SessionLocal() as db:
        assert podcasts.item_id(db.get(MediaRequest, req["id"])) == again


def test_added_again_by_its_feed_alone_is_found(app, ready, shelf):
    req = ask(person(app, ready)).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    shelf.items.pop("li-1")
    # Added again by its feed address, so without Apple's id.
    again = shelf.shelve(None, "Harbor Talk", FEED_HARBOR, episodes=1)
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "available"
    with SessionLocal() as db:
        assert podcasts.item_id(db.get(MediaRequest, req["id"])) == again


def test_one_gone_from_audiobookshelf_is_removed(app, ready, shelf):
    req = ask(person(app, ready)).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    shelf.items.clear()
    tracking.check_now("audiobookshelf")
    assert ready.get(f"/api/requests/{req['id']}").json()["status"] == "removed"


# --- the folder name ---------------------------------------------------------------------


def test_folder_names_are_made_as_audiobookshelf_makes_them():
    assert podcasts.folder_name("Talk: The Show?") == "Talk - The Show"
    assert podcasts.folder_name('A/B\\C*D|E"F<G>') == "ABCDEFG"
    assert podcasts.folder_name("Trailing dots...  ") == "Trailing dots"
    assert podcasts.folder_name("CON") == ""
    assert podcasts.folder_name("...") == ""
    assert len(podcasts.folder_name("x" * 400).encode()) <= 255
    assert podcasts._path("/more/", "CON", "1001") == "/more/Podcast 1001"
    # Never "." or "..", however the spaces around them are written.
    for title in ("..\u2003", ".\u00a0", " . . ", "\u3000..\u3000"):
        assert podcasts.folder_name(title) == "", repr(title)
        assert podcasts._path("/p", title, "7") == "/p/Podcast 7"
    assert podcasts._path("/p", "Harbor Talk", "1001", own=True) == "/p/Harbor Talk (1001)"


# --- links and problem reports -------------------------------------------------------------


def test_listen_in_bookend_goes_to_its_podcast_page(app, ready, shelf):
    assert ready.put("/api/settings/links", json={"bookend": "https://listen.example.org"}).status_code == 200
    shelf.shelve(1003, "Garden Hour", FEED_GARDEN, episodes=2)
    garden = find(ready, "garden").json()[0]
    assert garden["play"]["url"] == "https://listen.example.org/podcasts/show/li-1"
    assert garden["play"]["verb"] == "listen"
    assert library.link_for("podcast", {"item_id": "../etc"})["url"] == "https://listen.example.org/podcasts"


def test_reporting_a_problem_with_a_podcast_on_the_server(app, ready, shelf):
    shelf.shelve(1003, "Garden Hour", FEED_GARDEN, episodes=2)
    shelf.shelve(1001, "Harbor Talk", FEED_HARBOR, episodes=0)
    kid = person(app, ready)
    body = {"kind": "podcast", "provider": "itunes", "foreign_id": "1003"}
    r = kid.post("/api/problems", json={"type": "episodes", **body})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["title"], p["type_label"]) == ("Garden Hour", "Missing episodes")
    assert p["can_fix"]["search"] is False and "Audiobookshelf" in p["can_fix"]["why"]
    r = kid.post("/api/problems", json={"type": "wrong", **body})
    assert r.status_code == 201 and r.json()["type_label"] == "Wrong podcast or episode"
    r = kid.post("/api/problems", json={"type": "pages", **body})
    assert r.status_code == 422 and "doesn't fit a podcast" in r.json()["detail"]
    # No episode on the server yet, or not Apple's number.
    assert kid.post("/api/problems", json={"type": "play", **body, "foreign_id": "1001"}).status_code == 404
    assert kid.post("/api/problems", json={"type": "play", **body, "foreign_id": "x1"}).status_code == 422
