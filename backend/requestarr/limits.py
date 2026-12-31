"""Request limits: how many movies, TV seasons, books and games a profile may
request over a rolling window, for example 10 movies every 7 days.

- The server has a window (days) and a default limit per kind; no default
  means no limit.
- A profile can have its own limit per kind instead. 0 means that profile
  can't request that kind at all.
- Admins have no limits.
- Declined requests don't count.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import KINDS, STATUS_DECLINED, MediaRequest, Setting, User, utcnow
from .saving import put_setting
from .services import words
from .services.words import keep, tr, tr_n

DEFAULT_DAYS = 7
# Better copies (services/better.py) everyone but admins can ask for a day.
DEFAULT_BETTER = 3
MAX_BETTER = 100
_BETTER_KEY = "better_per_day"
MAX_DAYS = 365
MAX_LIMIT = 10_000
_DAYS_KEY = "limit_days"

NOUN = {
    "movie": "movie",
    "tv": "TV season",
    "book": "book",
    "game": "game",
    "comic": "comic",
    "music": "album",
    "manga": "manga series",
    "magazine": "magazine",
    "podcast": "podcast",
    "youtube": "YouTube channel",
    "subtitles": "subtitle request",
}
PLURAL = {
    "movie": "movies",
    "tv": "TV shows",
    "book": "books",
    "game": "games",
    "comic": "comics",
    "music": "albums",
    "manga": "manga series",
    "magazine": "magazines",
    "podcast": "podcasts",
    "youtube": "YouTube channels",
    "subtitles": "subtitle requests",
}
# "Your account isn't set up to request movies.": one sentence for each kind.
NOT_SET_UP = {
    "movie": keep("Your account isn't set up to request movies."),
    "tv": keep("Your account isn't set up to request TV shows."),
    "book": keep("Your account isn't set up to request books."),
    "game": keep("Your account isn't set up to request games."),
    "comic": keep("Your account isn't set up to request comics."),
    "music": keep("Your account isn't set up to request music."),
    "manga": keep("Your account isn't set up to request manga."),
    "magazine": keep("Your account isn't set up to request magazines."),
    "podcast": keep("Your account isn't set up to request podcasts."),
    "youtube": keep("Your account isn't set up to request YouTube channels."),
    "subtitles": keep("Your account isn't set up to request subtitles."),
}


class LimitReached(Exception):
    """Raised when a request would go over the profile's limit. The message is
    written for the person making the request."""


def _default_key(kind: str) -> str:
    return f"limit_default_{kind}"


def _read(db: Session, key: str) -> str | None:
    row = db.get(Setting, key)
    return row.value if row else None


def _write(db: Session, key: str, value: str | None) -> None:
    put_setting(db, key, value)


def _as_int(raw: str | None) -> int | None:
    try:
        return int(raw) if raw not in (None, "") else None
    except ValueError:
        return None


def get_policy(db: Session) -> dict:
    """The server's window and default limits."""
    days = _as_int(_read(db, _DAYS_KEY)) or DEFAULT_DAYS
    return {
        "days": max(1, min(days, MAX_DAYS)),
        "defaults": {kind: _as_int(_read(db, _default_key(kind))) for kind in KINDS},
        "better_per_day": better_per_day(db),
    }


def better_per_day(db: Session) -> int:
    """How many better copies a profile can ask for a day (0 turns them off)."""
    saved = _as_int(_read(db, _BETTER_KEY))
    return DEFAULT_BETTER if saved is None else max(0, min(saved, MAX_BETTER))


def set_policy(db: Session, days: int, defaults: dict[str, int | None], better: int | None = None) -> dict:
    _write(db, _DAYS_KEY, str(days))
    if better is not None:
        _write(db, _BETTER_KEY, str(better))
    for kind in KINDS:
        if kind in defaults:
            value = defaults[kind]
            _write(db, _default_key(kind), None if value is None else str(value))
    db.commit()
    return get_policy(db)


def limit_for(user: User, kind: str, policy: dict) -> int | None:
    if user.is_admin:
        return None
    own = user.own_limit(kind)
    if own is not None:
        return own
    # Then its role's, then the server's.
    role = user.role_limit(kind)
    if role is not None:
        return role
    return policy["defaults"].get(kind)


def _aware(dt: datetime) -> datetime:
    # SQLite hands back UTC times without their zone.
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _counted(user: User, kind: str, since: datetime):
    return (
        MediaRequest.user_id == user.id,
        MediaRequest.kind == kind,
        MediaRequest.status != STATUS_DECLINED,
        MediaRequest.created_at >= since,
        # Better copies have their own a day.
        MediaRequest.redo.is_(False),
    )


def status_for(db: Session, user: User, kind: str, *, now: datetime | None = None, policy=None) -> dict:
    policy = policy or get_policy(db)
    now = now or utcnow()
    days = policy["days"]
    since = now - timedelta(days=days)
    limit = limit_for(user, kind, policy)
    used = db.scalar(
        select(func.coalesce(func.sum(MediaRequest.units), 0)).where(*_counted(user, kind, since))
    )
    used = int(used or 0)
    out = {
        "kind": kind,
        "limit": limit,
        "used": used,
        "remaining": None if limit is None else max(0, limit - used),
        "days": days,
        "next_free_at": None,
    }
    if limit is not None and limit > 0 and used >= limit:
        oldest = db.scalar(select(func.min(MediaRequest.created_at)).where(*_counted(user, kind, since)))
        if oldest is not None:
            out["next_free_at"] = (_aware(oldest) + timedelta(days=days)).isoformat()
    return out


def all_status(db: Session, user: User, *, now: datetime | None = None) -> list[dict]:
    policy = get_policy(db)
    return [status_for(db, user, kind, now=now, policy=policy) for kind in KINDS]


def when_words(iso: str) -> str:
    """'Mon Dec 29 at 3:05 PM', in the server's time. In a translated
    reply: the day and month as numbers and a 24-hour time ('29.12. um 15:05')."""
    return _when(iso)


# How each translated language writes a day and month as numbers.
DAY_MONTH = {"de": "{d}.{m}."}


def _when(iso: str) -> str:
    dt = datetime.fromisoformat(iso).astimezone()
    code = words.file_for(words.LANGUAGE.get())
    if code is None:
        hour = dt.hour % 12 or 12
        return f"{dt:%a %b} {dt.day} at {hour}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'}"
    date = DAY_MONTH.get(code, "{d}/{m}").format(d=dt.day, m=dt.month)
    return tr("{date} at {time}", date=date, time=f"{dt.hour}:{dt:%M}")


def check(db: Session, user: User, kind: str, units: int = 1, *, now: datetime | None = None) -> None:
    """Raise LimitReached if this request would go over the profile's limit."""
    if kind not in KINDS:
        raise ValueError(kind)
    st = status_for(db, user, kind, now=now)
    limit = st["limit"]
    if limit is None:
        return
    if limit == 0:
        raise LimitReached(tr(NOT_SET_UP[kind]))
    if st["used"] + units <= limit:
        return
    if st["remaining"]:
        raise LimitReached(_too_many(kind, limit, st["days"], units=units, remaining=st["remaining"]))
    if st["next_free_at"]:
        raise LimitReached(_used_up_next(kind, limit, st["days"], when=_when(st["next_free_at"])))
    raise LimitReached(_used_up(kind, limit, st["days"]))


# The words for a limit that's reached, one whole sentence for each kind, for
# a window of one day or of several. ``n`` is the limit.


def _too_many(kind: str, n: int, days: int, **v) -> str:
    """'That's 3 movies, but you have 2 of your 10 movies for the last 7 days left.'"""
    if days == 1:
        if kind == "movie":
            return tr_n(
                n,
                "That's {units} movies, but you have {remaining} of your {n} movie for the last day left.",
                "That's {units} movies, but you have {remaining} of your {n} movies for the last day left.",
                **v,
            )
        if kind == "tv":
            return tr_n(
                n,
                "That's {units} TV seasons, but you have {remaining} of your {n} TV season for the last day left.",
                "That's {units} TV seasons, but you have {remaining} of your {n} TV seasons for the last day left.",
                **v,
            )
        if kind == "book":
            return tr_n(
                n,
                "That's {units} books, but you have {remaining} of your {n} book for the last day left.",
                "That's {units} books, but you have {remaining} of your {n} books for the last day left.",
                **v,
            )
        if kind == "game":
            return tr_n(
                n,
                "That's {units} games, but you have {remaining} of your {n} game for the last day left.",
                "That's {units} games, but you have {remaining} of your {n} games for the last day left.",
                **v,
            )
        if kind == "magazine":
            return tr_n(
                n,
                "That's {units} magazines, but you have {remaining} of your {n} magazine for the last day left.",
                "That's {units} magazines, but you have {remaining} of your {n} magazines for the last day left.",
                **v,
            )
        if kind == "podcast":
            return tr_n(
                n,
                "That's {units} podcasts, but you have {remaining} of your {n} podcast for the last day left.",
                "That's {units} podcasts, but you have {remaining} of your {n} podcasts for the last day left.",
                **v,
            )
        if kind == "youtube":
            return tr_n(
                n,
                "That's {units} YouTube channels, but you have {remaining} of your {n} YouTube channel for the last day left.",
                "That's {units} YouTube channels, but you have {remaining} of your {n} YouTube channels for the last day left.",
                **v,
            )
        if kind == "subtitles":
            return tr_n(
                n,
                "That's {units} subtitle requests, but you have {remaining} of your {n} subtitle request for the last day left.",
                "That's {units} subtitle requests, but you have {remaining} of your {n} subtitle requests for the last day left.",
                **v,
            )
        if kind == "manga":
            return tr_n(
                n,
                "That's {units} manga series, but you have {remaining} of your {n} manga series for the last day left.",
                "That's {units} manga series, but you have {remaining} of your {n} manga series for the last day left.",
                **v,
            )
        if kind == "music":
            return tr_n(
                n,
                "That's {units} albums, but you have {remaining} of your {n} album for the last day left.",
                "That's {units} albums, but you have {remaining} of your {n} albums for the last day left.",
                **v,
            )
        return tr_n(
            n,
            "That's {units} comics, but you have {remaining} of your {n} comic for the last day left.",
            "That's {units} comics, but you have {remaining} of your {n} comics for the last day left.",
            **v,
        )
    if kind == "movie":
        return tr_n(
            n,
            "That's {units} movies, but you have {remaining} of your {n} movie for the last {days} days left.",
            "That's {units} movies, but you have {remaining} of your {n} movies for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "tv":
        return tr_n(
            n,
            "That's {units} TV seasons, but you have {remaining} of your {n} TV season for the last {days} days left.",
            "That's {units} TV seasons, but you have {remaining} of your {n} TV seasons for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "book":
        return tr_n(
            n,
            "That's {units} books, but you have {remaining} of your {n} book for the last {days} days left.",
            "That's {units} books, but you have {remaining} of your {n} books for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "game":
        return tr_n(
            n,
            "That's {units} games, but you have {remaining} of your {n} game for the last {days} days left.",
            "That's {units} games, but you have {remaining} of your {n} games for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "magazine":
        return tr_n(
            n,
            "That's {units} magazines, but you have {remaining} of your {n} magazine for the last {days} days left.",
            "That's {units} magazines, but you have {remaining} of your {n} magazines for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "podcast":
        return tr_n(
            n,
            "That's {units} podcasts, but you have {remaining} of your {n} podcast for the last {days} days left.",
            "That's {units} podcasts, but you have {remaining} of your {n} podcasts for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "youtube":
        return tr_n(
            n,
            "That's {units} YouTube channels, but you have {remaining} of your {n} YouTube channel for the last {days} days left.",
            "That's {units} YouTube channels, but you have {remaining} of your {n} YouTube channels for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "subtitles":
        return tr_n(
            n,
            "That's {units} subtitle requests, but you have {remaining} of your {n} subtitle request for the last {days} days left.",
            "That's {units} subtitle requests, but you have {remaining} of your {n} subtitle requests for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "manga":
        return tr_n(
            n,
            "That's {units} manga series, but you have {remaining} of your {n} manga series for the last {days} days left.",
            "That's {units} manga series, but you have {remaining} of your {n} manga series for the last {days} days left.",
            days=days,
            **v,
        )
    if kind == "music":
        return tr_n(
            n,
            "That's {units} albums, but you have {remaining} of your {n} album for the last {days} days left.",
            "That's {units} albums, but you have {remaining} of your {n} albums for the last {days} days left.",
            days=days,
            **v,
        )
    return tr_n(
        n,
        "That's {units} comics, but you have {remaining} of your {n} comic for the last {days} days left.",
        "That's {units} comics, but you have {remaining} of your {n} comics for the last {days} days left.",
        days=days,
        **v,
    )


def _used_up(kind: str, n: int, days: int) -> str:
    """'You've used your 10 movies for the last 7 days.'"""
    if days == 1:
        if kind == "movie":
            return tr_n(
                n,
                "You've used your {n} movie for the last day.",
                "You've used your {n} movies for the last day.",
            )
        if kind == "tv":
            return tr_n(
                n,
                "You've used your {n} TV season for the last day.",
                "You've used your {n} TV seasons for the last day.",
            )
        if kind == "book":
            return tr_n(
                n,
                "You've used your {n} book for the last day.",
                "You've used your {n} books for the last day.",
            )
        if kind == "game":
            return tr_n(
                n,
                "You've used your {n} game for the last day.",
                "You've used your {n} games for the last day.",
            )
        if kind == "magazine":
            return tr_n(
                n,
                "You've used your {n} magazine for the last day.",
                "You've used your {n} magazines for the last day.",
            )
        if kind == "podcast":
            return tr_n(
                n,
                "You've used your {n} podcast for the last day.",
                "You've used your {n} podcasts for the last day.",
            )
        if kind == "youtube":
            return tr_n(
                n,
                "You've used your {n} YouTube channel for the last day.",
                "You've used your {n} YouTube channels for the last day.",
            )
        if kind == "subtitles":
            return tr_n(
                n,
                "You've used your {n} subtitle request for the last day.",
                "You've used your {n} subtitle requests for the last day.",
            )
        if kind == "manga":
            return tr_n(
                n,
                "You've used your {n} manga series for the last day.",
                "You've used your {n} manga series for the last day.",
            )
        if kind == "music":
            return tr_n(
                n,
                "You've used your {n} album for the last day.",
                "You've used your {n} albums for the last day.",
            )
        return tr_n(
            n, "You've used your {n} comic for the last day.", "You've used your {n} comics for the last day."
        )
    if kind == "movie":
        return tr_n(
            n,
            "You've used your {n} movie for the last {days} days.",
            "You've used your {n} movies for the last {days} days.",
            days=days,
        )
    if kind == "tv":
        return tr_n(
            n,
            "You've used your {n} TV season for the last {days} days.",
            "You've used your {n} TV seasons for the last {days} days.",
            days=days,
        )
    if kind == "book":
        return tr_n(
            n,
            "You've used your {n} book for the last {days} days.",
            "You've used your {n} books for the last {days} days.",
            days=days,
        )
    if kind == "game":
        return tr_n(
            n,
            "You've used your {n} game for the last {days} days.",
            "You've used your {n} games for the last {days} days.",
            days=days,
        )
    if kind == "magazine":
        return tr_n(
            n,
            "You've used your {n} magazine for the last {days} days.",
            "You've used your {n} magazines for the last {days} days.",
            days=days,
        )
    if kind == "podcast":
        return tr_n(
            n,
            "You've used your {n} podcast for the last {days} days.",
            "You've used your {n} podcasts for the last {days} days.",
            days=days,
        )
    if kind == "youtube":
        return tr_n(
            n,
            "You've used your {n} YouTube channel for the last {days} days.",
            "You've used your {n} YouTube channels for the last {days} days.",
            days=days,
        )
    if kind == "subtitles":
        return tr_n(
            n,
            "You've used your {n} subtitle request for the last {days} days.",
            "You've used your {n} subtitle requests for the last {days} days.",
            days=days,
        )
    if kind == "manga":
        return tr_n(
            n,
            "You've used your {n} manga series for the last {days} days.",
            "You've used your {n} manga series for the last {days} days.",
            days=days,
        )
    if kind == "music":
        return tr_n(
            n,
            "You've used your {n} album for the last {days} days.",
            "You've used your {n} albums for the last {days} days.",
            days=days,
        )
    return tr_n(
        n,
        "You've used your {n} comic for the last {days} days.",
        "You've used your {n} comics for the last {days} days.",
        days=days,
    )


def _used_up_next(kind: str, n: int, days: int, when: str) -> str:
    """'You've used your 10 movies for the last 7 days. The next one frees up
    Mon Dec 29 at 3:05 PM.'"""
    if days == 1:
        if kind == "movie":
            return tr_n(
                n,
                "You've used your {n} movie for the last day. The next one frees up {when}.",
                "You've used your {n} movies for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "tv":
            return tr_n(
                n,
                "You've used your {n} TV season for the last day. The next one frees up {when}.",
                "You've used your {n} TV seasons for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "book":
            return tr_n(
                n,
                "You've used your {n} book for the last day. The next one frees up {when}.",
                "You've used your {n} books for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "game":
            return tr_n(
                n,
                "You've used your {n} game for the last day. The next one frees up {when}.",
                "You've used your {n} games for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "magazine":
            return tr_n(
                n,
                "You've used your {n} magazine for the last day. The next one frees up {when}.",
                "You've used your {n} magazines for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "podcast":
            return tr_n(
                n,
                "You've used your {n} podcast for the last day. The next one frees up {when}.",
                "You've used your {n} podcasts for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "youtube":
            return tr_n(
                n,
                "You've used your {n} YouTube channel for the last day. The next one frees up {when}.",
                "You've used your {n} YouTube channels for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "subtitles":
            return tr_n(
                n,
                "You've used your {n} subtitle request for the last day. The next one frees up {when}.",
                "You've used your {n} subtitle requests for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "manga":
            return tr_n(
                n,
                "You've used your {n} manga series for the last day. The next one frees up {when}.",
                "You've used your {n} manga series for the last day. The next one frees up {when}.",
                when=when,
            )
        if kind == "music":
            return tr_n(
                n,
                "You've used your {n} album for the last day. The next one frees up {when}.",
                "You've used your {n} albums for the last day. The next one frees up {when}.",
                when=when,
            )
        return tr_n(
            n,
            "You've used your {n} comic for the last day. The next one frees up {when}.",
            "You've used your {n} comics for the last day. The next one frees up {when}.",
            when=when,
        )
    if kind == "movie":
        return tr_n(
            n,
            "You've used your {n} movie for the last {days} days. The next one frees up {when}.",
            "You've used your {n} movies for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "tv":
        return tr_n(
            n,
            "You've used your {n} TV season for the last {days} days. The next one frees up {when}.",
            "You've used your {n} TV seasons for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "book":
        return tr_n(
            n,
            "You've used your {n} book for the last {days} days. The next one frees up {when}.",
            "You've used your {n} books for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "game":
        return tr_n(
            n,
            "You've used your {n} game for the last {days} days. The next one frees up {when}.",
            "You've used your {n} games for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "magazine":
        return tr_n(
            n,
            "You've used your {n} magazine for the last {days} days. The next one frees up {when}.",
            "You've used your {n} magazines for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "podcast":
        return tr_n(
            n,
            "You've used your {n} podcast for the last {days} days. The next one frees up {when}.",
            "You've used your {n} podcasts for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "youtube":
        return tr_n(
            n,
            "You've used your {n} YouTube channel for the last {days} days. The next one frees up {when}.",
            "You've used your {n} YouTube channels for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "subtitles":
        return tr_n(
            n,
            "You've used your {n} subtitle request for the last {days} days. The next one frees up {when}.",
            "You've used your {n} subtitle requests for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "manga":
        return tr_n(
            n,
            "You've used your {n} manga series for the last {days} days. The next one frees up {when}.",
            "You've used your {n} manga series for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    if kind == "music":
        return tr_n(
            n,
            "You've used your {n} album for the last {days} days. The next one frees up {when}.",
            "You've used your {n} albums for the last {days} days. The next one frees up {when}.",
            days=days,
            when=when,
        )
    return tr_n(
        n,
        "You've used your {n} comic for the last {days} days. The next one frees up {when}.",
        "You've used your {n} comics for the last {days} days. The next one frees up {when}.",
        days=days,
        when=when,
    )
