from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, event, select
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from .db import Base

# A profile is an admin (fixed: can do everything) or has one of the roles
# in the roles table (users.role "user" and users.role_id). The two roles
# every server starts with are editable and keep these keys; an admin can
# add more (Family, Friends, Kids).
ROLE_ADMIN = "admin"
# The starting role that approves, declines and changes requests, without
# the rest of an admin's power (Settings, profiles, problem reports).
ROLE_MANAGER = "manager"
ROLE_USER = "user"
ROLES = (ROLE_ADMIN, ROLE_MANAGER, ROLE_USER)

# What can be requested.
KIND_MOVIE = "movie"
KIND_TV = "tv"
KIND_BOOK = "book"
KIND_GAME = "game"
KIND_COMIC = "comic"
# An album (services/music.py): a whole artist is one request per album.
KIND_MUSIC = "music"
# A whole series from AniList (services/manga.py), through Bindarr.
KIND_MANGA = "manga"
# A magazine asked for by its name (services/magazines.py), through Bindarr:
# its new issues.
KIND_MAGAZINE = "magazine"
# A podcast from Apple's directory (services/podcasts.py), through
# Audiobookshelf: its episodes, new ones as they come.
KIND_PODCAST = "podcast"
# A YouTube channel, by hand (services/youtube.py): an admin adds it in
# Pinchflat and marks it done.
KIND_YOUTUBE = "youtube"
# Subtitles for a movie or an episode on the server, through Bazarr
# (services/subtitles.py): a language that's missing, or one that's wrong
# or out of sync.
KIND_SUBTITLES = "subtitles"
KINDS = (
    KIND_MOVIE,
    KIND_TV,
    KIND_BOOK,
    KIND_GAME,
    KIND_COMIC,
    KIND_MUSIC,
    KIND_MANGA,
    KIND_MAGAZINE,
    KIND_PODCAST,
    KIND_YOUTUBE,
    KIND_SUBTITLES,
)
# The kinds that can be asked for in 4K.
KINDS_4K = (KIND_MOVIE, KIND_TV)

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
# It was on the server, then nobody needed it any more and an admin freed up
# its space (services/freeing.py): its files are gone and Radarr or Sonarr
# no longer looks for it. Not open, so someone can ask for it again.
STATUS_FREED = "freed"
STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_DOWNLOADING,
    STATUS_DECLINED,
    STATUS_AVAILABLE,
    STATUS_FAILED,
    STATUS_REMOVED,
    STATUS_FREED,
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


class Role(Base):
    """What the profiles with this role can do. Admins have no role: they
    can do everything."""

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # ROLE_MANAGER or ROLE_USER for the two starting roles, which can be
    # changed but not removed; None for the ones an admin adds.
    key: Mapped[str | None] = mapped_column(String(16), unique=True, default=None)
    name: Mapped[str] = mapped_column(String(40))
    # Lower-cased copy of the name, so "Kids" and "kids" can't both exist.
    name_key: Mapped[str] = mapped_column(String(40), unique=True)
    # The kinds it can search for and ask for, comma-separated (others are
    # hidden, not only refused).
    kinds: Mapped[str] = mapped_column(String(128), default=",".join(KINDS))
    # The kinds whose requests approve themselves, for profiles that don't
    # pick their own.
    auto_kinds: Mapped[str] = mapped_column(String(128), default="")
    # Request limits per kind for its profiles, over the server's window.
    # None follows the server default; a profile's own limit wins.
    limit_movie: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_tv: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_book: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_game: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_comic: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_music: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_manga: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_magazine: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_podcast: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_youtube: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_subtitles: Mapped[int | None] = mapped_column(Integer, default=None)
    # Approves, declines and changes everyone's requests (Approvals).
    can_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    # Sees everyone's requests on My requests, and who asked.
    see_others: Mapped[bool] = mapped_column(Boolean, default=False)
    can_report: Mapped[bool] = mapped_column(Boolean, default=True)
    can_better: Mapped[bool] = mapped_column(Boolean, default=True)
    can_free: Mapped[bool] = mapped_column(Boolean, default=True)
    can_along: Mapped[bool] = mapped_column(Boolean, default=True)
    # Parts of an admin's work, for roles trusted with them (never Roles,
    # Sign-in, Apps, Backups or making admins: those stay with Admin).
    # Sees and handles everyone's problem reports (Problems).
    can_problems: Mapped[bool] = mapped_column(Boolean, default=False)
    # Makes and changes profiles that aren't admins (Profiles).
    can_users: Mapped[bool] = mapped_column(Boolean, default=False)
    # Changes Connections, Requests, Email and Webhooks in Settings.
    can_settings: Mapped[bool] = mapped_column(Boolean, default=False)
    # Asks for movies and shows in 4K too (needs a 4K Radarr or Sonarr).
    can_4k: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # The kinds (movies, TV) whose 4K requests approve themselves.
    auto_4k_kinds: Mapped[str] = mapped_column(String(64), default="", server_default="")
    # Picks the Radarr or Sonarr, quality profile and folder when asking
    # (admins and request managers always can).
    can_advanced: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Podcasts their own label marks explicit aren't shown or asked for. A
    # limit, not a right: admins never have it (User.hides_explicit_podcasts).
    hide_explicit_podcasts: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)

    @property
    def kind_list(self) -> list[str]:
        chosen = set((self.kinds or "").split(","))
        return [k for k in KINDS if k in chosen]

    @property
    def auto_list(self) -> list[str]:
        chosen = set((self.auto_kinds or "").split(","))
        return [k for k in KINDS if k in chosen]

    @property
    def auto_4k_list(self) -> list[str]:
        chosen = set((self.auto_4k_kinds or "").split(","))
        return [k for k in KINDS_4K if k in chosen]

    def limit(self, kind: str) -> int | None:
        return getattr(self, f"limit_{kind}")


@event.listens_for(Role.__table__, "after_create")
def _seed_roles(target, connection, **kw) -> None:
    """Every new roles table starts with the two starting roles."""
    from .migrations import starting_roles

    starting_roles(connection)


# What a profile can do besides asking (Role's switches), by the names the
# API and the apps use.
RIGHTS = {
    "approve": "can_approve",
    "see_others": "see_others",
    "report": "can_report",
    "better": "can_better",
    "free": "can_free",
    "along": "can_along",
    "problems": "can_problems",
    "users": "can_users",
    "settings": "can_settings",
    "four_k": "can_4k",
    "advanced": "can_advanced",
}
# A profile with no role (it can't happen once the database is upgraded):
# what the starting User role can do.
BASIC_RIGHTS = {
    "approve": False,
    "see_others": False,
    "report": True,
    "better": True,
    "free": True,
    "along": True,
    "problems": False,
    "users": False,
    "settings": False,
    "four_k": False,
    "advanced": False,
}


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
    # ROLE_ADMIN, or ROLE_USER with the role in role_id.
    role: Mapped[str] = mapped_column(String(16), default=ROLE_USER)
    role_id: Mapped[int | None] = mapped_column(
        ForeignKey("roles.id", ondelete="SET NULL"), index=True, default=None
    )
    role_ref: Mapped[Role | None] = relationship(lazy="joined")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Set when an admin picks the password (new profile or reset): the
    # person chooses their own at their next sign-in.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    # Before 1.0: one switch for every kind. Kept in step with
    # auto_approve_kinds (True when that holds every kind).
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    # The kinds this profile's requests approve themselves for,
    # comma-separated ("" for none). None follows its role.
    auto_approve_kinds: Mapped[str | None] = mapped_column(String(128), default=None)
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
    limit_music: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_manga: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_magazine: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_podcast: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_youtube: Mapped[int | None] = mapped_column(Integer, default=None)
    limit_subtitles: Mapped[int | None] = mapped_column(Integer, default=None)
    # Email alerts: each person sets their own address and which alerts
    # they want (comma-separated events; None = all of theirs).
    email: Mapped[str | None] = mapped_column(String(255), default=None)
    email_alerts: Mapped[bool | None] = mapped_column(Boolean, default=False)
    email_events: Mapped[str | None] = mapped_column(String(300), default=None)
    # Phone alerts: which ones to send to this person's phones (same rule).
    push_events: Mapped[str | None] = mapped_column(String(300), default=None)
    # The Ombi user this profile was copied from, if any.
    ombi_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    # Their own language (TMDB's kind of code, es-ES) and country for
    # Discover and Where to watch; None follows the server's
    # (services/regional.py).
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    region: Mapped[str | None] = mapped_column(String(2), default=None)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def rights(self) -> dict[str, bool]:
        """What this profile can do besides asking (RIGHTS), from its role."""
        if self.is_admin:
            return dict.fromkeys(RIGHTS, True)
        if self.role_ref is None:
            return dict(BASIC_RIGHTS)
        return {name: bool(getattr(self.role_ref, column)) for name, column in RIGHTS.items()}

    def can(self, right: str) -> bool:
        return self.rights[right]

    @property
    def kinds(self) -> list[str]:
        """The kinds its role lets it search for and ask for."""
        if self.is_admin or self.role_ref is None:
            return list(KINDS)
        return self.role_ref.kind_list

    @property
    def can_manage(self) -> bool:
        """Can approve, decline and change everyone's requests."""
        return self.can("approve")

    @property
    def hides_explicit_podcasts(self) -> bool:
        """Its role hides podcasts marked explicit (never an admin's)."""
        return not self.is_admin and self.role_ref is not None and bool(self.role_ref.hide_explicit_podcasts)

    @property
    def picks_where(self) -> bool:
        """Can pick the Radarr or Sonarr, quality profile and folder of a
        movie or show when asking."""
        return self.can_manage or self.can("advanced")

    @property
    def sees_others(self) -> bool:
        """Sees everyone's requests, and who asked."""
        return self.can_manage or self.can("see_others")

    @property
    def own_auto_kinds(self) -> bool:
        """This profile picks its own auto-approved kinds (not its role's)."""
        return self.auto_approve_kinds is not None

    @property
    def auto_kinds(self) -> list[str]:
        if self.auto_approve_kinds is None:
            return self.role_ref.auto_list if self.role_ref is not None else []
        chosen = set(self.auto_approve_kinds.split(","))
        return [k for k in KINDS if k in chosen]

    def set_auto_kinds(self, kinds) -> None:
        """This profile's own choice; None goes back to its role's."""
        if kinds is None:
            self.auto_approve_kinds = None
            self.auto_approve = False
            return
        chosen = [k for k in KINDS if k in set(kinds)]
        self.auto_approve_kinds = ",".join(chosen)
        self.auto_approve = len(chosen) == len(KINDS)

    def auto_approves(self, kind: str, four_k: bool = False) -> bool:
        # Admins and request managers would approve their own anyway. 4K
        # follows the role only.
        if four_k:
            return self.can_manage or (self.role_ref is not None and kind in self.role_ref.auto_4k_list)
        return self.can_manage or kind in self.auto_kinds

    def role_limit(self, kind: str) -> int | None:
        return None if self.role_ref is None else self.role_ref.limit(kind)

    def own_limit(self, kind: str) -> int | None:
        return getattr(self, f"limit_{kind}")

    def set_own_limit(self, kind: str, value: int | None) -> None:
        if kind not in KINDS:
            raise ValueError(kind)
        setattr(self, f"limit_{kind}", value)


@event.listens_for(User, "before_insert")
def _starting_role(mapper, connection, user: User) -> None:
    """A new profile that isn't an admin and got no role gets the starting
    User role (or the manager one, for the old "manager" role)."""
    if user.role == ROLE_MANAGER:
        user.role = ROLE_USER
        key = ROLE_MANAGER
    elif user.role != ROLE_ADMIN and user.role_id is None:
        key = ROLE_USER
    else:
        return
    user.role_id = connection.scalar(select(Role.id).where(Role.key == key))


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
    # Movies and TV: a Radarr or Sonarr quality profile and folder an admin
    # picked for this one request. None uses the ones on Settings.
    quality_profile_id: Mapped[int | None] = mapped_column(Integer, default=None)
    root_folder: Mapped[str | None] = mapped_column(String(512), default=None)
    # A better copy of a movie, or of a show's episodes, that's on the server
    # already (services/better.py). What's wrong with it is in ``details``.
    redo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # TV: the episodes asked for, by season (JSON, like {"2": [3, 5]}). None
    # when whole seasons were asked for.
    episodes: Mapped[str | None] = mapped_column(Text, default=None)
    # Movies and TV: asked for in 4K (it goes to a 4K Radarr or Sonarr).
    is_4k: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Podcasts: its own label marks it explicit (Apple's directory says so).
    explicit: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # The Radarr or Sonarr it was sent to (ArrServer). None until it's sent,
    # or once that server is removed: then it's the default one.
    server_id: Mapped[int | None] = mapped_column(
        ForeignKey("arr_servers.id", ondelete="SET NULL"), index=True, default=None
    )
    # The server was picked (when asking, or by an admin while it waits):
    # rules for where requests go (services/routing.py) don't move it.
    server_picked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # An admin or request manager who asked for it for this person.
    made_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), default=None)

    @property
    def season_list(self) -> list[int]:
        return [int(x) for x in (self.seasons or "").split(",") if x.strip().isdigit()]

    @property
    def episode_map(self) -> dict[int, list[int]]:
        """{season: [episode numbers]}, or {} for whole seasons."""
        try:
            raw = json.loads(self.episodes) if self.episodes else {}
        except ValueError:
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[int, list[int]] = {}
        for season, numbers in raw.items():
            if str(season).isdigit() and isinstance(numbers, list):
                out[int(season)] = sorted({int(n) for n in numbers if isinstance(n, int) and n >= 0})
        return {s: n for s, n in out.items() if n}

    @property
    def full_seasons(self) -> list[int]:
        """The seasons asked for whole, not only some of their episodes."""
        picked = self.episode_map
        return [n for n in self.season_list if n not in picked]

    @property
    def missing_only(self) -> bool:
        """Asked as "the missing episodes" of a season or the show, so it
        reads "S2: 4 missing episodes"."""
        if self.kind != "tv" or self.redo or not self.details:
            return False
        try:
            return bool(json.loads(self.details).get("missing"))
        except (ValueError, AttributeError):
            return False

    @property
    def format_list(self) -> list[str]:
        return [x for x in (self.formats or "").split(",") if x]

    @property
    def asked_for(self) -> dict | None:
        return json.loads(self.unlisted) if self.unlisted else None

    @property
    def needs_match(self) -> bool:
        return bool(self.unlisted) and not self.foreign_id


class ArrServer(Base):
    """A Radarr, Sonarr or Lidarr. There can be several of each, some
    Radarr and Sonarr ones for 4K. Requests go to the default one (the
    default 4K one for 4K), and its API key is never sent back to the
    browser."""

    __tablename__ = "arr_servers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(40))
    url: Mapped[str | None] = mapped_column(String(500), default=None)
    api_key: Mapped[str | None] = mapped_column(String(200), default=None)
    root_folder: Mapped[str | None] = mapped_column(String(500), default=None)
    quality_profile_id: Mapped[int | None] = mapped_column(Integer, default=None)
    # Kept only to show on the Settings page.
    quality_profile_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # Radarr: when it starts looking ("announced", "inCinemas", "released").
    minimum_availability: Mapped[str | None] = mapped_column(String(16), default=None)
    # Radarr and Sonarr: anime's own folder and profile (optional), and
    # tags anime gets too, comma-separated labels (services/anime.py).
    anime_root_folder: Mapped[str | None] = mapped_column(String(500), default=None)
    anime_quality_profile_id: Mapped[int | None] = mapped_column(Integer, default=None)
    anime_quality_profile_name: Mapped[str | None] = mapped_column(String(200), default=None)
    anime_tags: Mapped[str | None] = mapped_column(String(500), default=None)
    # Lidarr: which kinds of releases an artist's albums are (its metadata
    # profile).
    metadata_profile_id: Mapped[int | None] = mapped_column(Integer, default=None)
    metadata_profile_name: Mapped[str | None] = mapped_column(String(200), default=None)
    is_4k: Mapped[bool] = mapped_column(Boolean, default=False)
    # The one requests go to, among this service's 4K or other servers.
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # Radarr or Sonarr tags added to everything sent here, comma-separated
    # labels (services/routing.py), and whether the person who asked gets
    # a tag of their own too ("7-mom").
    tags: Mapped[str | None] = mapped_column(String(500), default=None)
    tag_requester: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class RoutingRule(Base):
    """Where a movie or show request goes (services/routing.py): the first
    rule, in order, whose conditions all match picks the Radarr or Sonarr,
    and can pick its quality profile, folder and extra tags. An empty
    condition matches everything; a filled one matches any of its values."""

    __tablename__ = "routing_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(60))
    is_on: Mapped[bool] = mapped_column(Boolean, default=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("arr_servers.id", ondelete="CASCADE"), index=True)
    # Conditions, comma-separated: TMDB genre ids, original languages (ISO
    # 639-1), profile ids and role ids of whoever asked.
    genres: Mapped[str] = mapped_column(String(200), default="")
    languages: Mapped[str] = mapped_column(String(200), default="")
    # TMDB keywords as JSON, [{"id": 210024, "name": "anime"}], names kept
    # only to show.
    keywords: Mapped[str] = mapped_column(Text, default="")
    user_ids: Mapped[str] = mapped_column(String(500), default="")
    role_ids: Mapped[str] = mapped_column(String(200), default="")
    # What it picks, on that server; empty: the server's own.
    quality_profile_id: Mapped[int | None] = mapped_column(Integer, default=None)
    quality_profile_name: Mapped[str | None] = mapped_column(String(200), default=None)
    root_folder: Mapped[str | None] = mapped_column(String(500), default=None)
    tags: Mapped[str] = mapped_column(String(500), default="")
    # Sonarr only: the series type it adds shows as ("standard", "anime",
    # "daily"); empty: anime is "anime", the rest "standard".
    series_type: Mapped[str | None] = mapped_column(String(16), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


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
    # Whose album (music) or book, when known.
    author: Mapped[str | None] = mapped_column(String(255), default=None)
    # Music: the Lidarr with the album (there can be several), once known.
    server_id: Mapped[int | None] = mapped_column(Integer, default=None)
    # Where in it: a time ("1:12:30") or words ("the whole episode") for a
    # movie or episode; for TV the season, and the episode (none = the whole
    # season). Older databases say VARCHAR(16) here; SQLite doesn't enforce it.
    at_time: Mapped[str | None] = mapped_column(String(200), default=None)
    season: Mapped[int | None] = mapped_column(Integer, default=None)
    episode: Mapped[int | None] = mapped_column(Integer, default=None)
    # A better copy of some of a season's episodes: their numbers ("3,5").
    episodes: Mapped[str | None] = mapped_column(String(2000), default=None)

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
    # The sign-in (sign_ins.id) it last signed up from: signing that one out
    # stops these alerts. Empty for alerts from before sign-ins were kept,
    # until the phone opens Requestarr again; a sign-in that runs out
    # leaves it as it was.
    sign_in_id: Mapped[int | None] = mapped_column(Integer, index=True, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class WebPushSub(Base):
    """A browser that shows this person's alerts (Web Push). The endpoint is
    the browser maker's push address for that browser; the two keys
    encrypt what's sent, so only that browser can read it."""

    __tablename__ = "web_push_subs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    # Like phones: a password change stops alerts until it signs up again.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)
    # Like phones: the sign-in it last signed up from.
    sign_in_id: Mapped[int | None] = mapped_column(Integer, index=True, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


# A sign-in's kind: a browser (the cookie) or the phone or TV app (its token).
SIGN_IN_WEB = "web"
SIGN_IN_APP = "app"
SIGN_IN_KINDS = (SIGN_IN_WEB, SIGN_IN_APP)


class SignIn(Base):
    """One place a profile is signed in: a browser, or the phone or TV app.
    Its token carries a random id whose SHA-256 is kept here, never the id
    itself. A token counts only while its row is there, so signing out
    (deleting the row) ends it on the server, a copy of the cookie too. The
    label is only the browser and system ("Firefox · Windows"); no address
    is kept."""

    __tablename__ = "sign_ins"
    # An id is never given out twice, even after the newest row is deleted
    # (plain SQLite reuses it): phone and browser alerts name their sign-in
    # by id, and a stale list's Sign out must not end a newer one.
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    sid_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(8), default=SIGN_IN_WEB)
    label: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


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


KEY_APP = "app"
KEY_ADMIN = "admin"
KEY_SCOPES = (KEY_APP, KEY_ADMIN)


class ServiceKey(Base):
    """A key for another app or a script. Only a hash is kept; the key itself
    is shown once, when it's made.

    - "app" keys (like The Vault's) open the /api/service routes and ask for
      a named person.
    - "admin" keys, for scripts and dashboards, act as the admin who made
      them, everywhere that admin can go, except making keys and restoring
      a backup. They stop working if that admin stops being one."""

    __tablename__ = "service_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # The start of the key, so admins can tell keys apart.
    prefix: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    scope: Mapped[str | None] = mapped_column(String(16), default=KEY_APP)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), default=None)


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


TARGET_WEBHOOK = "webhook"
TARGET_DISCORD = "discord"
TARGET_NTFY = "ntfy"
TARGET_TELEGRAM = "telegram"
TARGET_PUSHOVER = "pushover"
TARGET_GOTIFY = "gotify"
TARGET_SLACK = "slack"
TARGET_PUSHBULLET = "pushbullet"
TARGET_KINDS = (
    TARGET_DISCORD,
    TARGET_TELEGRAM,
    TARGET_SLACK,
    TARGET_NTFY,
    TARGET_PUSHOVER,
    TARGET_GOTIFY,
    TARGET_PUSHBULLET,
    TARGET_WEBHOOK,
)


MEDIA_PLEX = "plex"
MEDIA_JELLYFIN = "jellyfin"
MEDIA_EMBY = "emby"
MEDIA_KINDS = (MEDIA_PLEX, MEDIA_JELLYFIN, MEDIA_EMBY)
MEDIA_NAMES = {MEDIA_PLEX: "Plex", MEDIA_JELLYFIN: "Jellyfin", MEDIA_EMBY: "Emby"}
# Not a media server: a MediaLink of this kind is the name a reverse proxy
# signs the profile in with (services/proxy_sign_in.py). It's never listed
# with the media accounts.
MEDIA_PROXY = "proxy"


class MediaLink(Base):
    """A profile's account on a media server (services/media.py): it signs
    in to that profile. One account of each kind per profile, and each
    account belongs to one profile. Requestarr keeps the account's id and
    name only, never its password or token."""

    __tablename__ = "media_links"
    __table_args__ = (
        UniqueConstraint("kind", "ref", name="uq_media_links_account"),
        UniqueConstraint("user_id", "kind", name="uq_media_links_profile"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    # The account's id: plex.tv's account number, or the Jellyfin or Emby
    # server's user id.
    ref: Mapped[str] = mapped_column(String(64))
    # Its user name there, to show.
    name: Mapped[str] = mapped_column(String(128), default="")
    # Plex: the email plex.tv last gave, so keeping people in step
    # (services/people_sync.py) only replaces an email it copied itself.
    email: Mapped[str | None] = mapped_column(String(255), default=None)
    # When keeping people in step turned the profile off because the
    # account lost access to the server; it comes back on if access does.
    lost_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class Watch(Base):
    """A movie or an episode a profile watched, or was partway through, on
    a media server (services/watching.py). Read from Plex's play history and
    what's playing now, for the profiles linked to a Plex account. One row
    per profile and movie or episode, wherever it was watched."""

    __tablename__ = "watches"
    __table_args__ = (UniqueConstraint("user_id", "item", "season", "episode", name="uq_watches_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Where it was seen: plex.
    source: Mapped[str] = mapped_column(String(16), default=MEDIA_PLEX)
    media_kind: Mapped[str] = mapped_column(String(8))
    # The movie or show: "tmdb:603" for a movie, "tvdb:81189" for a show
    # ("tmdb:1396" when Plex has no TVDB number for it).
    item: Mapped[str] = mapped_column(String(32), index=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    # 0 and 0 for a movie.
    season: Mapped[int] = mapped_column(Integer, default=0)
    episode: Mapped[int] = mapped_column(Integer, default=0)
    # The server counts it as watched; until then, how far in (percent).
    finished: Mapped[bool] = mapped_column(Boolean, default=False)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    # When it was watched, or last seen playing.
    watched_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    title: Mapped[str] = mapped_column(String(512), default="")


FREE_WAITING = "waiting"
FREE_FREED = "freed"
FREE_KEPT = "kept"
FREE_STATUSES = (FREE_WAITING, FREE_FREED, FREE_KEPT)


class FreeUp(Base):
    """A movie, a show or one season of it that someone said is no longer
    needed, waiting for an admin; or one an admin freed up (its files
    deleted) or kept (services/freeing.py). Nothing is deleted until an
    admin says so."""

    __tablename__ = "free_ups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_kind: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    # One season of a show; None for a whole movie or show.
    season: Mapped[int | None] = mapped_column(Integer, default=None)
    title: Mapped[str] = mapped_column(String(512), default="")
    year: Mapped[int | None] = mapped_column(Integer, default=None)
    poster: Mapped[str | None] = mapped_column(String(512), default=None)
    status: Mapped[str] = mapped_column(String(16), default=FREE_WAITING, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    # How much space freeing it gave back, in bytes.
    freed_bytes: Mapped[int | None] = mapped_column(Integer, default=None)
    # The last try that went wrong (it stays waiting).
    error: Mapped[str | None] = mapped_column(String(500), default=None)
    # Why it's on the list when nobody said so: "along" for a season its
    # requester finished on Watch as you go.
    reason: Mapped[str | None] = mapped_column(String(32), default=None)


class WatchAlong(Base):
    """Watch as you go: a show request that keeps its requester a season or
    so ahead of where they are on Plex (services/along.py). ``through`` is
    the last season asked of Sonarr so far."""

    __tablename__ = "watch_alongs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("requests.id", ondelete="CASCADE"), unique=True, index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tvdb_id: Mapped[int] = mapped_column(Integer, index=True)
    # The show's seasons (not counting specials), as Sonarr last said.
    total: Mapped[int] = mapped_column(Integer, default=0)
    through: Mapped[int] = mapped_column(Integer, default=0)
    # The first season the requester hasn't finished, as of the last check.
    next_up: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    # Paused after weeks without a play; it picks up at the next one.
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    # Every season watched.
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    # Finished seasons already put on Ready to free up, comma-separated.
    listed: Mapped[str] = mapped_column(String(512), default="")
    error: Mapped[str | None] = mapped_column(String(500), default=None)

    @property
    def listed_seasons(self) -> set[int]:
        return {int(x) for x in (self.listed or "").split(",") if x.strip().isdigit()}


class FreeUpAsk(Base):
    """Someone who said a FreeUp's title is no longer needed."""

    __tablename__ = "free_up_asks"
    __table_args__ = (UniqueConstraint("free_up_id", "user_id", name="uq_free_up_asks"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    free_up_id: Mapped[int] = mapped_column(ForeignKey("free_ups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)


class AlertTarget(Base):
    """Somewhere alerts go besides people's inboxes, set up by an admin: a
    Discord channel, an ntfy topic, or any address that takes JSON
    (services/outgoing.py). Each picks the alerts it gets. The address and
    the secret are never sent back to the website whole: Discord's address
    is its password."""

    __tablename__ = "alert_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(1000))
    # ntfy: an access token (or user:password); webhook: the Authorization
    # header's whole value.
    secret: Mapped[str | None] = mapped_column(String(500), default=None)
    # webhook only: the JSON to send, with {{placeholders}}.
    template: Mapped[str | None] = mapped_column(Text, default=None)
    events: Mapped[str] = mapped_column(String(400), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), default=None)
    last_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_error: Mapped[str | None] = mapped_column(String(500), default=None)
    # Set for someone's own channel (My account, services/personal.py),
    # whose events are that person's alert choices; None for an admin's.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), default=None, index=True
    )

    @property
    def event_list(self) -> list[str]:
        return [e for e in (self.events or "").split(",") if e]


class Event(Base):
    """One thing someone did, for System > Events: when, who did it, what
    (an action code such as "user.add") and what it was done to. The page
    says it in the reader's language. Kept 90 days. When a profile is
    removed, its name comes out of every event (who and target)."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None, index=True
    )
    who: Mapped[str | None] = mapped_column(String(64), default=None)
    action: Mapped[str] = mapped_column(String(40))
    target_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None, index=True
    )
    target: Mapped[str | None] = mapped_column(String(200), default=None)
