"""What the outside sources found for a search, kept for a few minutes.

Search as you type asks the same words again and again ("dune", then
"dune " and back), several people may look up the same thing, and "All"
asks every source at once. So each source's raw answer for a search is kept
for ``TTL`` seconds, and while one is being fetched, others asking the same
thing wait for that answer instead of asking again.

Only the outside part is kept (Radarr's and Sonarr's lookups, Bindarr,
Arcadarr, ComicVine through Bindarr, TMDB's people). Whether something is
requested, yours or on the server is worked out again on every search.

When a source says 429 (slow down), it isn't asked again for ``BACKOFF``
seconds; searches meanwhile get the same answer straight away.
"""

from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

TTL = 300  # seconds a search's answer is kept
MAX = 400  # answers kept, oldest dropped first
BACKOFF = 60  # seconds a source rests after it said 429
WAIT = 30  # seconds to wait for the same search running elsewhere

_lock = threading.Lock()
_hits: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
_flights: dict[tuple, _Flight] = {}
_resting: dict[str, tuple[float, Exception]] = {}


class _Flight:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.ok = False
        self.result: Any = None
        self.error: Exception | None = None


def words(term: str) -> str:
    """The words as a key: "Dune  " and "dune" are the same search."""
    return " ".join((term or "").split()).casefold()


def said_slow_down(e: Exception) -> bool:
    status = getattr(e, "status", None) or getattr(e, "status_code", None)
    return status == 429 or type(e).__name__ == "TmdbSlowDown"


def fetch(source: str, key: tuple, ask: Callable[[], Any]) -> Any:
    """``ask()``'s answer for this source and key, from the last few minutes
    when there is one."""
    k = (source, *key)
    now = time.monotonic()
    with _lock:
        rest = _resting.get(source)
        if rest and rest[0] > now:
            raise rest[1]
        hit = _hits.get(k)
        if hit and now - hit[0] < TTL:
            _hits.move_to_end(k)
            return copy.deepcopy(hit[1])
        flight = _flights.get(k)
        leader = flight is None
        if leader:
            flight = _flights[k] = _Flight()
    if not leader:
        # The same search is running for someone else: use its answer.
        if flight.done.wait(WAIT):
            if flight.error is not None:
                raise flight.error
            if flight.ok:
                return copy.deepcopy(flight.result)
        return ask()
    try:
        result = ask()
    except Exception as e:
        flight.error = e
        if said_slow_down(e):
            with _lock:
                _resting[source] = (time.monotonic() + BACKOFF, e)
        raise
    else:
        kept = copy.deepcopy(result)
        flight.result, flight.ok = kept, True
        with _lock:
            _hits[k] = (time.monotonic(), kept)
            _hits.move_to_end(k)
            while len(_hits) > MAX:
                _hits.popitem(last=False)
        return result
    finally:
        with _lock:
            _flights.pop(k, None)
        flight.done.set()


def forget(source: str | None) -> None:
    """Drop one source's kept answers (Radarr says a download finished, say),
    so the next search shows it at once."""
    if not source:
        return
    with _lock:
        for k in [k for k in _hits if k[0] == source]:
            del _hits[k]


def clear() -> None:
    with _lock:
        _hits.clear()
        _resting.clear()


class SearchPace:
    """At most ``burst`` searches at once per profile, refilled at ``rate``
    a second: plenty for search as you type ("All" is six searches a pause),
    not for a script hammering the outside sources through Requestarr."""

    def __init__(self, burst: int = 36, rate: float = 8.0) -> None:
        self.burst, self.rate = burst, rate
        self._lock = threading.Lock()
        self._buckets: dict[int, tuple[float, float]] = {}

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, at = self._buckets.get(user_id, (float(self.burst), now))
            tokens = min(self.burst, tokens + (now - at) * self.rate)
            if tokens < 1:
                self._buckets[user_id] = (tokens, now)
                return False
            self._buckets[user_id] = (tokens - 1, now)
            if len(self._buckets) > 5000:
                self._buckets.clear()
            return True
