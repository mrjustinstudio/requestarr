"""Odd input never gives a 500, on any route.

- A number too big for the database (an id past 2^63) in any path: 4xx.
- Every PATCH and PUT with a JSON body: a sent null, text far too long, and
  text with a broken character (half a character pair, which can't be
  saved) are refused with a 4xx or taken as "not sent", never a 500.

The routes are read from the app itself, so a new one is checked too. Each
odd value goes in an otherwise good body (one made from the route's own
schema, with a few values set by hand below), one field at a time, so it's
the odd value that's judged, not a missing field. The rows the edit routes
change are made first where that's simple (a person, a role, a webhook), so
those routes get past "not found" to the text; the rest still answer 404 or
use the app's own settings row.
"""

from __future__ import annotations

import enum
import json
import re
import typing
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel

from requestarr.main import create_app
from requestarr.textcheck import broken

from .conftest import ADMIN, client_for, make_user, sign_in

HUGE = 10**20


# (method, path as asked for, with /api) -> the route that answers it.
ROUTES: dict[tuple[str, str], APIRoute] = {
    (m, c.path): c.original_route
    for c in iter_route_contexts(create_app().routes)
    if isinstance(c.original_route, APIRoute) and c.path.startswith("/api/")
    for m in c.original_route.methods - {"HEAD", "OPTIONS"}
}


def _int_params(route: APIRoute) -> set[str]:
    return {p.name for p in route.dependant.path_params if p.field_info.annotation is int}


def _allowed(route: APIRoute, name: str) -> str:
    """A value the route takes for a path part that isn't a number."""
    for p in route.dependant.path_params:
        if p.name != name:
            continue
        kind = p.field_info.annotation
        if typing.get_origin(kind) is typing.Literal:
            options = [str(a) for a in typing.get_args(kind)]
        elif isinstance(kind, type) and issubclass(kind, enum.Enum):
            options = [str(e.value) for e in kind]
        else:
            return NAMED.get(name, "1")
        return NAMED[name] if NAMED.get(name) in options else options[0]
    return NAMED.get(name, "1")


def _fill(method: str, path: str, number, ids: dict | None = None) -> str:
    route = ROUTES[method, path]
    ints = _int_params(route)

    def part(m):
        if m[1] in ints:
            return str((ids or {}).get(m[1], number))
        return _allowed(route, m[1])

    return re.sub(r"\{([^}:]+)(:[^}]+)?\}", part, path)


def _body_model(route: APIRoute):
    body = route.body_field
    if body is None:
        return None
    model = getattr(body, "type_", None) or getattr(getattr(body, "field_info", None), "annotation", None)
    return model if isinstance(model, type) and issubclass(model, BaseModel) else None


# Values the schema alone can't make good: an address that refuses at once
# (port 9 on this machine), a plain-text key long enough, and so on.
GOOD = {
    "url": "http://127.0.0.1:9",
    "key": "k" * 32,
    "smtp_provider": "other",
    "machine_id": "m" * 12,
}
# Path parts that aren't numbers, where the first value a route takes
# isn't the one to use (plex has its own routes). Others take the first.
NAMED = {"kind": "jellyfin"}


def _sample(schema: dict, defs: dict, name: str = ""):
    """A good value for one field of a route's body, from its JSON schema."""
    if "$ref" in schema:
        return _sample(defs[schema["$ref"].rsplit("/", 1)[1]], defs, name)
    if name in GOOD:
        return GOOD[name]
    if "default" in schema:
        return schema["default"]
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            options = [s for s in schema[key] if s.get("type") != "null"]
            return _sample(options[0], defs, name) if options else None
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "string":
        return "x" * max(schema.get("minLength", 1), 1)
    if kind == "integer":
        return max(schema.get("minimum", 1), schema.get("exclusiveMinimum", 0) + 1)
    if kind == "number":
        return max(schema.get("minimum", 1), 1)
    if kind == "boolean":
        return False
    if kind == "array":
        return [_sample(schema.get("items", {}), defs)] * schema.get("minItems", 0)
    if kind == "object":
        return {
            k: _sample(v, defs, k)
            for k, v in schema.get("properties", {}).items()
            if k in schema.get("required", [])
        }
    return None


def _good_body(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    return {
        k: _sample(v, defs, k) for k, v in schema["properties"].items() if k in schema.get("required", [])
    }


def _missing(r) -> list:
    """The fields a 422 says weren't sent: the good body wasn't good enough."""
    if r.status_code != 422 or not isinstance(r.json().get("detail"), list):
        return []
    return [e.get("loc") for e in r.json()["detail"] if e.get("type") == "missing"]


def _text_fields(model: type[BaseModel]) -> list[str]:
    out = []
    for name, f in model.model_fields.items():
        args = typing.get_args(f.annotation) or (f.annotation,)
        if str in args:
            out.append(name)
    return out


NUMBERED = sorted(
    {(m, p) for (m, p), r in ROUTES.items() if _int_params(r)},
    key=lambda x: (x[1], x[0]),
)
EDITS = sorted(
    {(m, p) for (m, p), r in ROUTES.items() if m in ("PATCH", "PUT") and _body_model(r)},
    key=lambda x: (x[1], x[0]),
)


def test_there_are_routes_to_check():
    assert ("GET", "/api/requests/{request_id}") in NUMBERED
    assert ("GET", "/api/users/{user_id}") in NUMBERED
    assert len(NUMBERED) >= 40
    assert ("PUT", "/api/settings/general") in EDITS or len(EDITS) >= 20


@pytest.fixture
def lenient(app, admin_client):
    """The admin's client, giving back a fault as a 500 instead of raising."""
    admin_client._transport.raise_server_exceptions = False  # noqa: SLF001
    yield admin_client
    admin_client._transport.raise_server_exceptions = True  # noqa: SLF001


@pytest.fixture
def rows(lenient):
    """One row for each edit route that's simple to fill: the ids to use."""
    user = make_user(lenient)
    role = lenient.post("/api/roles", json={"name": "Odd input"}).json()
    hook = lenient.post(
        "/api/settings/webhooks",
        json={
            "kind": "discord",
            "name": "Odd",
            "url": "https://discord.com/api/webhooks/1/made-up",
            "events": ["request_new"],
        },
    ).json()
    return {"user_id": user["id"], "role_id": role["id"], "target_id": hook["id"]}


@pytest.mark.parametrize(("method", "path"), NUMBERED, ids=[f"{m} {p}" for m, p in NUMBERED])
def test_a_number_too_big_never_500s(lenient, method, path):
    url = _fill(method, path, HUGE)
    model = _body_model(ROUTES[method, path])
    # A good body, so the number is what's judged, not a missing field.
    kwargs = {"json": _good_body(model) if model else {}} if method in ("POST", "PUT", "PATCH") else {}
    r = lenient.request(method, url, **kwargs)
    # 503 is the planned answer while the app a route needs isn't connected
    # yet (as here, with none set up); any other 5xx is a fault.
    assert r.status_code < 500 or r.status_code == 503, (url, r.status_code, r.text[:200])
    if r.status_code == 422:
        # About the number, not some other part of the address or the body.
        assert _about_the_number(r, _int_params(ROUTES[method, path])), (url, r.text[:300])


def _about_the_number(r, ints: set[str]) -> bool:
    detail = r.json().get("detail")
    if isinstance(detail, str):
        return detail == "That number is too big."
    return bool(detail) and all(
        e.get("loc", [None, None])[:1] == ["path"] and e["loc"][1] in ints for e in detail
    )


@pytest.mark.parametrize(("method", "path"), EDITS, ids=[f"{m} {p}" for m, p in EDITS])
def test_null_long_and_broken_text_never_500(lenient, rows, method, path):
    url = _fill(method, path, 1, rows)
    model = _body_model(ROUTES[method, path])
    good = _good_body(model)
    bad = []

    def send(name, what, **kwargs):
        r = lenient.request(method, url, **kwargs)
        # 502/503: an app the route needs isn't there (none is set up here).
        if r.status_code >= 500 and r.status_code not in (502, 503):
            bad.append(f"{name}={what} gave {r.status_code}")
        if _missing(r):
            bad.append(f"{name}={what}: the good body lacks {_missing(r)}")

    for name in model.model_fields:
        send(name, "null", json={**good, name: None})
    for name in _text_fields(model):
        send(name, "long", json={**good, name: "a" * 100_000})
        body = json.dumps({**good, name: "a\ud800b"})
        send(name, "broken", content=body, headers={"content-type": "application/json"})
    assert not bad, " ".join(bad)


def test_a_huge_id_says_the_number_is_too_big(admin_client):
    for method, url in (
        ("GET", f"/api/requests/{HUGE}"),
        ("DELETE", f"/api/requests/{HUGE}"),
        ("POST", f"/api/requests/{HUGE}/approve"),
        ("GET", f"/api/users/{HUGE}"),
    ):
        r = admin_client.request(method, url)
        assert r.status_code in (404, 422), (url, r.status_code)


def test_broken_text_is_refused_where_it_would_be_saved_and_a_real_pair_kept(admin_client):
    kid = make_user(admin_client)
    hdr = {"content-type": "application/json"}
    url = f"/api/users/{kid['id']}"
    r = admin_client.patch(url, content='{"display_name": "a\\ud800"}', headers=hdr)
    assert r.status_code == 422 and "broken character" in r.json()["detail"]
    r = admin_client.patch(url, content='{"display_name": "Smile \\ud83d\\ude00"}', headers=hdr)
    assert r.status_code == 200, r.text
    assert admin_client.get(url).json()["display_name"] == "Smile \U0001f600"


def test_signed_out_broken_text_still_gets_401(app):
    c = client_for(app)
    r = c.patch(
        "/api/users/1", content='{"display_name": "a\\ud800"}', headers={"content-type": "application/json"}
    )
    assert r.status_code == 401


@pytest.mark.parametrize(
    ("body", "bad"),
    [
        (b'{"a": "plain"}', False),
        (b'{"a": "\\ud83d\\ude00"}', False),
        (b'{"a": "\\uD83D\\uDE00"}', False),
        (b'{"a": "\\\\ud800"}', False),  # a backslash, then the letters
        (b'{"a": "\\ud800"}', True),
        (b'{"a": "\\udc00"}', True),
        (b'{"a": "\\ud800x\\udc00"}', True),
        (b'{"a": "\\ud800\\ud800\\udc00"}', True),
        (b'{"a": "\\\\\\ud800"}', True),  # a backslash, then a real half
        # A pair with an escaped backslash between its halves: two halves.
        (b'{"a": "\\ud83d\\\\\\ude00"}', True),
        (b'{"a": "\\\\\\ud83d\\ude00"}', False),  # a backslash, then a whole pair
        # The half as raw bytes, not an escape (UTF-8's own form of it).
        (b'{"a": "a\xed\xa0\x80"}', True),
        (b'{"a": "caf\xc3\xa9 \xf0\x9f\x98\x80"}', False),
        # UTF-16, which JSON also allows: a lone half, then a real pair.
        ('{"a": "a\ud800"}'.encode("utf-16-le", "surrogatepass"), True),
        ('{"a": "\U0001f600"}'.encode("utf-16-le"), False),
        (b'\xff\xfe{"a', False),  # not JSON in any encoding: left to the route
    ],
)
def test_broken_character_detector(body, bad):
    assert broken(body) is bad


@pytest.mark.parametrize(
    "body",
    [
        b'{"display_name": "a\xed\xa0\x80"}',
        '{"display_name": "a\ud800"}'.encode("utf-16-le", "surrogatepass"),
    ],
    ids=["raw UTF-8 bytes", "UTF-16"],
)
def test_broken_text_in_any_encoding_is_refused(admin_client, body):
    kid = make_user(admin_client)
    r = admin_client.patch(
        f"/api/users/{kid['id']}", content=body, headers={"content-type": "application/json"}
    )
    assert r.status_code == 422, r.text
    assert "broken character" in r.json()["detail"]


def test_a_body_sent_in_pieces_is_checked_too(admin_client):
    """No Content-Length (chunked): still read, checked and passed on whole."""
    kid = make_user(admin_client)
    url = f"/api/users/{kid['id']}"
    hdr = {"content-type": "application/json"}

    def pieces(*parts):
        yield from parts

    r = admin_client.patch(url, content=pieces(b'{"display_name": ', b'"a\\ud800"}'), headers=hdr)
    assert r.status_code == 422 and "broken character" in r.json()["detail"], r.text
    r = admin_client.patch(url, content=pieces(b'{"display_name": ', b'"Pieces"}'), headers=hdr)
    assert r.status_code == 200, r.text
    assert admin_client.get(url).json()["display_name"] == "Pieces"


@pytest.mark.parametrize(
    "bad", ["(" * 200_000, "[" * 200_000, ", the" + " " * 200_000 + "x", "!@!." + "!." * 100_000]
)
def test_a_long_odd_game_name_is_matched_quickly(bad):
    # Without the cap in _bare_key, 200,000 "(" took over two minutes.
    import time

    from requestarr.services.catalog import BARE_NAME_MAX, _bare_key

    started = time.perf_counter()
    _bare_key(bad)
    assert time.perf_counter() - started < 1
    assert _bare_key("Zelda no Densetsu (Japan) (Rev 1)") == _bare_key("Zelda no Densetsu")
    assert BARE_NAME_MAX >= 255


# The routes other apps call take an app key, not a sign-in, so the admin's
# client above only ever gets 401 from them. These ask with a key, for a real
# person, so the odd input reaches the code behind them.
APP_ROUTES = sorted((m, p) for (m, p) in ROUTES if p.startswith("/api/service/"))


def test_the_app_routes_are_all_here():
    # A new one gets odd input here too: add it to the tests below.
    assert set(APP_ROUTES) == {
        ("GET", "/api/service/ping"),
        ("GET", "/api/service/requests"),
        ("POST", "/api/service/requests"),
        ("DELETE", "/api/service/requests/{request_id}"),
    }


@pytest.fixture
def app_caller(app, admin_client):
    """A client with an app key, asking for a person who may use it, giving
    back a fault as a 500 instead of raising."""
    make_user(admin_client, "odd-asker", "odd asker password", must_change_password=False)
    made = admin_client.post("/api/settings/apps", json={"name": "Odd input", "scope": "app"})
    assert made.status_code == 201, made.text
    with client_for(app) as c:
        c.headers.update({"X-Api-Key": made.json()["key"], "X-Requestarr-User": "odd-asker"})
        c._transport.raise_server_exceptions = False  # noqa: SLF001
        yield c


def _fine(r) -> bool:
    # 502/503: Arcadarr isn't there (it isn't set up here).
    return r.status_code < 500 or r.status_code in (502, 503)


def test_the_app_key_and_person_work(app_caller):
    # So the odd input below is judged by the code, not turned away at the door.
    r = app_caller.get("/api/service/ping")
    assert r.status_code == 200, r.text
    assert r.json()["user"] == "odd-asker"
    assert app_caller.get("/api/service/requests").status_code == 200


@pytest.mark.parametrize(
    "who",
    ["x" * 100_000, "   ", "odd-asker\t", "%00", "a\u00ffb", "ODD-ASKER", "odd-asker" + " " * 5000 + "z"],
)
def test_an_odd_person_name_never_500s(app_caller, who):
    headers = {"X-Requestarr-User": who.encode("latin-1")}
    for method, path in APP_ROUTES:
        url = path.replace("{request_id}", "1")
        body = {"kind": "game", "platform": "n64", "title": "Zelda"} if method == "POST" else None
        r = app_caller.request(method, url, headers=headers, json=body)
        assert _fine(r), (method, url, who[:20], r.status_code, r.text[:200])


@pytest.mark.parametrize(
    "query", ["limit=0", f"limit={HUGE}", "limit=abc", "kind=movie", "kind=", "limit=-1"]
)
def test_an_odd_list_query_never_500s(app_caller, query):
    r = app_caller.get(f"/api/service/requests?{query}")
    assert _fine(r), (query, r.status_code, r.text[:200])


@pytest.mark.parametrize("request_id", [HUGE, 0, -1, 2**63, "abc"])
def test_taking_back_an_odd_id_never_500s(app_caller, request_id):
    r = app_caller.delete(f"/api/service/requests/{request_id}")
    assert _fine(r), (request_id, r.status_code, r.text[:200])


def test_an_odd_game_request_never_500s(app_caller):
    model = _body_model(ROUTES["POST", "/api/service/requests"])
    good = {"kind": "game", "platform": "n64", "title": "The Legend of Zelda: Ocarina of Time"}
    bad = []

    def send(what, **kwargs):
        r = app_caller.post("/api/service/requests", **kwargs)
        if not _fine(r):
            bad.append(f"{what} gave {r.status_code}: {r.text[:120]}")

    for name in model.model_fields:
        send(f"{name}=null", json={**good, name: None})
    for name in _text_fields(model):
        send(f"{name}=long", json={**good, name: "a" * 100_000})
        body = json.dumps({**good, name: "a\ud800b"})
        send(f"{name}=broken", content=body, headers={"content-type": "application/json"})
    send("names=11", json={**good, "names": ["x"] * 11})
    send("names=long", json={**good, "names": ["(" * 512] * 10})
    send("names=not a list", json={**good, "names": "Zelda"})
    send("title=tags only", json={**good, "title": "(" * 512})
    send("link=javascript", json={**good, "link": "javascript:alert(1)"})
    send("platform=odd", json={**good, "platform": "../../etc"})
    send("kind=movie", json={**good, "kind": "movie"})
    send("empty body", json={})
    send("a list", json=[good])
    send("not JSON", content=b"{", headers={"content-type": "application/json"})
    assert not bad, " ".join(bad)


# The routes the Schemathesis scan leaves out (.github/workflows/quality.yml):
# each could end or weaken the scan's own admin sign-in, or stop the copy.
# They get their odd input here instead.
LEFT_OUT = [
    ("POST", "/api/auth/setup"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/logout-everywhere"),
    ("DELETE", "/api/auth/sign-ins/{sign_in_id}"),
    ("POST", "/api/auth/password"),
    ("POST", "/api/auth/media/{kind}"),
    ("POST", "/api/auth/plex/check"),
    ("POST", "/api/account/delete"),
    ("POST", "/api/users/{user_id}/password"),
    ("PATCH", "/api/users/{user_id}"),
    ("DELETE", "/api/users/{user_id}"),
    ("POST", "/api/system/restart"),
    ("POST", "/api/system/shutdown"),
    ("POST", "/api/settings/backups/{name}/restore"),
    ("POST", "/api/settings/backups/upload"),
]
BY_NAME = {("PATCH", "/api/users/{user_id}"), ("DELETE", "/api/users/{user_id}")}
WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "quality.yml"


def _admin_scan() -> str:
    text = WORKFLOW.read_text(encoding="utf-8")
    start = text.index("- name: Every route, signed in as the admin")
    return text[start : text.index("- name:", start + 10)]


@pytest.mark.skipif(not WORKFLOW.is_file(), reason="only in the repository")
def test_the_scan_leaves_out_exactly_these():
    scan = _admin_scan()
    paths = set(re.findall(r"--exclude-path '?([^'\s]+)'?", scan))
    names = set(re.findall(r"--exclude-name '([^']+)'", scan))
    assert paths == {p for m, p in LEFT_OUT if (m, p) not in BY_NAME}
    assert names == {f"{m} {p}" for m, p in BY_NAME}
    # A path left out whole is left out for every method; each one is here.
    for path in paths:
        assert {(m, path) for m, p in ROUTES if p == path} <= set(LEFT_OUT), path
    # The routes other apps call get their own pass, with an app key.
    assert "--exclude-path-regex '^/api/service/'" in scan


ODD_PARTS = [str(HUGE), "-1", "abc", "%00", "a" * 300, "..%2F..%2Fetc", "%ff", " "]


@pytest.mark.parametrize(("method", "path"), LEFT_OUT, ids=[f"{m} {p}" for m, p in LEFT_OUT])
def test_the_routes_the_scan_leaves_out_never_500(app, admin_client, monkeypatch, method, path):
    from requestarr.login_throttle import LoginThrottle
    from requestarr.services import lifecycle

    # Restart and Shut down only note that they would stop; odd sign-ins
    # mustn't lock the admin out of signing back in.
    monkeypatch.setattr(lifecycle, "_stop", lambda: None)
    monkeypatch.setattr(lifecycle, "_stopping", None)
    app.state.login_throttle = LoginThrottle(max_per_client=100_000, max_total=100_000)
    other = make_user(admin_client, "odd-target", "odd target password", must_change_password=False)
    route = ROUTES[method, path]
    model = _body_model(route)
    good = _good_body(model) if model else {}
    url = _fill(method, path, 1, {"user_id": other["id"], "sign_in_id": 1})
    now = {"client": admin_client}
    bad = []

    def admin():
        # A case that signed the admin out (or changed nothing) is fine:
        # sign in again for the next one.
        c = now["client"]
        if (c.get("/api/auth/status").json().get("user") or {}).get("role") != "admin":
            c = sign_in(app, ADMIN["username"], ADMIN["password"])
            now["client"] = c
        c._transport.raise_server_exceptions = False  # noqa: SLF001
        return c

    def send(what, target=url, **kwargs):
        r = admin().request(method, target, **kwargs)
        if r.status_code >= 500 and r.status_code not in (502, 503):
            bad.append(f"{what} gave {r.status_code}: {r.text[:120]}")

    if model:
        for name in model.model_fields:
            send(f"{name}=null", json={**good, name: None})
            send(f"{name}=number", json={**good, name: 12345})
        for name in _text_fields(model):
            send(f"{name}=long", json={**good, name: "a" * 100_000})
            body = json.dumps({**good, name: "a\ud800b"})
            send(f"{name}=broken", content=body, headers={"content-type": "application/json"})
        send("empty body", json={})
    send("a list", json=[good])
    send("not JSON", content=b"{", headers={"content-type": "application/json"})
    send("long query", target=f"{url}?x={'a' * 10_000}")
    send("odd bytes", content=b"\x00\xff" * 5000, headers={"content-type": "application/octet-stream"})
    # One path part at a time made odd, the others as above.
    for i, piece in enumerate(path.split("/")):
        if not piece.startswith("{"):
            continue
        for odd in ODD_PARTS:
            parts = url.split("/")
            parts[i] = odd
            send(f"{piece}={odd[:12]}", target="/".join(parts), json=good or None)
    assert not bad, " ".join(bad)


BODIES = sorted(
    {(m, p) for (m, p), r in ROUTES.items() if m in ("POST", "PUT", "PATCH") and _body_model(r)},
    key=lambda x: (x[1], x[0]),
)


@pytest.mark.parametrize(("method", "path"), BODIES, ids=[f"{m} {p}" for m, p in BODIES])
def test_a_body_of_bytes_that_arent_text_never_500s(lenient, method, path):
    # Not JSON, so FastAPI hands the bytes to its 422 answer, which used to
    # read them as UTF-8 and fail.
    r = lenient.request(
        method,
        _fill(method, path, 1),
        content=b"\x00\xff\xfe" * 1000,
        headers={"content-type": "application/octet-stream"},
    )
    assert r.status_code < 500 or r.status_code in (502, 503), (path, r.status_code, r.text[:200])
    if r.status_code == 422 and isinstance(r.json()["detail"], list):
        # Where and what didn't fit, never the input itself (main._plain_errors).
        assert all(set(e) == {"type", "loc", "msg"} for e in r.json()["detail"])
