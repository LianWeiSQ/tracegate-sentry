"""Scrub synthetic and model-generated text before it crosses a boundary."""

import json
import re
from typing import Any

_SECRET_FIELD = re.compile(
    r"(?i)^(?:.*[_-])?(?:password|passwd|secret|api[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|authorization|cookie|private[_-]?key|token|dsn)$"
)
_FILTERS = [
    (re.compile(r"(?i)\b(?:bearer|basic)\s+[\w.+/=-]+"), "[AUTH]"),
    (re.compile(r"(?i)\b(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-|AIza|sntrys_)[\w.-]{6,}"), "[KEY]"),
    (re.compile(r"(?i)(https?://)[^/\s]+@"), r"\1[AUTH]@"),
    (re.compile(r"\b[\w.%+-]+@[\w.-]+\.[a-zA-Z]{2,}\b"), "[EMAIL]"),
    (re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)"), "[IP]"),
    (re.compile(r"(?<!\w)(?:\+\d{1,3}[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"), "[PHONE]"),
    (
        re.compile(
            r"""(?i)(\b(?:api[_-]?key|password|passwd|secret|token|authorization|cookie)\b["']?\s*[:=]\s*["']?)[^"'\s,;}&]+"""
        ),
        r"\1[REDACTED]",
    ),
]


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(redact(key)): "[REDACTED]" if _SECRET_FIELD.match(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        for pattern, replacement in _FILTERS:
            value = pattern.sub(replacement, value)
    return value


def encode(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
