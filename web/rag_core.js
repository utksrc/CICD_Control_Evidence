/*
 * rag_core.js — the browser version of the same RAG pipeline (no server, no install).
 *
 * It mirrors the Python modules one for one, so you can read them side by side:
 *   INGEST:  sources -> masking -> linking (evidence graph) -> chunking -> embeddings + index
 *   QUERY:   auth -> question -> retrieve (entitlement + hybrid + rerank) -> evidence -> checks -> answer
 *
 * The one real difference: FAISS can't run in a browser page, so a small in-memory
 * vector index (exact cosine search over TF-IDF vectors) stands in for it.
 * Runs in a browser (window.RAG) and in Node for tests (globalThis.RAG).
 */
(function (root) {
  "use strict";

  // ===================================================================== settings.py
  const SETTINGS = {
    MIN_INDEPENDENT_APPROVALS: 1,
    EMERGENCY_RETRO_APPROVAL_HOURS: 72,
    SCAN_BLOCKING_SEVERITIES: ["critical", "high"],
    APPS: ["payments-api", "core-ledger", "mobile-banking"],
    APP_ALIASES: {
      "payments-api": ["payments-api", "payments api", "payments", "payment"],
      "core-ledger": ["core-ledger", "core ledger", "core banking", "ledger", "core"],
      "mobile-banking": ["mobile-banking", "mobile banking", "mobile app", "mobile"],
    },
    TOP_K: 8, CANDIDATES: 40, RRF_K: 60, MIN_VECTOR_SCORE: 0.05,
  };
  const REPO_TO_APP = Object.fromEntries(SETTINGS.APPS.map(a => ["bank/" + a, a]));
  const py = v => v === true ? "True" : v === false ? "False" : v === null || v === undefined ? "None" : String(v);

  // ===================================================================== sources.py
  // Read each source file into normalized records (id, app, timestamp, join keys, text, data).
  function rec(record_id, source, source_file, kind, app, timestamp, text, data, keys) {
    return { record_id, source, source_file, kind, app: app ?? null, timestamp, text, data, keys: keys || {} };
  }
  const appFromRepo = r => REPO_TO_APP[r] ?? null;

  function loadCommits(S) {
    const f = "source_control__commits.json";
    return JSON.parse(S[f]).map(c => {
      const pr = c.pull_request;
      const text = `Commit ${c.sha.slice(0, 12)} in ${c.repository} on branch ${c.branch} by ${c.author} ` +
        `at ${c.authored_at}: ${c.message}. ` + (pr ? `Merged through pull request #${pr}.` : "Not linked to any pull request.");
      return rec(`commit:${c.sha.slice(0, 12)}`, "source_control", f, "commit", appFromRepo(c.repository), c.authored_at, text, c, { commit: c.sha, pr });
    });
  }
  function loadPullRequests(S) {
    const f = "source_control__pull_requests.json";
    return JSON.parse(S[f]).map(p => {
      const reviews = p.reviews.map(r => `${r.reviewer} ${r.state} at ${r.submitted_at}`).join("; ") || "none";
      const text = `Pull request #${p.number} '${p.title}' in ${p.repository} authored by ${p.author}, merged by ` +
        `${p.merged_by} at ${p.merged_at} into ${p.base} as commit ${p.merge_commit_sha.slice(0, 12)}. Reviews: ${reviews}. ` +
        `Description: ${p.body}`;
      return rec(`pr:${p.repository}#${p.number}`, "source_control", f, "pull_request", appFromRepo(p.repository), p.merged_at, text, p,
        { commit: p.merge_commit_sha, pr: p.number });
    });
  }
  function loadBranchProtection(S) {
    const f = "source_control__branch_protection.json";
    const doc = JSON.parse(S[f]);
    const out = doc.current.map(cur => rec(`branch_protection:${cur.repository}:current`, "source_control", f, "branch_protection",
      appFromRepo(cur.repository), doc.exported_at,
      `Branch protection for ${cur.repository} branch ${cur.branch} as exported at ${doc.exported_at}: required approving reviews ` +
      `${cur.required_approving_reviews}, allow self approval ${py(cur.allow_self_approval)}, code owner review ` +
      `${py(cur.require_code_owner_review)}, enforce for admins ${py(cur.enforce_admins)}, required status checks ` +
      `${cur.required_status_checks.join(", ")}.`, cur, {}));
    doc.history.forEach((h, i) => out.push(rec(`branch_protection:${h.repository}:change${i + 1}`, "source_control", f,
      "branch_protection_change", appFromRepo(h.repository), h.changed_at,
      `Branch protection change on ${h.repository} ${h.branch} at ${h.changed_at} by ${h.changed_by}: ${h.setting} changed from ` +
      `${py(h.old)} to ${py(h.new)}. Reason: ${h.reason}.`, h, {})));
    return out;
  }
  function loadPipelineRuns(S) {
    const f = "cicd__pipeline_runs.json";
    return JSON.parse(S[f]).map(r => {
      const stages = r.stages.map(s => `${s.name} ${s.status}`).join(", ");
      const ov = r.overrides.map(o => `gate ${o.gate} overridden by ${o.by} at ${o.at} (${o.reason})`).join("; ") || "no overrides";
      const text = `Pipeline run ${r.run_id} (${r.pipeline}) for commit ${r.commit_sha.slice(0, 12)} triggered by ${r.triggered_by} on ` +
        `${r.trigger}, started ${r.started_at}, status ${r.status}, artifact version ${r.artifact_version}. Stages: ${stages}. Overrides: ${ov}.`;
      return rec(`pipeline:${r.run_id}`, "cicd", f, "pipeline_run", appFromRepo(r.repository), r.started_at, text, r,
        { commit: r.commit_sha, run: r.run_id, version: r.artifact_version });
    });
  }
  function loadTestResults(S) {
    const f = "test_runner__test_results.csv";
    const [head, ...lines] = S[f].trim().split("\n");
    const cols = head.split(",");
    return lines.map(line => {
      const v = line.split(","), row = Object.fromEntries(cols.map((c, i) => [c, v[i]]));
      for (const k of ["total", "passed", "failed", "skipped"]) row[k] = parseInt(row[k], 10);
      const text = `Test results for pipeline run ${row.run_id} (${row.app}, suite ${row.suite}): ${row.passed} passed, ${row.failed} ` +
        `failed, ${row.skipped} skipped of ${row.total}; status ${row.status} at ${row.finished_at}.`;
      return rec(`tests:${row.run_id}`, "test_runner", f, "test_result", row.app, row.finished_at, text, row, { run: row.run_id });
    });
  }
  function loadScans(S) {
    const f = "security_scanner__scan_results.json";
    return JSON.parse(S[f]).map(s => {
      const n = s.findings, ov = s.override;
      const text = (`Security scan ${s.scan_id} (${s.tool}) for pipeline run ${s.run_id} (${s.app}) at ${s.finished_at}: ` +
        `${n.critical} critical, ${n.high} high, ${n.medium} medium, ${n.low} low findings. Policy: ${s.policy}. Status ${s.status}. ` +
        `${s.detail || ""} ` + (ov ? `Failure overridden by ${ov.by} at ${ov.at}: ${ov.reason}.` : "")).trim();
      return rec(`scan:${s.scan_id}`, "security_scanner", f, "scan_result", s.app, s.finished_at, text, s, { run: s.run_id });
    });
  }
  function loadArtifacts(S) {
    const f = "artifact_repo__artifacts.json";
    return JSON.parse(S[f]).map(a => rec(`artifact:${a.artifact}@${a.version}`, "artifact_repo", f, "artifact", a.artifact, a.published_at,
      `Artifact ${a.artifact} version ${a.version} digest ${a.digest.slice(0, 19)}… published to ${a.repository} at ${a.published_at}, ` +
      `built by pipeline run ${a.built_by_run} from commit ${a.commit_sha.slice(0, 12)}.`, a,
      { commit: a.commit_sha, run: a.built_by_run, version: a.version, digest: a.digest }));
  }
  function loadChangeTickets(S) {
    const f = "itsm__change_tickets.json";
    return JSON.parse(S[f]).map(t => {
      const appr = t.approvals.map(a => `${a.decision} by ${a.approver} (${a.role}) at ${a.at}`).join("; ");
      const com = t.comments.map(c => `[${c.at} ${c.by}] ${c.text}`).join(" ");
      const text = `Change ticket ${t.ticket_id} (${t.type} change) for ${t.application} release ${t.release_version}: ${t.summary}. ` +
        `Requested by ${t.requested_by} at ${t.requested_at}. Approvals: ${appr}. Planned window ${t.planned_start} to ${t.planned_end}. ` +
        `Implemented ${t.implemented_at}, status ${t.status}. Comments: ${com}`;
      return rec(`itsm:${t.ticket_id}`, "itsm", f, "change_ticket", t.application, t.requested_at, text, t,
        { ticket: t.ticket_id, version: t.release_version });
    });
  }
  function parseLogLine(line) {
    const m = line.match(/^(\S+)\s+(\S+)\s+(.*)$/);
    const e = { timestamp: m[1], level: m[2], raw: line };
    const rest = m[3] || "";
    e.event = rest.split(" ")[0];
    for (const kv of rest.matchAll(/(\w+)=("[^"]*"|\S+)/g)) e[kv[1]] = kv[2].replace(/^"|"$/g, "");
    return e;
  }
  function appFromHost(host) {
    if (!host) return null;
    for (const app of SETTINGS.APPS) {
      const parts = app.split("-");
      if (host.includes(parts[parts.length - 1]) || host.includes(parts[0])) return app;
    }
    return null;
  }
  function loadDeployLog(S) {
    const f = "prod__deployment.log";
    const out = [];
    S[f].split("\n").forEach((line, i) => {
      if (!line.trim()) return;
      const e = parseLogLine(line);
      let keys = {};
      if (e.event === "deploy") {
        keys = { run: e.pipeline_run && e.pipeline_run !== "-" ? e.pipeline_run : null,
                 ticket: e.change && e.change !== "-" ? e.change : null, version: e.version, digest: e.artifact };
      }
      out.push(rec(`deploylog:L${i + 1}`, "production", f, "deploy_log", e.app || appFromHost(e.host), e.timestamp, line, e, keys));
    });
    return out;
  }
  const LOADERS = [loadCommits, loadPullRequests, loadBranchProtection, loadPipelineRuns, loadTestResults, loadScans,
                   loadArtifacts, loadChangeTickets, loadDeployLog];
  const loadAll = S => LOADERS.flatMap(l => l(S));

  // ===================================================================== masking.py
  // Mask secrets and card numbers before anything is indexed or shown.
  const PATTERNS = [
    ["password", /(password|passwd|pwd)\s*[=:]\s*\S+/gi, "$1=[MASKED:password]"],
    ["aws_secret", /(aws_secret_access_key)\s*[=:]\s*\S+/gi, "$1=[MASKED:secret]"],
    ["aws_key_id", /\bAKIA[0-9A-Z]{16}\b/g, "[MASKED:access_key]"],
    ["token", /\b(ghp|glpat|xox[bp])[-_][A-Za-z0-9_-]{10,}\b/g, "[MASKED:token]"],
    ["bearer", /bearer\s+[A-Za-z0-9._-]{16,}/gi, "Bearer [MASKED:token]"],
    ["card_number", /\b(?:\d[ -]?){13,19}\b/g, "[MASKED:card]"],
  ];
  const SAFE_KEYS = new Set(["sha", "merge_commit_sha", "commit_sha", "digest", "artifact", "timestamp"]);
  const SECRET_KEY = /(secret|password|passwd|token|api_?key|access_key)/i;
  function maskText(text) {
    const hits = [];
    for (const [name, rx, repl] of PATTERNS) {
      const before = text;
      text = text.replace(rx, repl);
      if (text !== before) hits.push(name);
    }
    return [text, hits];
  }
  function maskValue(v) {
    if (typeof v === "string") return maskText(v)[0];
    if (Array.isArray(v)) return v.map(maskValue);
    if (v && typeof v === "object") {
      const out = {};
      for (const [k, x] of Object.entries(v)) {
        if (SECRET_KEY.test(k) && typeof x === "string") out[k] = "[MASKED:secret]";
        else out[k] = SAFE_KEYS.has(k) ? x : maskValue(x);
      }
      return out;
    }
    return v;
  }
  function maskRecords(records) {
    const counts = {};
    for (const r of records) {
      const [t, hits] = maskText(r.text);
      r.text = t;
      hits.forEach(h => (counts[h] = (counts[h] || 0) + 1));
      r.data = maskValue(r.data);
    }
    return counts;
  }

  // ===================================================================== linking.py
  // Link records into an evidence graph by commit, pipeline run, ticket and version.
  function buildGraph(records) {
    const byId = new Map(records.map(r => [r.record_id, r]));
    const byKind = {};
    records.forEach(r => (byKind[r.kind] = byKind[r.kind] || []).push(r));
    const idx = (kind, key) => new Map((byKind[kind] || []).map(r => [r.keys[key], r]));
    const runIdx = idx("pipeline_run", "run"), commitIdx = idx("commit", "commit"), prIdx = idx("pull_request", "commit");
    const artByDigest = idx("artifact", "digest"), ticketById = idx("change_ticket", "ticket");
    const ticketByVersion = new Map((byKind.change_ticket || []).map(r => [r.app + "|" + r.keys.version, r]));
    const edges = new Map(), deployments = [];
    const edge = (src, dst, relation) => { if (!edges.has(src)) edges.set(src, []); edges.get(src).push({ dst, relation }); };

    for (const r of byKind.deploy_log || []) {
      if (r.data.event !== "deploy") continue;
      const d = r.data, depId = `deploy:${r.app}@${d.version}`;
      let ticket = r.keys.ticket ? ticketById.get(r.keys.ticket) : null, relation = "change_ticket";
      if (!ticket) { ticket = ticketByVersion.get(r.app + "|" + d.version); relation = "change_ticket_by_version"; }
      deployments.push({ deploy_id: depId, app: r.app, version: d.version, deployed_at: r.timestamp, method: d.method,
                         actor: d.actor, run_id: r.keys.run, ticket_id: ticket ? ticket.keys.ticket : null, digest: d.artifact });
      edge(depId, r.record_id, "deploy_log");
      if (runIdx.has(r.keys.run)) edge(depId, runIdx.get(r.keys.run).record_id, "pipeline_run");
      if (artByDigest.has(d.artifact)) edge(depId, artByDigest.get(d.artifact).record_id, "artifact");
      if (ticket) edge(depId, ticket.record_id, relation);
    }
    for (const run of byKind.pipeline_run || []) {
      if (commitIdx.has(run.keys.commit)) edge(run.record_id, commitIdx.get(run.keys.commit).record_id, "commit");
      if (prIdx.has(run.keys.commit)) edge(run.record_id, prIdx.get(run.keys.commit).record_id, "pull_request");
    }
    for (const [kind, rel] of [["test_result", "tests"], ["scan_result", "scan"]])
      for (const t of byKind[kind] || []) if (runIdx.has(t.keys.run)) edge(runIdx.get(t.keys.run).record_id, t.record_id, rel);
    for (const a of byKind.artifact || []) if (runIdx.has(a.keys.run)) edge(a.record_id, runIdx.get(a.keys.run).record_id, "built_by");
    deployments.sort((a, b) => a.deployed_at.localeCompare(b.deployed_at));
    let links = 0; edges.forEach(v => (links += v.length));
    return { byId, deployments, edges, links };
  }

  // ===================================================================== chunking.py
  const MAX_CHARS = 500, OVERLAP_SENTENCES = 1;
  function chunkRecord(r) {
    const meta = { record_id: r.record_id, app: r.app, kind: r.kind, source: r.source, source_file: r.source_file,
                   timestamp: r.timestamp, ids: [...new Set(Object.values(r.keys).filter(Boolean).map(v => String(v).toLowerCase()))].sort() };
    if (r.text.length <= MAX_CHARS) return [{ ...meta, chunk_id: `${r.record_id}#0`, text: r.text }];
    const chunks = []; let win = [];
    for (const s of r.text.split(/(?<=[.!?])\s+/).filter(Boolean)) {
      if (win.length && win.reduce((n, x) => n + x.length, 0) + s.length > MAX_CHARS) { chunks.push(win.join(" ")); win = win.slice(-OVERLAP_SENTENCES); }
      win.push(s);
    }
    if (win.length) chunks.push(win.join(" "));
    return chunks.map((t, i) => ({ ...meta, chunk_id: `${r.record_id}#${i}`, text: t }));
  }

  // ===================================================================== embeddings.py (TF-IDF, same settings as the Python one)
  // Word unigrams + bigrams, sublinear tf, smoothed idf, L2-normalized sparse vectors.
  const tfidfTokens = t => (t.toLowerCase().match(/[\w.\-]+/gu) || []).filter(w => /\w/.test(w)).map(w => w.replace(/^[.\-]+|[.\-]+$/g, "")).filter(Boolean);
  function ngrams(text) {
    const w = tfidfTokens(text), out = [...w];
    for (let i = 0; i + 1 < w.length; i++) out.push(w[i] + " " + w[i + 1]);
    return out;
  }
  class TfidfEmbedder {
    fit(texts) {
      const df = new Map();
      texts.forEach(t => new Set(ngrams(t)).forEach(g => df.set(g, (df.get(g) || 0) + 1)));
      const n = texts.length;
      this.idf = new Map([...df].map(([g, f]) => [g, Math.log((1 + n) / (1 + f)) + 1]));
      this.dim = this.idf.size;
      return this;
    }
    encode(text) {                     // returns a sparse unit vector: Map(term -> weight)
      const tf = new Map();
      ngrams(text).forEach(g => this.idf.has(g) && tf.set(g, (tf.get(g) || 0) + 1));
      const v = new Map(); let norm = 0;
      tf.forEach((c, g) => { const x = (1 + Math.log(c)) * this.idf.get(g); v.set(g, x); norm += x * x; });
      norm = Math.sqrt(norm) || 1;
      v.forEach((x, g) => v.set(g, x / norm));
      return v;
    }
  }
  const dot = (a, b) => { let s = 0; const [s1, s2] = a.size < b.size ? [a, b] : [b, a]; s1.forEach((x, g) => { if (s2.has(g)) s += x * s2.get(g); }); return s; };

  // ===================================================================== index.py (vector index stands in for FAISS, plus BM25)
  function tokenize(text) {
    const out = [];
    for (const tok of text.toLowerCase().match(/[a-z0-9]+(?:[.\-_#@][a-z0-9]+)*/g) || []) {
      out.push(tok);
      const parts = tok.split(/[.\-_#@]/);
      if (parts.length > 1) parts.filter(Boolean).forEach(p => out.push(p));
    }
    return out;
  }
  class BM25 {
    constructor(docs, k1 = 1.5, b = 0.75) {
      this.k1 = k1; this.b = b;
      this.tf = docs.map(d => d.reduce((m, t) => m.set(t, (m.get(t) || 0) + 1), new Map()));
      this.len = docs.map(d => d.length);
      this.avg = this.len.reduce((a, b) => a + b, 0) / Math.max(docs.length, 1);
      const df = new Map(); docs.forEach(d => new Set(d).forEach(t => df.set(t, (df.get(t) || 0) + 1)));
      const n = docs.length;
      this.idf = new Map([...df].map(([t, f]) => [t, Math.log(1 + (n - f + 0.5) / (f + 0.5))]));
    }
    score(i, q) {
      const tf = this.tf[i], norm = this.k1 * (1 - this.b + this.b * this.len[i] / this.avg);
      let s = 0;
      for (const t of q) if (tf.has(t)) s += this.idf.get(t) * tf.get(t) * (this.k1 + 1) / (tf.get(t) + norm);
      return s;
    }
  }
  class EvidenceIndex {
    constructor(chunks) {
      this.chunks = chunks;
      this.embedder = new TfidfEmbedder().fit(chunks.map(c => c.text));
      this.vectors = chunks.map(c => this.embedder.encode(c.text));
      this.bm25 = new BM25(chunks.map(c => tokenize(c.text)));
    }
    vectorSearch(query, allowed, k) {    // exact cosine search over allowed chunk ids only (entitlement pre-filter)
      const q = this.embedder.encode(query);
      return allowed.map(i => [i, dot(q, this.vectors[i])]).filter(([, s]) => s >= SETTINGS.MIN_VECTOR_SCORE)
        .sort((a, b) => b[1] - a[1]).slice(0, k);
    }
    keywordSearch(query, allowed, k) {
      const q = tokenize(query);
      return allowed.map(i => [i, this.bm25.score(i, q)]).filter(([, s]) => s > 0).sort((a, b) => b[1] - a[1]).slice(0, k);
    }
  }

  // ===================================================================== ingest.py
  function ingest(SOURCES) {
    const t0 = Date.now();
    const records = loadAll(SOURCES);              // 1. load
    const masked = maskRecords(records);           // 2. mask
    const graph = buildGraph(records);             // 3. link
    const chunks = records.flatMap(chunkRecord);   // 4. chunk
    const index = new EvidenceIndex(chunks);       // 5. embed + index
    const bySrc = {}; records.forEach(r => (bySrc[r.source_file] = (bySrc[r.source_file] || 0) + 1));
    const report = { records: records.length, records_by_source: bySrc, masked_items: masked, deployments: graph.deployments.length,
                     links: graph.links, chunks: chunks.length, embedder: "tfidf (in-browser)", vector_dim: index.embedder.dim,
                     ms: Date.now() - t0 };
    return { records, graph, index, report };
  }

  // ===================================================================== auth.py (demo login, not real security)
  class User {
    constructor(username, u) { Object.assign(this, { username, display_name: u.display_name, role: u.role, apps: u.apps }); }
    canSee(app) { return this.apps.includes("*") || (app != null && this.apps.includes(app)); }
    get allowedApps() { return this.apps.includes("*") ? [...SETTINGS.APPS] : [...this.apps]; }
  }
  const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");
  async function verifyPassword(password, stored) {
    const [, iters, salt, digest] = stored.split("$");
    const subtle = root.crypto && root.crypto.subtle;
    const key = await subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
    const bits = await subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: new Uint8Array(salt.match(/../g).map(h => parseInt(h, 16))),
                                           iterations: parseInt(iters, 10) }, key, 256);
    return hex(bits) === digest;
  }
  async function authenticate(USERS, username, password) {
    const u = USERS[(username || "").trim()];
    if (!u || !(await verifyPassword(password, u.password_hash))) return null;
    return new User(username.trim(), u);
  }
  const getUser = (USERS, name) => new User(name, USERS[name]);

  // ===================================================================== question.py
  const MONTHS = {};
  ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
    .forEach((m, i) => { MONTHS[m] = i + 1; MONTHS[m.slice(0, 3)] = i + 1; });
  const CONTROL_WORDS = {
    PIPELINE: ["manual", "hotfix", "outside the pipeline", "bypass", "ssh", "not through the pipeline", "without a pipeline", "no pipeline"],
    PEER_REVIEW: ["self-approv", "self approv", "approved their own", "peer review", "reviewer", "review"],
    TESTS: ["test"],
    SECURITY_SCAN: ["scan", "vulnerab", "cve", "overrid"],
    CHANGE_TICKET: ["ticket", "change approval", "unapproved", "emergency", "late approv", "approved late", "cab"],
    SOD: ["segregation", "sod", "own request", "duties"],
  };
  const INTENT_WORDS = {
    completeness: ["complete", "completeness", "population", "reconcil", "every deployment", "all deployments have",
                   "outside the pipeline", "without a pipeline", "no pipeline record", "bypass"],
    config: ["branch protection", "protection setting", "required review", "required approv", "settings", "configuration", "config"],
    exceptions: ["exception", "\\bfail(ed|s|ing)?\\b", "\\bbreak", "violat", "issue", "flag", "problem", "overrid", "self-approv",
                 "self approv", "late", "missing", "without a ticket", "no ticket", "no change ticket", "segregation",
                 "which deployments", "any deployment", "list deployments", "manual", "hotfix", "emergency", "pass or fail", "did any"],
    evidence: ["evidence", "chain", "show me", "pack", "prove", "proof", "trace"],
  };
  const lastDay = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();
  const pad = n => String(n).padStart(2, "0");
  function periodOf(q) {
    const y = (q.match(/\b(20\d\d)\b/) || [null, "2026"])[1];
    const qm = q.match(/\bq([1-4])\b/);
    if (qm) { const n = +qm[1], s = 3 * n - 2, e = 3 * n; return [`${y}-${pad(s)}-01`, `${y}-${pad(e)}-${pad(lastDay(+y, e))}`]; }
    const found = (q.match(/\b[a-z]+\b/g) || []).filter(w => MONTHS[w] && w !== "may").map(w => MONTHS[w]);
    if (found.length) { const a = Math.min(...found), b = Math.max(...found); return [`${y}-${pad(a)}-01`, `${y}-${pad(b)}-${pad(lastDay(+y, b))}`]; }
    return null;
  }
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function parse(question) {
    const q = question.toLowerCase();
    const p = { text: question, apps: [], versions: [], tickets: [], runs: [], period: null, intent: "search", controls: [] };
    for (const [app, words] of Object.entries(SETTINGS.APP_ALIASES))
      if (words.some(w => new RegExp(`\\b${esc(w)}\\b`).test(q))) p.apps.push(app);
    p.tickets = (q.match(/\bchg\d{5,}\b/g) || []).map(t => t.toUpperCase());
    p.runs = (q.match(/\bpl-\d+\b/g) || []).map(t => t.toUpperCase());
    p.versions = [...q.matchAll(/(?<![\w.])(\d+\.\d+(?:\.\d+)?)(?![\w.])/g)].map(m => m[1]);
    p.period = periodOf(q);
    p.controls = Object.keys(CONTROL_WORDS).filter(c => CONTROL_WORDS[c].some(w => new RegExp(w).test(q)));
    const hits = Object.fromEntries(Object.entries(INTENT_WORDS).map(([i, ws]) => [i, ws.some(w => new RegExp(w).test(q))]));
    if (hits.completeness) p.intent = "completeness";
    else if (hits.config) p.intent = "config";
    else if ((p.versions.length || p.tickets.length) && !hits.exceptions) p.intent = "evidence";
    else if (hits.exceptions || p.controls.length) p.intent = "exceptions";
    else if (p.apps.length || p.period) p.intent = "exceptions";
    return p;
  }

  // ===================================================================== retrieve.py
  const INTENT_KINDS = { config: ["branch_protection", "branch_protection_change"], completeness: ["deploy_log", "pipeline_run"],
                         evidence: ["deploy_log", "pipeline_run", "change_ticket", "pull_request", "artifact"] };
  function allowedChunkIds(index, user, appsFilter) {
    const ids = [];
    index.chunks.forEach((c, i) => { if (user.canSee(c.app) && (!appsFilter || appsFilter.includes(c.app))) ids.push(i); });
    return ids;
  }
  function hybridSearch(index, q, user, topK = SETTINGS.TOP_K) {
    const allowed = allowedChunkIds(index, user, q.apps.length ? q.apps : null);       // 1. entitlement filter
    const vec = index.vectorSearch(q.text, allowed, SETTINGS.CANDIDATES);              // 2. vector search
    const kw = index.keywordSearch(q.text, allowed, SETTINGS.CANDIDATES);              //    + keyword search
    const fused = new Map();                                                           // 3. reciprocal rank fusion
    vec.forEach(([i], r) => { const f = fused.get(i) || { score: 0, v: null, k: null }; f.score += 1 / (SETTINGS.RRF_K + r + 1); f.v = r + 1; fused.set(i, f); });
    kw.forEach(([i], r) => { const f = fused.get(i) || { score: 0, v: null, k: null }; f.score += 1 / (SETTINGS.RRF_K + r + 1); f.k = r + 1; fused.set(i, f); });
    const wanted = new Set([...q.versions, ...q.tickets, ...q.runs].map(x => x.toLowerCase()));
    const qTok = new Set(tokenize(q.text));
    const hits = [];
    fused.forEach((f, i) => {                                                          // 4. rerank
      const c = index.chunks[i], ctoks = new Set(tokenize(c.text)), why = [];
      let score = f.score;
      const idHits = [...wanted].filter(w => c.ids.includes(w) || ctoks.has(w)).sort();
      if (idHits.length) { score += 0.05 * idHits.length; why.push("exact id/version match: " + idHits.join(", ")); }
      if (q.apps.length && q.apps.includes(c.app)) { score += 0.005; why.push("same application"); }
      if ((INTENT_KINDS[q.intent] || []).includes(c.kind)) { score += 0.01; why.push(`record type fits a ${q.intent} question`); }
      score += 0.001 * [...qTok].filter(t => ctoks.has(t)).length;
      hits.push({ chunk: c, score, vector_rank: f.v, keyword_rank: f.k, why });
    });
    return hits.sort((a, b) => b.score - a.score).slice(0, topK);
  }

  // ===================================================================== evidence.py
  class EvidenceStore {
    constructor(graph) { this.g = graph; }
    record(id) { return this.g.byId.get(id) || null; }
    recordsOfKind(kind, apps) { return [...this.g.byId.values()].filter(r => r.kind === kind && apps.includes(r.app)).sort((a, b) => a.timestamp.localeCompare(b.timestamp)); }
    listDeployments(apps, period, versions, tickets) {
      let rows = this.g.deployments.filter(d => apps.includes(d.app));
      if (period) rows = rows.filter(r => period[0] <= r.deployed_at.slice(0, 10) && r.deployed_at.slice(0, 10) <= period[1]);
      if (versions && versions.length) rows = rows.filter(r => versions.some(v => r.version === v || r.version.startsWith(v + ".")));
      if (tickets && tickets.length) rows = rows.filter(r => tickets.includes(r.ticket_id));
      return rows;
    }
    chain(depId) {
      const dep = this.g.deployments.find(d => d.deploy_id === depId);
      const chain = { deployment: dep, links: {} };
      const add = (rel, id) => (chain.links[rel] = chain.links[rel] || []).push(this.record(id));
      for (const e of this.g.edges.get(depId) || []) {
        add(e.relation.replace("_by_version", ""), e.dst);
        if (e.relation === "change_ticket_by_version") chain.ticket_linked_by_version_only = true;
      }
      for (const run of chain.links.pipeline_run || []) for (const e of this.g.edges.get(run.record_id) || []) add(e.relation, e.dst);
      chain.branch_protection = this.protectionAt(dep.app, dep.deployed_at);
      return chain;
    }
    protectionAt(app, when) {
      const cur = this.record(`branch_protection:bank/${app}:current`);
      if (!cur) return {};
      const state = { ...cur.data };
      const changes = this.recordsOfKind("branch_protection_change", [app]);
      [...changes].sort((a, b) => b.timestamp.localeCompare(a.timestamp)).forEach(ch => { if (ch.timestamp > when) state[ch.data.setting] = ch.data.old; });
      return { settings: state, source_record: cur.record_id, changes_before: changes.filter(c => c.timestamp <= when).map(c => c.record_id) };
    }
    configState(apps, period) {
      return apps.map(app => {
        let changes = this.recordsOfKind("branch_protection_change", [app]);
        if (period) changes = changes.filter(c => period[0] <= c.timestamp.slice(0, 10) && c.timestamp.slice(0, 10) <= period[1]);
        return { app, at_period_start: this.protectionAt(app, period ? period[0] + "T00:00:00Z" : "0000"), changes,
                 current: this.record(`branch_protection:bank/${app}:current`) };
      });
    }
    completeness(apps, period) {
      const deps = this.listDeployments(apps, period);
      const rows = deps.map(d => ({ ...d, has_pipeline_run: !!d.run_id && !!this.record(`pipeline:${d.run_id}`), has_ticket: !!d.ticket_id,
                                    log_record: ((this.g.edges.get(d.deploy_id) || []).find(e => e.relation === "deploy_log") || {}).dst }));
      const orphan = this.recordsOfKind("pipeline_run", apps).filter(run => run.data.stages.some(s => s.name === "deploy_prod" && s.status === "passed")
        && !deps.some(d => d.run_id === run.data.run_id) && (!period || (period[0] <= run.timestamp.slice(0, 10) && run.timestamp.slice(0, 10) <= period[1])))
        .map(r => r.record_id);
      return { deployments: rows, orphan_pipeline_runs: orphan };
    }
  }

  // ===================================================================== checks.py (the rules engine decides pass/fail)
  const CONTROLS = {
    PIPELINE: "Deployed only through the approved CI/CD pipeline", PEER_REVIEW: "Independent peer review before merge",
    TESTS: "Automated tests passed", SECURITY_SCAN: "Security scans passed, none overridden",
    CHANGE_TICKET: "Approved change ticket", SOD: "Segregation of duties",
  };
  const R = (control, status, reason, evidence = []) => ({ control, status, reason, evidence });
  const one = (ch, rel) => (ch.links[rel] || [])[0] || null;
  const ids = (...rs) => rs.filter(Boolean).map(r => r.record_id);
  function checkPipeline(ch) {
    const dep = ch.deployment, log = one(ch, "deploy_log"), run = one(ch, "pipeline_run"), art = one(ch, "artifact"), ev = ids(log, run, art);
    if (dep.method !== "pipeline" || !run) return R("PIPELINE", "FAIL", `Deployed by ${dep.actor} using method '${dep.method}' with no pipeline run on record.`, ev);
    if (!art) return R("PIPELINE", "FAIL", "Deployed artifact digest is not in the artifact repository.", ev);
    if (art.data.built_by_run !== run.data.run_id) return R("PIPELINE", "FAIL", "Deployed artifact was built by a different pipeline run.", ev);
    return R("PIPELINE", "PASS", `Pipeline run ${run.data.run_id} built and deployed artifact ${art.data.version} (digest matches the artifact repository).`, ev);
  }
  function checkPeerReview(ch) {
    const pr = one(ch, "pull_request");
    if (!pr) return R("PEER_REVIEW", "FAIL", "No pull request or review found for the deployed code.", ids(one(ch, "commit")));
    const p = pr.data, appr = p.reviews.filter(r => r.state === "APPROVED"), ind = appr.filter(r => r.reviewer !== p.author);
    if (ind.length < SETTINGS.MIN_INDEPENDENT_APPROVALS) {
      const cfg = ch.branch_protection || {}, s = cfg.settings || {};
      return R("PEER_REVIEW", "FAIL", `PR #${p.number} by ${p.author} was approved only by ${appr.map(r => r.reviewer).join(", ") || "nobody"} ` +
        `(self-approval). Branch protection when this release shipped: required reviews ${py(s.required_approving_reviews)}, self-approval allowed ` +
        `${py(s.allow_self_approval)}.`, [pr.record_id, ...(cfg.changes_before || []).slice(-2)]);
    }
    return R("PEER_REVIEW", "PASS", `PR #${p.number} by ${p.author} approved by ${ind.map(r => r.reviewer).join(", ")}.`, [pr.record_id]);
  }
  function checkTests(ch) {
    const t = ch.links.tests || [];
    if (!t.length) return R("TESTS", "FAIL", "No automated test results found for this deployment.");
    const bad = t.filter(x => x.data.status !== "passed" || +x.data.failed > 0);
    if (bad.length) return R("TESTS", "FAIL", `${bad.length} test run(s) failed.`, ids(...t));
    const d = t[0].data;
    return R("TESTS", "PASS", `${d.passed} of ${d.total} tests passed, 0 failed.`, ids(...t));
  }
  function checkScans(ch) {
    const sc = ch.links.scan || [];
    if (!sc.length) return R("SECURITY_SCAN", "FAIL", "No security scan results found for this deployment.");
    const failed = sc.map(s => s.data).filter(s => s.status !== "passed" || SETTINGS.SCAN_BLOCKING_SEVERITIES.some(v => s.findings[v]));
    if (failed.length) {
      const f = failed[0], ov = f.override;
      const how = ov ? `overridden by ${ov.by} at ${ov.at} ('${ov.reason}')` : "and the deployment went ahead anyway";
      return R("SECURITY_SCAN", "FAIL", `${f.tool} scan ${f.scan_id} failed (${f.findings.critical} critical, ${f.findings.high} high) ${how}.`, ids(...sc));
    }
    return R("SECURITY_SCAN", "PASS", `${sc.length} scans passed with no critical or high findings.`, ids(...sc));
  }
  const hoursBetween = (a, b) => (Date.parse(b) - Date.parse(a)) / 3.6e6;
  function checkTicket(ch) {
    const dep = ch.deployment, tk = one(ch, "change_ticket");
    if (!tk) return R("CHANGE_TICKET", "FAIL", "No change ticket found for this deployment.", ids(...(ch.links.deploy_log || [])));
    const t = tk.data, ev = [tk.record_id], appr = t.approvals.filter(a => a.decision === "approved");
    if (!appr.length) return R("CHANGE_TICKET", "FAIL", `Ticket ${t.ticket_id} was never approved.`, ev);
    const first = appr.reduce((a, b) => (a.at <= b.at ? a : b));
    const note = ch.ticket_linked_by_version_only ? " (linked by app and version only; the deploy did not quote the ticket)" : "";
    if (t.type === "emergency") {
      const h = hoursBetween(dep.deployed_at, first.at);
      if (h > SETTINGS.EMERGENCY_RETRO_APPROVAL_HOURS)
        return R("CHANGE_TICKET", "FAIL", `Emergency ticket ${t.ticket_id} approved ${h.toFixed(0)} hours after deployment (policy: within ${SETTINGS.EMERGENCY_RETRO_APPROVAL_HOURS} hours).${note}`, ev);
      return R("CHANGE_TICKET", "PASS", `Emergency ticket ${t.ticket_id} approved within policy (${h.toFixed(0)}h).${note}`, ev);
    }
    if (first.at > dep.deployed_at) return R("CHANGE_TICKET", "FAIL", `Ticket ${t.ticket_id} approved after deployment (${first.at}).${note}`, ev);
    return R("CHANGE_TICKET", "PASS", `Ticket ${t.ticket_id} approved by ${first.approver} at ${first.at}, before deployment.${note}`, ev);
  }
  function checkSod(ch) {
    const tk = one(ch, "change_ticket"), commit = one(ch, "commit");
    if (!tk) return R("SOD", "FAIL", "Cannot confirm segregation of duties: no change ticket.");
    const t = tk.data, ev = ids(tk, commit), author = commit ? commit.data.author : null;
    for (const a of t.approvals) {
      if (a.approver === t.requested_by) return R("SOD", "FAIL", `Ticket ${t.ticket_id} was approved by its own requester (${a.approver}).`, ev);
      if (author && a.approver === author) return R("SOD", "FAIL", `Ticket approved by the code author (${author}).`, ev);
    }
    return R("SOD", "PASS", `Requester ${t.requested_by}, approver ${t.approvals.map(a => a.approver).join(", ")} and code author ${author} are different people.`, ev);
  }
  function runChecks(ch) {
    const results = [checkPipeline, checkPeerReview, checkTests, checkScans, checkTicket, checkSod].map(c => c(ch));
    const logIds = (ch.links.deploy_log || []).map(r => r.record_id);
    results.forEach(r => { if (!r.evidence.length) r.evidence = logIds; r.control_name = CONTROLS[r.control]; });
    const d = ch.deployment;
    return { deploy_id: d.deploy_id, app: d.app, version: d.version, deployed_at: d.deployed_at,
             overall: results.every(r => r.status === "PASS") ? "PASS" : "FAIL", results };
  }

  // ===================================================================== answer.py (template writer; every statement cited)
  const ICON = { PASS: "✅", FAIL: "❌" };
  class Citations {
    constructor(store) { this.store = store; this.order = []; this.num = new Map(); }
    cite(...rids) {
      const out = [];
      for (const r of rids) { if (!r) continue; if (!this.num.has(r)) { this.num.set(r, this.order.length + 1); this.order.push(r); } out.push(`[${this.num.get(r)}]`); }
      return [...new Set(out)].join("");
    }
    sources() { return this.order.map(rid => { const r = this.store.record(rid) || {}; return { n: this.num.get(rid), record_id: rid, source_file: r.source_file, timestamp: r.timestamp, text: r.text || "" }; }); }
  }
  const scope = (q, user) => (q.apps.length ? q.apps : user.allowedApps).join(", ") + (q.period ? ` between ${q.period[0]} and ${q.period[1]}` : "");
  function templateAnswer(q, user, ctx, cites) {
    const L = [];
    if (ctx.denied_apps.length) L.push(`You don't have access to evidence for ${ctx.denied_apps.join(", ")}, so it is not included.`);
    if (q.intent === "evidence") {
      if (!ctx.verdicts.length) L.push("Not found: no production deployment in your access matches that release or ticket.");
      for (const v of ctx.verdicts) {
        const log = ((ctx.chains[v.deploy_id].links.deploy_log || [])[0] || {}).record_id;
        L.push(`**${v.app} ${v.version}** was deployed to production at ${v.deployed_at} ${cites.cite(log)}. Overall result: **${v.overall}**.`);
        v.results.forEach(r => L.push(`- ${ICON[r.status]} ${r.control_name}: ${r.reason} ${cites.cite(...r.evidence)}`));
      }
    } else if (q.intent === "exceptions") {
      const focus = ctx.focus_controls || [], label = focus.length ? ` for ${focus.join(", ")}` : "";
      L.push(`I checked ${ctx.verdicts.length} production deployments (${scope(q, user)}). ${ctx.failing.length} failed at least one control${label}.`);
      for (const v of ctx.failing) {
        const bad = v.results.filter(r => r.status === "FAIL" && (!focus.length || focus.includes(r.control)));
        L.push(`- **${v.app} ${v.version}** (${v.deployed_at.slice(0, 10)}): ` + bad.map(r => `${r.control_name}: ${r.reason} ${cites.cite(...r.evidence)}`).join("; "));
      }
      if (!ctx.failing.length) L.push("No exceptions found in that scope.");
    } else if (q.intent === "completeness") {
      const comp = ctx.completeness, rows = comp.deployments, noRun = rows.filter(r => !r.has_pipeline_run), noTkt = rows.filter(r => !r.has_ticket);
      L.push(`The production deploy log has ${rows.length} deployments (${scope(q, user)}). ${rows.length - noRun.length} match a pipeline run and ${rows.length - noTkt.length} match a change ticket.`);
      noRun.forEach(r => L.push(`- ❌ No pipeline record: ${r.app} ${r.version} deployed by ${r.actor} (method ${r.method}) at ${r.deployed_at} ${cites.cite(r.log_record)}`));
      noTkt.forEach(r => L.push(`- ❌ No change ticket: ${r.app} ${r.version} at ${r.deployed_at} ${cites.cite(r.log_record)}`));
      L.push(comp.orphan_pipeline_runs.length ? "- Pipeline runs that deployed to production with no deploy log entry: " + comp.orphan_pipeline_runs.map(x => cites.cite(x)).join(" ")
                                            : "- Every pipeline run that deployed to production has a matching deploy log entry.");
    } else if (q.intent === "config") {
      for (const c of ctx.config) {
        const st = c.at_period_start.settings || {};
        L.push(`**${c.app}** (${st.repository}, branch main) at the start of the period: required approving reviews ${py(st.required_approving_reviews)}, ` +
               `self-approval allowed ${py(st.allow_self_approval)}, required checks ${(st.required_status_checks || []).join(", ")} ${cites.cite(c.current && c.current.record_id)}.`);
        if (!c.changes.length) L.push("- No changes to these settings in the period.");
        for (const ch of c.changes) {
          const d = ch.data;
          const weak = (d.setting === "required_approving_reviews" && d.new < d.old) || (d.setting === "allow_self_approval" && d.new === true);
          L.push(`- ${weak ? "⚠️ weakened" : "changed"}: ${d.setting} ${py(d.old)} → ${py(d.new)} by ${d.changed_by} at ${d.changed_at} ('${d.reason}') ${cites.cite(ch.record_id)}`);
        }
      }
    }
    if (q.intent === "search") {
      if (!ctx.hits.length) L.push("Not found in the records you can access. I won't guess.");
      else { L.push("These records match your question best:"); ctx.hits.slice(0, 5).forEach(h => L.push(`- ${h.chunk.text.slice(0, 320)} ${cites.cite(h.chunk.record_id)}`)); }
    }
    return L.join("\n");
  }

  // ===================================================================== query.py
  function answerQuestion(question, user, kb) {
    const store = kb.store || (kb.store = new EvidenceStore(kb.graph));
    const q = parse(question);                                                  // 1. understand
    const denied = q.apps.filter(a => !user.canSee(a));                         // 2. entitlements
    q.apps = q.apps.filter(a => user.canSee(a));
    if (denied.length && !q.apps.length) q.apps = ["__none__"];
    const scopeApps = (q.apps.length ? q.apps : user.allowedApps).filter(a => SETTINGS.APPS.includes(a));
    const hits = hybridSearch(kb.index, q, user);                               // 3. hybrid search
    const ctx = { hits, verdicts: [], chains: {}, failing: [], denied_apps: denied };
    if (q.intent === "evidence" || q.intent === "exceptions") {                 // 4 + 5. chain + checks
      for (const d of store.listDeployments(scopeApps, q.period, q.versions, q.tickets)) {
        const ch = store.chain(d.deploy_id);
        ctx.chains[d.deploy_id] = ch;
        ctx.verdicts.push(runChecks(ch));
      }
      ctx.focus_controls = q.controls;
      ctx.failing = ctx.verdicts.filter(v => v.results.some(r => r.status === "FAIL" && (!q.controls.length || q.controls.includes(r.control))));
    } else if (q.intent === "completeness") ctx.completeness = store.completeness(scopeApps, q.period);
    else if (q.intent === "config") ctx.config = store.configState(scopeApps, q.period);
    const cites = new Citations(store);                                         // 6. cited answer
    const answer = templateAnswer(q, user, ctx, cites);
    hits.slice(0, 5).forEach(h => cites.cite(h.chunk.record_id));
    const inText = new Set([...answer.matchAll(/\[(\d+)\]/g)].map(m => +m[1]));
    const sources = cites.sources().map(s => ({ ...s, cited: inText.has(s.n) }));
    return { question, user: user.username, intent: q.intent, parsed: q, answer, writer: "template", sources,
             verdicts: ctx.verdicts, chains: ctx.chains,
             hits: hits.map(h => ({ record_id: h.chunk.record_id, score: +h.score.toFixed(4), vector_rank: h.vector_rank, keyword_rank: h.keyword_rank, why: h.why, text: h.chunk.text })) };
  }

  root.RAG = { SETTINGS, CONTROLS, ingest, authenticate, getUser, User, parse, hybridSearch, EvidenceStore, runChecks, answerQuestion,
               maskText, tokenize, allowedChunkIds };
})(typeof window !== "undefined" ? window : globalThis);
