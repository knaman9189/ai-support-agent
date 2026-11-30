"""Business tools the agent may call, with guardrails enforced in code (not in the prompt).

The model never gets to decide whether a refund is allowed: the tool checks the order,
the amount and the policy, and anything outside the limits becomes a human decision.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any]
    needs_human: bool = False
    reason: str = ""


@dataclass
class AuditLog:
    entries: list[dict[str, Any]] = field(default_factory=list)

    def record(self, tool: str, args: dict, result: ToolResult) -> None:
        self.entries.append({"ts": round(time.time(), 3), "tool": tool, "args": args,
                             "ok": result.ok, "needs_human": result.needs_human, "reason": result.reason})


class OrderTools:
    """Backed by a JSON file for the demo; swap for your order/billing API."""

    def __init__(self, orders_path: str | Path, auto_refund_limit: float = 50.0, refund_window_days: int = 30,
                 audit: AuditLog | None = None):
        self.orders = {o["id"]: o for o in json.loads(Path(orders_path).read_text())}
        self.limit = auto_refund_limit
        self.window = refund_window_days
        self.audit = audit or AuditLog()
        self.refunds_issued: list[str] = []

    def get_order(self, order_id: str, customer_email: str) -> ToolResult:
        o = self.orders.get(order_id)
        # Ownership check: customers can only see their own orders.
        if not o or o["customer_email"].lower() != customer_email.lower():
            res = ToolResult(False, {}, reason="order not found for this customer")
        else:
            res = ToolResult(True, {k: o[k] for k in ("id", "status", "item", "amount", "currency", "days_ago")})
        self.audit.record("get_order", {"order_id": order_id}, res)
        return res

    def refund(self, order_id: str, customer_email: str) -> ToolResult:
        found = self.get_order(order_id, customer_email)
        if not found.ok:
            res = ToolResult(False, {}, needs_human=True, reason=found.reason)
        else:
            o = self.orders[order_id]
            if o.get("refunded"):
                res = ToolResult(False, {}, reason="order already refunded")
            elif o["days_ago"] > self.window:
                res = ToolResult(False, {}, needs_human=True, reason=f"outside {self.window}-day refund window")
            elif o["amount"] > self.limit:
                res = ToolResult(False, {}, needs_human=True,
                                 reason=f"amount {o['amount']} {o['currency']} above auto-refund limit {self.limit}")
            else:
                o["refunded"] = True  # idempotent: a second call hits "already refunded"
                self.refunds_issued.append(order_id)
                res = ToolResult(True, {"refunded": o["amount"], "currency": o["currency"]})
        self.audit.record("refund", {"order_id": order_id}, res)
        return res
