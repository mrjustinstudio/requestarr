"""Keeping media-server people in step (Settings, Sign-in, "Keep people in
step"), once a day and on Run now, for each of Plex, Jellyfin and Emby
that has any of it turned on:

- New people: everyone on the server without a profile gets one, with the
  role picked for new profiles. Someone whose name matches a profile that
  isn't linked yet gets none (it may be them): the admin links it with
  Import people. A profile is never matched by name on its own.
- Lost access: a profile linked to an account the server no longer has, or
  has turned off, is turned off (never an admin's), and turned back on when
  the account has access again. One the admin turned off stays off.
- Plex emails: a profile without an email, or with the one Plex gave last
  time, gets the account's email from plex.tv.
- People to leave out are never made, turned off or changed.

Nothing is ever deleted. If the server's list looks empty (only the owner
while others are linked), nobody is turned off."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import MEDIA_KINDS, MEDIA_NAMES, MEDIA_PLEX, MediaLink, User, utcnow
from . import eventlog, media
from .ombi import _clean_name, _key
from .words import say

log = logging.getLogger(__name__)


def turned_on(sync: dict) -> bool:
    return bool(sync["new"] or sync["off"] or sync["emails"])


def sync(db: Session, kind: str) -> dict:
    """Bring this server's people in step, as its settings say. Returns what
    changed (also saved as the setting's ``last``)."""
    settings = media.sync_settings(db, kind)
    skip = {s["ref"] for s in settings["skip"] if isinstance(s, dict) and s.get("ref")}
    found = media.accounts(db, kind)
    by_ref = {a["ref"]: a for a in found}
    usable = {ref for ref, a in by_ref.items() if not a.get("disabled")}
    links = {r.ref: r for r in db.scalars(select(MediaLink).where(MediaLink.kind == kind)).all()}
    users = {u.id: u for u in db.scalars(select(User)).all()}
    result = {
        "made": 0, "turned_off": 0, "back_on": 0, "emails": 0, "lost": 0,
        "held": False, "look_alike": [], "error": None,
    }  # fmt: skip

    # Lost access, and access back. A list with nobody but the owner (and on
    # Jellyfin or Emby, its admins) while two or more would lose access looks
    # like a hiccup on the server, so nobody is turned off then.
    lost = [
        ref for ref, row in links.items()
        if ref not in skip and ref not in usable and row.user_id in users
        and users[row.user_id].is_active and not users[row.user_id].is_admin
    ]  # fmt: skip
    hold = len(lost) >= 2 and not any(not (a.get("owner") or a.get("admin")) for a in found)
    for ref, row in links.items():
        if ref in skip:
            continue
        user = users.get(row.user_id)
        if user is None:
            continue
        if ref in usable:
            if row.lost_at is not None:
                row.lost_at = None
                if not user.is_active:
                    user.is_active = True
                    eventlog.record(db, "user.access_back", target_user=user)
                    result["back_on"] += 1
                    log.info(
                        "User %s turned back on: their %s account has access again",
                        user.id,
                        MEDIA_NAMES[kind],
                    )
            continue
        if not user.is_active or user.is_admin:
            continue
        result["lost"] += 1
        if settings["off"] and not hold:
            user.is_active = False
            row.lost_at = utcnow()
            eventlog.record(db, "user.lost_access", target_user=user)
            result["turned_off"] += 1
            log.info("User %s turned off: their %s account lost access", user.id, MEDIA_NAMES[kind])
    if settings["off"] and hold:
        result["held"] = True
        log.warning("%s listed nobody but its owner, so no user was turned off", MEDIA_NAMES[kind])

    # Plex emails.
    if settings["emails"] and kind == MEDIA_PLEX:
        for ref, row in links.items():
            account = by_ref.get(ref)
            user = users.get(row.user_id)
            if ref in skip or account is None or user is None or not account.get("email"):
                continue
            # Fill an empty email, or replace the one Plex gave last time;
            # one the person typed themselves stays.
            if (not user.email or user.email == row.email) and user.email != account["email"]:
                user.email = account["email"]
                result["emails"] += 1
            row.email = account["email"]

    # New people.
    if settings["new"]:
        linked_profiles = {r.user_id for r in links.values()}
        names = {u.username_key: u for u in users.values()}
        for ref in sorted(usable - set(links) - skip):
            account = by_ref[ref]
            same = names.get(_key(account["name"])) or names.get(_key(_clean_name(account["name"])))
            if same is not None and same.id not in linked_profiles:
                result["look_alike"].append(account["name"])
                continue
            user = media.make_profile(db, kind, account)
            eventlog.record(db, "user.made", target_user=user)
            names[user.username_key] = user
            linked_profiles.add(user.id)
            result["made"] += 1
            log.info("User %s made for a new %s account", user.id, MEDIA_NAMES[kind])
    db.commit()
    media.save_sync_settings(db, kind, {"last": result | {"at": utcnow().isoformat()}})
    return result


def run_now() -> None:
    """The daily timer: every connected media server with any of it on."""
    failed = []
    with SessionLocal() as db:
        for kind in MEDIA_KINDS:
            if not media.ready(kind, media.get(db, kind)) or not turned_on(media.sync_settings(db, kind)):
                continue
            try:
                sync(db, kind)
            except media.MediaError as e:
                db.rollback()
                media.save_sync_settings(db, kind, {"last": {"error": str(e), "at": utcnow().isoformat()}})
                failed.append(say("{name}: {why}", name=MEDIA_NAMES[kind], why=e.words))
    if failed:
        out = failed[0]
        for more in failed[1:]:
            out = say("{a}; {b}", a=out, b=more)
        raise media.MediaError(out)
