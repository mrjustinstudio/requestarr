from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from .db import Base

ROLE_ADMIN = "admin"
ROLE_USER = "user"
ROLES = (ROLE_ADMIN, ROLE_USER)

# What can be requested.
KIND_MOVIE = "movie"
KIND_TV = "tv"
KIND_BOOK = "book"
KIND_GAME = "game"
KIND_COMIC = "comic"
KINDS = (KIND_MOVIE, KIND_TV, KIND_BOOK, KIND_GAME, KIND_COMIC)

# Where a request is. Declined requests don't count toward a limit.
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DOWNLOADING = "downloading"
STATUS_DECLINED = "declined"
STATUS_AVAILABLE = "available"
STATUS_FAILED = "failed"
# Radarr or Sonarr no longer has the movie or show (someone deleted it there).
# Nothing follows it or sends it again by itself; an admin sends it again or
# closes it. Not open, so someone can ask for it afresh.
STATUS_REMOVED = "removed"
STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_DOWNLOADING,
    STATUS_DECLINED,
    STATUS_AVAILABLE,
    STATUS_FAILED,
    STATUS_REMOVED,
)
# Still being worked on: the same thing can't be requested again meanwhile.
OPEN_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_FAILED)

# Problem reports.
PROBLEM_OPEN = "open"
# An admin is on it (marked In progress, or a fix is waiting for a new copy).
PROBLEM_WORKING = "working"
PROBLEM_RESOLVED = "resolved"
# Can't be fixed; the answer says why.
PROBLEM_WONTFIX = "wontfix"
PROBLEM_STATUSES = (PROBLEM_OPEN, PROBLEM_WORKING, PROBLEM_RESOLVED, PROBLEM_WONTFIX)
# Still being looked at, and done with.
PROBLEM_ACTIVE = (PROBLEM_OPEN, PROBLEM_WORKING)
PROBLEM_CLOSED = (PROBLEM_RESOLVED, PROBLEM_WONTFIX)


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """A moment in time, kept and given back in UTC.

    SQLite keeps no time zone, so times used to come back without one and
    went out to the website and apps without the UTC mark; an app then read
    20:25 UTC as 20:25 its own time. Times read back are now marked UTC, so
    every app shows them in its own time zone."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def new_epoch() -> int:
    """A profile's first session_epoch: random, so a sign-in token for a
    removed profile never fits a new profile that gets the same id."""
    return secrets.randbelow(2**52) + 1


class User(Base):
    """A Requestarr profile. Everyone signs in with a user name and password."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Lower-cased copy of the user name, so "Mom" and "mom" can't both exist.
    username_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str | None] = mapped_column(String(128), default=None)
    # Profile picture: a built-in picture's name, or "photo:<time>" for an
    # uploaded photo (services/avatars.py). None shows the plain icon.
    avatar: Mapped[str | None] = mapped_column(String(32), default=None)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=ROLE_USER)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Set when an admin picks the password (new profile or reset): the
    # person chooses their own at their next sign-in.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    # Bumped whenever the password changes, which signs out every other
    # session of this profile.
    session_epoch: Mapped[int] = mapped_column(Integer, default=new_epoch)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    password_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    # This profile's own request limits, per kind, over the server's window
    # (for example 10 movies every 7 days). None follows the server default;
    # 0 means this profile can't request that kind.
    limit_movie: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_tv: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_book: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_game: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_comic: Mapped[int | None] = mapped_column(Integer, default=None)
    # Email alerts: each person sets their own address and which alerts
    # they want (comma-separated events; None = all of theirs).
    email: Mapped[str | None] = mapped_column(String(255), default=None)
    email_alerts: Mapped[bool | None] = mapped_column(Boolean, default=False)
    email_events: Mapped[str | None] = mapped_column(String(300), default=None)
    # Phone alerts: which ones to send to this person's phones (same rule).
    push_events: Mapped[str | None] = mapped_column(String(300), default=None)
    # The Ombi user this profile was copied from, if any.
    ombi_ref: Mapped[str | None] = mapped_column(String(64), default=None)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    def own_limit(self, kind: str) -> int | None:
        return getattr(self, f"limit_{kind}")

    def set_own_limit(self, kind: str, value: int | None) -> None:
        if kind not in KINDS:
            raise ValueError(kind)
        setattr(self, f"limit_{kind}", value)


class MediaRequest(Base):
    """Something a profile asked for: a movie, seasons of a show, a book in
    one or both formats, or a game on one platform."""

    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Kept when a profile is removed, so the history stays.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, default=None
    )
    kind: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(512))
    # How much of a limit this uses: 1, the number of seasons for TV, or the
    # number of formats for a book.
    units: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # What was asked for. Movies use tmdb_id, TV uses tvdb_id.
    year: Mapped[int | None] = mapped_column(Integer, default=None)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    imdb_id: Mapped[str | None] = mapped_column(String(16), default=None)
    poster: Mapped[str | None] = mapped_column(String(512), default=None)
    # TV: the season numbers asked for, comma-separated ("1,2").
    seasons: Mapped[str | None] = mapped_column(String(512), default=None)
    # Books and games: which metadata source and id Bindarr/Arcadarr know
    # the title by ("google_books", "igdb", ...).
    provider: Mapped[str | None] = mapped_column(String(32), default=None)
    foreign_id: Mapped[str | None] = mapped_column(String(128), default=None, index=True)
    # Books: the author, the formats asked for ("ebook,audiobook") and the
    # search result Bindarr adds the book from (JSON).
    author: Mapped[str | None] = mapped_column(String(255), default=None)
    formats: Mapped[str | None] = mapped_column(String(64), default=None)
    details: Mapped[str | None] = mapped_column(Text, default=None)
    # Games: the platform, as Arcadarr's slug and its name.
    platform: Mapped[str | None] = mapped_column(String(64), default=None)
    platform_name: Mapped[str | None] = mapped_column(String(128), default=None)
    # Books asked for together (all of an author's, or a series) share a
    # batch, so they can be approved or declined together.
    batch: Mapped[str | None] = mapped_column(String(16), default=None)
    # The series' name, when the books were asked for as one.
    batch_name: Mapped[str | None] = mapped_column(String(255), default=None)

    # Approval and hand-off.
    decided_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    decline_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # The id in Radarr/Sonarr/Bindarr/Arcadarr once it's been sent there.
    arr_id: Mapped[int | None] = mapped_column(Integer, default=None)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    error: Mapped[str | None] = mapped_column(String(500), default=None)
    # Tracking: when the app was last asked about it, and when it was ready.
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    available_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    # Books: the formats Bindarr is still looking for, as of ``checked_at``
    # (JSON, services/looking.py).
    searches: Mapped[str | None] = mapped_column(Text, default=None)
    # Books search couldn't find: what the person typed (JSON: title, author,
    # series, ref, note; services/unlisted.py). Until an admin matches it to
    # a book there's no provider or foreign_id.
    unlisted: Mapped[str | None] = mapped_column(Text, default=None)
    # The Ombi request this was copied from, like "movie:12" or "tv:34".
    ombi_ref: Mapped[str | None] = mapped_column(String(32), default=None)
    # Made through another app (its key's name, like "The Vault"), and that
    # app's page for it.
    source: Mapped[str | None] = mapped_column(String(64), default=None)
    link: Mapped[str | None] = mapped_column(String(512), default=None)

    @property
    def season_list(self) -> list[int]:
        return [int(x) for x in (self.seasons or "").split(",") if x.strip().isdigit()]

    @property
    def format_list(self) -> list[str]:
        return [x for x in (self.formats or "").split(",") if x]

    @property
    def asked_for(self) -> dict | None:
        return json.loads(self.unlisted) if self.unlisted else None

    @property
    def needs_match(self) -> bool:
        return bool(self.unlisted) and not self.foreign_id


class RequestFollower(Base):
    """Someone else who asked for what a request is for: they get its
    alerts too, and it's on their My requests. Joining uses none of their
    limit. Only admins see who follows a request."""

    __tablename__ = "request_followers"
    __table_args__ = (UniqueConstraint("request_id", "user_id", name="uq_request_follower"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class Problem(Base):
    """Something wrong with what's on the server, reported by a profile:
    about one of their requests, or anything search shows as there."""

    __tablename__ = "problems"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, default=None
    )
    request_id: Mapped[int | None] = mapped_column(
        ForeignKey("requests.id", ondelete="SET NULL"), index=True, default=None
    )
    # audio, subtitles, quality, episodes, wrong, other
    type: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(1000), default=None)
    status: Mapped[str] = mapped_column(String(16), default=PROBLEM_OPEN, index=True)
    # The note an admin gave with the latest change: what's being done,
    # what was done, or why it can't be fixed.
    answer: Mapped[str | None] = mapped_column(String(1000), default=None)
    # Every change since it was reported, oldest first (JSON list of
    # {at, status, by, note, via}).
    history: Mapped[str | None] = mapped_column(Text, default=None)

    # What it's about, as the request or the app describes it.
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(512))
    year: Mapped[int | None] = mapped_column(Integer, default=None)
    poster: Mapped[str | None] = mapped_column(String(512), default=None)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, default=None)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, default=None)
    provider: Mapped[str | None] = mapped_column(String(32), default=None)
    foreign_id: Mapped[str | None] = mapped_column(String(128), default=None)
    platform: Mapped[str | None] = mapped_column(String(64), default=None)
    platform_name: Mapped[str | None] = mapped_column(String(128), default=None)
    # Where in it: a time ("1:12:30") or words ("the whole episode") for a
    # movie or episode; for TV the season, and the episode (none = the whole
    # season). Older databases say VARCHAR(16) here; SQLite doesn't enforce it.
    at_time: Mapped[str | None] = mapped_column(String(200), default=None)
    season: Mapped[int | None] = mapped_column(Integer, default=None)
    episode: Mapped[int | None] = mapped_column(Integer, default=None)

    # A fix an admin started: "replace" (a release they picked) or "search".
    # The report closes by itself once a new copy arrives after fix_at.
    fix: Mapped[str | None] = mapped_column(String(16), default=None)
    fix_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    fix_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), default=None)
    # What was done, in words: the release picked, the file removed.
    fix_detail: Mapped[str | None] = mapped_column(String(1000), default=None)
    # Radarr's movie id, Sonarr's show id, Bindarr's book id or Arcadarr's
    # game id, and for TV the episode ids waiting for a new copy ("101,102").
    fix_arr_id: Mapped[int | None] = mapped_column(Integer, default=None)
    fix_episodes: Mapped[str | None] = mapped_column(String(2000), default=None)
    # Which of a book's copies is being replaced: "ebook", "audiobook" or "comic".
    fix_part: Mapped[str | None] = mapped_column(String(16), default=None)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow, index=True)
    resolved_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)


class Alert(Base):
    """One alert in a person's Requestarr inbox. An email copy goes out too
    when the person has turned that on."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # request_new, request_approved, request_declined, request_failed,
    # request_downloading, request_ready, problem_new, problem_progress,
    # problem_fixed, problem_cant_fix, test
    event: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(String(1000), default=None)
    # Page in Requestarr it's about, like /requests.
    link: Mapped[str | None] = mapped_column(String(200), default=None)
    poster: Mapped[str | None] = mapped_column(String(512), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)


class PushDevice(Base):
    """A phone with the Requestarr app that shows this person's alerts on its
    lock screen. The token is Expo's address for that phone's app."""

    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(255), unique=True)
    platform: Mapped[str | None] = mapped_column(String(16), default=None)
    # The profile's session_epoch when the phone signed up. A password change
    # stops alerts to phones that haven't signed in again since.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class RecentSearch(Base):
    """A search this profile ran, so they can see what they already looked
    for and run it again. Nobody else sees it, and it goes with the profile.
    The same words in the same kind are one row."""

    __tablename__ = "recent_searches"
    __table_args__ = (UniqueConstraint("user_id", "kind", "key", name="uq_recent_search"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # A request's kind, or "person".
    kind: Mapped[str] = mapped_column(String(16))
    words: Mapped[str] = mapped_column(String(200))
    # The words in lower case, so "Dune" and "dune" are the same search.
    key: Mapped[str] = mapped_column(String(400))
    # Games: the platform it was narrowed to, as Arcadarr's slug and name.
    platform: Mapped[str | None] = mapped_column(String(64), default=None)
    platform_name: Mapped[str | None] = mapped_column(String(128), default=None)
    # How many results it brought up.
    found: Mapped[int] = mapped_column(Integer, default=0)
    at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class ServiceKey(Base):
    """A key another app (like The Vault) uses to make requests for people.
    Only a hash is kept; the key itself is shown once, when it's made."""

    __tablename__ = "service_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # The start of the key, so admins can tell keys apart.
    prefix: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)


class SavedList(Base):
    """A list Discover read from elsewhere (TMDB, Open Library, Radarr's or
    Sonarr's library), kept as JSON so a restart doesn't make anyone wait
    for it again. Only a copy: losing it costs a slower first visit."""

    __tablename__ = "saved_lists"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    saved_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    data: Mapped[str] = mapped_column(Text, default="")


class Setting(Base):
    """Flat key/value store for values the app makes itself (session secret)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
