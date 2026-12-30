"""Language and region: which language TMDB's titles, descriptions and
people's bios come in, and which country Discover's Popular rows and "Where
to watch" follow.

- The server has a default (Settings, TMDB), US English to start.
- Each person can pick their own on My account; None follows the server's.
- The language is TMDB's kind of code (es-ES, pt-BR), so it can also pick
  the website's words once they're translated; the region is a country code.
- Age limits keep using US ratings, whatever the region (DESIGN: Ratings).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..models import Setting, User
from .words import tr

DEFAULT_LANGUAGE = "en-US"
DEFAULT_REGION = "US"
LANGUAGE_SETTING = "tmdb_language"
REGION_SETTING = "tmdb_region"

# The languages TMDB has the most translations for.
LANGUAGES = (
    "en-US", "en-GB", "en-AU", "en-CA", "es-ES", "es-MX", "fr-FR", "fr-CA", "de-DE", "it-IT", "pt-BR", "pt-PT",
    "nl-NL", "sv-SE", "da-DK", "nb-NO", "fi-FI", "is-IS", "pl-PL", "cs-CZ", "sk-SK", "hu-HU", "ro-RO", "bg-BG",
    "el-GR", "hr-HR", "sr-RS", "sl-SI", "uk-UA", "ru-RU", "lt-LT", "lv-LV", "et-EE", "tr-TR", "he-IL", "ar-SA",
    "fa-IR", "hi-IN", "ta-IN", "te-IN", "bn-BD", "th-TH", "vi-VN", "id-ID", "ms-MY", "fil-PH", "zh-CN", "zh-TW",
    "zh-HK", "ja-JP", "ko-KR", "ca-ES", "eu-ES", "gl-ES",
)  # fmt: skip

# Countries TMDB has release dates and watch providers for (ISO 3166-1).
REGIONS = (
    "AD", "AE", "AG", "AL", "AO", "AR", "AT", "AU", "AZ", "BA", "BB", "BE", "BF", "BG", "BH", "BM", "BO", "BR",
    "BS", "BY", "BZ", "CA", "CH", "CI", "CL", "CM", "CO", "CR", "CU", "CV", "CY", "CZ", "DE", "DK", "DO", "DZ",
    "EC", "EE", "EG", "ES", "FI", "FJ", "FR", "GB", "GF", "GG", "GH", "GI", "GQ", "GR", "GT", "GY", "HK", "HN",
    "HR", "HU", "ID", "IE", "IL", "IN", "IQ", "IS", "IT", "JM", "JO", "JP", "KE", "KR", "KW", "LB", "LC", "LI",
    "LT", "LU", "LV", "LY", "MA", "MC", "MD", "ME", "MG", "MK", "ML", "MT", "MU", "MW", "MX", "MY", "MZ", "NE",
    "NG", "NI", "NL", "NO", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PS", "PT", "PY", "QA", "RO",
    "RS", "RU", "SA", "SC", "SE", "SG", "SI", "SK", "SM", "SN", "SV", "TC", "TD", "TH", "TN", "TR", "TT", "TW",
    "TZ", "UA", "UG", "US", "UY", "VA", "VE", "XK", "YE", "ZA", "ZM", "ZW",
)  # fmt: skip


class PlaceProblem(Exception):
    pass


@dataclass(frozen=True)
class Place:
    language: str = DEFAULT_LANGUAGE
    region: str = DEFAULT_REGION

    @property
    def tag(self) -> str:
        """For keys of kept TMDB answers."""
        return f"{self.language}:{self.region}"

    @property
    def is_default(self) -> bool:
        return self.language == DEFAULT_LANGUAGE and self.region == DEFAULT_REGION


US = Place()


def check_language(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if value not in LANGUAGES:
        raise PlaceProblem(tr("Pick a language from the list."))
    return value


def check_region(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    value = value.upper()
    if value not in REGIONS:
        raise PlaceProblem(tr("Pick a country from the list."))
    return value


def _get(db: Session, key: str) -> str | None:
    row = db.get(Setting, key)
    return row.value if row and row.value else None


def _put(db: Session, key: str, value: str | None) -> None:
    row = db.get(Setting, key)
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def server_place(db: Session) -> Place:
    return Place(
        language=_get(db, LANGUAGE_SETTING) or DEFAULT_LANGUAGE,
        region=_get(db, REGION_SETTING) or DEFAULT_REGION,
    )


def save_server_place(db: Session, language: str | None, region: str | None) -> Place:
    _put(db, LANGUAGE_SETTING, check_language(language))
    _put(db, REGION_SETTING, check_region(region))
    db.commit()
    return server_place(db)


def for_user(db: Session, user: User | None) -> Place:
    """The person's own picks, else the server's."""
    server = server_place(db)
    if user is None:
        return server
    return Place(language=user.language or server.language, region=user.region or server.region)


def in_use(db: Session, limit: int = 6) -> list[Place]:
    """The server's place and the ones people picked, most used first, so
    the regular refresh renews their Discover rows too."""
    from collections import Counter

    from sqlalchemy import select

    server = server_place(db)
    picks = db.execute(
        select(User.language, User.region).where(
            User.is_active.is_(True), (User.language.is_not(None)) | (User.region.is_not(None))
        )
    ).all()
    counts = Counter(
        Place(language=lang or server.language, region=reg or server.region) for lang, reg in picks
    )
    out = [server] + [p for p, _ in counts.most_common() if p != server]
    return out[:limit]


def choices() -> dict:
    """The lists the pickers show; the website names them in the person's
    own language (Intl.DisplayNames)."""
    return {"languages": list(LANGUAGES), "regions": list(REGIONS)}
