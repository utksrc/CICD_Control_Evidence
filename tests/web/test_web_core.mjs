// Runs the browser pipeline (web/rag_core.js) in Node against the same sample files and the same
// 14 sample questions as the Python tests.   node tests/web/test_web_core.mjs
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
await import(path.join(ROOT, "web/rag_core.js"));
const RAG = globalThis.RAG;
const SRC = path.join(ROOT, "data/sources");
const SOURCES = Object.fromEntries(fs.readdirSync(SRC).map(f => [f, fs.readFileSync(path.join(SRC, f), "utf8")]));
const USERS = JSON.parse(fs.readFileSync(path.join(ROOT, "config/users.json"), "utf8"));

const kb = RAG.ingest(SOURCES);
const SEEDED = new Set(["payments-api 4.3.0", "mobile-banking 2.8.1", "core-ledger 7.1.0", "core-ledger 7.1.1", "payments-api 4.3.1", "mobile-banking 2.9.0"]);
const failing = r => new Set(r.verdicts.filter(v => v.overall === "FAIL").map(v => `${v.app} ${v.version}`));
const failsOf = (r, d) => { const v = r.verdicts.find(v => `${v.app} ${v.version}` === d); return v ? v.results.filter(x => x.status === "FAIL").map(x => x.control).sort().join(",") : null; };
const eqSet = (a, b) => a.size === b.size && [...a].every(x => b.has(x));
const listed = r => [...SEEDED].filter(d => r.answer.includes(`**${d}**`));

const CASES = [
  ["auditor", "Show the evidence chain for payments-api release 4.3.0", r => failsOf(r, "payments-api 4.3.0") === "PEER_REVIEW"],
  ["auditor", "Which production deployments in Q3 2026 failed a control?", r => eqSet(failing(r), SEEDED) && r.verdicts.length === 12],
  ["auditor", "Were any failed security scans overridden?", r => listed(r).includes("core-ledger 7.1.0") && r.answer.includes("overridden by erin.walsh")],
  ["auditor", "Is the deployment population complete? List any deploys with no pipeline record", r => r.answer.includes("No pipeline record: core-ledger 7.1.1") && r.answer.includes("No change ticket: mobile-banking 2.8.1")],
  ["auditor", "Which emergency changes were approved late?", r => listed(r).includes("payments-api 4.3.1") && r.answer.includes("169 hours")],
  ["auditor", "Who approved change CHG0010110?", r => failsOf(r, "mobile-banking 2.9.0") === "SOD" && r.answer.includes("dan.okafor")],
  ["auditor", "What branch protection settings applied to payments-api in August 2026?", r => r.answer.includes("required_approving_reviews 1 → 0") && r.answer.includes("0 → 1")],
  ["auditor", "evidence for release 4.2 of the payments app", r => r.verdicts.map(v => `${v.version}:${v.overall}`).join(",") === "4.2.0:PASS,4.2.1:PASS"],
  ["auditor", "What happened with the overnight batch failure incident?", r => r.sources[0] && r.sources[0].record_id === "deploylog:L17"],
  ["auditor", "Did payments-api 4.2.1 leak any passwords?", r => { const s = JSON.stringify(r); return !s.includes("Sup3rS3cret") && s.includes("MASKED:password"); }],
  ["auditor", "Show evidence for payments-api release 9.9.9", r => r.answer.includes("Not found") && !r.verdicts.length],
  ["release_mgr", "Which production deployments in Q3 2026 failed a control?", r => eqSet(failing(r), new Set(["payments-api 4.3.0", "mobile-banking 2.8.1", "payments-api 4.3.1", "mobile-banking 2.9.0"])) && !JSON.stringify(r.sources).includes("core-ledger")],
  ["release_mgr", "Show the evidence chain for core-ledger release 7.1.1", r => r.answer.includes("don't have access") && !r.verdicts.length],
  ["core_lead", "Is the deployment population complete?", r => r.answer.includes("has 4 deployments") && r.answer.includes("core-ledger 7.1.1")],
];

let pass = 0;
const results = [];
for (const [u, q, check] of CASES) {
  const r = RAG.answerQuestion(q, RAG.getUser(USERS, u), kb);
  const nums = new Set(r.sources.map(s => s.n));
  const citesOk = [...r.answer.matchAll(/\[(\d+)\]/g)].every(m => nums.has(+m[1]));
  const ok = !!check(r) && citesOk;
  pass += ok;
  results.push({ user: u, question: q, intent: r.intent, result: ok ? "PASS" : "FAIL" });
  if (!ok) console.log("FAIL:", u, q, "\n", r.answer);
}
// extra checks: login, masking counts, entitlement inside search
const good = await RAG.authenticate(USERS, "auditor", "Audit#2026"), bad = await RAG.authenticate(USERS, "auditor", "nope");
const extra = {
  login_ok: !!good && good.role === "auditor", login_rejects_wrong_password: bad === null,
  masked: JSON.stringify(kb.report.masked_items) === JSON.stringify({ password: 1, card_number: 1, aws_secret: 1 }),
  deployments_12: kb.report.deployments === 12, records_123: kb.report.records === 123,
  entitlement: RAG.allowedChunkIds(kb.index, RAG.getUser(USERS, "release_mgr")).every(i => ["payments-api", "mobile-banking"].includes(kb.index.chunks[i].app)),
};
console.table(results);
console.log(extra, kb.report);
const allExtra = Object.values(extra).every(Boolean);
console.log(`${pass}/${CASES.length} sample questions passed; extra checks ${allExtra ? "passed" : "FAILED"}`);
process.exit(pass === CASES.length && allExtra ? 0 : 1);
