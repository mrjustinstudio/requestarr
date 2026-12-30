"""Restart and Shut down, from the account menu (admins only).

In Docker (and Podman) Requestarr is started again by the container's
restart policy (`restart: unless-stopped`), so Restart just stops the
process cleanly. Shut down there would come straight back, so only Restart
is offered. Run on its own (no container), only Shut down is offered: there
is nothing to start it again.

Either way it first waits for a running timer (a backup, the request check,
a library read) and for a backup or restore to finish, up to two minutes,
and writes who asked to the log.

After a restart the process exits with RESTART_EXIT (not 0), so Docker's
`on-failure` policy starts it again too. BOOT changes every time the
process starts: the website's Restarting page reloads once an admin's
/api/auth/status answers with a new one. (Health says only ok and the
version, on purpose.)
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import signal
import time
from pathlib import Path

from . import backups, jobs
from .words import tr

log = logging.getLogger(__name__)

WAIT_SECONDS = 120
# Time for the reply to reach the browser before the process stops.
FIRST_PAUSE = 0.5
CHECK_EVERY = 1.0
RESTART_EXIT = 3
BOOT = secrets.token_hex(6)

_stopping: str | None = None
_task: asyncio.Task | None = None


def in_container() -> bool:
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def kind() -> str:
    """'restart' in a container, 'shut_down' when Requestarr runs on its own."""
    return "restart" if in_container() else "shut_down"


def busy() -> list[str]:
    """What's still running, by name in the reader's language."""
    out = [tr(job.label) for job in jobs.JOBS.values() if job.running]
    if backups.busy():
        out.append(tr("A backup or restore"))
    return out


def stopping() -> str | None:
    return _stopping


def _stop() -> None:
    # Ctrl+C's SIGINT: uvicorn stops cleanly on it (open requests finish,
    # the timers stop, the database is closed), then raises it again, and
    # uvicorn.run swallows that KeyboardInterrupt, so main.run() goes on to
    # exit with RESTART_EXIT. SIGTERM would be raised again too, and kill
    # the process under an init like tini before that; on Windows os.kill
    # would end it at once.
    signal.raise_signal(signal.SIGINT)


async def _when_free(what: str) -> None:
    await asyncio.sleep(FIRST_PAUSE)
    deadline = time.monotonic() + WAIT_SECONDS
    while busy() and time.monotonic() < deadline:
        await asyncio.sleep(CHECK_EVERY)
    left = busy()
    if left:
        log.warning("Stopping although this is still running: %s", ", ".join(left))
    log.warning("Requestarr is stopping now (%s)", "restart" if what == "restart" else "shut down")
    _stop()


def begin(user_id: int, what: str) -> list[str] | None:
    """Start stopping. Returns what it waits for first, or None when it's
    stopping already. Call from a running event loop."""
    global _stopping, _task
    if _stopping:
        return None
    _stopping = what
    log.warning("User %s asked Requestarr to %s", user_id, "restart" if what == "restart" else "shut down")
    waiting = busy()
    _task = asyncio.get_running_loop().create_task(_when_free(what))
    return waiting
