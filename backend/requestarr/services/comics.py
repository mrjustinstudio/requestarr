"""Comics: series runs, story arcs and issues from ComicVine, through Bindarr.

- A run (ComicVine calls it a volume, like "Saga (2012)"), a story arc or
  one issue is one request, and counts as one comic against the limit, the
  way a TV season does. The request's id is ComicVine's own: 4050-… for a
  run, 4045-… for an arc, 4000-… for an issue.
- Approving a run makes Bindarr follow it, so new issues come too. An arc
  or an issue adds just those issues.
- Pages show every issue marked on the server, downloading, requested or
  missing, and who worked on it. A person's page lists the runs they worked
  on, grouped by their role. Everything needs Bindarr's ComicVine key;
  Bindarr keeps ComicVine's answers for a day, and what the library has and
  what's been asked for is checked fresh on every view.
"""

from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_COMIC,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    MediaRequest,
)
from . import config, progress, search_cache
from .arr import ArrError
from .catalog import AlreadyAsked, CatalogProblem
from .words import say_n, tr, tr_n

PROVIDER = "comicvine"
RUN, ARC, ISSUE = "4050", "4045", "4000"
SCOPE = {RUN: "run", ARC: "arc", ISSUE: "issue"}
TARGET = re.compile(r"^(4050|4045|4000)-(\d{1,10})$")
MAX_SEARCH = 30
SEARCH_CHUNK = 100

# A person's runs, by the role they had on them; the first that fits wins.
ROLE_GROUPS = (
    ("Writer", {"Writer", "Plotter", "Scripter", "Story", "Script"}),
    ("Artist", {"Artist", "Penciler", "Penciller", "Pencils", "Inker", "Inks", "Illustrator", "Breakdowns"}),
    ("Cover artist", {"Cover", "Cover artist"}),
)
OTHER = "Other"
# Runs ComicVine was only asked about in bulk: their role isn't known.
MORE = "More runs"


def target(prefix: str, comic_id: int) -> str:
    return f"{prefix}-{comic_id}"


def parse(target_id: str | None) -> tuple[str, int]:
    m = TARGET.match(target_id or "")
    if not m:
        raise CatalogProblem(tr("Which comic?"), 422)
    return m.group(1), int(m.group(2))


def _say(e: ArrError) -> CatalogProblem:
    """Bindarr's answer, in words for the person looking."""
    if e.status == 503:
        return CatalogProblem(
            tr("Bindarr needs a ComicVine API key (Settings > Connections) for comics."), 503
        )
    if e.status == 429:
        return CatalogProblem(tr("ComicVine's hourly limit is used up. Try again later."), 429)
    if e.status == 404:
        if "doesn't know" in e.detail:  # Bindarr's own words
            return CatalogProblem(tr("ComicVine doesn't know that one."), 404)
        return CatalogProblem(tr("Bindarr needs an update to show comics."), 502)
    return CatalogProblem(str(e), 502)


def _ask(db: Session, fn):
    with config.client_for(db, "bindarr") as bindarr:
        try:
            return fn(bindarr)
        except ArrError as e:
            raise _say(e) from e


def _year(date: str | None) -> int | None:
    if isinstance(date, str) and re.match(r"\d{4}", date):
        return int(date[:4])
    return None


def details(req: MediaRequest) -> dict:
    try:
        data = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# --- what's been asked for ------------------------------------------------------------


class Asked:
    """Open comic requests, by what they cover: a run, an arc (and the
    issues in it), or an issue."""

    def __init__(self, db: Session):
        stmt = select(MediaRequest).where(
            MediaRequest.kind == KIND_COMIC, MediaRequest.status.in_(OPEN_STATUSES)
        )
        self.by_target: dict[str, list[MediaRequest]] = {}
        self.in_arcs: dict[int, list[MediaRequest]] = {}
        for req in db.scalars(stmt):
            self.by_target.setdefault(req.foreign_id or "", []).append(req)
            if (req.foreign_id or "").startswith(ARC + "-"):
                for iid in details(req).get("issue_ids") or []:
                    self.in_arcs.setdefault(iid, []).append(req)

    def of(self, target_id: str) -> list[MediaRequest]:
        return list(self.by_target.get(target_id, []))

    def issue(self, issue_id: int, volume_id: int | None) -> list[MediaRequest]:
        reqs = self.of(target(ISSUE, issue_id)) + self.in_arcs.get(issue_id, [])
        if volume_id:
            reqs += self.of(target(RUN, volume_id))
        return list({r.id: r for r in reqs}.values())


def _issue_state(lib: dict | None, reqs: list[MediaRequest]) -> str:
    lib = lib or {}
    if lib.get("has_comic"):
        return "available"
    if lib.get("status") == "downloading" or any(q.status == STATUS_DOWNLOADING for q in reqs):
        return "downloading"
    if (lib.get("want_comic") and lib.get("monitored")) or reqs:
        return "requested"
    return "none"


def issue_title(issue: dict) -> str:
    """ "Saga #1: Chapter One", "#1" without the run."""
    run = (issue.get("volume") or {}).get("name") or ""
    number = f"#{issue['number']}" if issue.get("number") else ""
    head = " ".join(x for x in (run, number) if x) or issue.get("name") or "Issue"
    name = issue.get("name")
    return f"{head}: {name}" if name and number else head


def _issue_row(issue: dict, asked: Asked) -> dict:
    vol = issue.get("volume") or {}
    reqs = asked.issue(issue["id"], vol.get("id"))
    return {
        "kind": KIND_COMIC,
        "scope": "issue",
        "id": issue["id"],
        "target": target(ISSUE, issue["id"]),
        "number": issue.get("number"),
        "name": issue.get("name"),
        "title": issue_title(issue),
        "poster": issue.get("image"),
        "cover_date": issue.get("cover_date"),
        "year": _year(issue.get("cover_date")),
        "volume": {"id": vol["id"], "name": vol.get("name") or ""} if vol.get("id") else None,
        "requested": any(q.foreign_id == target(ISSUE, issue["id"]) for q in reqs),
        "state": _issue_state(issue.get("library"), reqs),
    }


def _run_row(run: dict, asked: Asked) -> dict:
    """A run in a list (search, a person's page)."""
    lib = run.get("library") or {}
    reqs = asked.of(target(RUN, run["id"]))
    count = run.get("issue_count")
    have = lib.get("have") or 0
    if count and have >= count:
        state = "available"
    elif any(q.status == STATUS_DOWNLOADING for q in reqs):
        state = "downloading"
    elif lib.get("monitored") or reqs:
        state = "requested"
    else:
        state = "none"
    return {
        "kind": KIND_COMIC,
        "scope": "run",
        "id": run["id"],
        "target": target(RUN, run["id"]),
        "title": run.get("name") or "",
        "year": run.get("start_year"),
        "publisher": run.get("publisher"),
        "poster": run.get("image"),
        "deck": run.get("deck"),
        "issue_count": count,
        "have": have,
        "followed": bool(lib.get("monitored")),
        "requested": bool(reqs),
        "state": state,
    }


def _whole(rows: list[dict], reqs: list[MediaRequest], *, followed: bool = False) -> str:
    """A run's or an arc's state from its issues: on the server when every
    issue is; requested when it's asked for (or followed)."""
    states = {r["state"] for r in rows}
    if rows and states == {"available"}:
        return "available"
    if any(q.status == STATUS_DOWNLOADING for q in reqs):
        return "downloading"
    if followed or reqs:
        return "requested"
    return "none"


# --- pages ---------------------------------------------------------------------------


def search(db: Session, term: str) -> list[dict]:
    found = _ask(
        db,
        lambda b: search_cache.fetch(
            "comic", (search_cache.words(term), b.url), lambda: b.comic_search(term)
        ),
    )[:MAX_SEARCH]
    asked = Asked(db)
    return [_run_row(r, asked) for r in found]


def run_page(db: Session, volume_id: int) -> dict:
    data = _ask(db, lambda b: b.comic_page("volume", volume_id))
    asked = Asked(db)
    issues = [_issue_row(i, asked) for i in data.get("issues") or []]
    lib = data.get("library") or {}
    reqs = asked.of(target(RUN, volume_id))
    row = _run_row(data | {"issue_count": data.get("issue_count") or len(issues)}, asked)
    row["state"] = _whole(issues, reqs, followed=bool(lib.get("monitored")))
    row.update(
        {
            "description": data.get("description"),
            "site_url": data.get("site_url"),
            "people": [
                {"id": p["id"], "name": p.get("name") or "", "count": p.get("count"), "photo": p.get("image")}
                for p in data.get("people") or []
            ],
            "issues": issues,
            "missing": sum(1 for i in issues if i["state"] == "none"),
            "have": sum(1 for i in issues if i["state"] == "available"),
        }
    )
    return row


def issue_page(db: Session, issue_id: int) -> dict:
    data = _ask(db, lambda b: b.comic_page("issue", issue_id))
    asked = Asked(db)
    row = _issue_row(data, asked)
    vol = row["volume"]
    run = None
    if vol:
        run_lib = data.get("run_library") or {}
        run_reqs = asked.of(target(RUN, vol["id"]))
        run = {
            "id": vol["id"],
            "name": vol["name"],
            "target": target(RUN, vol["id"]),
            "followed": bool(run_lib.get("monitored")),
            "requested": bool(run_reqs),
        }
    row.update(
        {
            "deck": data.get("deck"),
            "description": data.get("description"),
            "site_url": data.get("site_url"),
            "credits": [
                {
                    "id": c["id"],
                    "name": c.get("name") or "",
                    "roles": c.get("roles") or [],
                    "photo": c.get("image"),
                }
                for c in data.get("credits") or []
            ],
            "arcs": [
                {"id": a["id"], "name": a.get("name") or "", "target": target(ARC, a["id"])}
                for a in data.get("arcs") or []
            ],
            "run": run,
        }
    )
    return row


def arc_page(db: Session, arc_id: int) -> dict:
    data = _ask(db, lambda b: b.comic_page("arc", arc_id))
    asked = Asked(db)
    issues = [_issue_row(i, asked) for i in data.get("issues") or []]
    reqs = asked.of(target(ARC, arc_id))
    state = _whole(issues, reqs)
    if state == "none" and issues and all(i["state"] != "none" for i in issues):
        # Every issue is already on the server or asked for some other way.
        state = "requested"
    return {
        "kind": KIND_COMIC,
        "scope": "arc",
        "id": data["id"],
        "target": target(ARC, arc_id),
        "title": data.get("name") or "",
        "poster": data.get("image"),
        "publisher": data.get("publisher"),
        "deck": data.get("deck"),
        "description": data.get("description"),
        "site_url": data.get("site_url"),
        "issue_count": data.get("count") or len(issues),
        "issues": issues,
        "missing": sum(1 for i in issues if i["state"] == "none"),
        "have": sum(1 for i in issues if i["state"] == "available"),
        "requested": bool(reqs),
        "state": state,
    }


def role_group(roles: list[str]) -> str:
    found = set(roles or [])
    if not found:
        return MORE
    for name, words in ROLE_GROUPS:
        if found & words:
            return name
    return OTHER


def person_page(db: Session, person_id: int) -> dict:
    data = _ask(db, lambda b: b.comic_page("person", person_id))
    asked = Asked(db)
    groups: dict[str, list[dict]] = {}
    for run in data.get("runs") or []:
        row = _run_row(run, asked)
        row["roles"] = run.get("roles") or []
        row["by_person"] = run.get("by_person")
        groups.setdefault(role_group(row["roles"]), []).append(row)
    order = [name for name, _ in ROLE_GROUPS] + [OTHER, MORE]
    return {
        "id": data["id"],
        "name": data.get("name") or "",
        "photo": data.get("image"),
        "deck": data.get("deck"),
        "bio": data.get("description"),
        "born_year": data.get("born_year"),
        "death_year": data.get("death_year"),
        "country": data.get("country"),
        "issue_count": data.get("issue_count"),
        "site_url": data.get("site_url"),
        "groups": [{"role": name, "runs": groups[name]} for name in order if groups.get(name)],
        "total": sum(len(g) for g in groups.values()),
    }


# --- asking ---------------------------------------------------------------------------


def request_fields(db: Session, target_id: str) -> dict:
    """What a new request for a run, an arc or an issue saves. Someone
    else's open request for the same thing is joined instead
    (AlreadyAsked); something all on the server, or already followed or
    wanted, can't be asked for again."""
    prefix, cid = parse(target_id)
    open_reqs = Asked(db).of(target_id)
    if open_reqs:
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=open_reqs[0].title),
            open_reqs[0],
            open_reqs,
            yours=tr("{title} is already requested. It's on your My requests.", title=open_reqs[0].title),
        )
    if prefix == RUN:
        page = run_page(db, cid)
        if page["state"] == "available":
            raise CatalogProblem(tr("All of {title} is on the server.", title=page["title"]))
        if page["state"] != "none":
            raise CatalogProblem(
                tr("{title} is already followed: new issues come on their own.", title=page["title"])
            )
        info = {
            "scope": "run",
            "publisher": page["publisher"],
            "issue_count": page["issue_count"],
            "missing": page["missing"],
        }
        title, year = page["title"], page["year"]
    elif prefix == ARC:
        page = arc_page(db, cid)
        if page["state"] == "available":
            raise CatalogProblem(tr("All of {title} is on the server.", title=page["title"]))
        if page["state"] != "none":
            raise CatalogProblem(
                tr("Every issue of {title} is already on the server or requested.", title=page["title"])
            )
        info = {
            "scope": "arc",
            "publisher": page["publisher"],
            "issue_count": len(page["issues"]),
            "issue_ids": [i["id"] for i in page["issues"]],
        }
        title, year = page["title"], min((i["year"] for i in page["issues"] if i["year"]), default=None)
    else:
        page = issue_page(db, cid)
        if page["state"] == "available":
            raise CatalogProblem(tr("{title} is on the server.", title=page["title"]))
        covering = Asked(db).issue(cid, (page["volume"] or {}).get("id"))
        if covering:
            raise AlreadyAsked(
                tr("{title} has already been requested.", title=page["title"]),
                covering[0],
                covering,
                yours=tr("{title} is already requested. It's on your My requests.", title=page["title"]),
            )
        if page["state"] != "none":
            raise CatalogProblem(tr("{title} is already requested.", title=page["title"]))
        info = {"scope": "issue", "volume": page["volume"]}
        title, year = page["title"], page["year"]
    return {
        "kind": KIND_COMIC,
        "title": (title or "Comic")[:512],
        "year": year,
        "poster": page.get("poster"),
        "provider": PROVIDER,
        "foreign_id": target_id,
        "details": json.dumps(info),
    }


def send(cfg: dict, req: MediaRequest) -> dict:
    """Have Bindarr want the run (and follow it), the arc's issues or the
    issue, then look for them. Remembers Bindarr's book ids for tracking."""
    with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
        try:
            got = bindarr.comic_want(req.foreign_id or "")
        except ArrError as e:
            raise ArrError(str(_say(e)), e.status) from e
        book_ids = [int(i) for i in got.get("book_ids") or [] if isinstance(i, int)]
        for i in range(0, len(book_ids), SEARCH_CHUNK):
            bindarr.search_now(book_ids[i : i + SEARCH_CHUNK])
    info = details(req)
    info["book_ids"] = book_ids[:2000]
    if got.get("series_id"):
        info["series_id"] = got["series_id"]
    req.details = json.dumps(info)
    return {"id": got.get("series_id") or (book_ids[0] if book_ids else None)}


def progress_state(bindarr, req: MediaRequest) -> str:
    """Tracking: ready when every issue is on the shelf."""
    info = details(req)
    if (req.foreign_id or "").startswith(RUN + "-") and info.get("series_id"):
        p = bindarr.comic_progress(series_id=info["series_id"])
    else:
        p = bindarr.comic_progress(book_ids=info.get("book_ids") or ([req.arr_id] if req.arr_id else []))
    total, have = p.get("total") or 0, p.get("have") or 0
    if total and have >= total:
        return STATUS_AVAILABLE
    count = say_n(total, "{have} of {n} issue", "{have} of {n} issues", have=have) if total else None
    if p.get("downloading"):
        progress.note(req.id, "downloading", percent=have / total * 100 if total else None, note=count)
        return STATUS_DOWNLOADING
    if have:
        progress.note(req.id, "partial", note=count)
        return STATUS_DOWNLOADING
    progress.note(req.id, "searching")
    return STATUS_APPROVED


def note(req: MediaRequest) -> str | None:
    """A line under a comic request: "Series run · Image", "Story arc · 8
    issues", "Issue"."""
    if req.kind != KIND_COMIC:
        return None
    info = details(req)
    scope = info.get("scope") or SCOPE.get((req.foreign_id or "").split("-")[0])
    if scope == "run":
        publisher = info.get("publisher")
        return tr("Series run · {publisher}", publisher=publisher) if publisher else tr("Series run")
    if scope == "arc":
        n = info.get("issue_count")
        return tr_n(n, "Story arc · {n} issue", "Story arc · {n} issues") if n else tr("Story arc")
    return tr("Issue")
