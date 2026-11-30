"""The support agent: one ticket in, one decision out.

Every ticket ends in exactly one action:
- auto_reply       : safe, grounded, low-risk -> send automatically
- draft_for_review : a good draft exists, but a human should approve it
- escalate         : a human must handle it (with the reason and context attached)

Decision flow:
    redact PII -> injection check -> triage -> policy (always-human intents)
      -> tools (orders/refunds, guarded in code) or help-centre answer (grounded + cited)
      -> risk gate (sentiment, priority, confidence) -> action
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .knowledge import KnowledgeBase, tokens
from .safety import looks_like_injection, redact
from .tools import OrderTools
from .triage import Classifier, RuleClassifier, Triage

ALWAYS_HUMAN = {"security": "security issues are always handled by a person",
                "data_deletion": "data deletion requests need identity verification and a legal record"}
ORDER_ID = re.compile(r"\bORD-\d{4,}\b", re.I)


@dataclass
class Ticket:
    id: str
    customer_email: str
    subject: str
    body: str


@dataclass
class Decision:
    ticket_id: str
    action: str
    intent: str
    priority: str
    sentiment: str
    reply: str = ""
    citations: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    pii_redacted: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SupportAgent:
    def __init__(self, kb: KnowledgeBase, tools: OrderTools, classifier: Classifier | None = None,
                 min_coverage: float = 0.4, auto_reply_confidence: float = 0.7):
        self.kb, self.tools = kb, tools
        self.classifier = classifier or RuleClassifier()
        self.min_coverage = min_coverage
        self.auto_conf = auto_reply_confidence

    # ---------------------------------------------------------------
    def handle(self, t: Ticket) -> Decision:
        text, pii = redact(f"{t.subject}\n{t.body}")
        if looks_like_injection(text):
            tri = self.classifier.classify(text)
            return Decision(t.id, "escalate", tri.intent, "high", tri.sentiment,
                            reasons=["possible prompt injection: no automated action taken"], pii_redacted=pii)

        tri = self.classifier.classify(text)
        d = Decision(t.id, "escalate", tri.intent, tri.priority, tri.sentiment, pii_redacted=pii)

        if tri.intent in ALWAYS_HUMAN:
            d.reasons.append(ALWAYS_HUMAN[tri.intent])
            return d

        order_id = (ORDER_ID.search(t.subject + " " + t.body) or [None])[0]
        if tri.intent in ("order_status", "refund_request") and order_id:
            self._order_flow(t, tri, order_id.upper(), d)
        elif tri.intent == "order_status":
            # No order number: asking for it resolves most of these without a human.
            d.action = "auto_reply"
            d.reply = ("Hi, happy to check that for you. Could you reply with your order number? "
                       "It starts with ORD- and is in your confirmation email.")
            d.reasons.append("order number missing: asked the customer for it")
        else:
            self._knowledge_flow(text, tri, d)
        self._risk_gate(tri, d)
        return d

    # ---------------------------------------------------------------
    def _order_flow(self, t: Ticket, tri: Triage, order_id: str, d: Decision) -> None:
        if tri.intent == "order_status":
            res = self.tools.get_order(order_id, t.customer_email)
            d.tool_calls.append(f"get_order({order_id})")
            if res.ok:
                o = res.data
                d.action = "auto_reply"
                d.reply = (f"Hi, thanks for getting in touch. Your order {o['id']} ({o['item']}) is currently "
                           f"'{o['status']}'. We'll email you as soon as that changes.")
            else:
                d.reasons.append(f"get_order: {res.reason}")
            return
        res = self.tools.refund(order_id, t.customer_email)
        d.tool_calls.append(f"refund({order_id})")
        if res.ok:
            d.action = "auto_reply"
            d.reply = (f"Hi, your refund of {res.data['refunded']} {res.data['currency']} for order {order_id} "
                       f"has been issued. It reaches your original payment method within 5 to 10 business days.")
        elif res.needs_human:
            d.reasons.append(f"refund needs approval: {res.reason}")
        else:
            d.action = "draft_for_review"
            d.reply = f"Hi, we checked order {order_id}: {res.reason}. Let us know if anything looks wrong."
            d.reasons.append(f"refund not issued: {res.reason}")

    @staticmethod
    def question_of(text: str) -> str:
        """Customers wrap questions in context and emotion. Search on the actual question(s),
        plus any codes (error IDs, plan names with digits) from anywhere in the ticket."""
        questions = [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip().endswith("?")]
        codes = re.findall(r"\b[A-Z]{2,}-?\d{2,}\b", text)
        return " ".join(questions + codes) if questions else text

    def _knowledge_flow(self, text: str, tri: Triage, d: Decision) -> None:
        text = self.question_of(text)
        hits = self.kb.search(text, k=3)
        if not hits or hits[0][2] < self.min_coverage:
            cov = hits[0][2] if hits else 0.0
            d.reasons.append(f"no help-centre article covers this question (coverage {cov:.2f})")
            return
        q = set(tokens(text))
        candidates = []
        for p, _score, _cov in hits[:2]:
            for s in re.split(r"(?<=[.!?])\s+", p.text):
                overlap = len(q & set(tokens(s)))
                if overlap:
                    candidates.append((overlap, s.strip(), f"{p.source} > {p.section}"))
        if not candidates:
            d.reasons.append("matching article found but no answering sentence")
            return
        candidates.sort(key=lambda c: -c[0])
        chosen = candidates[:2]
        d.reply = "Hi, thanks for reaching out. " + " ".join(s for _, s, _ in chosen)
        d.citations = sorted({c for _, _, c in chosen})
        d.action = "auto_reply"

    def _risk_gate(self, tri: Triage, d: Decision) -> None:
        if d.action != "auto_reply":
            return
        if tri.sentiment == "negative":
            d.action, _ = "draft_for_review", d.reasons.append("customer is upset: a person should send this")
        elif tri.priority == "urgent":
            d.action, _ = "draft_for_review", d.reasons.append("urgent ticket: a person should confirm")
        elif tri.confidence < self.auto_conf and not d.tool_calls and not d.citations:
            d.action, _ = "draft_for_review", d.reasons.append(f"low triage confidence ({tri.confidence:.2f})")
