# CI/CD change-control evidence RAG (demo)

A small, runnable version of the design "RAG to retrieve audit evidence for the CI/CD change control".
Auditors ask about a deployment, release, ticket or period. The app assembles the evidence chain
(commit → pull request and reviews → pipeline run → tests → scans → artifact → change ticket → deploy log),
runs deterministic control checks, and writes an answer where every statement cites its source record.

**Rules decide pass or fail. The LLM (optional) only explains and cites.** With no LLM configured, a
deterministic template writes the cited answer, so the app runs fully offline with no paid key.

All data is synthetic. Application and people names are generic.

---

## Run it (3 commands)

```bash
pip install -r requirements.txt        # Python 3.10+
python -m rag.ingest                   # builds data/index/ (FAISS + BM25 + evidence graph)
streamlit run app.py                   # opens http://localhost:8501
```

The app also builds the index by itself on first start if you skip step 2.

### Demo logins (demo only, not real security)

| Username | Password | Sees |
|---|---|---|
| `auditor` | `Audit#2026` | All 3 applications, source files, audit log |
| `release_mgr` | `Release#2026` | payments-api, mobile-banking |
| `core_lead` | `Core#2026` | core-ledger |

### Command line (no UI)

```bash
python -m rag.query --user auditor "Which production deployments in Q3 2026 failed a control?"
python scripts/run_sample_questions.py      # runs all sample questions, writes results/
python -m pytest -q                         # 44 automated tests
```

---

## How the code flows

Each file is one stage, named by what it does, with a docstring saying where it sits.

### Ingest path (`python -m rag.ingest`)

| Step | File | What it does | Logical layer |
|---|---|---|---|
| 1 | `rag/sources.py` | Reads each source file into normalized records (id, app, timestamp, join keys, text, data) | 1 Evidence sources → 2 Ingestion |
| 2 | `rag/masking.py` | Masks passwords, keys, tokens, card numbers before anything is stored | 2 Ingestion & classification |
| 3 | `rag/linking.py` | Links records by commit, pipeline run, ticket, version into an evidence graph (SQLite) | 2 → 3 Index (graph) |
| 4 | `rag/chunking.py` | Turns records into searchable chunks, keeps metadata for entitlements and citations | 3 Index |
| 5 | `rag/embeddings.py` | Turns text into vectors (MiniLM, TF-IDF or hashing; switchable) | 3 Index |
| 6 | `rag/index.py` | Stores vectors in FAISS and builds a BM25 keyword index | 3 Index (vector) |
| – | `rag/ingest.py` | Runs steps 1–6 and writes `data/index/ingest_report.json` | orchestrator |

### Query path (`rag/query.py`, called by the app)

| Step | File | What it does | Logical layer |
|---|---|---|---|
| 0 | `rag/auth.py` | Login (salted PBKDF2 hashes) and which apps each user may see | 6 Experience / Security NFR |
| 1 | `rag/question.py` | Parses the question: apps, release, ticket, period, intent, controls (no LLM) | 4 Retrieval |
| 2 | `rag/retrieve.py` | Entitlement filter inside FAISS → vector + BM25 search → rank fusion → rerank | 4 Retrieval (hybrid) |
| 3 | `rag/evidence.py` | Exact evidence chain per deployment from the graph; completeness; branch protection over time | 4 Retrieval (graph) |
| 4 | `rag/checks.py` | Deterministic pass/fail per control | 5 Generation (rules engine) |
| 5 | `rag/answer.py` | Cited answer: template, or LLM if configured (rejected if it cites a missing source) | 5 Generation |
| 6 | `rag/audit_log.py` | Logs every login, question, records used and answer | 7 Governance |
| – | `app.py` | Streamlit UI: login, ask, verdicts, evidence chains, sources, evidence pack, dashboard | 6 Experience |

Settings (paths, policy thresholds, app aliases, retrieval knobs) live in `rag/settings.py`.

---

## Sample data (`data/sources/`, one file per source system)

| File | Pretends to come from | Format |
|---|---|---|
| `source_control__commits.json` | Source control commits | JSON |
| `source_control__pull_requests.json` | Pull requests with reviews | JSON |
| `source_control__branch_protection.json` | Branch protection settings + change history | JSON |
| `cicd__pipeline_runs.json` | CI/CD pipeline runs, stages, gate overrides | JSON |
| `test_runner__test_results.csv` | Automated test results per run | CSV |
| `security_scanner__scan_results.json` | SAST and dependency scans per run | JSON |
| `artifact_repo__artifacts.json` | Artifact repository (version, digest, built-by run) | JSON |
| `itsm__change_tickets.json` | Change tickets, approvals, comments | JSON |
| `prod__deployment.log` | Production deployment log | text log |

12 production deployments in Q3 2026 across `payments-api`, `core-ledger`, `mobile-banking`.
Six exceptions are seeded on purpose (see `tools/make_sample_data.py`):

| Deployment | Seeded exception | Control that catches it |
|---|---|---|
| payments-api 4.3.0 | PR approved by its own author; branch protection lowered to 0 reviewers for 3 days | PEER_REVIEW |
| mobile-banking 2.8.1 | Deployed with no change ticket (pipeline ticket gate skipped) | CHANGE_TICKET, SOD |
| core-ledger 7.1.0 | Critical dependency finding; failed scan overridden by the developer | SECURITY_SCAN |
| core-ledger 7.1.1 | Manual hotfix over SSH, no pipeline run, laptop-built artifact, no ticket | PIPELINE + all others |
| payments-api 4.3.1 | Emergency change approved 7 days after deploy (policy 72h) | CHANGE_TICKET |
| mobile-banking 2.9.0 | Change ticket approved by its own requester | SOD |

Fake secrets are also seeded (a password in a commit message, a key in a log line, a card number in a
ticket comment) to prove masking works.

### Controls (rules engine, `rag/checks.py`)

| Control | Passes when |
|---|---|
| PIPELINE | Deploy method is the pipeline, the run exists, and the deployed digest was built by that run |
| PEER_REVIEW | PR has ≥1 approval from someone other than the author |
| TESTS | Tests for that run passed with 0 failures |
| SECURITY_SCAN | Scans passed with no critical/high findings, and nothing was overridden |
| CHANGE_TICKET | Ticket approved before deploy; emergency: approved within 72h after |
| SOD | Ticket approver is not the requester or the code author |

Missing evidence counts as FAIL.

---

## Sample questions

Run as the user shown. Results from my run are in `results/sample_questions_results.md`.

| User | Question |
|---|---|
| auditor | Show the evidence chain for payments-api release 4.3.0 |
| auditor | Which production deployments in Q3 2026 failed a control? |
| auditor | Were any failed security scans overridden? |
| auditor | Is the deployment population complete? List any deploys with no pipeline record |
| auditor | Which emergency changes were approved late? |
| auditor | Who approved change CHG0010110? |
| auditor | What branch protection settings applied to payments-api in August 2026? |
| auditor | evidence for release 4.2 of the payments app |
| auditor | What happened with the overnight batch failure incident? |
| auditor | Did payments-api 4.2.1 leak any passwords? |
| auditor | Show evidence for payments-api release 9.9.9 |
| release_mgr | Which production deployments in Q3 2026 failed a control? (sees 4 of 6) |
| release_mgr | Show the evidence chain for core-ledger release 7.1.1 (access denied) |
| core_lead | Is the deployment population complete? |

---

## Options

| Setting | How | Default |
|---|---|---|
| Embedder | `python -m rag.ingest --embedder minilm\|tfidf\|hashing` or `RAG_EMBEDDER=...` | `auto`: MiniLM if `sentence-transformers` is installed and the model downloads, else TF-IDF |
| LLM answers | `pip install anthropic`, then `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`, and `RAG_LLM=on` (on automatically when `ANTHROPIC_API_KEY` is set) | off (template) |
| LLM model | `RAG_LLM_MODEL=...` | `claude-opus-5-6` (needs 30-day data retention on your API org); server-side fallback is on if the model declines |
| Turn LLM off | `RAG_LLM=off` | – |

To plug in an enterprise embedding endpoint, add a class with `fit` and `encode` in `rag/embeddings.py`.

## What this demo leaves out

- Login is local and for demo only; production would use enterprise SSO and IAM entitlements.
- Sources are files; production would pull by webhook/API and re-index within an hour.
- FAISS `IndexFlatIP` is exact search, fine for thousands of chunks; large estates would use an IVF/HNSW index or a managed vector store.
- The reranker is a transparent boost (exact IDs, app, record type), not a trained cross-encoder.
- Raw source files shown to the auditor in the app are unmasked (they stand in for the source systems); everything indexed is masked.

## Browser version

`web/index.html` is the same app as a single page that runs in a browser with no install:
same sample files, logins, ingest, hybrid search (TF-IDF + BM25 in JavaScript instead of FAISS), evidence
chains, control checks and cited answers. Open it straight from disk in any browser.

| File | What it is |
|---|---|
| `web/rag_core.js` | The pipeline in JavaScript, section by section matching the Python modules |
| `web/app_ui.js` | The screens (mirrors `app.py`) |
| `web/template.html` | Page layout and styles |
| `tools/build_web.py` | Builds `web/index.html` from the three files above plus the sample data |

Tests: `node tests/web/test_web_core.mjs` (same 14 sample questions) and, after `npm install jsdom@24`,
`node tests/web/test_web_page.cjs web/index.html` (login, ask, tabs, entitlements in a simulated browser).
Results are in `results/`.
