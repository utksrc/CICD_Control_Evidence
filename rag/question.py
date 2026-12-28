"""Query path, step 1: understand the question (deterministic parser, no LLM).

Where it sits: start of the query path, after login. Pulls out what the
auditor is asking about, so the right evidence can be fetched exactly:
  apps      "payments", "core banking", "mobile app" ...
  versions  "4.3.0" (exact) or "4.3" (all 4.3.x releases)
  tickets   "CHG0010105";  runs  "PL-1105"
  period    "Q3 2026", "August 2026", "in September"
  intent    evidence | exceptions | completeness | config | search
  controls  which controls the question is about ("overridden scans" -> SECURITY_SCAN)
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field

from . import settings

DEFAULT_YEAR = "2026"
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})

CONTROL_WORDS = {
    "PIPELINE": ["manual", "hotfix", "outside the pipeline", "bypass", "ssh", "not through the pipeline",
                 "without a pipeline", "no pipeline"],
    "PEER_REVIEW": ["self-approv", "self approv", "approved their own", "peer review", "reviewer", "review"],
    "TESTS": ["test"],
    "SECURITY_SCAN": ["scan", "vulnerab", "cve", "overrid"],
    "CHANGE_TICKET": ["ticket", "change approval", "unapproved", "emergency", "late approv", "approved late",
                      "cab"],
    "SOD": ["segregation", "sod", "own request", "duties"],
}
INTENT_WORDS = {
    "completeness": ["complete", "completeness", "population", "reconcil", "every deployment", "all deployments "
                     "have", "outside the pipeline", "without a pipeline", "no pipeline record", "bypass"],
    "config": ["branch protection", "protection setting", "required review", "required approv", "settings",
               "configuration", "config"],
    "exceptions": ["exception", r"\bfail(ed|s|ing)?\b", r"\bbreak",  "violat", "issue", "flag", "problem", "overrid", "self-approv",
                   "self approv", "late", "missing", "without a ticket", "no ticket", "no change ticket",
                   "segregation", "which deployments", "any deployment", "list deployments", "manual",
                   "hotfix", "emergency", "pass or fail", "did any"],
    "evidence": ["evidence", "chain", "show me", "pack", "prove", "proof", "trace"],
}


@dataclass
class ParsedQuestion:
    text: str
    apps: list[str] = field(default_factory=list)
    versions: list[str] = field(default_factory=list)
    tickets: list[str] = field(default_factory=list)
    runs: list[str] = field(default_factory=list)
    period: tuple[str, str] | None = None
    intent: str = "search"
    controls: list[str] = field(default_factory=list)


def _period(q: str):
    year = (re.search(r"\b(20\d\d)\b", q) or [None, DEFAULT_YEAR])[1]
    m = re.search(r"\bq([1-4])\b", q)
    if m:
        qn = int(m.group(1))
        start_m, end_m = 3 * qn - 2, 3 * qn
        return (f"{year}-{start_m:02d}-01", f"{year}-{end_m:02d}-{calendar.monthrange(int(year), end_m)[1]:02d}")
    found = [MONTHS[w] for w in re.findall(r"\b([a-z]+)\b", q) if w in MONTHS and w not in ("may",)]
    if found:
        a, b = min(found), max(found)
        return (f"{year}-{a:02d}-01", f"{year}-{b:02d}-{calendar.monthrange(int(year), b)[1]:02d}")
    return None


def parse(question: str) -> ParsedQuestion:
    q = question.lower()
    p = ParsedQuestion(text=question)
    for app, words in settings.APP_ALIASES.items():
        if any(re.search(rf"\b{re.escape(w)}\b", q) for w in words):
            p.apps.append(app)
    p.tickets = [t.upper() for t in re.findall(r"\bchg\d{5,}\b", q)]
    p.runs = [r.upper() for r in re.findall(r"\bpl-\d+\b", q)]
    p.versions = re.findall(r"(?<![\w.])(\d+\.\d+(?:\.\d+)?)(?![\w.])", q)
    p.period = _period(q)
    # word lists are small regular expressions (most are plain substrings)
    p.controls = [c for c, words in CONTROL_WORDS.items() if any(re.search(w, q) for w in words)]

    hits = {i: any(re.search(w, q) for w in words) for i, words in INTENT_WORDS.items()}
    if hits["completeness"]:
        p.intent = "completeness"
    elif hits["config"]:
        p.intent = "config"
    elif (p.versions or p.tickets) and not hits["exceptions"]:
        p.intent = "evidence"
    elif hits["exceptions"] or p.controls:
        p.intent = "exceptions"
    elif hits["evidence"] and (p.apps or p.period):
        p.intent = "exceptions"   # "evidence for core banking in Q3" -> every deployment with its checks
    elif p.apps or p.period:
        p.intent = "exceptions"
    return p
