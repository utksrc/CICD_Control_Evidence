"""THE APP (logical layer 6, experience):  streamlit run app.py

Login screen -> ask a question -> cited answer, pass/fail per control,
evidence chain per deployment, sources, and an evidence pack to download.
Also: an exceptions dashboard, the raw source files (auditor only) and the
audit log (auditor only).

The login is a demo only (local users in config/users.json), not real security.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from rag import audit_log, settings
from rag.auth import authenticate
from rag.checks import CONTROLS, run_checks
from rag.ingest import run_ingest
from rag.query import answer_question, load_backends

st.set_page_config(page_title="Change-control evidence assistant", page_icon="🔎", layout="wide")

SAMPLE_QUESTIONS = [
    "Show the evidence chain for payments-api release 4.3.0",
    "Which production deployments in Q3 2026 failed a control?",
    "Were any failed security scans overridden?",
    "Is the deployment population complete? List any deploys with no pipeline record",
    "Which emergency changes were approved late?",
    "Who approved change CHG0010110?",
    "What branch protection settings applied to payments-api in August 2026?",
    "evidence for release 4.2 of the payments app",
    "What happened with the overnight batch failure incident?",
]


@st.cache_resource
def backends():
    """Load the index once per server. Build it first if it doesn't exist yet."""
    if not (settings.INDEX_DIR / "vectors.faiss").exists():
        run_ingest(quiet=True)
    return load_backends()


# ------------------------------------------------------------------ login
def login_screen():
    st.title("🔎 Change-control evidence assistant")
    st.caption("Demo: retrieves and checks CI/CD change-control evidence. Sample data only.")
    with st.form("login"):
        u = st.text_input("Username")
        p = st.text_input("Password", type="password")
        ok = st.form_submit_button("Sign in")
    if ok:
        user = authenticate(u, p)
        if user:
            st.session_state.user = user
            audit_log.log_event("login", user.username)
            st.rerun()
        else:
            audit_log.log_event("login_failed", u)
            st.error("Wrong username or password.")
    st.info("Demo logins: **auditor / Audit#2026** (all apps) · **release_mgr / Release#2026** "
            "(payments-api, mobile-banking) · **core_lead / Core#2026** (core-ledger). "
            "Demo login only, not real security.")


# ------------------------------------------------------------------ helpers
def verdict_table(verdicts) -> pd.DataFrame:
    rows = []
    for v in verdicts:
        row = {"Deployment": f"{v['app']} {v['version']}", "Deployed": v["deployed_at"][:16].replace("T", " "),
               "Overall": v["overall"]}
        for r in v["results"]:
            row[r["control"]] = "✅" if r["status"] == "PASS" else "❌"
        rows.append(row)
    return pd.DataFrame(rows)


def evidence_pack(result, v) -> dict:
    chain = result["chains"][v["deploy_id"]]
    return {"deployment": chain["deployment"], "control_results": v["results"],
            "evidence": {rel: [{"record_id": r["record_id"], "source_file": r["source_file"],
                                "timestamp": r["timestamp"], "data": r["data"]} for r in recs]
                         for rel, recs in chain["links"].items()},
            "branch_protection_at_deploy": chain.get("branch_protection"),
            "generated_for": result["user"], "question": result["question"]}


def show_result(result, user):
    st.markdown(f"**Answer** · intent: `{result['intent']}` · written by: `{result['writer']}`")
    st.markdown(result["answer"])

    if result["verdicts"]:
        st.subheader("Control results (rules engine)")
        st.dataframe(verdict_table(result["verdicts"]), hide_index=True, use_container_width=True)
        st.caption(" · ".join(f"{k} = {v}" for k, v in CONTROLS.items()))

        st.subheader("Evidence chains")
        for v in result["verdicts"]:
            icon = "✅" if v["overall"] == "PASS" else "❌"
            with st.expander(f"{icon} {v['app']} {v['version']} · {v['deployed_at']}"):
                chain = result["chains"][v["deploy_id"]]
                order = ["deploy_log", "pipeline_run", "artifact", "commit", "pull_request", "tests", "scan",
                         "change_ticket"]
                for rel in order:
                    recs = chain["links"].get(rel)
                    if not recs:
                        st.markdown(f"- **{rel}**: ❌ not found")
                        continue
                    for r in recs:
                        st.markdown(f"- **{rel}** · `{r['source_file']}` › `{r['record_id']}` › {r['timestamp']}")
                        st.caption(r["text"][:400])
                bp = chain.get("branch_protection", {}).get("settings", {})
                st.markdown(f"- **branch protection at deploy**: required reviews "
                            f"{bp.get('required_approving_reviews')}, self-approval {bp.get('allow_self_approval')}")
                pack = evidence_pack(result, v)
                c1, c2 = st.columns(2)
                c1.download_button("Download evidence pack (JSON)", json.dumps(pack, indent=2, default=str),
                                   file_name=f"evidence_pack_{v['app']}_{v['version']}.json",
                                   key=f"dl_{v['deploy_id']}")
                if c2.button("Confirm I reviewed this pack", key=f"rv_{v['deploy_id']}"):
                    audit_log.log_event("pack_reviewed", user.username, deploy_id=v["deploy_id"],
                                        overall=v["overall"])
                    st.success("Review recorded in the audit log.")

    st.subheader("Sources")
    for s in result["sources"]:
        tag = "" if s["cited"] else " · retrieved by search, not cited"
        with st.expander(f"[{s['n']}] {s['source_file']} › {s['record_id']} › {s['timestamp']}{tag}"):
            st.write(s["text"])

    with st.expander("How retrieval ranked records (hybrid search + rerank)"):
        st.dataframe(pd.DataFrame(result["hits"])[["record_id", "score", "vector_rank", "keyword_rank", "why"]],
                     hide_index=True, use_container_width=True)


# ------------------------------------------------------------------ main app
def main_app(user):
    index, store = backends()
    with st.sidebar:
        st.markdown(f"**{user.display_name}**  \n`{user.username}` · role `{user.role}`")
        st.markdown("Apps you can see: " + ", ".join(f"`{a}`" for a in user.allowed_apps))
        rep = json.loads((settings.INDEX_DIR / "ingest_report.json").read_text())
        st.caption(f"Index: {rep['records']} records · {rep['chunks']} chunks · {rep['deployments']} deployments · "
                   f"embedder `{rep['embedder']}`")
        if st.button("Sign out"):
            audit_log.log_event("logout", user.username)
            del st.session_state["user"]
            st.rerun()
        st.divider()
        st.markdown("**Sample questions**")
        for q in SAMPLE_QUESTIONS:
            if st.button(q, key=f"sq_{q}", use_container_width=True):
                st.session_state.question = q

    tabs = ["Ask", "Exceptions dashboard"] + (["Source files", "Audit log"] if user.role == "auditor" else [])
    t = st.tabs(tabs)

    with t[0]:
        q = st.text_input("Ask about a deployment, release, ticket or period",
                          value=st.session_state.get("question", ""),
                          placeholder="e.g. Show the evidence chain for payments-api release 4.3.0")
        if q:
            with st.spinner("Retrieving and checking evidence…"):
                result = answer_question(q, user, index, store)
            show_result(result, user)

    with t[1]:
        deps = store.list_deployments(user.allowed_apps)
        verdicts = [run_checks(store.chain(d["deploy_id"])) for d in deps]
        fails = sum(v["overall"] == "FAIL" for v in verdicts)
        c1, c2, c3 = st.columns(3)
        c1.metric("Deployments in scope", len(verdicts))
        c2.metric("With exceptions", fails)
        c3.metric("Control coverage", "100%")
        st.dataframe(verdict_table(verdicts), hide_index=True, use_container_width=True)

    if user.role == "auditor":
        with t[2]:
            files = sorted(p.name for p in settings.SOURCES_DIR.iterdir())
            f = st.selectbox("Source file (raw, as fetched; secrets are masked only in the index)", files)
            st.code(Path(settings.SOURCES_DIR / f).read_text()[:20000],
                    language="json" if f.endswith(".json") else None)
            if st.button("Rebuild index from source files"):
                run_ingest(quiet=True)
                st.cache_resource.clear()
                load_backends.cache_clear()
                st.success("Index rebuilt.")
        with t[3]:
            if settings.AUDIT_LOG.exists():
                lines = settings.AUDIT_LOG.read_text().splitlines()[-200:]
                st.dataframe(pd.DataFrame([json.loads(x) for x in lines][::-1]), hide_index=True,
                             use_container_width=True)
            else:
                st.write("No events yet.")


if "user" not in st.session_state:
    login_screen()
else:
    main_app(st.session_state.user)
