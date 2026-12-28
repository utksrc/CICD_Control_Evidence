// Needs jsdom:  npm install jsdom@24   then:  node tests/web/test_web_page.cjs web/index.html
// Scripted check of web/index.html in a simulated browser (jsdom): login, ask, tabs, entitlements.
const fs = require("fs");
const { JSDOM } = require("jsdom");
const html = fs.readFileSync(process.argv[2], "utf8");
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function page() {
  const errors = [];
  const vc = new (require("jsdom").VirtualConsole)(); vc.on("jsdomError", e => errors.push(String(e.message || e)));
  const dom = new JSDOM(html, { runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) { if (!w.crypto?.subtle) w.crypto = require("crypto").webcrypto; w.CSS = { escape: s => s }; } });
  await sleep(200);
  return { dom, d: dom.window.document, w: dom.window, errors };
}
async function login(p, u, pw) {
  p.d.getElementById("user").value = u; p.d.getElementById("pw").value = pw;
  p.d.getElementById("loginForm").dispatchEvent(new p.w.Event("submit", { cancelable: true }));
  for (let i = 0; i < 100 && p.d.getElementById("appView").hidden && !p.d.getElementById("loginErr").textContent; i++) await sleep(100);
}
const checks = {};
(async () => {
  let p = await page();
  await login(p, "auditor", "wrong");
  checks.wrong_password_rejected = p.d.getElementById("loginErr").textContent.includes("Wrong");
  await login(p, "auditor", "Audit#2026");
  checks.auditor_login = !p.d.getElementById("appView").hidden;
  checks.tabs = [...p.d.querySelectorAll("#tabs button")].map(b => b.textContent).join("|") === "Ask|Exceptions dashboard|Ingest|Source files";
  const chip = [...p.d.querySelectorAll("#chips button")].find(b => b.textContent.includes("4.3.0"));
  chip.click(); await sleep(50);
  const res = p.d.getElementById("result").textContent;
  checks.answer_4_3_0 = res.includes("payments-api 4.3.0") && res.includes("self-approval") && res.includes("[1]");
  checks.matrix_rendered = p.d.querySelectorAll("#result table tbody tr").length >= 1;
  checks.evidence_chain = p.d.querySelectorAll("#result details summary").length >= 2;
  p.d.getElementById("q").value = "Which production deployments in Q3 2026 failed a control?";
  p.d.getElementById("askForm").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await sleep(50);
  checks.q3_six_exceptions = p.d.getElementById("result").textContent.includes("6 failed at least one control");
  p.d.querySelector('[data-tab="dash"]').click(); await sleep(50);
  checks.dashboard = p.d.getElementById("tab-dash").textContent.includes("with exceptions") && !p.d.getElementById("tab-dash").hidden;
  p.d.querySelector('[data-tab="ingest"]').click(); await sleep(50);
  checks.ingest_report = p.d.getElementById("tab-ingest").textContent.includes("12 deployments") || p.d.getElementById("tab-ingest").textContent.includes("Linked 12");
  p.d.querySelector('[data-tab="files"]').click(); await sleep(50);
  checks.source_files = p.d.getElementById("fileView").textContent.length > 100;
  checks.no_script_errors_auditor = p.errors.length === 0;
  const auditorErrors = p.errors;

  p = await page();
  await login(p, "release_mgr", "Release#2026");
  checks.release_mgr_no_files_tab = ![...p.d.querySelectorAll("#tabs button")].some(b => b.textContent === "Source files");
  p.d.getElementById("q").value = "Show the evidence chain for core-ledger release 7.1.1";
  p.d.getElementById("askForm").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await sleep(50);
  checks.release_mgr_denied_core = p.d.getElementById("result").textContent.includes("don't have access");
  p.d.querySelector('[data-tab="dash"]').click(); await sleep(50);
  checks.release_mgr_dashboard_8 = p.d.querySelectorAll("#tab-dash tbody tr").length === 8 && !p.d.getElementById("tab-dash").textContent.includes("core-ledger");
  checks.no_script_errors_release_mgr = p.errors.length === 0;
  console.log(checks, auditorErrors.concat(p.errors));
  const ok = Object.values(checks).every(Boolean);
  console.log(ok ? "PAGE CHECK: ALL PASSED" : "PAGE CHECK: FAILURES");
  process.exit(ok ? 0 : 1);
})();
