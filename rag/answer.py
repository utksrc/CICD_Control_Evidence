"""Query path, step 5: write the cited answer.

Where it sits: Logical layer 5 (generation). The rules engine (rag/checks.py)
has already decided pass/fail. This module only turns those results and the
retrieved records into readable text where every statement carries a citation
like [3], pointing to a source file, record id and timestamp.

Two writers, same inputs:
  - template (default): deterministic, offline, always available
  - LLM (optional): used if ANTHROPIC_API_KEY is set (or RAG_LLM=on with
    `ant auth login`) and the `anthropic` package is installed. It may only explain and cite; its output is rejected
    (template used instead) if it cites a source number that does not exist.
The verdict table shown in the app always comes from the rules engine, never the LLM.
"""
from __future__ import annotations

import json
import os
import re

ICON = {"PASS": "✅", "FAIL": "❌"}
LLM_MODEL = os.environ.get("RAG_LLM_MODEL", "claude-opus-5-6")


class Citations:
    """Numbers each record the first time it is cited: [1], [2], ..."""

    def __init__(self, store):
        self.store, self.order, self.num = store, [], {}

    def cite(self, *record_ids) -> str:
        out = []
        for rid in record_ids:
            if not rid:
                continue
            if rid not in self.num:
                self.num[rid] = len(self.order) + 1
                self.order.append(rid)
            out.append(f"[{self.num[rid]}]")
        return "".join(dict.fromkeys(out))

    def sources(self) -> list[dict]:
        out = []
        for rid in self.order:
            r = self.store.record(rid) or {}
            out.append({"n": self.num[rid], "record_id": rid, "source_file": r.get("source_file"),
                        "timestamp": r.get("timestamp"), "text": r.get("text", "")})
        return out


# ------------------------------------------------------------------ template writer
def _scope(q, user) -> str:
    apps = ", ".join(q.apps or user.allowed_apps)
    per = f" between {q.period[0]} and {q.period[1]}" if q.period else ""
    return f"{apps}{per}"


def template_answer(q, user, ctx, cites: Citations) -> str:
    lines: list[str] = []
    if ctx.get("denied_apps"):
        lines.append(f"You don't have access to evidence for {', '.join(ctx['denied_apps'])}, "
                     f"so it is not included.")

    if q.intent == "evidence":
        if not ctx["verdicts"]:
            lines.append("Not found: no production deployment in your access matches that release or ticket.")
        for v in ctx["verdicts"]:
            log = (ctx["chains"][v["deploy_id"]]["links"].get("deploy_log") or [{}])[0].get("record_id")
            lines.append(f"**{v['app']} {v['version']}** was deployed to production at {v['deployed_at']} "
                         f"{cites.cite(log)}. Overall result: **{v['overall']}**.")
            for r in v["results"]:
                lines.append(f"- {ICON[r['status']]} {r['control_name']}: {r['reason']} {cites.cite(*r['evidence'])}")

    elif q.intent == "exceptions":
        focus = ctx.get("focus_controls") or []
        failing = ctx["failing"]
        label = f" for {', '.join(focus)}" if focus else ""
        lines.append(f"I checked {len(ctx['verdicts'])} production deployments ({_scope(q, user)}). "
                     f"{len(failing)} failed at least one control{label}.")
        for v in failing:
            bad = [r for r in v["results"] if r["status"] == "FAIL" and (not focus or r["control"] in focus)]
            lines.append(f"- **{v['app']} {v['version']}** ({v['deployed_at'][:10]}): " + "; ".join(
                f"{r['control_name']}: {r['reason']} {cites.cite(*r['evidence'])}" for r in bad))
        if not failing:
            lines.append("No exceptions found in that scope.")

    elif q.intent == "completeness":
        comp = ctx["completeness"]
        rows = comp["deployments"]
        no_run = [r for r in rows if not r["has_pipeline_run"]]
        no_tkt = [r for r in rows if not r["has_ticket"]]
        lines.append(f"The production deploy log has {len(rows)} deployments ({_scope(q, user)}). "
                     f"{len(rows) - len(no_run)} match a pipeline run and {len(rows) - len(no_tkt)} match a "
                     f"change ticket.")
        for r in no_run:
            lines.append(f"- ❌ No pipeline record: {r['app']} {r['version']} deployed by {r['actor']} "
                         f"(method {r['method']}) at {r['deployed_at']} {cites.cite(r['log_record'])}")
        for r in no_tkt:
            lines.append(f"- ❌ No change ticket: {r['app']} {r['version']} at {r['deployed_at']} "
                         f"{cites.cite(r['log_record'])}")
        if comp["orphan_pipeline_runs"]:
            lines.append("- Pipeline runs that deployed to production with no deploy log entry: "
                         + " ".join(cites.cite(x) for x in comp["orphan_pipeline_runs"]))
        else:
            lines.append("- Every pipeline run that deployed to production has a matching deploy log entry.")

    elif q.intent == "config":
        for c in ctx["config"]:
            st = c["at_period_start"].get("settings", {})
            cur = c["current"]
            lines.append(f"**{c['app']}** ({st.get('repository')}, branch main) at the start of the period: "
                         f"required approving reviews {st.get('required_approving_reviews')}, self-approval "
                         f"allowed {st.get('allow_self_approval')}, required checks "
                         f"{', '.join(st.get('required_status_checks', []))} {cites.cite(cur and cur['record_id'])}.")
            if not c["changes"]:
                lines.append("- No changes to these settings in the period.")
            for ch in c["changes"]:
                d = ch["data"]
                weak = d["setting"] in ("required_approving_reviews", "allow_self_approval") and (
                    (d["setting"] == "required_approving_reviews" and d["new"] < d["old"]) or
                    (d["setting"] == "allow_self_approval" and d["new"] is True))
                lines.append(f"- {'⚠️ weakened' if weak else 'changed'}: {d['setting']} {d['old']} → {d['new']} "
                             f"by {d['changed_by']} at {d['changed_at']} ('{d['reason']}') "
                             f"{cites.cite(ch['record_id'])}")

    # Free-text evidence from hybrid search, for every intent
    hits = ctx["hits"]
    if q.intent == "search":
        if not hits:
            lines.append("Not found in the records you can access. I won't guess.")
        else:
            lines.append("These records match your question best:")
    if hits and q.intent == "search":
        for h in hits[:5]:
            lines.append(f"- {h.chunk['text'][:320]} {cites.cite(h.chunk['record_id'])}")
    return "\n".join(lines)


# ------------------------------------------------------------------ optional LLM writer
SYSTEM = ("You explain audit evidence for a bank's CI/CD change-control test. Use ONLY the findings and "
          "sources given. Pass/fail results come from a rules engine: never change, soften or add verdicts. "
          "Every sentence that states a fact must end with the source numbers it relies on, like [2] or [2][5]. "
          "If something is not in the sources, say it was not found. Be brief: at most 8 sentences or bullets.")


def llm_answer(question: str, draft: str, sources: list[dict]) -> str | None:
    """Rewrite the cited draft in plain language with Claude. Returns None on any problem (template is used)."""
    mode = os.environ.get("RAG_LLM", "auto")       # auto: on only if ANTHROPIC_API_KEY is set
    if mode == "off" or (mode == "auto" and not os.environ.get("ANTHROPIC_API_KEY")):
        return None
    try:
        import anthropic
        client = anthropic.Anthropic()
        src = "\n".join(f"[{s['n']}] {s['source_file']} | {s['record_id']} | {s['timestamp']} | {s['text']}"
                        for s in sources)
        resp = client.beta.messages.create(
            model=LLM_MODEL, max_tokens=2000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",   # reroute if the model declines
            output_config={"effort": "low"},
            system=SYSTEM,
            messages=[{"role": "user", "content":
                       f"Question: {question}\n\nRules-engine findings (keep every verdict as is):\n{draft}\n\n"
                       f"Sources:\n{src}"}],
        )
        if resp.stop_reason != "end_turn":
            return None
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception as exc:  # network, auth, package missing: fall back quietly
        print(f"[answer] LLM unavailable ({type(exc).__name__}); using template")
        return None
    # Guardrail: every cited number must exist, and at least one citation must be present.
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", text)}
    if not cited or not cited <= {s["n"] for s in sources}:
        return None
    return text


def write_answer(q, user, ctx, store) -> dict:
    cites = Citations(store)
    draft = template_answer(q, user, ctx, cites)
    # make sure retrieved records are in the source list even when the template didn't cite them
    for h in ctx["hits"][:5]:
        cites.cite(h.chunk["record_id"])
    sources = cites.sources()
    in_text = {int(n) for n in re.findall(r"\[(\d+)\]", draft)}
    for src in sources:
        src["cited"] = src["n"] in in_text      # False = retrieved by search but not needed in the answer
    llm = llm_answer(q.text, draft, sources)
    return {"markdown": llm or draft, "writer": "llm" if llm else "template", "sources": sources,
            "template_markdown": draft}


def to_json(obj) -> str:
    return json.dumps(obj, indent=2, default=str)
