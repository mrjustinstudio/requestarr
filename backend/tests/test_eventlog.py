"""System > Events: what admins did, who did it, and names taken out when a
profile goes (services/eventlog.py, GET /api/system/events)."""

from datetime import timedelta

import pytest

from requestarr.db import SessionLocal
from requestarr.models import Event, User, utcnow
from requestarr.services import eventlog

from .conftest import ADMIN, client_for, make_user, sign_in


def _events(client, **params) -> list[tuple]:
    r = client.get("/api/system/events", params=params)
    assert r.status_code == 200, r.text
    return [(e["who"], e["action"], e["target"]) for e in r.json()["events"]]


def test_setting_up_is_the_first_event(admin_client):
    assert _events(admin_client) == [("Boss", "setup.admin", None)]


def test_profile_changes_each_say_what_happened(app, admin_client):
    kid = make_user(admin_client, "kid", "first password 1")
    # A change that fails writes nothing.
    assert (
        admin_client.post("/api/users", json={"username": "KID", "password": "first password 1"}).status_code
        == 409
    )
    admin_client.patch(f"/api/users/{kid['id']}", json={"display_name": "Little one"})
    admin_client.patch(f"/api/users/{kid['id']}", json={"is_active": False})
    admin_client.patch(f"/api/users/{kid['id']}", json={"is_active": True, "role": "admin"})
    # Saving with nothing different isn't an event.
    admin_client.patch(f"/api/users/{kid['id']}", json={"display_name": "Little one"})
    admin_client.post(f"/api/users/{kid['id']}/password", json={"password": "second password 2"})
    assert _events(admin_client) == [
        ("Boss", "user.reset_password", "kid"),
        # One edit, two events: newest first.
        ("Boss", "user.turn_on", "kid"),
        ("Boss", "user.role", "kid"),
        ("Boss", "user.turn_off", "kid"),
        ("Boss", "user.change", "kid"),
        ("Boss", "user.add", "kid"),
        ("Boss", "setup.admin", None),
    ]


def test_a_removed_profiles_name_comes_out_of_every_event(app, admin_client):
    kid = make_user(admin_client, "kid", "first password 1", role="admin", must_change_password=False)
    helper = sign_in(app, "kid", "first password 1")
    make_user(helper, "pal", "first password 3")
    assert admin_client.delete(f"/api/users/{kid['id']}").status_code == 204
    events = _events(admin_client)
    assert ("Boss", "user.remove", None) == events[0]
    # What kid did, and what was done to kid, no longer name them.
    assert (None, "user.add", "pal") in events
    assert ("Boss", "user.add", None) in events
    assert all("kid" not in str(e) for e in events)


def test_deleting_your_own_profile_leaves_no_name(app, admin_client):
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    kid = sign_in(app, "kid", "first password 1")
    kid.post(
        "/api/auth/password", json={"current_password": "first password 1", "new_password": "a new one 22"}
    )
    assert kid.post("/api/account/delete", json={"password": "a new one 22"}).json() == {"ok": True}
    events = _events(admin_client)
    assert events[0] == (None, "account.delete", None)
    assert (None, "account.password", None) in events
    assert all("kid" not in str(e) for e in events)


def test_settings_connections_and_keys_are_events(admin_client):
    admin_client.put("/api/settings/photos", json={"badges": False})
    key = admin_client.post("/api/settings/apps", json={"name": "Phone  widget", "scope": "app"}).json()
    admin_client.delete(f"/api/settings/apps/{key['id']}")
    admin_client.put("/api/system/update", json={"on": False})
    admin_client.delete("/api/system/logs")
    assert _events(admin_client)[:5] == [
        ("Boss", "logs.clear", None),
        ("Boss", "settings.save", "updates"),
        ("Boss", "key.remove", "Phone widget"),
        ("Boss", "key.add", "Phone widget"),
        ("Boss", "settings.save", "photos"),
    ]


def test_roles_are_events(admin_client):
    role = admin_client.post("/api/roles", json={"name": "Teens"}).json()
    admin_client.patch(f"/api/roles/{role['id']}", json={"name": "Teenagers"})
    admin_client.delete(f"/api/roles/{role['id']}")
    assert _events(admin_client)[:3] == [
        ("Boss", "role.remove", "Teenagers"),
        ("Boss", "role.change", "Teenagers"),
        ("Boss", "role.add", "Teens"),
    ]


def test_backups_and_restores_are_events(admin_client):
    name = admin_client.post("/api/settings/backups").json()["name"]
    assert (
        admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True}).status_code == 200
    )
    # The restored database has the restore in it, but not the backup made
    # after the moment it holds.
    events = _events(admin_client)
    assert events[0] == ("Boss", "backup.restore", name)
    assert ("Boss", "backup.make", name) not in events


def test_after_a_restore_the_person_is_found_by_name_or_not_named():
    with SessionLocal() as db:
        # Not in the restored database: no name is kept (removing a profile
        # could never take it out again).
        ghost = User(id=999, username="ghost", username_key="ghost", password_hash="x")
        eventlog.note("backup.restore", by=ghost, target="old.zip")
        # In it, under another id: that profile is the one named, and linked.
        ann = User(username="Ann", username_key="ann", password_hash="x")
        db.add(ann)
        db.commit()
        old_ann = User(id=ann.id + 50, username="Ann", username_key="ann", password_hash="x")
        eventlog.note("backup.restore", by=old_ann, target="older.zip")
        rows = db.query(Event).order_by(Event.id).all()
        assert [(r.user_id, r.who, r.target) for r in rows] == [
            (None, None, "old.zip"),
            (ann.id, "Ann", "older.zip"),
        ]
        eventlog.forget(db, ann.id)
        db.commit()
        assert all(r.who is None for r in db.query(Event).all())


def test_a_failed_event_after_a_saved_change_isnt_an_error():
    class Broken:
        def add(self, _):
            pass

        def commit(self):
            raise RuntimeError("database is locked")

        def rollback(self):
            self.rolled_back = True

    db = Broken()
    eventlog.write(db, "settings.save", target="photos")
    assert db.rolled_back is True


def test_freed_up_seasons_are_named_for_the_website():
    from requestarr.models import FreeUp
    from requestarr.services import freeing

    assert freeing._event_name(FreeUp(title="Dune", year=2021)) == "Dune (2021)"
    assert freeing._event_name(FreeUp(title="Lost", year=2004, season=2)) == "Lost (2004)|2"
    assert freeing._event_name(FreeUp(title="Untitled", season=0)) == "Untitled|0"


def test_a_task_is_named_in_the_readers_language(admin_client):
    with SessionLocal() as db:
        db.add(Event(action="task.run", who="Boss", target="backup"))
        db.add(Event(action="task.run", who="Boss", target="gone-task"))
        db.commit()
    r = admin_client.get("/api/system/events", headers={"Accept-Language": "de"}).json()["events"]
    assert [e["target"] for e in r[:2]] == ["gone-task", "Tägliches Backup"]


def test_pages_and_areas(admin_client):
    with SessionLocal() as db:
        for n in range(5):
            db.add(Event(action="key.add", who="Boss", target=f"key {n}"))
        db.commit()
    first = admin_client.get("/api/system/events", params={"limit": 2}).json()
    assert [e["target"] for e in first["events"]] == ["key 4", "key 3"] and first["more"] is True
    assert first["kept_days"] == 90
    rest = admin_client.get(
        "/api/system/events", params={"limit": 10, "before": first["events"][-1]["id"]}
    ).json()
    assert [e["target"] for e in rest["events"]] == ["key 2", "key 1", "key 0", None] and rest[
        "more"
    ] is False
    assert [a for _, a, _ in _events(admin_client, area="setup")] == ["setup.admin"]
    assert _events(admin_client, area="backup") == []
    # Underscores and percent signs are letters here, not patterns.
    assert admin_client.get("/api/system/events", params={"area": "%"}).status_code == 422
    assert _events(admin_client, area="ke_") == []


def test_only_admins_read_events(app, admin_client):
    assert client_for(app).get("/api/system/events").status_code == 401
    make_user(admin_client, "kid", "first password 1", must_change_password=False)
    assert sign_in(app, "kid", "first password 1").get("/api/system/events").status_code == 403


def test_events_older_than_90_days_go(admin_client):
    with SessionLocal() as db:
        db.add(Event(action="key.add", who="Boss", target="old", at=utcnow() - timedelta(days=91)))
        db.add(Event(action="key.add", who="Boss", target="recent", at=utcnow() - timedelta(days=89)))
        db.commit()
    eventlog.prune_old()
    targets = [t for _, _, t in _events(admin_client)]
    assert "recent" in targets and "old" not in targets


def test_people_turned_off_by_their_media_server_say_so():
    with SessionLocal() as db:
        kid = User(username="kid", username_key="kid", password_hash="x")
        db.add(kid)
        db.flush()
        eventlog.record(db, "user.lost_access", target_user=kid)
        db.commit()
        row = db.query(Event).one()
        assert (row.who, row.action, row.target) == (None, "user.lost_access", "kid")


def test_an_unknown_action_is_a_mistake():
    with pytest.raises(ValueError):
        eventlog.note("user.dance")
    with SessionLocal() as db, pytest.raises(ValueError):
        eventlog.record(db, "nope.nope")


def test_every_action_has_words_on_the_website():
    from pathlib import Path

    words = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "eventText.js").read_text(
        encoding="utf-8"
    )
    missing = [a for a in sorted(eventlog.ACTIONS) if f"'{a}'" not in words]
    assert not missing, missing
    assert ADMIN["username"] == "Boss"


def test_the_privacy_page_says_what_the_events_list_keeps(client):
    page = " ".join(client.get("/privacy").text.split())
    assert "A list of what admins changed, for 90 days" in page
    assert "It never holds a password, key or token." in page
    assert "backups made before that still hold the list" in page


def _every_event_word(db) -> str:
    return " ".join(f"{e.who} {e.action} {e.target}" for e in db.query(Event).all())


def test_no_key_password_or_token_goes_into_an_event(app, admin_client):
    key = admin_client.post("/api/settings/apps", json={"name": "Dashboard", "scope": "admin"}).json()["key"]
    secret = "123456789:AAH-telegram-bot-token-0123456789abcdefgh"
    r = admin_client.post(
        "/api/settings/webhooks",
        json={"name": "Family chat", "kind": "telegram", "url": "-1001234567890", "secret": secret,
              "events": ["request_new"]},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    kid = make_user(admin_client, "kid", "first password 1")
    admin_client.post(f"/api/users/{kid['id']}/password", json={"password": "a secret new one 9"})
    with SessionLocal() as db:
        words = _every_event_word(db)
    assert "Dashboard" in words and "Family chat" in words
    for hidden in (
        key,
        secret,
        "-1001234567890",
        "first password 1",
        "a secret new one 9",
        ADMIN["password"],
    ):
        assert hidden not in words


def test_backups_hold_the_list_as_it_was(admin_client):
    kid = make_user(admin_client, "kid", "first password 1")
    name = admin_client.post("/api/settings/backups").json()["name"]
    admin_client.delete(f"/api/users/{kid['id']}")
    assert all("kid" not in str(e) for e in _events(admin_client))
    admin_client.post(f"/api/settings/backups/{name}/restore", json={"confirm": True})
    assert ("Boss", "user.add", "kid") in _events(admin_client)
