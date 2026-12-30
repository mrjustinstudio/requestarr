import re
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

URL_BASE_PART = re.compile(r"[A-Za-z0-9._~-]+")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REQUESTARR_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    host: str = "0.0.0.0"
    port: int = 7979
    log_level: str = "INFO"
    # Reverse proxies whose X-Forwarded-For / -Proto headers are believed
    # (comma-separated, or "*"). Behind one, this is what gives the sign-in
    # limit the visitor's real address and marks the session cookie Secure
    # over HTTPS. A proxy in front of a Docker container usually connects
    # from the bridge network (172.16.0.0/12).
    trusted_proxies: str = "127.0.0.1"
    # Expo's push access token, if "enhanced push security" is on for the
    # project at expo.dev (then only this server can send to the phones).
    expo_access_token: str = ""
    # The first admin can only be created from the home network (or this
    # machine), so a fresh install facing the internet can't be claimed by
    # a stranger. Set to true to allow it from anywhere.
    allow_remote_setup: bool = False
    # How often approved requests are checked with Radarr, Sonarr, Bindarr
    # and Arcadarr, in minutes (0 turns the regular check off; webhooks
    # still work).
    check_minutes: int = 5
    # How often Discover's saved lists are refreshed in the background, in
    # minutes (0 turns it off; pages then refresh them when they're old).
    discover_refresh_minutes: int = 15
    # How often data/reports/updates/ is read for report changes, in
    # seconds (0 turns it off).
    report_inbox_seconds: int = 30
    # How often the download queues are read while something is
    # downloading, for the status badges (0 = off).
    live_seconds: int = 15
    # How often the Plex, Jellyfin and Emby libraries are read, in seconds
    # (0 turns it off).
    library_seconds: int = 3600
    # How often Plex's play history is read for what each profile watched,
    # in seconds (0 turns it off; so does the switch in Settings).
    watch_seconds: int = 900
    # The daily backup and the new-version check (false: neither timer runs;
    # tests turn them off). Each also has its own switch in Settings.
    timers_on: bool = True
    # A sub-path to serve everything under, for a reverse proxy that puts
    # Requestarr at https://example.com/requestarr: then set "/requestarr".
    # The proxy passes the path on as it is (it doesn't strip it). Empty, the
    # default, serves at the root.
    url_base: str = ""

    @field_validator("url_base")
    @classmethod
    def _clean_url_base(cls, value: str) -> str:
        parts = [p for p in value.strip().split("/") if p]
        for part in parts:
            if not URL_BASE_PART.fullmatch(part) or part in (".", ".."):
                raise ValueError(
                    f"REQUESTARR_URL_BASE can only have letters, digits, - _ . ~ and slashes, like /requestarr "
                    f"(got {value!r})"
                )
        return "".join(f"/{p}" for p in parts)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "requestarr.db"


settings = Settings()
