"""Odd input to every route Requestarr has, signed in as an admin, never
answers 500, and never only 401 or 403 (ported from The Vault's 90d0686).

quality.yml's Schemathesis run does this against a running copy, but leaves
out the routes that could end or weaken its own admin (signing in and out,
ending sign-ins, passwords, setup, changing a user, restart, restoring a
backup). Here each route gets its own fresh database, so those are tried too.
For every route: each path and query parameter, then each body field, gets
every value in ODD with the rest left plausible, and then the body as a whole
is replaced by odd bytes. The routes other apps call get the ci-app key and a
person who may use it, as the scan's own pass does.

Nothing reaches the internet: every name lookup but this machine's fails, as
on the scan's copy with no way out.
"""

import asyncio
import json
import socket
from urllib.parse import quote

import pytest
from fastapi import Request
from fastapi.exceptions import RequestValidationError

from requestarr import main
from requestarr.login_throttle import LoginThrottle
from requestarr.main import create_app
from requestarr.services import alerts, lifecycle

from .conftest import ADMIN, client_for, make_user
from .test_odd_input import LEFT_OUT as SCAN_LEAVES_OUT

API = create_app().openapi()
COMPONENTS = API.get("components", {}).get("schemas", {})
METHODS = ("get", "post", "put", "patch", "delete")

LONG = "x" * 100_000
ODD = [
    "",
    " ",
    "\x00",
    "a\x00b",
    LONG,
    "😀" * 2000,
    "../../../etc/passwd",
    "%00",
    "<script>alert(1)</script>",
    "'; DROP TABLE users; --",
    -1,
    0,
    2**31,
    2**63,
    10**40,
    -(10**40),
    1.5,
    True,
    None,
    [],
    {},
    ["x"],
    {"a": "b"},
]
# Raw bodies, sent as JSON whatever the route takes.
ODD_BODIES = [
    b"",
    b"not json",
    b"null",
    b"[]",
    b'"x"',
    b"1e999999",
    b"{",
    b'{"a": NaN}',
    b"\xff\xfe\xfd",
    # Deep enough to pass the recursion limit when written back, shallow
    # enough for the JSON reader (which turns 50,000 down on Python 3.13).
    b"[" * 1500 + b"]" * 1500,
    b"[" * 50_000 + b"]" * 50_000,
    b'{"a":' * 20_000 + b"1" + b"}" * 20_000,
]
HERE = {"localhost", "127.0.0.1", "::1", "testserver"}


def _resolve(schema):
    while isinstance(schema, dict) and "$ref" in schema:
        schema = COMPONENTS[schema["$ref"].rsplit("/", 1)[-1]]
    return schema or {}


def plausible(schema, depth=0):
    """A value the route would likely take, so the odd one in its place gets
    past everything else."""
    schema = _resolve(schema)
    if depth > 6:
        return None
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [_resolve(s) for s in schema[key]]
            real = [s for s in options if s.get("type") != "null"] or options
            return plausible(real[0], depth + 1)
    if "allOf" in schema:
        return plausible(schema["allOf"][0], depth + 1)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {name: plausible(sub, depth + 1) for name, sub in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind == "integer":
        low = int(schema.get("minimum", schema.get("exclusiveMinimum", 0) + 1))
        return max(low, 1) if "maximum" not in schema else low
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return True
    if kind == "string":
        if schema.get("format") == "date":
            return "2001-01-01"
        if schema.get("format") == "date-time":
            return "2001-01-01T00:00:00Z"
        return "a" * max(int(schema.get("minLength", 1)), 1)
    return None


def _operations():
    for path, ops in API["paths"].items():
        for method in METHODS:
            if method in ops:
                yield pytest.param(method, path, ops[method], id=f"{method.upper()} {path}")


def _no_way_out(real):
    def lookup(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name not in HERE:
            raise socket.gaierror(socket.EAI_NONAME, "no way out to the internet in tests")
        return real(host, *args, **kwargs)

    return lookup


def _ids(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for v in value.values():
            if isinstance(v, list):
                return v
    return []


@pytest.fixture
def world(request, monkeypatch, app, admin_client):
    """An admin signed in, a member who may be asked for by another app, an
    app key, a role, a webhook and (for the backup routes) a backup to point
    path parameters at.

    monkeypatch comes first, so its changes are undone only after the
    client has closed: nothing runs without them."""
    path = request.node.callspec.params.get("path", "") if hasattr(request.node, "callspec") else ""
    monkeypatch.setattr(socket, "getaddrinfo", _no_way_out(socket.getaddrinfo))
    # Alerts go out while the request is answered, not from a worker after.
    monkeypatch.setattr(alerts, "SYNC", True)
    # Restart and Shut down only note that they would stop.
    monkeypatch.setattr(lifecycle, "_stop", lambda: None)
    monkeypatch.setattr(lifecycle, "_stopping", None)
    monkeypatch.setattr(lifecycle, "FIRST_PAUSE", 0)
    monkeypatch.setattr(lifecycle, "CHECK_EVERY", 0.05)
    # Odd sign-ins mustn't lock the admin out of signing back in.
    app.state.login_throttle = LoginThrottle(max_per_client=100_000, max_total=100_000)
    admin_client._transport.raise_server_exceptions = False  # noqa: SLF001
    kid = make_user(admin_client, "kid", "first password 1", must_change_password=False)
    key = admin_client.post("/api/settings/apps", json={"name": "Odd input", "scope": "app"}).json()
    role = admin_client.post("/api/roles", json={"name": "Odd input"}).json()
    hook = admin_client.post(
        "/api/settings/webhooks",
        json={
            "kind": "discord",
            "name": "Odd",
            "url": "https://discord.com/api/webhooks/1/made-up",
            "events": ["request_new"],
        },
    ).json()
    # Backups stay in the data folder between tests: only where they're used.
    backup = (
        admin_client.post("/api/settings/backups").json() if path.startswith("/api/settings/backups") else {}
    )
    sign_ins = _ids(admin_client.get("/api/auth/sign-ins").json())
    known = {
        "user_id": kid["id"],
        "key_id": key.get("id", 1),
        "role_id": role.get("id", 1),
        "target_id": hook.get("id", 1),
        "name": (backup.get("name") if isinstance(backup, dict) else None) or "none.zip",
        "sign_in_id": sign_ins[0]["id"] if sign_ins and isinstance(sign_ins[0], dict) else 1,
    }
    app_headers = {"X-Api-Key": key.get("key", ""), "X-Requestarr-User": "kid"}
    return admin_client, known, app_headers


def _params(op, where):
    return [p for p in op.get("parameters", []) if p.get("in") == where]


def _url(path, values):
    for name, value in values.items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    return path


def _body_schema(op):
    content = op.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        return "json", _resolve(content["application/json"].get("schema", {}))
    if content:
        return next(iter(content)), {}
    return None, {}


def _as_text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value)


@pytest.mark.parametrize(("method", "path", "op"), list(_operations()))
def test_odd_input_never_answers_500(world, method, path, op):
    client, known, app_headers = world
    headers = app_headers if path.startswith("/api/service/") else {}
    path_values = {
        p["name"]: known.get(p["name"], plausible(p.get("schema", {}))) for p in _params(op, "path")
    }
    # Headers the route reads (X-Requestarr-User) stay as set above.
    query = {p["name"]: plausible(p.get("schema", {})) for p in _params(op, "query")}
    kind, schema = _body_schema(op)
    body = plausible(schema) if kind == "json" else None
    crashes = []
    answers = []

    def send(what, path_vals=path_values, params=query, json_body=body, raw=None, content_type=None):
        url = _url(path, path_vals)
        # httpx itself refuses a URL part over 64 KB.
        clean = {k: _as_text(v)[:8000] for k, v in params.items() if v is not None}
        try:
            if raw is not None:
                r = client.request(
                    method,
                    url,
                    params=clean,
                    content=raw,
                    headers={**headers, "Content-Type": content_type or "application/json"},
                )
            elif kind == "json" and method != "get":
                r = client.request(method, url, params=clean, json=json_body, headers=headers)
            elif kind:
                r = client.request(
                    method, url, params=clean, content=b"odd", headers={**headers, "Content-Type": kind}
                )
            else:
                r = client.request(method, url, params=clean, headers=headers)
        except Exception as e:  # noqa: BLE001 -- the app raised instead of answering
            crashes.append(f"{what}: {type(e).__name__}: {str(e)[:200]}")
            return
        answers.append(r.status_code)
        # 502/503: an app the route needs isn't there (none is set up here).
        if r.status_code >= 500 and r.status_code not in (502, 503):
            crashes.append(f"{what}: {r.status_code} {r.text[:200]}")
        if r.status_code in (401, 403) and client.get("/api/auth/status").json().get("user") is None:
            # A route that ended the admin's own sign-in (signing out, ending
            # sign-ins): sign in again so the rest is still tried.
            relog = client.post("/api/auth/login", json=ADMIN)
            assert relog.status_code == 200, f"after {what}, signing in again failed: {relog.text}"

    send("plausible input")
    for name in path_values:
        for value in ODD:
            if value is None or value == "":
                continue  # an empty path part is another route
            send(f"path {name}={value!r:.40}", path_vals={**path_values, name: _as_text(value)[:8000]})
    for name in query:
        for value in ODD:
            send(f"query {name}={value!r:.40}", params={**query, name: value})
    if isinstance(body, dict):
        for name in body:
            for value in ODD:
                send(f"body {name}={value!r:.40}", json_body={**body, name: value})
    if kind or method != "get":
        for raw in ODD_BODIES:
            send(f"raw body {raw[:20]!r}", raw=raw, content_type=kind if kind not in (None, "json") else None)
    assert not crashes, "\n".join(crashes[:40])
    # Really tried, not turned away at the door as a scan once was.
    assert set(answers) - {401, 403}, f"every answer was {sorted(set(answers))}"


def test_the_routes_the_scan_leaves_out_are_tried_here():
    tried = {(p.values[0].upper(), p.values[1]) for p in _operations()}
    assert set(SCAN_LEAVES_OUT) <= tried, set(SCAN_LEAVES_OUT) - tried


def test_nan_and_infinity_in_a_body_answer_422(admin_client):
    # Python reads both from JSON, and FastAPI's 422 repeats the input: JSON
    # can't hold NaN or infinity, so the answer couldn't be written (a 500).
    for raw in (b'{"username": NaN}', b'{"username": 1e999}', b'{"username": -Infinity}', b'{"x": [NaN]}'):
        r = admin_client.post("/api/auth/login", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 422, (raw, r.status_code, r.text)
        assert r.json()["detail"], raw


def _deep(levels: int):
    # Built in a loop: a recursive build would hit the limit itself.
    value: list = []
    for _ in range(levels):
        value = [value]
    return value


def test_a_422_never_repeats_the_input_however_deep_it_is(app):
    # Writing input nested deep back out passes Python's recursion limit
    # (FastAPI's own 422 did, from about 1,000 levels), while the JSON reader
    # reads far deeper on some versions and systems (Python 3.15: 50,000).
    # So the handler is called straight, with the input already read, the
    # same on every version: it mustn't walk the input at all.
    handler = app.exception_handlers[RequestValidationError]
    odd = {
        "deep": _deep(50_000),
        "nan": float("nan"),
        "bytes": b"\xff\xfe",
        "password": "a typed password",
    }
    error = RequestValidationError(
        [
            {
                "type": "model_attributes_type",
                "loc": ("body", "a", 0, True),
                "msg": "Input should be a valid dictionary",
                "input": odd,
                "ctx": {"error": ValueError("odd"), "deep": _deep(50_000)},
            }
        ]
        * 200
    )
    r = asyncio.run(handler(Request({"type": "http", "method": "POST", "path": "/", "headers": []}), error))
    assert r.status_code == 422
    detail = json.loads(r.body)["detail"]
    assert len(detail) == main.MAX_ERRORS
    assert detail[0] == {
        "type": "model_attributes_type",
        "loc": ["body", "a", 0, "True"],
        "msg": "Input should be a valid dictionary",
    }


def test_a_typed_password_isnt_sent_back(app):
    c = client_for(app)
    r = c.post("/api/auth/login", json={"username": 12345, "password": "a typed password"})
    assert r.status_code == 422
    assert "a typed password" not in r.text
