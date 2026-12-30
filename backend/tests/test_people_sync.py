"""Keeping media-server people in step (services/people_sync.py): new
people get profiles, people who lost access have theirs turned off and back
on, Plex emails are copied, and people to leave out are left alone. plex.tv
and the servers are the fakes from test_media."""

from requestarr.db import SessionLocal
from requestarr.models import MediaLink, User
from requestarr.services import people_sync

from . import test_media
from .conftest import client_for, make_user, sign_in
from .test_media import FRIEND, SERVER, _jellyfin, _plex, _profiles

fake = test_media.fake
plex_ready = test_media.plex_ready
# Everyone the fake Plex server is shared with: Friend and Cousin Ray.
ORIGINAL = test_media.SHARED

ONLY_FRIEND = f"""<?xml version="1.0" encoding="UTF-8"?>
<MediaContainer size="1">
  <User id="22" title="Friend" username="Friend" email="{{email}}">
    <Server id="1" machineIdentifier="{SERVER}" name="Home" owned="1"/>
  </User>
</MediaContainer>"""
NOBODY = '<?xml version="1.0" encoding="UTF-8"?><MediaContainer size="0"></MediaContainer>'


def save(admin, kind="plex", status=200, **body):
    r = admin.put(f"/api/settings/media/{kind}/sync", json=body)
    assert r.status_code == status, r.text
    return r.json()


def run(admin, kind="plex") -> dict:
    r = admin.post(f"/api/settings/media/{kind}/sync/run")
    assert r.status_code == 200, r.text
    return r.json()["result"]


def new_role(admin, name="Family") -> int:
    r = admin.post("/api/roles", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def email_of(username) -> str | None:
    with SessionLocal() as db:
        return db.query(User).filter_by(username=username).one().email


def test_new_plex_people_get_profiles_with_the_role_and_email(plex_ready, fake):
    family = new_role(plex_ready)
    saved = save(plex_ready, new=True, role_id=family, emails=True)
    assert saved["plex"]["sync"] | {"last": None} == {
        "new": True,
        "role_id": family,
        "off": False,
        "emails": True,
        "skip": [],
        "last": None,
    }
    got = run(plex_ready)
    assert (got["made"], got["look_alike"], got["error"]) == (2, [], None)
    people = _profiles(plex_ready)
    assert {"Friend", "Cousin Ray"} <= set(people) and "Elsewhere" not in people
    friend = people["Friend"]
    assert (friend["role_id"], email_of("Friend")) == (family, "f@example.com")
    assert email_of("Cousin Ray") is None
    # Nothing new the second time; how it went is kept.
    assert run(plex_ready)["made"] == 0
    last = plex_ready.get("/api/settings/media").json()["plex"]["sync"]["last"]
    assert last["made"] == 0 and last["at"]


def test_a_look_alike_is_left_for_the_admin_and_leave_out_is_kept(plex_ready, fake):
    make_user(plex_ready, "friend", "friend password 1")
    save(
        plex_ready, new=True, skip=[{"ref": "33", "name": "Cousin Ray"}, {"ref": "33", "name": "Cousin Ray"}]
    )
    got = run(plex_ready)
    assert (got["made"], got["look_alike"]) == (0, ["Friend"])
    assert "Cousin Ray" not in _profiles(plex_ready)
    assert plex_ready.get("/api/settings/media").json()["plex"]["sync"]["skip"] == [
        {"ref": "33", "name": "Cousin Ray"}
    ]


def test_lost_access_turns_a_profile_off_and_back_on(plex_ready, fake, monkeypatch):
    save(plex_ready, new=True)
    run(plex_ready)
    # Without "turn off", lost access is only counted.
    monkeypatch.setattr(test_media, "SHARED", ONLY_FRIEND.replace("{email}", "f@example.com"))
    save(plex_ready, new=True, off=False)
    got = run(plex_ready)
    assert (got["lost"], got["turned_off"]) == (1, 0)
    save(plex_ready, new=True, off=True)
    got = run(plex_ready)
    assert (got["lost"], got["turned_off"]) == (1, 1)
    people = _profiles(plex_ready)
    assert people["Cousin Ray"]["is_active"] is False and people["Friend"]["is_active"] is True
    assert people["Boss"]["is_active"] is True, "the owner and admins are never turned off"
    # Access back: the profile comes back on.
    monkeypatch.setattr(test_media, "SHARED", ORIGINAL)
    got = run(plex_ready)
    assert got["back_on"] == 1 and _profiles(plex_ready)["Cousin Ray"]["is_active"] is True
    # System > Events: each run by hand, the profiles it made, and the one turned off and back on.
    events = [
        (e["who"], e["action"], e["target"])
        for e in plex_ready.get("/api/system/events", params={"area": "user"}).json()["events"]
    ]
    assert events[:2] == [(None, "user.access_back", "Cousin Ray"), ("Boss", "user.sync", "Plex")]
    assert (None, "user.lost_access", "Cousin Ray") in events
    assert (None, "user.made", "Cousin Ray") in events
    assert events.count(("Boss", "user.sync", "Plex")) == 4


def test_an_empty_list_turns_nobody_off_and_admins_choice_stays(plex_ready, fake, monkeypatch):
    save(plex_ready, new=True, off=True)
    run(plex_ready)
    monkeypatch.setattr(test_media, "SHARED", NOBODY)
    got = run(plex_ready)
    assert (got["lost"], got["turned_off"], got["held"]) == (2, 0, True)
    assert all(p["is_active"] for p in _profiles(plex_ready).values())
    # Turned off by the admin: access coming back doesn't turn it on.
    with SessionLocal() as db:
        cousin = db.query(User).filter_by(username="Cousin Ray").one()
        cousin.is_active = False
        db.commit()
    monkeypatch.setattr(test_media, "SHARED", ORIGINAL)
    assert run(plex_ready)["back_on"] == 0
    assert _profiles(plex_ready)["Cousin Ray"]["is_active"] is False


def test_signing_in_again_with_access_turns_the_profile_back_on(plex_ready, fake, monkeypatch, app):
    save(plex_ready, new=True, off=True)
    run(plex_ready)
    monkeypatch.setattr(
        test_media,
        "SHARED",
        ONLY_FRIEND.replace(
            'id="22" title="Friend" username="Friend"', 'id="33" title="Cousin Ray" username=""'
        ),
    )
    assert run(plex_ready)["turned_off"] == 1
    assert _profiles(plex_ready)["Friend"]["is_active"] is False
    # Plex says the friend can use the server again: signing in works.
    r = _plex(client_for(app), fake, FRIEND)
    assert r.status_code == 200, r.text
    assert _profiles(plex_ready)["Friend"]["is_active"] is True
    with SessionLocal() as db:
        assert db.query(MediaLink).filter_by(ref="22").one().lost_at is None


def test_plex_emails_only_replace_what_plex_gave(plex_ready, fake, monkeypatch):
    save(plex_ready, new=True)
    run(plex_ready)
    assert email_of("Friend") is None, "copying emails was off"
    # Turned on later: the empty email is filled.
    save(plex_ready, new=True, emails=True)
    assert run(plex_ready)["emails"] == 1
    assert email_of("Friend") == "f@example.com"
    monkeypatch.setattr(test_media, "SHARED", ONLY_FRIEND.replace("{email}", "new@example.com"))
    save(plex_ready, emails=True)
    assert run(plex_ready)["emails"] == 1
    assert email_of("Friend") == "new@example.com"
    # The person typed their own: Plex's next change leaves it.
    with SessionLocal() as db:
        friend = db.query(User).filter_by(username="Friend").one()
        friend.email = "mine@example.com"
        db.commit()
    monkeypatch.setattr(test_media, "SHARED", ONLY_FRIEND.replace("{email}", "newer@example.com"))
    assert run(plex_ready)["emails"] == 0
    assert email_of("Friend") == "mine@example.com"


def test_jellyfin_turned_off_accounts_lose_access(admin_client, fake):
    _jellyfin(admin_client)
    save(admin_client, "jellyfin", new=True, off=True, emails=True)
    assert admin_client.get("/api/settings/media").json()["jellyfin"]["sync"]["emails"] is False
    got = run(admin_client, "jellyfin")
    assert got["made"] == 2, "Ann and Nopass; Off is turned off on Jellyfin"
    assert "Off" not in _profiles(admin_client)
    fake.jellyfin[("ann", "ann pw")]["Policy"] = {"IsDisabled": True}
    assert run(admin_client, "jellyfin")["turned_off"] == 1
    assert _profiles(admin_client)["Ann"]["is_active"] is False


def test_the_timer_runs_only_what_is_turned_on(plex_ready, fake, admin_client):
    people_sync.run_now()
    assert "Friend" not in _profiles(plex_ready), "nothing is on yet"
    save(plex_ready, new=True)
    people_sync.run_now()
    assert "Friend" in _profiles(plex_ready)


def test_only_admins_and_known_roles(plex_ready, fake, app):
    make_user(plex_ready, "kid", "kid password 1", must_change_password=False)
    kid = sign_in(app, "kid", "kid password 1")
    assert kid.put("/api/settings/media/plex/sync", json={"new": True}).status_code == 403
    assert kid.post("/api/settings/media/plex/sync/run").status_code == 403
    save(plex_ready, status=422, role_id=9999)
    assert plex_ready.post("/api/settings/media/emby/sync/run").status_code == 409


def test_a_first_sign_in_gets_the_role_for_new_profiles(plex_ready, fake, app):
    family = new_role(plex_ready)
    save(plex_ready, role_id=family, emails=True)
    r = _plex(client_for(app), fake, FRIEND)
    assert r.status_code == 200, r.text
    assert _profiles(plex_ready)["Friend"]["role_id"] == family
    assert email_of("Friend") is None, "plex.tv's own account answer has no email in the fake"


def test_the_only_friend_losing_access_is_turned_off(plex_ready, fake, monkeypatch):
    save(plex_ready, new=True, off=True)
    run(plex_ready)
    with SessionLocal() as db:
        db.query(MediaLink).filter_by(ref="33").delete()
        db.query(User).filter_by(username="Cousin Ray").delete()
        db.commit()
    monkeypatch.setattr(test_media, "SHARED", NOBODY)
    got = run(plex_ready)
    assert (got["turned_off"], got["held"]) == (1, False)
