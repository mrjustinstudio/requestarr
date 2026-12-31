"""Magazines: asked for by name, through Bindarr.

- Bindarr has no magazine catalog to search: it finds a title's issues by
  its name in the indexers. So a magazine is asked for by the name someone
  types: trimmed, its spaces squashed, cut to NAME_MAX characters.
- One name is one request and counts as one magazine. Its id is the name's
  key (``key``), where capitals, accents and apostrophes don't count:
  "Élan" and "elan" are one request, and someone else asking joins it.
- Search shows the titles Bindarr has whose name has the words typed (on
  the server once Bindarr has an issue), then open requests for other names,
  then one "Ask for" card for the name as typed, unless one of those is it.
- A name Bindarr has already isn't asked for: its new issues come on their
  own.
- Approving adds the title to Bindarr wanting every new issue (not back
  issues), then has Bindarr look for its issues in the background, since
  that waits on the indexers. A look that fails is only logged: Bindarr's
  own sweep looks again.
- Ready once Bindarr has an issue of it.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import unicodedata
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_MAGAZINE,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    MediaRequest,
)
from . import config, progress, search_cache
from .arr import ArrError
from .catalog import AlreadyAsked, CatalogProblem
from .words import say, tr

log = logging.getLogger(__name__)

PROVIDER = "name"
NAME_MAX = 120
KEY_MAX = 128
MAX_SEARCH = 30
ABOUT_MAX = 600


def _start(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="magazine-refresh", daemon=True).start()


# How the issue search after approving runs: on its own thread. Tests run it
# at once.
LATER: Callable[[Callable[[], None]], None] = _start


# How a Bindarr from before magazines (0.6, 0.7) answers: its old
# /api/magazines/{book_id} reads "titles" as a book number (422 for the
# list, 405 for adding), or the route isn't there (404).
OLD = frozenset({404, 405, 422})


class TooOld(CatalogProblem):
    """A Bindarr from before magazines."""

    def __init__(self):
        super().__init__(tr("Update Bindarr to ask for magazines."), 502)


def tidy(name) -> str:
    """The name as it's kept: trimmed, spaces squashed, at most NAME_MAX."""
    return " ".join(str(name or "").split())[:NAME_MAX].strip() if isinstance(name, str) else ""


def words(text: str | None) -> list[str]:
    """Lower case words without accents, apostrophes or punctuation."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.findall(r"[^\W_]+", t.replace("'", "").replace("’", ""))


def key(name: str | None) -> str:
    """The name's id: "Élan" and "elan" are the same magazine."""
    return "-".join(words(name))[:KEY_MAX].strip("-")


def _matches(title: list[str], typed: list[str]) -> bool:
    """Every word typed is in the name; the last may be the start of one
    (Search shows results as you type)."""
    if not typed:
        return False
    *whole, last = typed
    return all(w in title for w in whole) and any(w.startswith(last) for w in title)


def _text(value, most: int) -> str:
    return value.strip()[:most] if isinstance(value, str) else ""


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def details(req: MediaRequest) -> dict:
    try:
        data = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _say(e: ArrError) -> CatalogProblem:
    """For reading the titles list, which takes no input: a 404, 405 or 422
    only comes from a Bindarr from before magazines."""
    if e.status in OLD:
        return TooOld()
    return CatalogProblem(str(e), 502)


def _ask(db: Session, fn):
    with config.client_for(db, "bindarr") as bindarr:
        try:
            return fn(bindarr)
        except ArrError as e:
            raise _say(e) from e


def _state(title: dict) -> str:
    """A title in Bindarr: on the server once it has an issue, else
    requested (being looked for, or the admin's choice there)."""
    return "available" if _count(title.get("have")) else "requested"


class Asked:
    """Open magazine requests, by the name's key."""

    def __init__(self, db: Session):
        stmt = select(MediaRequest).where(
            MediaRequest.kind == KIND_MAGAZINE, MediaRequest.status.in_(OPEN_STATUSES)
        )
        self.by_key: dict[str, list[MediaRequest]] = {}
        for req in db.scalars(stmt.order_by(MediaRequest.id)):
            self.by_key.setdefault(req.foreign_id or "", []).append(req)

    def of(self, k: str) -> list[MediaRequest]:
        return list(self.by_key.get(k, []))


def _card(title: str, k: str, **more) -> dict:
    return {
        "kind": KIND_MAGAZINE,
        "provider": PROVIDER,
        "foreign_id": k,
        "title": title,
        "poster": None,
        "publisher": None,
        "overview": None,
        "issues": 0,
        "have": 0,
        "latest_issue": None,
        "in_bindarr": False,
        "requested": False,
        "ask": False,
        "state": "none",
    } | more


def _from_bindarr(t: dict, asked: Asked) -> dict:
    # The name as a request keeps it, so asking, joining and "already in
    # Bindarr" all go by the same key.
    name = tidy(t.get("name"))
    k = key(name)
    return _card(
        name,
        k,
        poster=t.get("cover_url") if isinstance(t.get("cover_url"), str) else None,
        publisher=_text(t.get("publisher"), 255) or None,
        overview=_text(t.get("description"), ABOUT_MAX) or None,
        issues=_count(t.get("issues")),
        have=_count(t.get("have")),
        latest_issue=t.get("latest_issue") if isinstance(t.get("latest_issue"), str) else None,
        in_bindarr=True,
        requested=bool(asked.of(k)),
        state=_state(t),
    )


def _from_request(reqs: list[MediaRequest]) -> dict:
    first = reqs[0]
    busy = any(q.status == STATUS_DOWNLOADING for q in reqs)
    return _card(
        first.title, first.foreign_id or "", requested=True, state="downloading" if busy else "requested"
    )


def search(db: Session, term: str) -> list[dict]:
    """Bindarr's titles with the words typed, open requests for others, and
    an "Ask for" card for the name as typed."""
    name = tidy(term)
    typed = words(name)
    if not typed:
        return []
    titles = _ask(db, lambda b: search_cache.fetch("magazine", (b.url,), b.magazine_titles))
    asked = Asked(db)
    rows: list[dict] = []
    shown: set[str] = set()
    for t in titles:
        if _matches(words(t.get("name")), typed):
            card = _from_bindarr(t, asked)
            # One card per key: "Élan" and "Elan" in Bindarr are one name here.
            if card["foreign_id"] and card["foreign_id"] not in shown:
                rows.append(card)
                shown.add(card["foreign_id"])
    for k, reqs in asked.by_key.items():
        if k not in shown and _matches(k.split("-"), typed):
            rows.append(_from_request(reqs))
            shown.add(k)
    exact = key(name)
    # The name as typed first when it's there, then the rest by name.
    rows.sort(key=lambda r: (r["foreign_id"] != exact, words(r["title"])))
    if exact and exact not in shown:
        # Room is kept for it, however many names match.
        return [*rows[: MAX_SEARCH - 1], _card(name, exact, ask=True)]
    return rows[:MAX_SEARCH]


def in_bindarr(bindarr, k: str) -> dict | None:
    """Bindarr's title with that name's key, or None."""
    for t in bindarr.magazine_titles():
        if key(tidy(t.get("name"))) == k:
            return t
    return None


def request_fields(db: Session, name) -> dict:
    """What a new request for a magazine saves. Someone else's open request
    for the same name is joined instead (AlreadyAsked); a name Bindarr has
    already isn't asked for."""
    name = tidy(name)
    k = key(name)
    if not k:
        raise CatalogProblem(tr("Type the magazine's name."), 422)
    open_reqs = Asked(db).of(k)
    if open_reqs:
        title = open_reqs[0].title
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=title),
            open_reqs[0],
            open_reqs,
            yours=tr("{title} is already requested. It's on your My requests.", title=title),
        )
    there = _ask(db, lambda b: in_bindarr(b, k))
    if there is not None:
        title = tidy(there.get("name")) or name
        if _state(there) == "available":
            raise CatalogProblem(tr("{title} is on the server.", title=title))
        raise CatalogProblem(tr("{title} is already in Bindarr: new issues come on their own.", title=title))
    return {
        "kind": KIND_MAGAZINE,
        "title": name,
        "provider": PROVIDER,
        "foreign_id": k,
        "details": json.dumps({"name": name}),
    }


def _look(cfg: dict, title_id: int) -> None:
    """Bindarr's search for the title's issues (it waits on the indexers)."""
    try:
        with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
            bindarr.magazine_refresh(title_id)
    except Exception as e:  # its own sweep looks again
        log.info("Looking for magazine %s's issues: %s", title_id, e)


def send(cfg: dict, req: MediaRequest) -> dict:
    """Have Bindarr add the title by its name, wanting every new issue, then
    look for its issues in the background. A title Bindarr gained since it
    was asked for (by this name's key: Bindarr's own match counts accents)
    is used as it is."""
    info = details(req)
    name = tidy(info.get("name")) or tidy(req.title)
    with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
        try:
            title = in_bindarr(bindarr, req.foreign_id or key(name))
        except ArrError as e:
            if e.status in OLD:
                raise ArrError(say("Update Bindarr to ask for magazines."), e.status) from e
            raise
        if title is None:
            try:
                title = bindarr.magazine_add(name)
            except ArrError as e:
                # A 422 from adding is Bindarr's own word on the name.
                if e.status in (404, 405):
                    raise ArrError(say("Update Bindarr to ask for magazines."), e.status) from e
                raise
    info["title_id"] = title["id"]
    req.details = json.dumps(info)
    LATER(lambda: _look(cfg, title["id"]))
    return {"id": title["id"]}


def progress_state(bindarr, req: MediaRequest) -> str:
    """Tracking: ready once Bindarr has an issue."""
    tid = req.arr_id or details(req).get("title_id")
    title = bindarr.magazine_one(int(tid)) if tid else {}
    if _count(title.get("have")):
        return STATUS_AVAILABLE
    progress.note(req.id, "searching")
    return STATUS_APPROVED


def note(req: MediaRequest) -> str | None:
    """A line under a magazine request: "Magazine · new issues"."""
    if req.kind != KIND_MAGAZINE:
        return None
    return tr("Magazine · new issues")
