"""A person's own data (STUDIO-GAPS.md, gap 8): "Export my data" on My account
gives a file with everything Requestarr keeps about this one person, and
nothing about anyone else.

Left out on purpose: the password (not even scrambled), sign-in and phone
tokens, browser push addresses and keys, API key hashes and first letters,
alert-service addresses and secrets, and other people's names (who approved a
request, who answered a report). The profile photo is in it, as the WebP
Requestarr keeps."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import __version__
from ..models import (
    KIND_SUBTITLES,
    Alert,
    AlertTarget,
    Event,
    FreeUp,
    FreeUpAsk,
    MediaLink,
    MediaRequest,
    Problem,
    PushDevice,
    RecentSearch,
    RequestFollower,
    ServiceKey,
    SignIn,
    User,
    Watch,
    WatchAlong,
    WebPushSub,
)
from . import alerts as alert_kinds
from . import avatars, roles, subtitles


def _for_admins(event: str) -> bool:
    """An alert sent to admins or request managers (a new request, a report,
    a better copy asked): its words name the person it's about, so only its
    title goes in the file. Unknown kinds count as one."""
    event = alert_kinds.CHOICE_OF.get(event, event)
    return alert_kinds.EVENTS.get(event, (None, True))[1]


def _details(text: str | None):
    """A request's own details, without the long list of an album's editions."""
    value = _value(text)
    if isinstance(value, dict):
        value.pop("releases", None)
    return value


def _at(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat(timespec="seconds")


def _json(text: str | None, default):
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def _value(text: str | None):
    """A saved list as a list (stored as JSON), else the text as it is."""
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def _photo(user: User) -> dict | None:
    if not (user.avatar or "").startswith(avatars.PHOTO_PREFIX):
        return None
    try:
        data = avatars.photo_path(user.id).read_bytes()
    except OSError:
        return None
    return {"type": "image/webp", "base64": base64.b64encode(data).decode("ascii")}


def export_for(db: Session, user: User) -> dict:
    """Everything kept about ``user``, and nothing about anyone else."""
    me = user.id
    mine = lambda model: select(model).where(model.user_id == me)  # noqa: E731

    requests = [
        {
            "kind": r.kind,
            "title": r.title,
            "year": r.year,
            "status": r.status,
            "asked_at": _at(r.created_at),
            "decided_at": _at(r.decided_at),
            "why_not": r.decline_reason,
            "available_at": _at(r.available_at),
            "seasons": _value(r.seasons),
            "episodes": _value(r.episodes),
            "4k": bool(r.is_4k),
            "author": r.author,
            "formats": r.formats,
            "platform": r.platform_name,
            "source": r.source,
            "better_copy": bool(r.redo),
            # Subtitles: what was asked, not the server's file paths.
            "details": subtitles.out(r) if r.kind == KIND_SUBTITLES else _details(r.details),
            "what_you_described": _value(r.unlisted),
            "tmdb_id": r.tmdb_id,
            "tvdb_id": r.tvdb_id,
            "imdb_id": r.imdb_id,
            "asked_for_you": r.made_by_id is not None and r.made_by_id != me,
        }
        for r in db.scalars(mine(MediaRequest).order_by(MediaRequest.created_at))
    ]
    following = [
        {"kind": r.kind, "title": r.title, "year": r.year, "since": _at(f.created_at)}
        for f, r in db.execute(
            select(RequestFollower, MediaRequest)
            .join(MediaRequest, MediaRequest.id == RequestFollower.request_id)
            .where(RequestFollower.user_id == me)
            .order_by(RequestFollower.created_at)
        )
    ]
    problems = [
        {
            "kind": p.kind,
            "title": p.title,
            "year": p.year,
            "problem": p.type,
            "your_words": p.note,
            "status": p.status,
            "answer": p.answer,
            "where": {"season": p.season, "episode": p.episode, "at": p.at_time},
            "reported_at": _at(p.created_at),
            "resolved_at": _at(p.resolved_at),
            # Each step, without who took it.
            "steps": [
                {"at": s.get("at"), "status": s.get("status"), "note": s.get("note")}
                for s in _json(p.history, [])
                if isinstance(s, dict)
            ],
        }
        for p in db.scalars(mine(Problem).order_by(Problem.created_at))
    ]
    alerts = [
        {
            "title": a.title,
            # An admin's alert names who it's about: only its title.
            "words": None if _for_admins(a.event) else a.body,
            "link": a.link,
            "at": _at(a.created_at),
            "read_at": _at(a.read_at),
        }
        for a in db.scalars(mine(Alert).order_by(Alert.created_at))
    ]
    phones = [
        {"platform": d.platform, "added_at": _at(d.created_at), "last_seen": _at(d.seen_at)}
        for d in db.scalars(mine(PushDevice).order_by(PushDevice.created_at))
    ]
    browsers = [
        {"added_at": _at(b.created_at), "last_seen": _at(b.seen_at)}
        for b in db.scalars(mine(WebPushSub).order_by(WebPushSub.created_at))
    ]
    # Where you're signed in: never the hash that stands for each one.
    sign_ins = [
        {
            "kind": s.kind,
            "label": s.label,
            "signed_in_at": _at(s.created_at),
            "last_used_at": _at(s.last_seen_at),
        }
        for s in db.scalars(mine(SignIn).order_by(SignIn.created_at))
    ]
    searches = [
        {"kind": s.kind, "words": s.words, "platform": s.platform_name, "found": s.found, "at": _at(s.at)}
        for s in db.scalars(mine(RecentSearch).order_by(RecentSearch.at))
    ]
    linked = [
        {
            "service": m.kind,
            "name": m.name,
            "email": m.email,
            "linked_at": _at(m.created_at),
            "lost_at": _at(m.lost_at),
        }
        for m in db.scalars(mine(MediaLink).order_by(MediaLink.created_at))
    ]
    watched = [
        {
            "from": w.source,
            "kind": w.media_kind,
            "title": w.title,
            "season": w.season,
            "episode": w.episode,
            "finished": w.finished,
            "progress": w.progress,
            "at": _at(w.watched_at),
        }
        for w in db.scalars(mine(Watch).order_by(Watch.watched_at))
    ]
    along = [
        {
            "title": r.title,
            "through": w.through,
            "next_up": w.next_up,
            "of": w.total,
            "started_at": _at(w.created_at),
            "paused_at": _at(w.paused_at),
            "done_at": _at(w.done_at),
        }
        for w, r in db.execute(
            select(WatchAlong, MediaRequest)
            .join(MediaRequest, MediaRequest.id == WatchAlong.request_id)
            .where(WatchAlong.user_id == me)
            .order_by(WatchAlong.created_at)
        )
    ]
    free_up = [
        {"kind": f.media_kind, "title": f.title, "year": f.year, "asked_at": _at(a.created_at)}
        for a, f in db.execute(
            select(FreeUpAsk, FreeUp)
            .join(FreeUp, FreeUp.id == FreeUpAsk.free_up_id)
            .where(FreeUpAsk.user_id == me)
            .order_by(FreeUpAsk.created_at)
        )
    ]
    keys = [
        {"name": k.name, "scope": k.scope, "made_at": _at(k.created_at), "last_used_at": _at(k.last_used_at)}
        for k in db.scalars(mine(ServiceKey).order_by(ServiceKey.created_at))
    ]
    alert_apps = [
        {
            "kind": t.kind,
            "name": t.name,
            "events": _value(t.events),
            "on": t.enabled,
            "added_at": _at(t.created_at),
            "last_sent_at": _at(t.last_sent_at),
        }
        for t in db.scalars(mine(AlertTarget).order_by(AlertTarget.created_at))
    ]
    # What you did, and what was done to your account (without who did it).
    history = [
        {"at": _at(e.at), "what": e.action, "by_you": e.user_id == me}
        for e in db.scalars(
            select(Event).where(or_(Event.user_id == me, Event.target_user_id == me)).order_by(Event.at)
        )
    ]
    return {
        "app": "Requestarr",
        "version": __version__,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "profile": {
            "user_name": user.username,
            "display_name": user.display_name,
            "role": user.role_ref.name if user.role_ref else roles.role_word(user),
            "turned_on": user.is_active,
            "email": user.email,
            "email_alerts": user.email_alerts,
            "email_for": _value(user.email_events),
            "phone_alerts_for": _value(user.push_events),
            "language": user.language,
            "country": user.region,
            "made_at": _at(user.created_at),
            "last_sign_in": _at(user.last_login_at),
            "password_changed_at": _at(user.password_changed_at),
            "picture": None if (user.avatar or "").startswith(avatars.PHOTO_PREFIX) else user.avatar,
            "photo": _photo(user),
            "request_limits": {
                "movie": user.limit_movie,
                "tv": user.limit_tv,
                "book": user.limit_book,
                "game": user.limit_game,
                "comic": user.limit_comic,
                "music": user.limit_music,
                "manga": user.limit_manga,
                "magazine": user.limit_magazine,
                "podcast": user.limit_podcast,
                "youtube": user.limit_youtube,
                "subtitles": user.limit_subtitles,
            },
        },
        "requests": requests,
        "following": following,
        "problem_reports": problems,
        "alerts": alerts,
        "alert_apps": alert_apps,
        "sign_ins": sign_ins,
        "phones": phones,
        "browsers": browsers,
        "recent_searches": searches,
        "linked_accounts": linked,
        "watch_history": watched,
        "watch_as_you_go": along,
        "asked_to_free_up": free_up,
        "api_keys": keys,
        "history": history,
    }
