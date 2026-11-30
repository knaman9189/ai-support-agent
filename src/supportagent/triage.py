"""Ticket triage: intent, priority and sentiment.

The default classifier is rule-based so the project runs offline and deterministically.
``LLMClassifier`` is a drop-in replacement for real traffic; the rest of the agent
doesn't change.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

INTENTS = ["order_status", "refund_request", "billing_question", "technical_issue",
           "account_access", "security", "data_deletion", "how_to", "complaint", "other"]

RULES: list[tuple[str, str]] = [
    ("refund_request", r"\brefund|money back|charge ?back|reimburse"),
    ("order_status", r"\border\b.*\b(status|where|shipped|track)|\btrack(ing)? (my )?order|ORD-\d+"),
    ("security", r"\bhack(ed)?|breach|suspicious login|phish|compromised|2fa|two-factor"),
    ("account_access", r"can.?t (log ?in|sign ?in|access)|locked out|reset (my )?password|lost access"),
    ("data_deletion", r"delete (my|all) (data|account)|gdpr|erase my|right to be forgotten|close (my )?account"),
    ("billing_question", r"\binvoice|billing|charged|payment|plan|pricing|subscription|vat\b"),
    ("technical_issue", r"\berror|bug|crash|not working|broken|NW-\d{4}|429|500|timeout|webhook"),
    ("complaint", r"terrible|worst|unacceptable|furious|disappointed|scam"),
    ("how_to", r"\bhow (do|can|to)\b|where (can|do) i|is it possible"),
]

NEGATIVE = re.compile(r"angry|furious|terrible|worst|unacceptable|ridiculous|disappointed|scam|lawyer|"
                      r"cancel everything|!!", re.I)
URGENT = re.compile(r"urgent|asap|immediately|production (is )?down|outage|all users|can.?t work|blocked", re.I)


@dataclass
class Triage:
    intent: str
    priority: str      # low | normal | high | urgent
    sentiment: str     # negative | neutral
    confidence: float


class Classifier(Protocol):
    def classify(self, text: str) -> Triage: ...


class RuleClassifier:
    def classify(self, text: str) -> Triage:
        hits = [intent for intent, pat in RULES if re.search(pat, text, re.I)]
        intent = hits[0] if hits else "other"
        confidence = 0.9 if len(hits) == 1 else (0.7 if hits else 0.3)
        sentiment = "negative" if NEGATIVE.search(text) else "neutral"
        if URGENT.search(text) or intent == "security":
            priority = "urgent"
        elif sentiment == "negative" or intent in ("account_access", "refund_request"):
            priority = "high"
        elif intent in ("how_to", "other"):
            priority = "low"
        else:
            priority = "normal"
        return Triage(intent, priority, sentiment, confidence)


class LLMClassifier:
    """Any OpenAI-compatible model in JSON mode."""

    def __init__(self, model: str, base_url: str = "https://api.openai.com/v1", api_key_env: str = "OPENAI_API_KEY"):
        self.model, self.base_url = model, base_url.rstrip("/")
        self.key = os.getenv(api_key_env, "")

    def classify(self, text: str) -> Triage:
        prompt = (f"Classify this support ticket. intent is one of {INTENTS}; priority one of "
                  f"low|normal|high|urgent; sentiment negative|neutral; confidence 0-1. "
                  f'Reply JSON only: {{"intent":..,"priority":..,"sentiment":..,"confidence":..}}\n\n{text}')
        r = httpx.post(f"{self.base_url}/chat/completions", timeout=30,
                       headers={"Authorization": f"Bearer {self.key}"},
                       json={"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                             "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        d = json.loads(r.json()["choices"][0]["message"]["content"])
        intent = d.get("intent") if d.get("intent") in INTENTS else "other"
        return Triage(intent, d.get("priority", "normal"), d.get("sentiment", "neutral"),
                      float(d.get("confidence", 0.5)))
