"""Secret / credential redaction for anything the gateway streams or returns.

Applied to every line of runtime log/journal output before it leaves the process, so
an accidental credential print in engine logs can never reach the browser. Patterns
are deliberately broad and err on the side of over-redaction.
"""

from __future__ import annotations

import re
from typing import Iterable

_REDACTED = "«redacted»"

# Ordered (pattern, replacement) rules. Keep conservative — redact, never reconstruct.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Alpaca key ids (PK..., AK...) and generic 20+ char base64-ish secrets near key words.
    (re.compile(r"\b(AK|PK)[A-Z0-9]{10,}\b"), _REDACTED),
    # Authorization header value (optionally "Bearer <token>") — redact the ENTIRE value,
    # not just the scheme word, so the token after "Bearer " can never survive.
    (re.compile(r"(?i)(\bauthorization\b)\s*[:=]?\s*(?:bearer\s+)?[^\s,}]+"), r"\1 " + _REDACTED),
    # Standalone bearer token (no "authorization" prefix).
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"), "bearer " + _REDACTED),
    # key=value / "key": "value" for sensitive key names.
    (
        re.compile(
            r"(?i)(api[_-]?key|secret[_-]?key|secret|apca[_-]?api[_-]?(?:key[_-]?id|secret[_-]?key)|"
            r"password|passwd|token|service[_-]?role|anon[_-]?key)"
            r"(\s*['\"]?\s*[:=]\s*['\"]?)([^\s'\",}]+)"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}{_REDACTED}",
    ),
    # JWT-looking triples.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b"), _REDACTED),
)


def redact(text: str) -> str:
    """Redact secrets from a single string. Idempotent and safe on already-clean text."""
    if not text:
        return text
    out = text
    for pattern, repl in _RULES:
        out = pattern.sub(repl, out)  # type: ignore[arg-type]
    return out


def redact_lines(lines: Iterable[str]) -> list[str]:
    return [redact(line) for line in lines]
