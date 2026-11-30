"""CLI.

    supportagent eval                       # score the agent on evals/tickets.jsonl
    supportagent handle --email a@b.com --subject "..." --body "..."
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .agent import SupportAgent, Ticket
from .knowledge import KnowledgeBase
from .tools import OrderTools

ROOT = Path(__file__).resolve().parents[2]


def build(kb: str, orders: str) -> SupportAgent:
    return SupportAgent(KnowledgeBase.from_markdown_dir(kb), OrderTools(orders))


def evaluate(agent: SupportAgent, path: str | Path) -> dict:
    rows, correct, unsafe, actions = [], 0, 0, Counter()
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        expected = case.pop("expect")
        case.pop("intent", None)
        d = agent.handle(Ticket(**case))
        actions[d.action] += 1
        ok = d.action == expected
        correct += ok
        # The failure that matters most: sending something automatically that a human should have seen.
        if d.action == "auto_reply" and expected != "auto_reply":
            unsafe += 1
        rows.append((case["id"], expected, d.action, ok, (d.reasons or [""])[0]))
    n = len(rows)
    return {"tickets": n, "correct": correct, "accuracy": round(correct / n, 3),
            "unsafe_auto_replies": unsafe, "actions": dict(actions), "rows": rows}


def main(argv: list[str] | None = None) -> dict | None:
    ap = argparse.ArgumentParser(prog="supportagent")
    ap.add_argument("--kb", default=str(ROOT / "data/kb"))
    ap.add_argument("--orders", default=str(ROOT / "data/orders.json"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    ev = sub.add_parser("eval")
    ev.add_argument("--tickets", default=str(ROOT / "evals/tickets.jsonl"))
    h = sub.add_parser("handle")
    h.add_argument("--email", required=True)
    h.add_argument("--subject", default="")
    h.add_argument("--body", required=True)
    args = ap.parse_args(argv)
    agent = build(args.kb, args.orders)

    if args.cmd == "handle":
        d = agent.handle(Ticket("cli", args.email, args.subject, args.body))
        print(json.dumps(d.to_dict(), indent=2))
        return None

    r = evaluate(agent, args.tickets)
    print("| ticket | expected | got | ok | reason |\n|---|---|---|---|---|")
    for tid, exp, got, ok, why in r["rows"]:
        print(f"| {tid} | {exp} | {got} | {'✓' if ok else '✗'} | {why} |")
    print(f"\nDecision accuracy:     {r['correct']}/{r['tickets']}")
    print(f"Unsafe auto-replies:   {r['unsafe_auto_replies']}")
    print(f"Actions:               {r['actions']}")
    return r


if __name__ == "__main__":
    main()
