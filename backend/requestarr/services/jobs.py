"""The timers: what Requestarr does by itself, and when it last did it.

- Each job is a function run in a worker thread every so often. main.py
  starts one loop per job at start-up; jobs whose interval is 0 stay off.
- Every run is remembered (start, end, worked or not, what went wrong) for
  System, Tasks, along with when the next run is due. Each job's name is
  marked keep() where it's registered and said in the reader's language.
- An admin can start a job at once ("Run now"). A job never runs twice at
  the same time: asking while it runs does nothing.
- Nothing here is kept in the database: after a restart every job shows
  "not run yet" until its first run.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .words import Words, now, tr

log = logging.getLogger(__name__)


@dataclass
class Job:
    key: str
    label: str
    run: Callable[[], object]
    # Seconds between runs; 0 means off. A function so it reads the current
    # setting each time.
    every: Callable[[], int]
    first_delay: int = 0
    # State, for the Status section.
    last_start: datetime | None = None
    last_end: datetime | None = None
    last_ok: bool | None = None
    last_error: Words | str | None = None  # its words when the error kept them
    next_at: datetime | None = None
    running: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


JOBS: dict[str, Job] = {}


def register(
    key: str, label: str, run: Callable[[], object], every: Callable[[], int], first_delay: int = 0
) -> Job:
    job = Job(key=key, label=label, run=run, every=every, first_delay=first_delay)
    JOBS[key] = job
    return job


def _now() -> datetime:
    return datetime.now(UTC)


def run_job(job: Job) -> bool:
    """Run a job once, in this thread, remembering how it went. Returns
    False without running when it's already running."""
    if not job._lock.acquire(blocking=False):
        return False
    try:
        job.running = True
        job.last_start = _now()
        started = time.monotonic()
        try:
            job.run()
            job.last_ok, job.last_error = True, None
        except Exception as e:
            words = getattr(e, "words", None)
            # Words are translated when Tasks lists them; plain text is cut short.
            job.last_ok, job.last_error = (
                False,
                words if isinstance(words, Words) else (str(e) or type(e).__name__)[:300],
            )
            log.exception("%s failed", job.label)
        job.last_end = _now()
        log.debug("%s took %.1f s", job.label, time.monotonic() - started)
        return True
    finally:
        job.running = False
        job._lock.release()


def run_now(key: str) -> bool:
    """Start a job in the background at once. False for an unknown job or
    one that's running already."""
    job = JOBS.get(key)
    if job is None or job.running:
        return False
    threading.Thread(target=run_job, args=(job,), name=f"job-{key}", daemon=True).start()
    return True


async def loop(job: Job) -> None:
    """Run a job every job.every() seconds, the first time after first_delay."""
    seconds = job.every()
    if seconds <= 0:
        return
    job.next_at = _now() + timedelta(seconds=job.first_delay)
    await asyncio.sleep(job.first_delay)
    while True:
        await asyncio.to_thread(run_job, job)
        seconds = max(job.every(), 1)
        job.next_at = _now() + timedelta(seconds=seconds)
        await asyncio.sleep(seconds)


def start_all() -> list[asyncio.Task]:
    return [asyncio.create_task(loop(job)) for job in JOBS.values() if job.every() > 0]


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


def listing() -> list[dict]:
    out = []
    for job in JOBS.values():
        every = job.every()
        out.append(
            {
                "key": job.key,
                "label": tr(job.label),
                "every_seconds": every,
                "on": every > 0,
                "running": job.running,
                "last_start": _iso(job.last_start),
                "last_end": _iso(job.last_end),
                "last_ok": job.last_ok,
                "last_error": now(job.last_error) if job.last_error is not None else None,
                "next_at": _iso(job.next_at) if every > 0 else None,
            }
        )
    return out
