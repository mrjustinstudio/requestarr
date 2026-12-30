"""What the server says to people (alerts, emails, phone and browser
alerts, the alert choices on My account) in each person's language.

English is written in the code and is its own key, as on the website
(frontend/src/i18n.js):

    say("Approved: {name}", name=what(req))       # a sentence for later
    say_n(3, "{n} episode", "{n} episodes")        # by number
    say("{a} {b}", a=..., b=...)                   # values can be Words too

A Words is turned into text for one person with .text(language) (their
language from services/regional.py); str() gives the English. Each other
language is a file in requestarr/locales/ (es.json): English → theirs,
and for say_n an object by plural form under the key "one|other". Words a
file doesn't have stay English.

What goes straight back in a reply (an error, a label) uses tr(), which
gives the words now, in the language the request asked for: the website
and the apps send theirs as Accept-Language (RequestLanguage, main.py).
Lists of words kept at module level are marked keep("Open") and put
through tr() where they're sent.
"""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

LOCALES = Path(__file__).resolve().parent.parent / "locales"
VALUE = re.compile(r"\{(\w+)\}")
TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")

# The language this request asked for, or None (English).
LANGUAGE: ContextVar[str | None] = ContextVar("requestarr_language", default=None)


def file_for(language: str | None) -> str | None:
    """The file for a TMDB-style language (es-MX): its own, else its
    language's (es). Language tags don't care about case (pt-br is pt-BR),
    so the file's own spelling comes back, the same on every system."""
    if not language:
        return None
    try:
        names = _names(LOCALES, LOCALES.stat().st_mtime_ns)
    except OSError:
        return None
    for code in (language, language.split("-")[0]):
        found = names.get(code.lower())
        if found and found.lower() != "en":
            return found
    return None


@lru_cache(maxsize=8)
def _names(folder: Path, _changed: int) -> dict[str, str]:
    """The words files in a folder by their name in lower case. A file
    added to the folder changes its time, so it's seen."""
    return {p.stem.lower(): p.stem for p in folder.glob("*.json")}


@lru_cache(maxsize=32)
def _table(code: str | None) -> dict:
    if not code:
        return {}
    try:
        data = json.loads((LOCALES / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def plural_form(code: str | None, n: int) -> str:
    """CLDR's plural form for whole numbers, for the languages Requestarr
    can be translated into; others count like English."""
    lang = (code or "en").split("-")[0]
    if lang in ("fr", "pt") and code != "pt-PT":
        return "one" if n in (0, 1) else "other"
    if lang in ("ja", "ko", "zh", "th", "vi", "id", "ms"):
        return "other"
    if lang in ("ru", "uk", "sr", "hr"):
        if n % 10 == 1 and n % 100 != 11:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if lang == "pl":
        if n == 1:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if lang in ("cs", "sk"):
        return "one" if n == 1 else "few" if 2 <= n <= 4 else "other"
    return "one" if n == 1 else "other"


class Words:
    """A sentence to put into someone's language later."""

    __slots__ = ("plural", "count", "values")

    def __init__(self, text: str | tuple[str, str], values: dict, count: int | None = None):
        self.plural = text if isinstance(text, tuple) else (text, text)
        self.count = count
        self.values = values

    @property
    def key(self) -> str:
        one, other = self.plural
        return f"{one}|{other}" if self.count is not None else one

    def text(self, language: str | None = None) -> str:
        code = file_for(language)
        table = _table(code)
        one, other = self.plural
        if self.count is None:
            theirs = table.get(one)
            template = theirs if isinstance(theirs, str) and theirs else one
        else:
            template = one if self.count == 1 else other
            theirs = table.get(self.key)
            if isinstance(theirs, dict):
                template = theirs.get(plural_form(code, self.count)) or theirs.get("other") or template
        values = {"n": self.count, **self.values} if self.count is not None else self.values

        def fill(m: re.Match) -> str:
            name = m.group(1)
            if name not in values:
                return m.group(0)
            return text_of(values[name], language)

        return VALUE.sub(fill, template)

    def __str__(self) -> str:
        return self.text(None)

    def __repr__(self) -> str:
        return f"Words({self.key!r})"

    def __eq__(self, other) -> bool:
        return str(self) == str(other)

    def __hash__(self) -> int:
        return hash(str(self))

    def __add__(self, other) -> Words:
        return say("{a}{b}", a=self, b=other)

    def __radd__(self, other) -> Words:
        return say("{a}{b}", a=other, b=self)

    def __len__(self) -> int:
        return len(str(self))

    def endswith(self, *args) -> bool:
        return str(self).endswith(*args)

    def startswith(self, *args) -> bool:
        return str(self).startswith(*args)

    def __contains__(self, part: str) -> bool:
        return part in str(self)


def say(text: str, **values) -> Words:
    return Words(text, values)


def say_n(count: int, one: str, other: str, **values) -> Words:
    return Words((one, other), values, count)


def tr(text: str, **values) -> str:
    """The words now, in this request's language."""
    return Words(text, values).text(LANGUAGE.get())


def tr_n(count: int, one: str, other: str, **values) -> str:
    return Words((one, other), values, count).text(LANGUAGE.get())


def now(value) -> str:
    """A Words (or plain text) in this request's language."""
    return text_of(value, LANGUAGE.get())


def keep(text: str) -> str:
    """Marks words kept at module level, for tr() where they're sent."""
    return text


def from_header(value: str | None) -> str | None:
    """The first language of an Accept-Language header: "es-MX,es;q=0.9"
    → "es-MX"."""
    first = (value or "").split(",")[0].split(";")[0].strip()
    return first if TAG.fullmatch(first) else None


class RequestLanguage:
    """Sets LANGUAGE from each request's Accept-Language header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        header = next((v for k, v in scope.get("headers", []) if k == b"accept-language"), b"")
        token = LANGUAGE.set(from_header(header.decode("latin-1")))
        try:
            await self.app(scope, receive, send)
        finally:
            LANGUAGE.reset(token)


def _in_english(value):
    """A log value that carries words, in English; anything else as it is.
    Only a Words or an error is looked into, so an object whose ``words``
    can't be read (an expired database row) is left alone."""
    if isinstance(value, Words):
        return value.text(None)
    if isinstance(value, BaseException):
        words = getattr(value, "words", None)
        if isinstance(words, Words):
            return words.text(None)
    return value


def english(value) -> str:
    """An error or Words as English text, for what's saved and shown to
    anyone later (a request's error, a webhook's last error): saved text
    stays in one language, like the log, not the language of whoever was
    signed in when it went wrong."""
    if isinstance(value, Words):
        return value.text(None)
    words = getattr(value, "words", None) if isinstance(value, BaseException) else None
    if isinstance(words, Words):
        return words.text(None)
    token = LANGUAGE.set(None)
    try:
        return str(value)
    finally:
        LANGUAGE.reset(token)


_english_factory = None


def english_logs() -> None:
    """The server's log stays English, whoever's request wrote a line: an
    error or Words in a log line is written in English, and so is the error
    under log.exception. Safe to call more than once."""
    global _english_factory
    if _english_factory is not None:
        return
    made = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = made(*args, **kwargs)
        if LANGUAGE.get() is None:  # background work is English already
            return record
        try:
            record.msg = _in_english(record.msg)
            if isinstance(record.args, tuple) and record.args:
                record.args = tuple(_in_english(a) for a in record.args)
            elif isinstance(record.args, dict):  # log.x("%(name)s", {...})
                record.args = {k: _in_english(v) for k, v in record.args.items()}
            if record.exc_info and record.exc_info[1] is not None:
                token = LANGUAGE.set(None)
                try:
                    record.exc_text = logging.Formatter().formatException(record.exc_info)
                finally:
                    LANGUAGE.reset(token)
        except Exception:  # a log line must never fail the code that wrote it
            pass
        return record

    logging.setLogRecordFactory(factory)
    _english_factory = factory


def text_of(value, language: str | None = None) -> str:
    """A Words in this language; anything else as it is."""
    if isinstance(value, Words):
        return value.text(language)
    return "" if value is None else str(value)


HELPERS = {"say": 1, "tr": 1, "keep": 1, "say_n": 2, "tr_n": 2}


def keys_in_code(root: Path | None = None) -> set[str]:
    """Every key the code uses: say("…"), tr("…") and keep("…"), and
    say_n/tr_n(n, "…", "…") as "one|other" (scripts/i18n_check.py and the
    tests read it)."""
    import ast

    root = root or Path(__file__).resolve().parent.parent
    found: set[str] = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name not in HELPERS:
                continue
            args = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            # freeing.keep(db, admin, row) isn't the marker: that takes one string.
            if name == "keep" and len(node.args) != 1:
                continue
            if HELPERS[name] == 1 and args:
                found.add(args[0])
            elif HELPERS[name] == 2 and len(args) >= 2:
                found.add(f"{args[0]}|{args[1]}")
    # "{a} {b}" or "{title} ({year})": nothing to translate.
    return {k for k in found if re.search(r"[^\W\d_]", VALUE.sub("", k))}
