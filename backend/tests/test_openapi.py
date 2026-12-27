"""docs/openapi.json, the public API description, matches the code and lists
only what another app can call."""

import json
from pathlib import Path

from requestarr.openapi import build_spec

DOCS = Path(__file__).resolve().parents[2] / "docs" / "openapi.json"
STALE = "docs/openapi.json is out of date. From backend/, run: python scripts/export_openapi.py"


def test_the_published_file_matches_the_code(app):
    assert DOCS.is_file(), STALE
    assert json.loads(DOCS.read_text(encoding="utf-8")) == build_spec(app), STALE


def test_only_what_other_apps_can_call(app):
    assert set(build_spec(app)["paths"]) == {
        "/api/service/ping",
        "/api/service/requests",
        "/api/service/requests/{request_id}",
        "/api/system/health",
    }


def test_app_routes_say_they_need_the_key_and_the_person(app):
    spec = build_spec(app)
    scheme = spec["components"]["securitySchemes"]["AppKey"]
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "header", "X-Api-Key")
    seen = 0
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            where = f"{method.upper()} {path}"
            assert op["operationId"] and op["summary"] and op["description"], where
            if path.startswith("/api/service/"):
                seen += 1
                assert op["security"] == [{"AppKey": []}], where
                headers = {p["name"] for p in op["parameters"] if p["in"] == "header"}
                assert headers == {"X-Requestarr-User"}, where
                assert "401" in op["responses"], where
            else:
                assert "security" not in op, where
    assert seen == 4
