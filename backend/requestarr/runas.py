"""Run as an ordinary user, never as root.

The Docker image starts as root only so its entrypoint can give the data
folder to PUID:PGID (older images ran as root, so their files belong to
root). Requestarr then switches to that user before it opens anything, and
so does `docker exec ... requestarr reset-password`, because both see the
container's PUID and PGID.

Outside Docker, nothing changes: started as an ordinary user, it stays
that user.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

log = logging.getLogger(__name__)


class RunAsError(SystemExit):
    """PUID or PGID can't be used; the message says why."""


def _id(environ: Mapping[str, str], name: str) -> int | None:
    raw = (environ.get(name) or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise RunAsError(f"{name} must be a number (a user or group id), not {raw!r}.")
    value = int(raw)
    if value == 0:
        raise RunAsError(f"{name} can't be 0: Requestarr doesn't run as root. Use your own user's id.")
    return value


def drop_root(environ: Mapping[str, str] | None = None) -> bool:
    """Switch to PUID:PGID when running as root. Returns True if it switched."""
    environ = os.environ if environ is None else environ
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None or geteuid() != 0:
        return False
    uid = _id(environ, "PUID")
    gid = _id(environ, "PGID")
    if uid is None and gid is None:
        log.warning("Requestarr is running as root. Set PUID and PGID to run it as an ordinary user.")
        return False
    if uid is None or gid is None:
        raise RunAsError("Set both PUID and PGID, or neither.")
    # Groups first, while still allowed to change them; the user id last.
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    if os.geteuid() == 0:
        raise RunAsError("Couldn't stop running as root.")
    return True
