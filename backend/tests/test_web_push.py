"""Alerts in the browser (Web Push): signing up, encryption checked against
RFC 8291's own example, VAPID signing, and alerts reaching browsers."""

import json
import logging

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from requestarr.db import SessionLocal
from requestarr.models import Setting, WebPushSub
from requestarr.services import alerts, config, webpush
from requestarr.services.webpush import b64u, unb64u

from .conftest import make_user, sign_in
from .fake_arr import RADARR_KEY, RADARR_URL, FakeArr

CHROME = "https://fcm.googleapis.com/fcm/send/kid-chrome-0001"
FIREFOX = "https://updates.push.services.mozilla.com/wpush/v2/kid-firefox"

# RFC 8291, Appendix A.
RFC = {
    "plaintext": "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24",
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "as_public": "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    # The RFC's own published example, not a secret.
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",  # gitleaks:allow
    "body": (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6"
        "PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
    ),
}


def test_encryption_matches_the_rfcs_example():
    key = ec.derive_private_key(int.from_bytes(unb64u(RFC["as_private"]), "big"), ec.SECP256R1())
    assert b64u(webpush._public_bytes(key)) == RFC["as_public"]
    out = webpush.encrypt(
        unb64u(RFC["plaintext"]),
        unb64u(RFC["ua_public"]),
        unb64u(RFC["auth"]),
        as_private=key,
        salt=unb64u(RFC["salt"]),
    )
    assert b64u(out) == RFC["body"]


class Browser:
    """A browser: its own key pair and secret, and it reads what it's sent."""

    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"

    def keys(self) -> dict:
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return {"endpoint": self.endpoint, "p256dh": b64u(public), "auth": b64u(self.auth)}

    def read(self, body: bytes) -> dict:
        """Decrypt as a browser would (RFC 8291 from the other side)."""
        salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
        assert rs == 4096
        as_public, data = body[21 : 21 + idlen], body[21 + idlen :]
        shared = self.key.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
        )
        ua_public = unb64u(self.keys()["p256dh"])

        def hkdf(salt, ikm, info, n):
            return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(ikm)

        ikm = hkdf(self.auth, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
        cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(cek).decrypt(nonce, data, None)
        assert plain.endswith(b"\x02"), "one record, ended by the last-record delimiter"
        return json.loads(plain[:-1])


class PushService:
    def __init__(self):
        self.browsers: dict[str, Browser] = {}
        self.got: list[tuple[str, dict, httpx.Request]] = []
        self.gone: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in self.gone:
            return httpx.Response(410)
        b = self.browsers[url]
        assert request.headers["content-encoding"] == "aes128gcm"
        assert request.headers["ttl"] == "86400"
        self.got.append((url, b.read(request.content), request))
        return httpx.Response(201)


@pytest.fixture
def pushes(monkeypatch):
    service = PushService()
    monkeypatch.setattr(webpush, "TRANSPORT", httpx.MockTransport(service.handle))
    monkeypatch.setattr(config, "TRANSPORT", httpx.MockTransport(FakeArr().handle))
    monkeypatch.setattr(alerts, "SYNC", True)
    return service


@pytest.fixture
def ready(admin_client, pushes):
    r = admin_client.put(
        "/api/settings/services/radarr",
        json={"url": RADARR_URL, "api_key": RADARR_KEY, "root_folder": "/movies", "quality_profile_id": 7},
    )
    assert r.status_code == 200, r.text
    return admin_client


def person(app, admin, name="kid"):
    make_user(admin, name, f"{name} password 1", must_change_password=False)
    return sign_in(app, name, f"{name} password 1")


def sign_up(client, service: PushService, endpoint: str) -> Browser:
    b = Browser(endpoint)
    service.browsers[endpoint] = b
    r = client.post("/api/account/browser", json=b.keys())
    assert r.status_code == 200, r.text
    return b


def test_a_signed_up_browser_gets_the_alerts(app, ready, pushes):
    kid = person(app, ready)
    key = kid.get("/api/account/browser").json()["public_key"]
    assert len(unb64u(key)) == 65, "a P-256 key, as browsers want it"
    assert kid.get("/api/account/browser").json()["public_key"] == key, "made once and kept"
    sign_up(kid, pushes, CHROME)
    assert kid.get("/api/account/alerts").json()["browsers"] == 1
    assert kid.post("/api/account/browser/check", json={"endpoint": CHROME}).json() == {"on": True}
    assert ready.post("/api/account/browser/check", json={"endpoint": CHROME}).json() == {"on": False}

    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    [(url, msg, request)] = pushes.got
    assert url == CHROME
    assert msg == {
        "title": "Approved: The Matrix (1999)",
        "body": "It's being looked for now.",
        "link": "/requests",
    }
    # Signed with this server's key, for that push service.
    auth = request.headers["authorization"]
    assert auth.startswith("vapid t=") and auth.endswith(f", k={key}")
    token = auth[len("vapid t=") :].split(",")[0]
    head, claims, sig = token.split(".")
    payload = json.loads(unb64u(claims))
    assert payload["aud"] == "https://fcm.googleapis.com"
    assert payload["sub"] == webpush.CONTACT
    raw = unb64u(sig)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(key))
    public.verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
        f"{head}.{claims}".encode(),
        ec.ECDSA(hashes.SHA256()),
    )


def test_browsers_follow_the_phone_alert_choices(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, FIREFOX)
    kid.put("/api/account/alerts", json={"push_events": ["request_ready"]})
    req = kid.post("/api/requests", json={"kind": "movie", "tmdb_id": 603}).json()
    ready.post(f"/api/requests/{req['id']}/approve")
    assert pushes.got == []


def test_a_test_alert_reaches_the_browser(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    assert kid.post("/api/account/alerts/test").json()["browser"] == "sent"
    assert pushes.got[0][1]["title"] == "Test alert"


def test_turning_off_and_moving_browsers(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    assert kid.post("/api/account/browser/forget", json={"endpoint": CHROME}).json()["browsers"] == 0
    sign_up(kid, pushes, CHROME)
    # Someone else signs in on the same browser: it's theirs now.
    sign_up(ready, pushes, CHROME)
    assert kid.get("/api/account/alerts").json()["browsers"] == 0
    assert ready.get("/api/account/alerts").json()["browsers"] == 1


def test_browsers_that_are_gone_are_dropped(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    pushes.gone.add(CHROME)
    assert kid.post("/api/account/alerts/test").json()["browser"] != "sent"
    assert kid.get("/api/account/alerts").json()["browsers"] == 0


def test_a_password_change_stops_alerts_until_it_signs_up_again(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    r = kid.post(
        "/api/auth/password", json={"current_password": "kid password 1", "new_password": "kid password 2"}
    )
    assert r.status_code == 200, r.text
    assert kid.get("/api/account/alerts").json()["browsers"] == 0


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/x",
        "https://192.168.1.10/push",
        "https://nas.local:5001/push",
        "https://fcm.googleapis.com.evil.test/x",
        "https://user:pw@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
    ],
)
def test_only_the_browser_makers_push_services(app, ready, pushes, endpoint):
    kid = person(app, ready)
    b = Browser(CHROME).keys() | {"endpoint": endpoint}
    r = kid.post("/api/account/browser", json=b)
    assert r.status_code == 422 and "push service" in r.json()["detail"]


def test_the_keys_are_checked(app, ready, pushes):
    kid = person(app, ready)
    keys = Browser(CHROME).keys()
    for bad in ({"p256dh": "AAAA"}, {"auth": "short"}, {"p256dh": None}):
        r = kid.post("/api/account/browser", json=keys | bad)
        assert r.status_code == 422 and "keys" in r.json()["detail"]


def test_ten_browsers_at_most(app, ready, pushes):
    kid = person(app, ready)
    for n in range(12):
        sign_up(kid, pushes, f"{CHROME}-{n}")
    assert kid.get("/api/account/alerts").json()["browsers"] == 10


def test_the_private_key_never_leaves_the_server(app, ready, pushes, caplog):
    caplog.set_level(logging.DEBUG)
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    kid.post("/api/account/alerts/test")
    with SessionLocal() as db:
        private = db.get(Setting, webpush.PRIVATE_KEY).value
        assert db.query(WebPushSub).count() == 1
    seen = json.dumps(kid.get("/api/account/browser").json()) + json.dumps(
        kid.get("/api/account/alerts").json()
    )
    assert private not in seen
    # Requestarr's own lines (httpx's are off outside tests: main.run).
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("requestarr"))
    assert "browser" in ours
    assert private not in ours and CHROME not in ours


def test_contact_for_the_push_services():
    assert webpush.contact("https://requests.example.test/", None) == "https://requests.example.test"
    assert webpush.contact("http://192.168.1.5:5055", "me@example.test") == "mailto:me@example.test"
    assert webpush.contact(None, None) == webpush.CONTACT


def test_deleting_a_profile_removes_its_browsers(app, ready, pushes):
    kid = person(app, ready)
    sign_up(kid, pushes, CHROME)
    r = kid.post("/api/account/delete", json={"password": "kid password 1"})
    assert r.status_code in (200, 204), r.text
    with SessionLocal() as db:
        assert db.query(WebPushSub).count() == 0
