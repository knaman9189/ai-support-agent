"""Help-centre retrieval with grounded, cited answers (BM25, no dependencies)."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

STOP = set("a an the and or of to in on for is are was be by with as at it this that from how what when "
           "where which who do does did can i my we our you your me please hi hello thanks".split())


def stem(t: str) -> str:
    """Small suffix stripper: retries/retry, failed/fail, invitations/invitation."""
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    for suf in ("ing", "ed"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def tokens(text: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z0-9][a-z0-9\-]*", text.lower()):
        if t in STOP:
            continue
        out.append(stem(t))
    return out


@dataclass
class Passage:
    source: str
    section: str
    text: str


class KnowledgeBase:
    def __init__(self, passages: list[Passage]):
        self.passages = passages
        self.tf = [Counter(tokens(f"{p.section} {p.text}")) for p in passages]
        self.df: Counter = Counter()
        for tf in self.tf:
            self.df.update(tf.keys())
        self.avg = sum(sum(t.values()) for t in self.tf) / max(len(self.tf), 1)

    @classmethod
    def from_markdown_dir(cls, folder: str | Path) -> "KnowledgeBase":
        passages = []
        for f in sorted(Path(folder).glob("*.md")):
            section = ""
            for block in re.split(r"\n\s*\n", f.read_text(encoding="utf-8")):
                block = block.strip()
                if block.startswith("#"):
                    section = block.lstrip("#").strip().split("\n")[0]
                    rest = "\n".join(block.split("\n")[1:]).strip()
                    if rest:
                        passages.append(Passage(f.name, section, rest))
                elif block:
                    passages.append(Passage(f.name, section, block))
        return cls(passages)

    def idf(self, t: str) -> float:
        n = len(self.passages)
        return math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))

    def search(self, query: str, k: int = 3) -> list[tuple[Passage, float, float]]:
        """Returns (passage, bm25 score, query coverage) sorted by score."""
        q = set(tokens(query))
        if not q:
            return []
        total_idf = sum(self.idf(t) for t in q) or 1.0
        results = []
        for p, tf in zip(self.passages, self.tf):
            length = sum(tf.values())
            score = sum(self.idf(t) * tf[t] * 2.5 / (tf[t] + 1.5 * (0.25 + 0.75 * length / self.avg))
                        for t in q if t in tf)
            if score > 0:
                coverage = sum(self.idf(t) for t in q if t in tf) / total_idf
                results.append((p, score, coverage))
        return sorted(results, key=lambda x: -x[1])[:k]
