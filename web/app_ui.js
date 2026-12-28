/* app_ui.js — the browser version's screens (mirrors app.py): login, ask, dashboard, ingest report, source files. */
{
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const DEMO_PASSWORDS = { auditor: "Audit#2026", release_mgr: "Release#2026", core_lead: "Core#2026" }; // fallback if WebCrypto is blocked
  const SAMPLES = [
    "Show the evidence chain for payments-api release 4.3.0",
    "Which production deployments in Q3 2026 failed a control?",
    "Were any failed security scans overridden?",
    "Is the deployment population complete? List any deploys with no pipeline record",
    "Which emergency changes were approved late?",
    "Who approved change CHG0010110?",
    "What branch protection settings applied to payments-api in August 2026?",
    "evidence for release 4.2 of the payments app",
    "What happened with the overnight batch failure incident?",
  ];
  const ORDER = ["deploy_log", "pipeline_run", "artifact", "commit", "pull_request", "tests", "scan", "change_ticket"];
  let kb = null, user = null;
  const auditLog = [];

  // tiny markdown: **bold**, "- " bullets, [n] citations; everything escaped first
  function md(text) {
    const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/((?:\[\d+\])+)/g, '<span class="cite">$1</span>');
    let html = "", inList = false;
    for (const line of text.split("\n")) {
      if (line.startsWith("- ")) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${inline(line.slice(2))}</li>`; }
      else { if (inList) { html += "</ul>"; inList = false; } if (line.trim()) html += `<p>${inline(line)}</p>`; }
    }
    return html + (inList ? "</ul>" : "");
  }

  function matrix(verdicts) {
    const ctrls = Object.keys(RAG.CONTROLS);
    return `<div class="scroll"><table><thead><tr><th class="name">Deployment</th><th>Deployed</th><th>Overall</th>${ctrls.map(c => `<th title="${esc(RAG.CONTROLS[c])}">${esc(c)}</th>`).join("")}</tr></thead><tbody>` +
      verdicts.map(v => `<tr><td class="name"><b>${esc(v.app)} ${esc(v.version)}</b></td><td>${esc(v.deployed_at.slice(0, 16).replace("T", " "))}</td><td class="${v.overall}">${v.overall}</td>` +
        v.results.map(r => `<td class="${r.status}" title="${esc(r.reason)}">${r.status === "PASS" ? "✅" : "❌"}</td>`).join("") + "</tr>").join("") +
      `</tbody></table></div><p class="note">${Object.entries(RAG.CONTROLS).map(([k, v]) => `${esc(k)} = ${esc(v)}`).join(" · ")}</p>`;
  }

  function showResult(r) {
    let h = `<p class="meta">Intent <b>${esc(r.intent)}</b> · written by <b>${esc(r.writer)}</b> (no LLM in the browser version)</p><div class="answer">${md(r.answer)}</div>`;
    if (r.verdicts.length) {
      h += `<h2>Control results</h2>${matrix(r.verdicts)}<h2>Evidence chains</h2>`;
      for (const v of r.verdicts) {
        const ch = r.chains[v.deploy_id];
        const items = ORDER.map(rel => (ch.links[rel] || []).length
          ? ch.links[rel].map(x => `<li><span class="rel">${esc(rel)}</span><code>${esc(x.source_file)}</code> › <code>${esc(x.record_id)}</code> › ${esc(x.timestamp)}<br><span class="note">${esc(x.text.slice(0, 300))}</span></li>`).join("")
          : `<li><span class="rel">${esc(rel)}</span><span class="FAIL">not found</span></li>`).join("");
        const bp = (ch.branch_protection || {}).settings || {};
        h += `<details><summary><span class="${v.overall}">${v.overall === "PASS" ? "✅" : "❌"}</span> ${esc(v.app)} ${esc(v.version)} · ${esc(v.deployed_at)}</summary>
          <ul class="chain">${items}<li><span class="rel">branch protection</span>required reviews ${esc(bp.required_approving_reviews)}, self-approval ${esc(bp.allow_self_approval)} at deploy time</li></ul>
          <button class="ghost" data-pack="${esc(v.deploy_id)}">Copy evidence pack (JSON)</button> <button class="ghost" data-review="${esc(v.deploy_id)}">Confirm I reviewed this pack</button> <span class="note" data-msg="${esc(v.deploy_id)}"></span></details>`;
      }
    }
    h += `<h2>Sources</h2><ol class="chain" style="list-style:none">` + r.sources.map(s => `<li><span class="cite">[${s.n}]</span> <code>${esc(s.source_file)}</code> › <code>${esc(s.record_id)}</code> › ${esc(s.timestamp)}${s.cited ? "" : ' <span class="note">· retrieved by search, not cited</span>'}<br><span class="note">${esc(s.text.slice(0, 400))}</span></li>`).join("") + "</ol>";
    h += `<details><summary>How retrieval ranked records (hybrid search + rerank)</summary><div class="scroll"><table><thead><tr><th class="name">Record</th><th>Score</th><th>Vector rank</th><th>Keyword rank</th><th>Rerank boosts</th></tr></thead><tbody>` +
      r.hits.map(x => `<tr><td class="name"><code>${esc(x.record_id)}</code></td><td>${x.score}</td><td>${x.vector_rank ?? "–"}</td><td>${x.keyword_rank ?? "–"}</td><td>${esc(x.why.join("; ") || "–")}</td></tr>`).join("") + "</tbody></table></div></details>";
    $("result").innerHTML = h;
    $("result").onclick = e => {
      const pack = e.target.dataset.pack, rev = e.target.dataset.review;
      if (pack) {
        const v = r.verdicts.find(x => x.deploy_id === pack), ch = r.chains[pack];
        const json = JSON.stringify({ deployment: ch.deployment, control_results: v.results,
          evidence: Object.fromEntries(Object.entries(ch.links).map(([k, rs]) => [k, rs.map(x => ({ record_id: x.record_id, source_file: x.source_file, timestamp: x.timestamp, data: x.data }))])),
          branch_protection_at_deploy: ch.branch_protection, generated_for: user.username, question: r.question }, null, 2);
        const msg = document.querySelector(`[data-msg="${CSS.escape(pack)}"]`);
        navigator.clipboard.writeText(json).then(() => (msg.textContent = "Copied."), () => (msg.textContent = "Your browser blocked copying here."));
      }
      if (rev) {
        auditLog.push({ at: new Date().toISOString(), event: "pack_reviewed", user: user.username, deploy_id: rev });
        document.querySelector(`[data-msg="${CSS.escape(rev)}"]`).textContent = "Review recorded in this session's audit log.";
      }
    };
  }

  function ask(q) {
    if (!q.trim()) return;
    $("q").value = q;
    const r = RAG.answerQuestion(q, user, kb);
    auditLog.push({ at: new Date().toISOString(), event: "query", user: user.username, question: q, intent: r.intent, records: r.sources.map(s => s.record_id) });
    showResult(r);
  }

  function dashboard() {
    const store = kb.store || (kb.store = new RAG.EvidenceStore(kb.graph));
    const v = store.listDeployments(user.allowedApps).map(d => RAG.runChecks(store.chain(d.deploy_id)));
    const fails = v.filter(x => x.overall === "FAIL").length;
    $("tab-dash").innerHTML = `<h2>Exceptions dashboard</h2><div class="kpis"><div><b>${v.length}</b>deployments in your scope</div><div class="warn"><b>${fails}</b>with exceptions</div><div><b>100%</b>checked against every control</div></div>${matrix(v)}`;
  }

  function ingestTab() {
    const rp = kb.report;
    $("tab-ingest").innerHTML = `<h2>Ingest report</h2><p>Built in your browser in ${rp.ms} ms. <button class="ghost" id="reingest">Run ingest again</button></p>
      <ol class="flow"><li><b>01</b><span>Loaded <b>${rp.records}</b> records from ${Object.keys(rp.records_by_source).length} source files</span></li>
      <li><b>02</b><span>Masked ${Object.entries(rp.masked_items).map(([k, n]) => `${n} ${esc(k)}`).join(", ")}</span></li>
      <li><b>03</b><span>Linked <b>${rp.deployments}</b> deployments with <b>${rp.links}</b> evidence links (commit, run, ticket, version)</span></li>
      <li><b>04</b><span>Split into <b>${rp.chunks}</b> chunks; embedded with TF-IDF (${rp.vector_dim} terms); BM25 keyword index built</span></li></ol>
      <table><thead><tr><th>Source file</th><th>Records</th></tr></thead><tbody>${Object.entries(rp.records_by_source).map(([f, n]) => `<tr><td><code>${esc(f)}</code></td><td>${n}</td></tr>`).join("")}</tbody></table>
      ${user.role === "auditor" ? `<h3>Audit log (this session)</h3><pre>${esc(auditLog.map(e => JSON.stringify(e)).join("\n") || "No events yet.")}</pre>` : ""}`;
    $("reingest").onclick = () => { kb = RAG.ingest(SOURCES); ingestTab(); };
  }

  function filesTab() {
    const names = Object.keys(SOURCES).sort();
    $("tab-files").innerHTML = `<h2>Source files</h2><p class="note">Raw, as fetched from each system. Secrets are masked in the index, not here.</p>
      <div class="chips">${names.map(n => `<button data-f="${esc(n)}">${esc(n)}</button>`).join("")}</div><pre id="fileView"></pre>`;
    const show = n => ($("fileView").textContent = SOURCES[n]);
    $("tab-files").querySelectorAll("[data-f]").forEach(b => (b.onclick = () => show(b.dataset.f)));
    show(names[0]);
  }

  function enterApp(u) {
    user = u;
    kb = RAG.ingest(SOURCES);               // the ingest step runs here, in the browser
    auditLog.push({ at: new Date().toISOString(), event: "login", user: u.username });
    $("loginView").hidden = true; $("appView").hidden = false; $("who").hidden = false;
    $("whoName").textContent = `${u.display_name} · sees ${u.allowedApps.join(", ")}`;
    const tabs = [["ask", "Ask"], ["dash", "Exceptions dashboard"], ["ingest", "Ingest"]].concat(u.role === "auditor" ? [["files", "Source files"]] : []);
    $("tabs").innerHTML = tabs.map(([id, l], i) => `<button role="tab" data-tab="${id}" aria-selected="${i === 0}">${l}</button>`).join("");
    $("tabs").onclick = e => {
      const id = e.target.dataset.tab; if (!id) return;
      $("tabs").querySelectorAll("button").forEach(b => b.setAttribute("aria-selected", b.dataset.tab === id));
      ["ask", "dash", "ingest", "files"].forEach(t => ($("tab-" + t).hidden = t !== id));
      if (id === "dash") dashboard(); if (id === "ingest") ingestTab(); if (id === "files") filesTab();
    };
    $("chips").innerHTML = SAMPLES.map(s => `<button data-q="${esc(s)}">${esc(s)}</button>`).join("");
    $("chips").onclick = e => e.target.dataset.q && ask(e.target.dataset.q);
    $("result").innerHTML = `<p class="note">Pick a sample question or type your own.</p>`;
    if ($("q").value) ask($("q").value);
  }

  $("loginForm").addEventListener("submit", async e => {
    e.preventDefault();
    const un = $("user").value.trim(), pw = $("pw").value;
    $("loginErr").textContent = ""; $("signin").disabled = true;
    let u = null;
    try { u = await RAG.authenticate(USERS, un, pw); }
    catch { u = USERS[un] && DEMO_PASSWORDS[un] === pw ? RAG.getUser(USERS, un) : null; }
    $("signin").disabled = false;
    if (!u) { $("loginErr").textContent = "Wrong username or password."; return; }
    $("loginErr").textContent = ""; $("pw").value = "";
    enterApp(u);
  });
  $("askForm").addEventListener("submit", e => { e.preventDefault(); ask($("q").value); });
  $("logout").onclick = () => { user = null; $("appView").hidden = true; $("who").hidden = true; $("loginView").hidden = false; $("result").innerHTML = ""; $("q").value = ""; };
}
