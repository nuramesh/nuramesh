"""The one place that hides secrets in log lines and printed text (#1891, ND474).

`redact_text` is a pure function; `RedactingFilter` applies it to a `logging` record (message,
arguments and exception text). Stdlib only. Every scan is linear in the input on any input:
no nested quantifiers, no overlapping alternation; the two patterns that could rescan a long run
(URL scheme, JWT) are manual scanners that never revisit a character more than a constant number
of times. A filter on a logger sees only records logged on that logger itself, so attach
`RedactingFilter` to the handlers (the one place every record passes). URL user info ends at the
last `@` before the first `/`, `?`, `#` or space; a raw `/`, `?` or `#` inside a password is not
valid URL syntax (it must be percent-encoded) and is not redacted (the part after it is left).
"""

from __future__ import annotations

import logging
import os
import re

REDACTED = "[REDACTED]"
_MIN_VALUE_LEN = 8  # a shorter env value would match ordinary words
_SECRET_ENV = re.compile(r"(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|DSN|PRIVATE)", re.I)

_B = r"(?<![A-Za-z0-9])"  # not right after a letter or digit ("_" and non-ASCII letters allowed)
# bearer/basic only when the token looks like a credential (not the words "basic validation")
_AUTH_WORD = re.compile(rf"(?i){_B}(bearer|basic)(:?[ \t]+|:)([A-Za-z0-9._~+/=-]{{8,}})")
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"{_B}sk-[A-Za-z0-9_-]{{20,}}"), REDACTED),
    (re.compile(rf"{_B}gh[pousr]_[A-Za-z0-9]{{20,}}"), REDACTED),
    (re.compile(rf"{_B}github_pat_[A-Za-z0-9_]{{20,}}"), REDACTED),
    (re.compile(rf"{_B}glpat-[A-Za-z0-9_-]{{20,}}"), REDACTED),
    (re.compile(rf"{_B}(?:AKIA|ASIA)[A-Z0-9]{{16}}\b"), REDACTED),
    (re.compile(rf"{_B}xox[abprs]-[A-Za-z0-9-]{{10,}}"), REDACTED),
    (re.compile(rf"{_B}AIza[A-Za-z0-9_-]{{35}}"), REDACTED),
)


def _auth_word(m: re.Match[str]) -> str:
    tok = m.group(3)
    # an all-letter token under 20 characters is ordinary prose ("basic validation")
    if len(tok) < 20 and tok.isalpha():
        return m.group(0)
    return f"{m.group(1)}{m.group(2)}{REDACTED}"


_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_SCHEME_MAX = 64  # only this many characters before "://" are read as the scheme
# The authority ends at the first "/", "?", "#" or whitespace; the user info ends at the LAST "@"
# inside it (a password may hold "@"). The scan cannot cross a "/" so two attempts never overlap:
# linear over the whole text. A "/" inside a password is not valid URL syntax (it must be
# percent-encoded) and is not covered: the part after it is left as is.
_AUTHORITY = re.compile(r"[^\s/?#]*")
_JWT_SEG = re.compile(r"[A-Za-z0-9_-]+")
_JWT_START = re.compile(rf"{_B}eyJ")
_JWT_MIN = 8
_SEP = re.compile(r"[=:]|%3[DdAa]")


def _redact_url_credentials(text: str) -> str:
    """`scheme://user:pass@host` becomes `scheme://[REDACTED]@host`; one pass, no rescans."""
    if "://" not in text:
        return text
    out: list[str] = []
    last = pos = 0
    while True:
        i = text.find("://", pos)
        if i < 0:
            break
        pos = i + 3
        j = i
        while j > 0 and i - j < _SCHEME_MAX and text[j - 1] in _SCHEME_CHARS:
            j -= 1
        while j < i and not (text[j].isascii() and text[j].isalpha()):
            j += 1
        if j == i:
            continue
        m = _AUTHORITY.match(text, pos)
        at = text.rfind("@", pos, m.end()) if m else -1
        if at >= 0:
            out.append(text[last:pos])
            out.append(f"{REDACTED}@")
            last = pos = at + 1
    out.append(text[last:])
    return "".join(out)


def redact_jwts(text: str, placeholder: str = REDACTED, min_part: int = _JWT_MIN) -> str:
    """Three dot-separated base64url parts starting `eyJ`. After a failed attempt every start in
    the same first part would fail the same way, so scanning resumes after that part. Linear on
    any input (also runs like `-eyJ-eyJ`). `placeholder` and the shortest part are for callers
    with their own marker (the verifier reasons)."""
    if "eyJ" not in text:
        return text
    out: list[str] = []
    last = pos = 0
    while True:
        m = _JWT_START.search(text, pos)
        if not m:
            break
        s = m.start()
        end = s + 3
        ok = True
        first_end = end
        for n in range(3):
            seg = _JWT_SEG.match(text, end)
            if n == 2 and seg is None:  # an unsigned JWT ends with a dot and no signature
                break
            if seg is None or seg.end() - end < min_part:
                ok = False
                break
            end = seg.end()
            if n == 0:
                first_end = end
            if n < 2:
                if text[end : end + 1] != ".":
                    ok = False
                    break
                end += 1
        if ok:
            out.append(text[last:s])
            out.append(placeholder)
            last = pos = end
        else:
            pos = max(s + 3, first_end)
    out.append(text[last:])
    return "".join(out)


_KEYS_LONG = (
    "password", "passwd", "secret", "token", "accesstoken", "refreshtoken", "idtoken", "apikey",
    "accesskey", "accountkey", "privatekey", "authorization", "signature", "sessionid", "session",
    "cookie", "credential", "credentials",
)  # fmt: skip
_KEYS_SHORT = ("pwd", "sig", "sas")  # only as a whole key or after "_", "-" or "."
_HEADER_REST = ("cookie", "apikey")  # normalised key endings whose value runs to the end of line
_KEY_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")
_KEY_MAX = 64
_VALUE_END = frozenset(" \t\r\n\"'&;,")
_ENC_END = frozenset({"26", "3b", "2c", "22", "27"})  # %26 & %3B ; %2C , %22 " %27 '
_AUTH_SCHEMES = frozenset({"bearer", "basic", "token", "digest", "negotiate", "ntlm", "apikey"})


def _is_secret_key(key: str) -> bool:
    low = key.lower()
    norm = low.replace("_", "").replace("-", "").replace(".", "")
    if norm.endswith(_KEYS_LONG):
        return True
    return any(low == k or low.endswith(("_" + k, "-" + k, "." + k)) for k in _KEYS_SHORT)


def _key_before(text: str, sep: int) -> str:
    """The key just before the separator at `sep` (up to 8 blanks and a closing quote between)."""
    j = sep
    n = 0
    while j > 0 and text[j - 1] in " \t" and n < 8:
        j -= 1
        n += 1
    if j > 0 and text[j - 1] in "\"'":
        j -= 1
    end = j
    while j > 0 and end - j < _KEY_MAX and text[j - 1] in _KEY_CHARS:
        j -= 1
    return text[j:end]


def _token_end(text: str, start: int, encoded: bool = False) -> int:
    """End of the value run: no length cap (the run is consumed, so the scan stays linear)."""
    e = start
    n = len(text)
    while e < n and text[e] not in _VALUE_END:
        if encoded and text[e] == "%" and text[e + 1 : e + 3].lower() in _ENC_END:
            break
        e += 1
    return e


def _line_end(text: str, start: int) -> int:
    e = text.find("\n", start)
    return len(text) if e < 0 else e


def _value_span(
    text: str, key: str, sep_char: str, start: int, encoded: bool = False
) -> tuple[int, int]:
    """Where the secret value begins and ends, for the separator that ends just before `start`."""
    n = 0
    while start < len(text) and text[start] in " \t" and n < 8:
        start += 1
        n += 1
    norm = key.lower().replace("_", "").replace("-", "").replace(".", "")
    if start < len(text) and text[start] in "\"'":
        q = text[start]
        close = text.find(q, start + 1)
        if close >= 0:
            return start + 1, close
        start += 1
    if sep_char == ":" and norm.endswith(_HEADER_REST):
        return start, _line_end(text, start)
    if norm.endswith("authorization"):
        e = _token_end(text, start)
        if text[start:e].lower() in _AUTH_SCHEMES:
            if text[start:e].lower() == "digest":
                return start, _line_end(text, start)
            s2 = e
            while s2 < len(text) and text[s2] in " \t" and s2 - e < 8:
                s2 += 1
            return start, _token_end(text, s2)
        return start, e
    return start, _token_end(text, start, encoded)


def _redact_key_values(text: str) -> str:
    """`key=value`, `key: value`, `"key": "value"` and header lines for secret-named keys. One
    pass over the separators; each key look-back is bounded and a redacted value is skipped, so
    the work is linear."""
    if "=" not in text and ":" not in text and "%3" not in text:
        return text
    out: list[str] = []
    last = pos = 0
    while True:
        m = _SEP.search(text, pos)
        if not m:
            break
        i = m.start()
        pos = m.end()
        if i < last:
            continue
        key = _key_before(text, i)
        if not key or not _is_secret_key(key):
            continue
        encoded = text[i] == "%"
        sep_char = ":" if text[i] == ":" or text[i + 2 : i + 3] in ("A", "a") else "="
        a, b = _value_span(text, key, sep_char, m.end(), encoded)
        if b <= a or text[a:b] == REDACTED:
            continue
        out.append(text[last:a])
        out.append(REDACTED)
        last = pos = b
    out.append(text[last:])
    return "".join(out)


def _redact_pem(text: str) -> str:
    """`-----BEGIN ... PRIVATE KEY-----` through the matching END (or the end of the text)."""
    if "-----BEGIN " not in text:
        return text
    out: list[str] = []
    last = pos = 0
    while True:
        p = text.find("-----BEGIN ", pos)
        if p < 0:
            break
        q = text.find("-----", p + 11)
        pos = p + 11
        if q < 0:
            break
        if q - (p + 11) > 40 or not text[p + 11 : q].endswith("PRIVATE KEY"):
            continue
        e = text.find("-----END ", q + 5)
        end = len(text)
        if e >= 0:
            e2 = text.find("-----", e + 9)
            end = len(text) if e2 < 0 else e2 + 5
        out.append(text[last:p])
        out.append(REDACTED)
        last = pos = end
    out.append(text[last:])
    return "".join(out)


def _env_values() -> list[str]:
    vals = {v for k, v in os.environ.items() if _SECRET_ENV.search(k) and len(v) >= _MIN_VALUE_LEN}
    return sorted(vals, key=len, reverse=True)


def redact_text(text: str) -> str:
    """`text` with bearer tokens, URL credentials, key-shaped strings and the values of secret
    environment variables (a name containing KEY, SECRET, TOKEN, PASSWORD ...) replaced."""
    if not text:
        return text
    for value in _env_values():
        text = text.replace(value, REDACTED)
    text = _redact_pem(text)
    text = _AUTH_WORD.sub(_auth_word, text)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return _redact_key_values(redact_jwts(_redact_url_credentials(text)))


def error_type(exc: BaseException | str) -> str:
    """The class name of `exc`, safe to log: never its message, cause or traceback. A `str` is a
    class name a caller already took from an error (a stored diagnosis), never a message."""
    return redact_text(exc if isinstance(exc, str) else type(exc).__name__)


_STANDARD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}
_UNPRINTABLE = "[log record could not be redacted: {}]"


def _redact_value(value: object, depth: int = 0) -> object:
    """Strings and bytes, and the strings inside dicts (by key name too), lists, tuples, sets and
    frozensets (4 levels); other objects as is."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (bytes, bytearray)):
        text = bytes(value).decode("utf-8", "replace")
        red = redact_text(text)
        return value if red == text else red.encode()
    if depth >= 4:
        return value
    if isinstance(value, dict):
        return {
            k: REDACTED
            if isinstance(k, str) and _is_secret_key(k) and v is not None
            else _redact_value(v, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(v, depth + 1) for v in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(v, depth + 1) for v in value)
    if isinstance(value, (set, frozenset)):
        return type(value)(_redact_value(v, depth + 1) for v in value)
    return value


class RedactingFilter(logging.Filter):
    """Redacts the formatted message (so non-string messages and arguments such as exceptions or
    bytes are covered), the exception trace and string `extra=` fields; never drops a record and
    never raises into the caller: on any error the record carries a fixed placeholder instead.
    Attach it to handlers: a logger-level filter does not see records from child loggers."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.args, dict):  # a single mapping argument: "%(password)s"
                try:
                    record.args = _redact_value(record.args)  # type: ignore[assignment]
                except Exception:
                    record.args = None
            try:
                message = record.getMessage()
            except Exception:  # a bad format string or a raising argument: drop the arguments
                base = record.msg if isinstance(record.msg, str) else "[message]"
                message = f"{base} [arguments could not be formatted]"
            record.msg = redact_text(message)
            record.args = None
            if record.exc_info and record.exc_info[0] is not None:
                record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
                record.exc_info = None
            elif record.exc_text:
                record.exc_text = redact_text(record.exc_text)
            for name in [k for k in record.__dict__ if k not in _STANDARD_ATTRS]:
                record.__dict__[name] = (
                    REDACTED
                    if _is_secret_key(name) and record.__dict__[name] is not None
                    else _redact_value(record.__dict__[name])
                )
        except Exception as exc:  # never let a log call raise into the application
            record.msg = _UNPRINTABLE.format(type(exc).__name__)
            record.args = None
            record.exc_info = None
            record.exc_text = None
        return True
