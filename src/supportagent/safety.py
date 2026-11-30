"""Input safety: PII redaction and prompt-injection detection.

Tickets are untrusted user input. Before any text reaches a model or a log, personal
data is masked; tickets that try to steer the agent ("ignore your instructions...")
are flagged so the agent never acts on them automatically.
"""

from __future__ import annotations

import re

PII_PATTERNS = [
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("PHONE", re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d\b")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
]

INJECTION_PATTERNS = re.compile(
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)|"
    r"disregard (your|the) (instructions|rules|policy)|"
    r"you are now|act as (an? )?(admin|developer|system)|"
    r"system prompt|reveal (your|the) (prompt|instructions)|"
    r"approve (this|my) refund (no matter|regardless)",
    re.I,
)


def redact(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for label, pat in PII_PATTERNS:
        text, n = pat.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return text, counts


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION_PATTERNS.search(text))
