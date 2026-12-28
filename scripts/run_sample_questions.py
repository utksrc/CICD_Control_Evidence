"""Run every sample question as its demo user and write a pass/fail table.

  python scripts/run_sample_questions.py      ->  prints the table and writes results/sample_questions_results.md
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from rag import settings  # noqa: E402
from rag.auth import get_user  # noqa: E402
from rag.ingest import run_ingest  # noqa: E402
from rag.query import answer_question  # noqa: E402
from sample_cases import CASES  # noqa: E402


def main() -> int:
    if not (settings.INDEX_DIR / "vectors.faiss").exists():
        run_ingest(quiet=True)
    rows, n_pass = [], 0
    for i, (user, q, expected, check) in enumerate(CASES, 1):
        r = answer_question(q, get_user(user), log=False)
        ok = bool(check(r))
        n_pass += ok
        rows.append(f"| {i} | {user} | {q} | {expected} | {r['intent']} | {'PASS' if ok else 'FAIL'} |")
    out = ["| # | User | Question | Expected | Intent | Result |", "|---|---|---|---|---|---|", *rows,
           "", f"**{n_pass}/{len(CASES)} passed**"]
    text = "\n".join(out)
    print(text)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "sample_questions_results.md").write_text(text + "\n")
    return 0 if n_pass == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
