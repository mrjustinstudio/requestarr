"""What the server says, in each person's language (services/words.py):
alerts, emails and the alert choices, with English as the key."""

import json
import logging
import re
from pathlib import Path

import pytest

from requestarr.models import MEDIA_NAMES
from requestarr.services import arr, library, media, outgoing, words
from requestarr.services.words import LANGUAGE, from_header, plural_form, say, say_n, text_of

from . import test_alerts
from .test_alerts import person

fakes, ready = test_alerts.fakes, test_alerts.ready

SPANISH = {
    "Approved: {name}": "Aprobado: {name}",
    "{title} ({year})": "{title} ({year})",
    "It's being looked for now.": "Ya se está buscando.",
    "My request was approved": "Mi solicitud fue aprobada",
    "S{season}: {n} episode|S{season}: {n} episodes": {
        "one": "T{season}: {n} episodio",
        "other": "T{season}: {n} episodios",
    },
    "Test alert": "Alerta de prueba",
}


@pytest.fixture
def spanish(tmp_path, monkeypatch):
    (tmp_path / "es.json").write_text(json.dumps(SPANISH), encoding="utf-8")
    monkeypatch.setattr(words, "LOCALES", tmp_path)
    words._table.cache_clear()
    yield
    words._table.cache_clear()


def test_english_is_the_key():
    assert str(say("Approved: {name}", name="Dune")) == "Approved: Dune"
    assert say("Keep {missing}").text("es-ES") == "Keep {missing}"
    assert str(say_n(1, "{n} book", "{n} books")) == "1 book"
    assert str(say_n(3, "{n} book", "{n} books")) == "3 books"
    inner = say("{title} ({year})", title="Dune", year=2021)
    assert str(say("Ready: {name}", name=inner)) == "Ready: Dune (2021)"
    assert text_of(None) == "" and text_of("plain") == "plain"


def test_another_language_when_its_file_has_the_words(spanish):
    assert say("Approved: {name}", name="Dune").text("es-ES") == "Aprobado: Dune"
    assert say("Approved: {name}", name="Dune").text("es-MX") == "Aprobado: Dune", "es-MX uses es"
    assert say("Approved: {name}", name="Dune").text("fr-FR") == "Approved: Dune", "no French file"
    assert say("Declined: {name}", name="Dune").text("es-ES") == "Declined: Dune", (
        "missing words stay English"
    )
    many = say_n(5, "S{season}: {n} episode", "S{season}: {n} episodes", season=2)
    assert many.text("es-ES") == "T2: 5 episodios"


def test_plural_forms():
    assert [plural_form("en", n) for n in (0, 1, 2)] == ["other", "one", "other"]
    assert [plural_form("fr", n) for n in (0, 1, 2)] == ["one", "one", "other"]
    assert [plural_form("pt-BR", n) for n in (0, 1)] == ["one", "one"]
    assert plural_form("pt-PT", 0) == "other"
    assert [plural_form("ru", n) for n in (1, 3, 5, 11, 21, 22)] == [
        "one",
        "few",
        "many",
        "many",
        "one",
        "few",
    ]
    assert [plural_form("pl", n) for n in (1, 2, 5, 22)] == ["one", "few", "many", "few"]
    assert plural_form("ja", 1) == "other"


def test_each_person_gets_alerts_in_their_language(app, ready, fakes, spanish):
    kid = person(app, ready)
    sam = person(app, ready, "sam")
    assert kid.put("/api/account/place", json={"language": "es-ES"}).status_code == 200
    for who, movie in ((kid, 603), (sam, 604)):
        r = who.post("/api/requests", json={"kind": "movie", "tmdb_id": movie})
        assert r.status_code == 201, r.text
        ready.post(f"/api/requests/{r.json()['id']}/approve")
    mine = test_alerts.inbox(kid)[0]
    assert mine["title"] == "Aprobado: The Matrix (1999)"
    assert mine["body"] == "Ya se está buscando."
    theirs = test_alerts.inbox(sam)[0]
    assert theirs["title"] == "Approved: The Matrix Reloaded (2003)"
    labels = {c["event"]: c["label"] for c in kid.get("/api/account/alerts").json()["choices"]}
    assert labels["request_approved"] == "Mi solicitud fue aprobada"
    assert kid.post("/api/account/alerts/test").status_code == 200
    assert test_alerts.inbox(kid)[0]["title"] == "Alerta de prueba"


def test_replies_come_in_the_language_asked_for(app, spanish):
    from fastapi.testclient import TestClient

    more = {
        **SPANISH,
        "That came from another site, so Requestarr turned it down.": "Eso vino de otro sitio.",
    }
    (words.LOCALES / "es.json").write_text(json.dumps(more), encoding="utf-8")
    words._table.cache_clear()
    with TestClient(app) as c:
        bad = {"Origin": "https://elsewhere.example"}
        assert c.post("/api/auth/login", headers=bad, json={}).json()["detail"].startswith("That came")
        r = c.post("/api/auth/login", headers={**bad, "Accept-Language": "es-ES,es;q=0.9"}, json={})
        assert r.json()["detail"] == "Eso vino de otro sitio."
    # A plain (not async) route, run on another thread, gets it too.
    more["Wrong user name or password."] = "Usuario o contraseña incorrectos."
    (words.LOCALES / "es.json").write_text(json.dumps(more), encoding="utf-8")
    words._table.cache_clear()
    wrong = {"username": "nobody", "password": "not the password"}
    assert app_client_login(app, wrong, "es").json()["detail"] == "Usuario o contraseña incorrectos."
    assert app_client_login(app, wrong, None).json()["detail"] == "Wrong user name or password."
    assert from_header("es-MX,es;q=0.9,en;q=0.8") == "es-MX"
    assert from_header("de") == "de"
    assert from_header("*") is None and from_header("") is None and from_header(None) is None
    assert words.LANGUAGE.get() is None, "each request's language ends with it"


def app_client_login(app, body, language):
    from fastapi.testclient import TestClient

    headers = {"Accept-Language": language} if language else {}
    with TestClient(app, base_url="http://localhost") as c:
        return c.post("/api/auth/login", json=body, headers=headers)


# --- the translation files match the code ------------------------------------------

ROOT = Path(words.__file__).resolve().parent.parent
keys_in_code = words.keys_in_code


def test_the_code_has_words_to_translate():
    keys = keys_in_code()
    assert "Approved: {name}" in keys
    assert "S{season}: {n} episode|S{season}: {n} episodes" in keys
    assert any("Watch as you go" in k for k in keys), "joined strings are read whole"


@pytest.mark.parametrize("path", sorted((ROOT / "locales").glob("*.json")) or [None])
def test_each_translation_file_matches_the_code(path):
    if path is None:
        return
    keys = keys_in_code()
    for key, value in json.loads(path.read_text(encoding="utf-8")).items():
        assert key in keys, f"{path.name}: {key!r} isn't in the code any more"
        english = key.split("|")[-1]
        allowed = set(words.VALUE.findall(key)) | ({"n"} if "|" in key else set())
        for text in value.values() if isinstance(value, dict) else [value]:
            assert isinstance(text, str), f"{path.name}: {key!r}"
            extra = set(words.VALUE.findall(text)) - allowed
            assert not extra, f"{path.name}: {key!r} has {extra} the English ({english!r}) doesn't"


def test_dates_in_a_translated_reply():
    from requestarr import limits

    iso = "2026-12-29T15:05:00+00:00"
    assert re.fullmatch(r"\w{3} \w{3} \d+ at \d+:\d\d [AP]M", limits.when_words(iso))
    words._table.cache_clear()
    token = words.LANGUAGE.set("de-DE")
    try:
        assert re.fullmatch(r"\d+\.\d+\. um \d+:\d\d", limits.when_words(iso))
    finally:
        words.LANGUAGE.reset(token)


def test_a_words_file_is_found_whatever_the_tags_case():
    # The same answer on Linux (names care about case) and Windows (they don't).
    assert words.file_for("pt-br") == "pt-BR"
    assert words.file_for("PT-BR") == "pt-BR"
    assert words.file_for("DE") == "de"
    assert words.file_for("es-mx") == "es"
    assert words.file_for("EN") is None and words.file_for("xx") is None
    assert words.TAG.fullmatch("de\n") is None  # a whole tag, nothing after it


def test_service_errors_say_themselves_in_the_request_language():
    token = LANGUAGE.set("de")
    try:
        with pytest.raises(arr.ArrError) as caught:
            arr.Radarr("", "")
        assert str(caught.value) == "Radarr ist noch nicht verbunden."
    finally:
        LANGUAGE.reset(token)
    assert caught.value.words.text("en") == "Radarr isn't connected yet."
    assert caught.value.words.text("es") == "Radarr aún no está conectado."
    # A name in the words that is itself words ("The webhook") follows too.
    problem = outgoing.TargetProblem(say("{who} answered {status}.", who=say("The webhook"), status=500))
    assert problem.words.text("fr") == "Le webhook a répondu 500."
    assert problem.words.text("en") == "The webhook answered 500."


def test_a_kept_error_reads_in_whoever_reads_it_and_the_log_stays_english(caplog):
    # Made in a German request, kept, then read by someone in French (Discover
    # keeps a failed answer; identical searches share one): each reads their own.
    words.english_logs()
    log = logging.getLogger("requestarr.services.test_words")
    token = LANGUAGE.set("de")
    try:
        error = arr.ArrError(say("{name} isn't connected yet.", name="Radarr"))
        with caplog.at_level(logging.INFO):
            log.warning("Sending failed: %s", error)
            try:
                raise error
            except arr.ArrError:
                log.exception("It broke")
        logged = [r.getMessage() for r in caplog.records[-2:]]
        under = caplog.records[-1].exc_text
    finally:
        LANGUAGE.reset(token)
    assert logged == ["Sending failed: Radarr isn't connected yet.", "It broke"]
    assert "Radarr isn't connected yet." in under and "verbunden" not in under
    token = LANGUAGE.set("fr")
    try:
        assert str(error) == error.words.text("fr") != "Radarr isn't connected yet."
    finally:
        LANGUAGE.reset(token)
    assert str(error) == "Radarr isn't connected yet."  # background work: English


def test_a_failed_library_read_keeps_each_servers_words(app, monkeypatch):
    # The hourly library timer: System > Tasks puts its error into the
    # language of whoever opens it, so it has to keep the words to the end.
    monkeypatch.setattr(library, "_load", lambda: None)
    monkeypatch.setattr(library.media, "ready", lambda kind, cfg: True)

    def scan(db, kind):
        raise media.MediaError(say("{name} isn't set up on this Requestarr.", name=MEDIA_NAMES[kind]))

    monkeypatch.setattr(library, "scan", scan)
    with pytest.raises(media.MediaError) as caught:
        library.scan_all()
    english = caught.value.words.text("en")
    assert english.startswith("Plex: Plex isn't set up on this Requestarr. Jellyfin: ")
    german = say("{name} isn't set up on this Requestarr.", name="Plex").text("de")
    assert caught.value.words.text("de").startswith(f"Plex: {german} ")


def test_a_radarr_reason_is_its_own_sentence_part(monkeypatch):
    # French puts a space before ":", so the reason is its own part.
    with_reason = say("{name} answered {status}: {why}.", name="Radarr", status=400, why="Path is required")
    assert with_reason.text("en") == "Radarr answered 400: Path is required."
    assert with_reason.text("fr") == "Radarr a répondu 400\u00a0: Path is required."
    assert (
        say("{name} answered {status}.", name="Radarr", status=503).text("de")
        == "Radarr hat mit 503 geantwortet."
    )


def test_what_is_saved_stays_english_and_the_logs_page_too():
    # A request's error, a webhook's last error and the like are read later by
    # anyone (and sent in alerts), so they're saved in English, like the log.
    from requestarr import logbuffer

    words.english_logs()
    shown = logbuffer.BufferHandler()
    log = logging.getLogger("requestarr.services.test_saved")
    log.addHandler(shown)
    token = LANGUAGE.set("de")
    try:
        error = arr.ArrError(say("{name} isn't connected yet.", name="Radarr"))
        assert str(error) != "Radarr isn't connected yet."  # what the German reader sees
        assert words.english(error) == "Radarr isn't connected yet."
        assert words.english(say("{name} didn't answer.", name="Sonarr")) == "Sonarr didn't answer."
        assert words.english(ValueError("plain")) == "plain"
        try:
            raise error
        except arr.ArrError:
            log.error("It broke")
            log.exception("It broke again")
        log.error("For %(who)s: %(why)s", {"who": "Radarr", "why": error})
    finally:
        LANGUAGE.reset(token)
        log.removeHandler(shown)
    newest, under, _plain = shown.query(limit=3)
    assert newest["message"] == "For Radarr: Radarr isn't connected yet."
    assert "Radarr isn't connected yet." in under["exception"] and "verbunden" not in under["exception"]


def test_a_log_line_never_fails_on_an_odd_value(caplog):
    class Expired:
        @property
        def words(self):
            raise RuntimeError("row expired")

        def __str__(self):
            return "a row"

    words.english_logs()
    token = LANGUAGE.set("de")
    try:
        with caplog.at_level(logging.INFO):
            logging.getLogger("requestarr.services.test_odd").info("Looked at %s", Expired())
    finally:
        LANGUAGE.reset(token)
    assert caplog.records[-1].getMessage() == "Looked at a row"


def test_download_notes_read_in_the_readers_language():
    from requestarr.services import progress

    progress.clear()
    progress.note(901, "partial", note=say_n(10, "{have} of {n} episode", "{have} of {n} episodes", have=3))
    progress.note(902, "partial", note=say("Ebook in, audiobook still coming"))
    try:
        assert progress.public(progress.get(901))["note"] == "3 of 10 episodes"
        token = LANGUAGE.set("de")
        try:
            assert progress.public(progress.get(901))["note"] == "3 von 10 Folgen"
            assert progress.public(progress.get(902))["note"] == "E-Book ist da, Hörbuch kommt noch"
        finally:
            LANGUAGE.reset(token)
    finally:
        progress.clear()
