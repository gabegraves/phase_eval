// GIXRD judge calibration (workbench/gixrd_calibration.py). The owner fixes a cohort of routed runs,
// assigned reviewers review each run blind, and the owner compares the judge panel with the counted
// expert reviews. Every value comes from the server. Missing evidence reads as pending, never zero.
// The reviewer view (?mode=review) loads only the reviewer's own items: the server never sends it a
// route, a judge answer or another reviewer's record. In the owner launcher, review mode is the owner's
// rehearsal and never counts as expert evidence.
"use strict";
const API = "/api/attempts/gixrd/calibration";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const short = (d) => (d ? String(d).slice(0, 12) : "");
const newId = (prefix) => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
const HEX64 = /^[0-9a-f]{64}$/;
const BLIND_KEY = /^[0-9a-f]{32}$/;
const ROUTES = { needs_expert: "Needs expert review", audit: "Random audit", model_approved: "Model-approved", pending: "Model review pending",
  method_failure: "Required step missing", engineering: "Engineering", stopped: "Stopped by you" };
const PANEL = { approve: "Panel approved", escalate: "Panel escalated" };
const STATUS = { accept: "Method holds", reject: "Method fails", unresolved: "Unresolved", disputed: "Reviewers disagree", mechanical: "Operational defect",
  incomplete: "Fewer reviews than needed", missing: "No counted review", stale: "Records changed", source_pending: "Review collection pending",
  comparison_pending: "Reference not approved" };
const REASONS = { panel_fail: "Both judges say the method fails", disagreement: "Judges disagree", science_question: "A judge asked a scientific question",
  novelty: "A judge flagged possible novelty", missing_observation: "A judge found a missing observation", defer: "A judge deferred",
  judge_reported_mechanical: "A judge reported a defect", panel_pass: "Both judges approve", random_audit: "Both approve, random audit" };
const REFRESH_MS = 15000;
const VERDICTS = [["pass", "Method holds"], ["fail", "Method fails"], ["defer", "Cannot decide from this evidence"]];
const ISSUES = [["none", "No open question"], ["mechanical", "Operational, tool or packet defect"], ["missing_observation", "Needs an observation the run does not hold"],
  ["science_question", "Scientific question for an expert"], ["novelty", "Possible novel result"]];
const REPAIRS = [["not_applicable", "No error"], ["unrepaired", "Not repaired"], ["repaired", "Repaired later in the run"], ["unknown", "Cannot tell"]];
const EXPOSURE = [["judge_answers", "the judge models' answers"], ["route", "its route"], ["this_run", "this run"], ["owner_records", "the owner's records on it"]];
// S.nav counts navigations. A response that arrives after a later navigation is dropped, so an
// older answer never replaces the cohort, report or run the user chose last.
const S = { mode: "owner", busy: false, fresh: null, nav: 0, cohorts: null, candidates: null, draft: null, cohort: null, saved: null, assigned: null, item: null, form: null, timing: null, ack: "", error: "" };

function errorText(body, status) {
  const d = body && body.detail;
  if (Array.isArray(d)) return d.slice(0, 4).map((e) => `${(e.loc || []).filter((x) => x !== "body").join(" › ") || "request"}: ${String(e.msg).replace(/^Value error, /, "")}`).join("; ");
  if (typeof d === "string") return d;
  return `The server answered HTTP ${status}.`;
}
async function call(method, path, body) {
  const init = { method, cache: "no-store", headers: {} };
  if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
  const response = await PhaseEvalSession.fetch(path, init);
  const text = await response.text();
  let parsed = null;
  try { parsed = text ? JSON.parse(text) : null; } catch { parsed = null; }
  if (!response.ok) throw Object.assign(new Error(errorText(parsed, response.status)), { status: response.status });
  return parsed;
}
function status(text, error = false) { const el = $("status"); el.textContent = text || ""; el.classList.toggle("err", Boolean(error)); }
function setUrl(params) {
  const q = new URLSearchParams(params);
  history.replaceState(null, "", "/gixrd/calibration" + (q.toString() ? "?" + q : ""));
}

const IDLE_MS = 120000, GAP_MS = 5000;
function timingNew(packet) { const now = performance.now(); return { review_id: newId("gixrd-cal"), snapshot: packet, started: new Date(Date.now()).toISOString(), active: 0, last: now, activity: now }; }
function timingAccrue() {
  const T = S.timing; if (!T) return;
  const now = performance.now(), gap = now - T.last; T.last = now;
  if (document.visibilityState === "visible" && (typeof document.hasFocus !== "function" || document.hasFocus()) && now - T.activity < IDLE_MS) T.active += Math.min(gap, GAP_MS) / 1000;
}
function timingBody() {
  timingAccrue();
  const T = S.timing, ended = new Date(Date.now()), elapsed = Math.max(0, (ended - Date.parse(T.started)) / 1000);
  return { schema_version: "review-timing.v1", review_id: T.review_id, snapshot: T.snapshot, started_at_utc: T.started, ended_at_utc: ended.toISOString(),
    active_seconds: Math.floor(Math.min(T.active, elapsed)), method: "foreground-idle-v1", idle_timeout_seconds: 120 };
}
async function timingCheckpoint() {
  if (!S.timing || !S.item) return;
  try { await call("POST", `${API}/review/${S.item.key}/session`, timingBody()); } catch (e) { /* the next save carries the timing */ }
}

async function ownerLoad() { S.cohorts = await call("GET", `${API}/cohorts`); S.fresh = { at: Date.now(), error: "" }; }
// The owner view rereads cohorts, reports and approvals every REFRESH_MS, and redraws only when they
// changed, keeping open sections. It never refreshes the new-cohort form or a reviewer's form.
const sig = (c) => JSON.stringify(c ? { ...c, read_at_utc: null, report: c.report ? { ...c.report, cut_utc: null } : null } : null);
const listSig = (l) => JSON.stringify(l ? { ...l, read_at_utc: null } : null);
async function refreshOwner() {
  if (S.mode !== "owner" || S.busy || S.view === "new" || !S.cohorts) return;
  const nav = S.nav;
  try {
    const list = await call("GET", `${API}/cohorts`);
    const cohort = S.view === "cohort" && S.cohort ? await call("GET", `${API}/cohorts/${S.cohort.cohort}`) : null;
    const saved = cohort && S.saved ? await call("GET", `${API}/cohorts/${S.cohort.cohort}/reports/${S.saved.report}`) : null;
    if (S.busy || S.view === "new" || nav !== S.nav) return;
    const changed = listSig(list) !== listSig(S.cohorts) || (cohort && sig(cohort) !== sig(S.cohort)) || (saved && JSON.stringify(saved.current_use) !== JSON.stringify(S.saved.current_use));
    S.cohorts = list; if (cohort) S.cohort = cohort; if (saved) S.saved = saved;
    S.fresh = { at: Date.now(), error: "" };
    if (changed) render(); else showFresh();
  } catch (err) { S.fresh = { at: S.fresh ? S.fresh.at : null, error: err.message }; showFresh(); }
}
async function refreshReviewer() {
  if (S.mode !== "review" || !S.assigned) return;
  try { S.assigned = await call("GET", `${API}/review`); $("rail").innerHTML = railHtml(); } catch (e) { /* the list stays as loaded */ }
}
const clock = (ms) => new Date(ms).toISOString().slice(11, 19);
function freshText() {
  const f = S.fresh;
  if (!f || S.mode !== "owner") return "";
  return f.error ? `Refresh failed${f.at ? `; showing data read at ${clock(f.at)} UTC` : ""}: ${f.error}` : `Updated ${clock(f.at)} UTC. Refreshes every ${REFRESH_MS / 1000} s.`;
}
function showFresh() { const el = $("fresh"); if (el) el.textContent = freshText(); }
async function openCohort(digest) {
  const nav = ++S.nav;
  S.busy = true; render();
  let found = null, error = "";
  try { found = await call("GET", `${API}/cohorts/${digest}`); } catch (err) { error = err.message; }
  if (nav !== S.nav) return;
  if (found) { S.cohort = found; S.saved = null; S.view = "cohort"; S.fresh = { at: Date.now(), error: "" }; setUrl({ c: digest }); }
  S.error = error; S.busy = false; render();
}
async function openNew() {
  const nav = ++S.nav;
  S.busy = true; render();
  try {
    const listed = await call("GET", `${API}/candidates`);
    if (nav !== S.nav) return;
    S.candidates = listed;
    const groups = {};
    for (const c of S.candidates.items) if (!groups[c.measurement]) groups[c.measurement] = c.group ? { group: c.group.group, basis: c.group.basis, fixed: true } : { group: "", basis: "declared", fixed: false };
    S.draft = { selected: new Set(), groups, name: "", raters: "", min: 1, independence: "", exposure: "", errors: [] };
    S.view = "new"; S.error = ""; setUrl({ new: "1" });
  } catch (err) { if (nav !== S.nav) return; S.error = err.message; }
  S.busy = false; render();
}
function draftErrors(d) {
  const out = [], picked = S.candidates.items.filter((c) => d.selected.has(c.measurement + "|" + c.run_id));
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(d.name)) out.push("Name: letters, digits, dots, dashes or underscores, starting with a letter or digit.");
  if (!picked.length) out.push("Select at least one run.");
  if (picked.length && !picked.some((c) => c.eligible)) out.push("No selected run has a complete current judge panel. Nothing could be compared.");
  const versions = new Set(picked.filter((c) => c.eligible).map((c) => c.version_sha256));
  if (versions.size > 1) out.push(`The selected runs span ${versions.size} prompt, tool, model or policy versions. Select runs of one version.`);
  for (const m of new Set(picked.map((c) => c.measurement))) if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(d.groups[m].group)) out.push(`Specimen group missing or invalid for ${caseOf(m)}.`);
  const raters = d.raters.split(/[\s,]+/).filter(Boolean);
  if (!raters.length) out.push("Assign at least one reviewer.");
  if (!(d.min >= 1 && d.min <= raters.length)) out.push("Decisions needed per run must be between 1 and the number of reviewers.");
  if (!d.independence.trim()) out.push("Describe what the specimen groups do and do not make independent.");
  if (!d.exposure.trim()) out.push("Describe what these runs and specimens were already used for.");
  return out;
}
const caseOf = (m) => { const c = S.candidates && S.candidates.items.find((x) => x.measurement === m); return c ? c.case.label : short(m); };
function draftBody(d) {
  const runs = S.candidates.items.filter((c) => d.selected.has(c.measurement + "|" + c.run_id)).map((c) => ({ measurement: c.measurement, run_id: c.run_id }));
  return { name: d.name, runs, groups: [...new Set(runs.map((r) => r.measurement))].map((m) => ({ measurement: m, group: d.groups[m].group, basis: d.groups[m].basis })),
    independence_note: d.independence, exposure_history: d.exposure, raters: d.raters.split(/[\s,]+/).filter(Boolean), min_raters: Number(d.min) };
}
// A draft is the form as it stands, kept on the server under its name. It may be incomplete: reviewers can stay
// unassigned. Saving it fixes nothing; Fix this cohort still validates and sends the whole form.
async function saveDraft() {
  const d = S.draft;
  d.errors = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(d.name) ? [] : ["Name the draft: letters, digits, dots, dashes or underscores, starting with a letter or digit."];
  if (d.errors.length) { render(); return; }
  S.busy = true; render();
  try {
    await call("POST", `${API}/drafts`, draftBody(d));
    S.ack = `Draft ${d.name} saved. ${d.raters.trim() ? "" : "Reviewer assignment is pending. "}Nothing is fixed, and no review, approval or job started.`;
    await ownerLoad(); setUrl({ draft: d.name });
  } catch (err) { d.errors = [err.message]; }
  S.busy = false; render();
}
async function openDraft(name) {
  await openNew();
  if (S.view !== "new" || !S.draft) return;
  const saved = ((S.cohorts && S.cohorts.drafts) || []).find((x) => x.name === name);
  if (!saved) { S.error = `No saved draft named ${name}.`; render(); return; }
  const d = S.draft, known = new Set(S.candidates.items.map((c) => c.measurement + "|" + c.run_id)), keys = saved.runs.map((r) => r.measurement + "|" + r.run_id);
  d.selected = new Set(keys.filter((k) => known.has(k)));
  for (const g of saved.groups) if (d.groups[g.measurement] && !d.groups[g.measurement].fixed) Object.assign(d.groups[g.measurement], { group: g.group, basis: g.basis });
  Object.assign(d, { name: saved.name, raters: saved.raters.join(", "), min: saved.min_raters, independence: saved.independence_note, exposure: saved.exposure_history });
  const gone = keys.length - d.selected.size;
  S.ack = `Draft ${saved.name}, saved ${saved.saved_at_utc.slice(0, 16).replace("T", " ")} UTC. Not fixed.${gone ? ` ${plural(gone, "saved run is", "saved runs are")} no longer listed and left out.` : ""}`;
  setUrl({ draft: saved.name }); render();
}
async function fixCohort() {
  const d = S.draft; d.errors = draftErrors(d);
  if (d.errors.length) { render(); return; }
  S.busy = true; render();
  try {
    const saved = await call("POST", `${API}/cohorts`, draftBody(d));
    S.ack = saved.replayed ? `Cohort ${d.name} was already fixed with these contents.` : `Cohort ${d.name} is fixed. It cannot change. Fixing it started no review or job.`;
    await ownerLoad(); S.busy = false; await openCohort(saved.cohort); return;
  } catch (err) { d.errors = [err.message]; }
  S.busy = false; render();
}
// An owner action belongs to the cohort it was started on. If the owner moved on before it answered,
// the answer is a status line naming that cohort; the page does not reopen it.
async function ownerAction(suffix, done) {
  const digest = S.cohort.cohort, name = S.cohort.record.name, nav = S.nav;
  S.busy = true; render();
  let ack = "", error = "";
  try { ack = done(await call("POST", `${API}/cohorts/${digest}/${suffix}`)); } catch (err) { error = err.message; }
  if (nav !== S.nav) { status(`Cohort ${name}: ${error || ack}`, Boolean(error)); render(); return; }
  S.busy = false;
  S.ack = ack;
  const reopened = S.nav + 1;
  await openCohort(digest);
  if (error && S.nav === reopened) { S.error = error; render(); }
}
const prepareData = () => ownerAction("data-review", () => "Review-collection packet ready. Decide it in Data review. Preparing it approved nothing.");
const prepareComparison = () => ownerAction("comparison", () => "Reference selection ready. Read each review in Data review, then decide. Preparing it approved nothing.");
const publish = () => ownerAction("reports", (r) => `Report saved: ${short(r.report)}. It pins every review and judge record it read. It changes no route or policy.`);
async function openSaved(key) {
  const nav = ++S.nav;
  S.busy = true; render();
  let found = null, error = "";
  try { found = await call("GET", `${API}/cohorts/${S.cohort.cohort}/reports/${key}`); } catch (err) { error = err.message; }
  if (nav !== S.nav) return;
  if (found) S.saved = found;
  S.error = error; S.busy = false; render();
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
function rateCard(title, r, unit, event, pending) {
  const body = !r.runs_n ? `<p class="pending">Pending. ${esc(pending)}</p>`
    : `<p><span class="big">${r.runs_k} of ${r.runs_n}</span> ${esc(unit)} ${esc(event)}.</p><p class="muted">Specimen groups with at least one: ${r.groups_k} of ${r.groups_n}.</p>`;
  return `<div class="cal-card"><h3>${esc(title)}</h3>${body}</div>`;
}
function minutes(t) { return t.sessions ? `${t.total_minutes} min in ${plural(t.sessions, "session", "sessions")}, median ${t.median_minutes} min` : "Pending"; }
function reportHtml(b) {
  const p = b.panel, refs = b.references, pop = b.population;
  const banner = b.evidence === "software_synthetic" ? b.data_use.text : !b.current ? (b.problems || []).join(" ")
    : !b.scientific_runs ? "Blind expert evidence pending. No rate is shown until counted expert reviews exist." : "";
  const cards = [
    rateCard("Wrong approvals", p.wrong_approvals, "panel-approved runs with a decided expert verdict:", "the expert says the method fails", "No panel-approved run has a decided expert verdict."),
    rateCard("Missed failures", p.missed_failures, "runs the experts say fail:", "the panel approved", "No run has an expert verdict of method fails."),
    rateCard("Unnecessary escalations", p.unnecessary_escalations, "escalated runs with an expert verdict:", "the expert says the method holds", "No escalated run has an expert verdict."),
    rateCard("Approved but unresolved", p.approved_unresolved, "panel-approved runs with an expert verdict:", "the expert left unresolved", "No panel-approved run has an expert verdict."),
    rateCard("Escalations among accepted runs", p.escalated_among_accepted, "runs the experts say hold:", "the panel escalated", "No run has an expert verdict of method holds."),
    rateCard("Expert agreement", p.expert_agreement, "runs with two or more counted reviews:", "the reviewers give the same verdict", "No run has two counted expert reviews."),
    `<div class="cal-card"><h3>Panel approval coverage</h3><p><span class="big">${b.coverage.runs_k} of ${b.coverage.runs_n}</span> selected runs approved by the panel.</p><p class="muted">${esc(b.coverage.note)}</p></div>`,
    `<div class="cal-card"><h3>Expert review time</h3><p>${esc(minutes(b.review_time.expert))}</p><p class="muted">Owner rehearsal: ${esc(minutes(b.review_time.owner_rehearsal))}. Client-reported active time.</p></div>`];
  const counts = Object.entries(refs).map(([k, v]) => `${esc(STATUS[k])} ${v}`).join(" · ") + ` · Records changed ${pop.stale} · Review collection pending ${pop.source_pending} · Reference not approved ${pop.comparison_pending}`;
  const judges = b.judges.map((j) => `<tr><td>${esc(j.model)}<br><span class="muted">${esc(j.judge)} slot · ${esc(j.provenance_text)}</span></td>${["pass", "fail", "defer"].map((v) => `<td class="num">${["accept", "reject", "unresolved", "disputed"].map((k) => j.table[v][k]).join(" / ")}</td>`).join("")}<td class="num">${j.runs} answered${j.outside_subgroup ? `, ${j.outside_subgroup} answered by another provenance or model` : ""}</td>
    <td>${j.wrong_passes.runs_n ? `${j.wrong_passes.runs_k} of ${j.wrong_passes.runs_n}` : "Pending"}</td><td>${j.missed_failures.runs_n ? `${j.missed_failures.runs_k} of ${j.missed_failures.runs_n}` : "Pending"}</td></tr>`).join("");
  const rows = b.rows.map((r) => `<tr><td>${esc(r.case_label)}<br><span class="muted">Specimen group ${esc(r.group)}</span></td><td>${esc(PANEL[r.panel])}<br><span class="muted">${esc(ROUTES[r.route] || r.route)}</span></td>
    <td>${r.judges.map((j) => `${esc(j.model)}: ${esc(j.verdict)}${j.issue !== "none" ? ` (${esc(j.issue.replaceAll("_", " "))})` : ""}`).join("<br>")}</td>
    <td><b>${esc(STATUS[r.status] || r.status)}</b><br><span class="muted">${plural(r.counted, "counted review", "counted reviews")}${r.stale ? ". " + esc(r.stale) : ""}</span></td>
    <td>${r.owner_rehearsal.length ? r.owner_rehearsal.map((o) => esc(o.verdict)).join(", ") : '<span class="muted">None</span>'}</td>
    <td><a href="/gixrd?m=${esc(r.measurement)}&amp;r=${esc(r.run_id)}&amp;view=review">Open run</a></td></tr>`).join("");
  const reasons = {};
  for (const e of pop.excluded) reasons[e.reason_code] = (reasons[e.reason_code] || 0) + 1;
  const excluded = pop.excluded.length ? `<ul>${Object.entries(reasons).map(([k, v]) => `<li>${esc(k.replaceAll("_", " "))}: ${v}</li>`).join("")}</ul>
    <table class="cal"><tr><th>Run</th><th>Route</th><th>Why excluded</th></tr>${pop.excluded.map((e) => `<tr><td class="mono">${esc(e.run_id)}</td><td>${esc(ROUTES[e.route] || e.route || "Not routed")}</td><td>${esc(e.reason)}</td></tr>`).join("")}</table>` : "<p>No selected run was excluded.</p>";
  const reviewsOut = Object.keys(b.excluded_reviews).length ? Object.entries(b.excluded_reviews).map(([k, v]) => `${esc(k.replaceAll("_", " "))}: ${v}`).join(" · ") : "None";
  return `${banner ? `<div class="cal-banner">${esc(banner)}</div>` : ""}
  <p class="cal-note">${esc(b.construct)} ${plural(pop.compared, "run", "runs")} compared in ${plural(pop.groups, "specimen group", "specimen groups")}, ${pop.selected} selected. ${b.min_raters} counted ${b.min_raters === 1 ? "review" : "reviews"} needed per run.</p>
  <div class="cal-cards">${cards.join("")}</div>
  <p class="cal-note">${counts}</p>
  <h2>Each judge model</h2>
  <table class="cal"><tr><th>Judge</th><th class="num">Pass</th><th class="num">Fail</th><th class="num">Defer</th><th class="num">Runs in this row</th><th>Wrong passes</th><th>Missed failures</th></tr>${judges}</table>
  <p class="muted">Each cell: runs whose expert verdict is holds / fails / unresolved / disputed. Operator-attested imports and observed subscription runs are separate rows. Prompt ${esc(short(b.versions.prompt_sha256))}, schema ${esc(short(b.versions.schema_sha256))}.</p>
  <h2>Expert outcomes by routing reason</h2>
  <table class="cal"><tr><th>Routing reason</th><th>Panel</th><th class="num">Runs</th><th class="num">Holds</th><th class="num">Fails</th><th class="num">Unresolved</th><th class="num">Disagree</th><th class="num">Operational</th><th class="num">Pending</th><th class="num">Not current</th></tr>${(b.by_reason || []).map((r) => `<tr><td>${esc(REASONS[r.reason_code] || r.reason_code.replaceAll("_", " "))}</td><td>${esc(PANEL[r.panel])}</td>${[r.runs, r.accept, r.reject, r.unresolved, r.disputed, r.mechanical, r.pending, r.not_current].map((n) => `<td class="num">${n}</td>`).join("")}</tr>`).join("")}</table>
  <p class="muted">${esc(b.by_reason_note || "")} Counts only. No route or policy changes from this table.</p>
  <h2>Runs</h2>
  <table class="cal"><tr><th>Sample</th><th>Panel</th><th>Judge verdicts</th><th>Expert reference</th><th>Owner rehearsal</th><th></th></tr>${rows}</table>
  <details><summary>Excluded runs (${pop.excluded.length})</summary>${excluded}</details>
  <details><summary>Reviews not counted</summary><p>${reviewsOut}</p><p class="muted">${esc(b.owner_rehearsal.note)} ${b.owner_rehearsal.reviews} owner rehearsal ${b.owner_rehearsal.reviews === 1 ? "review" : "reviews"}, ${b.owner_rehearsal.same_as_panel} with the panel's decision.</p></details>
  <details><summary>How each number is counted</summary><ul>
    <li>Wrong approvals: among runs the panel approved (model-approved or random audit) whose expert verdict is holds or fails, the runs the expert says fail.</li>
    <li>Missed failures: among runs the experts say fail, the runs the panel approved.</li>
    <li>Unnecessary escalations: among runs the panel escalated whose expert verdict is holds, fails or unresolved, the runs the expert says hold.</li>
    <li>A counted review comes from an assigned expert with current permission, no declared prior exposure and the frozen evidence version. Owner reviews never count.</li>
    <li>A specimen group counts once when any of its runs meets the condition: the group event, not a run-level rate. No interval is shown, because an owner-targeted selection is not a random sample.</li>
    <li>A real cohort counts only the exact reviews of the approved reference selection, while that approval and the review-collection approval are the latest decisions and every included reviewer still permits internal evaluation. Newer reviews wait for a new selection.</li>
    <li>Unresolved, disputed, operational, incomplete, missing, changed, collection-pending and reference-pending runs stay outside every error count.</li></ul></details>
  <details><summary>What this cannot show</summary><ul>${b.limits.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>
  <details><summary>Versions and identifiers</summary><dl class="gx-kv">${Object.entries(b.versions).map(([k, v]) => `<dt>${esc(k.replaceAll("_", " "))}</dt><dd class="mono">${esc(v)}</dd>`).join("")}<dt>cohort</dt><dd class="mono">${esc(b.cohort)}</dd><dt>cut</dt><dd class="mono">${esc(b.cut_utc)}</dd></dl></details>`;
}
function decisionText(d) { return !d ? "none" : `${(d.decision || "unreviewed").replaceAll("_", " ")}${d.decision_digest ? ` (${short(d.decision_digest)})` : ""}`; }
function cohortHtml() {
  const c = S.cohort, b = c.report, rec = c.record, use = b.data_use, cmp = b.comparison, rv = b.reference_version;
  const prepare = use.status === "not_prepared" ? ` <button type="button" class="qbtn" data-act="prepare">Prepare the review-collection packet</button>` : "";
  const link = (url) => (url ? ` <a href="${esc(url)}">Open in Data review</a>` : "");
  const compare = !rec.synthetic && use.serves && rv.newer_reviews ? ` <button type="button" class="qbtn" data-act="compare">Prepare a reference selection of the ${rv.newer_reviews} unselected ${rv.newer_reviews === 1 ? "review" : "reviews"}</button>` : "";
  const saved = c.saved.length ? `<ul>${c.saved.map((s) => `<li><button type="button" class="qbtn" data-act="saved" data-key="${esc(s.report)}">Report of ${esc(s.cut_utc.slice(0, 19).replace("T", " "))} UTC</button></li>`).join("")}</ul>` : "<p class=\"muted\">No saved report.</p>";
  const u = S.saved ? S.saved.current_use : null;
  const savedView = S.saved ? `<h2>Saved report ${esc(short(S.saved.report))}</h2>
    <div class="cal-banner">${u.current ? "Current for use: the source and comparison approvals it consumed are still the latest decisions, every reviewer's permission holds and the records are unchanged."
      : `Not current for use. ${esc(u.problems.join(" ") || "The report was not current when it was saved.")}`} The saved numbers below are the historical record and do not change.</div>
    <details><summary>Owner decisions: consumed and current</summary><dl class="gx-kv"><dt>Review collection</dt><dd>consumed ${esc(short(u.consumed.source_decision) || "none")}; now ${esc(decisionText(u.source))}</dd>
      <dt>Reference selection</dt><dd>consumed ${esc(short(u.consumed.comparison_decision) || "none")}; now ${esc(decisionText(u.comparison))}${u.current_comparison_packet && u.current_comparison_packet !== u.consumed.comparison_packet ? ". A different selection is approved now." : ""}</dd></dl></details>
    ${reportHtml(S.saved.record.body)}` : "";
  return `<h1>${esc(rec.name)}</h1><p class="muted" id="fresh" aria-live="polite">${esc(freshText())}</p>
  <p class="cal-note">${rec.synthetic ? "Synthetic software cohort." : "Development cohort, selected by the owner."} Fixed ${esc(rec.created_at_utc.slice(0, 16).replace("T", " "))} UTC. Reviewers: ${esc(rec.raters.join(", "))}. ${esc(b.held_out)}</p>
  <p class="cal-note"><b>Review collection.</b> ${esc(use.text)}${link(use.review_url)}${prepare}</p>
  ${rec.synthetic ? "" : `<p class="cal-note"><b>Expert reference for comparison.</b> ${esc(cmp.text)}${rv.newer_reviews ? ` ${rv.newer_reviews} saved ${rv.newer_reviews === 1 ? "review is" : "reviews are"} not in the approved selection.` : ""}${link(cmp.review_url)}${compare}</p>`}
  <p><button type="button" class="qbtn" data-act="publish"${S.busy ? " disabled" : ""}>Save this report</button> <span class="muted">Saves the current numbers with every record and owner decision they read. Changes no route or policy.</span></p>
  ${savedView || `<h2>Current comparison</h2>${reportHtml(b)}`}
  <h2>Saved reports</h2>${saved}${S.saved ? `<p><button type="button" class="qbtn" data-act="cohort" data-digest="${esc(c.cohort)}">Back to the current comparison</button></p>` : ""}`;
}
function newHtml() {
  const d = S.draft, byM = {};
  for (const c of S.candidates.items) (byM[c.measurement] ||= []).push(c);
  const blocks = Object.entries(byM).map(([m, runs]) => {
    const g = d.groups[m];
    return `<fieldset><legend>${esc(runs[0].case.label)}${runs[0].case.synthetic ? " · synthetic software example" : ""}</legend>
    <label>Specimen group <input type="text" data-group="${esc(m)}" value="${esc(g.group)}"${g.fixed ? " disabled" : ""} aria-describedby="g-${esc(m)}"></label>
    <label>Basis <select data-basis="${esc(m)}"${g.fixed ? " disabled" : ""}><option value="declared"${g.basis === "declared" ? " selected" : ""}>Declared specimen</option><option value="unknown"${g.basis === "unknown" ? " selected" : ""}>Specimen unknown</option></select></label>
    <span class="muted" id="g-${esc(m)}">${g.fixed ? "Declared in an earlier cohort. A measurement keeps one group." : "Every run of this measurement joins this group."}</span>
    <table class="cal"><tr><th></th><th>Run</th><th>Route</th><th>Why</th></tr>${runs.map((c) => { const key = c.measurement + "|" + c.run_id;
      return `<tr><td><input type="checkbox" data-sel="${esc(key)}"${d.selected.has(key) ? " checked" : ""} aria-label="Select run ${esc(c.run_id)}"></td>
      <td>${esc((c.created_at_utc || "").slice(0, 16).replace("T", " "))}<br><span class="muted mono">${esc(c.run_id)}</span></td><td>${esc(ROUTES[c.route] || c.route)}${c.eligible ? "" : '<br><span class="muted">Kept as an exclusion</span>'}</td><td class="muted">${esc(c.reason)}</td></tr>`; }).join("")}</table></fieldset>`;
  }).join("") || "<p>No agent run exists yet.</p>";
  return `<h1>New cohort</h1>
  <p class="cal-note">${esc(S.candidates.construct)} Select runs and declare each measurement's specimen group before any review. Runs without a complete current judge panel stay in the cohort as exclusions. Fixing a cohort starts no review, evaluation or job.</p>
  <form class="cal-form" id="fix-form" novalidate>
    <label>Name <input type="text" data-draft="name" value="${esc(d.name)}" placeholder="dev-gixrd-2026-11"></label>
    ${blocks}
    <label>Assigned reviewers (configured reviewer ids, comma separated) <input type="text" data-draft="raters" value="${esc(d.raters)}"></label>
    <label>Counted reviews needed per run <input type="number" min="1" max="20" data-draft="min" value="${esc(d.min)}"></label>
    <label>Independence limits <textarea rows="2" data-draft="independence" placeholder="What the specimen groups do and do not make independent">${esc(d.independence)}</textarea></label>
    <label>Exposure history <textarea rows="2" data-draft="exposure" placeholder="What these runs and specimens were already used for: prompts, policies, earlier review">${esc(d.exposure)}</textarea></label>
    ${d.errors.length ? `<ul class="cal-err" role="alert">${d.errors.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : ""}
    <p><button type="submit" class="qbtn"${S.busy ? " disabled" : ""}>Fix this cohort</button> <button type="button" class="qbtn" data-act="save-draft"${S.busy ? " disabled" : ""}>Save draft</button> <span class="muted">A fixed cohort cannot change. Fix a new one to change it. A draft fixes nothing, and its reviewers can stay pending.</span></p>
  </form>`;
}

async function reviewLoad() { S.assigned = await call("GET", `${API}/review`); }
// A reviewer names an assigned run only by its blind key; the server keeps the mapping to the run.
async function openItem(key) {
  const nav = ++S.nav;
  S.busy = true; render();
  try {
    const found = await call("GET", `${API}/review/${key}`);
    if (nav !== S.nav) return;
    S.item = found;
    const own = S.item.own, last = own.length ? own[own.length - 1].record : null, latest = own.length ? own[own.length - 1].digest : null;
    let kept = draftRead(S.item);
    if (kept && kept.pending && own.some((o) => o.record.submission_id === kept.pending.body.submission_id) && storedContent(kept) === kept.pending.sent) {
      draftDrop(S.item); kept = null;  // the unconfirmed save was stored and nothing was edited since
    }
    S.form = kept ? formFromDraft(kept, latest) : formFrom(last, latest);
    S.timing = timingNew(S.item.projection_sha256); S.error = ""; S.ack = "";
    setUrl({ mode: "review", k: key });
  } catch (err) { if (nav !== S.nav) return; S.item = null; S.error = err.message; }
  S.busy = false; render();
}
function key(ref) { return ref ? (ref.call_index == null ? String(ref.turn_index) : `${ref.turn_index}.${ref.call_index}`) : ""; }
function ref(k) { if (!k) return null; const [t, c] = k.split("."); return c === undefined ? { turn_index: Number(t) } : { turn_index: Number(t), call_index: Number(c) }; }
const turnOf = (k) => Number(String(k).split(".")[0]);
function formFrom(last, digest) {
  const a = last ? last.assessment : null;
  return { submission: newId("cal-review"), supersedes: digest, verdict: a ? a.verdict : "", issue: a ? a.issue : "none", question: (a && a.question) || "", note: a ? a.note : "",
    evidence: new Set(a ? a.evidence.map(key) : []), error: a ? key(a.earliest_error) : "", repair: a ? key(a.observed_repair) : "", repairStatus: a ? a.repair_status : "not_applicable",
    proposed: a ? a.proposed_repair : "", exposure: last ? (last.prior_exposure.length ? "some" : "none") : "", seen: new Set(last ? last.prior_exposure : []), errors: [] };
}
function formErrors(f) {
  const out = [];
  if (!f.verdict) out.push("Choose a verdict.");
  if (!f.note.trim()) out.push("Write the evidence-backed reason, or why you cannot decide.");
  if (!f.exposure) out.push("Declare your prior exposure.");
  if (f.exposure === "some" && !f.seen.size) out.push("Name what you saw before this review.");
  if (f.verdict === "pass" && !f.evidence.size) out.push("A method that holds cites supporting evidence.");
  if (f.verdict === "fail" && (!f.error || !f.evidence.size)) out.push("A method that fails names the earliest error and cites supporting evidence.");
  if (f.error && [...f.evidence].some((k) => turnOf(k) >= turnOf(f.error))) out.push("Supporting evidence must come before the earliest error's turn.");
  if (!f.error && (f.repair || f.repairStatus !== "not_applicable")) out.push("A repair needs an earlier error. Clear the repair or name the error.");
  if (f.error && f.repairStatus === "not_applicable") out.push("Say whether the error was repaired.");
  if (f.error && (f.repairStatus === "repaired") !== Boolean(f.repair)) out.push("Repaired needs the later repair event, and only repaired names one.");
  if (f.repair && f.error && turnOf(f.repair) <= turnOf(f.error)) out.push("The repair must come in a later agent turn than the error.");
  if (f.verdict === "pass" && f.error && f.repairStatus !== "repaired") out.push("A method that holds cannot carry an unrepaired error.");
  if (["science_question", "novelty"].includes(f.issue) !== Boolean(f.question.trim())) out.push(["science_question", "novelty"].includes(f.issue) ? "State the specific open scientific question." : "A question belongs only with a scientific question or novelty.");
  return out;
}
function reviewBody(f) {
  const q = ["science_question", "novelty"].includes(f.issue);
  return { submission_id: f.submission, supersedes: f.supersedes, projection_sha256: S.item.projection_sha256,
    prior_exposure: f.exposure === "some" ? EXPOSURE.map(([k]) => k).filter((k) => f.seen.has(k)) : [],
    assessment: { verdict: f.verdict, note: f.note, issue: f.issue, question: q ? f.question : null, evidence: [...f.evidence].sort((a, b) => turnOf(a) - turnOf(b)).map(ref),
      earliest_error: ref(f.error), observed_repair: ref(f.repair), repair_status: f.error ? f.repairStatus : "not_applicable", proposed_repair: f.proposed },
    timing: timingBody() };
}
// ---- review drafts: the GIXRD page's pattern, per reviewer, run and evidence version, in localStorage.
// A draft is written only by the reviewer's own input and is never submitted automatically.
const DRAFT_PREFIX = "phaseeval.gixrd-calibration.draft.";
const FIELDS = ["submission", "supersedes", "verdict", "issue", "question", "note", "error", "repair", "repairStatus", "proposed", "exposure"];
const sameRun = (a, b) => Boolean(a && b && a.key === b.key && a.projection_sha256 === b.projection_sha256);
function draftKeyOf(t) { return S.assigned && t ? `${DRAFT_PREFIX}${S.assigned.principal_id}|${t.key}|${t.projection_sha256}` : null; }
function draftOf(f) { const out = {}; for (const k of FIELDS) out[k] = f[k]; out.evidence = [...f.evidence].sort(); out.seen = [...f.seen].sort(); out.pending = f.pending || null; return out; }
const storedContent = (d) => { const c = { ...d }; delete c.submission; delete c.supersedes; delete c.pending; return JSON.stringify(c); };
const contentOf = (f) => storedContent(draftOf(f));
// A stored draft belongs to a sent request only with the sent content, the same base and no other pending submission.
const ownDraft = (d, body, sent) => !d || (storedContent(d) === sent && d.supersedes === body.supersedes && (!d.pending || d.pending.body.submission_id === body.submission_id));
function draftRead(t) { const k = draftKeyOf(t); try { return k ? JSON.parse(localStorage.getItem(k) || "null") : null; } catch { return null; } }
function draftWrite(t, f) { const k = draftKeyOf(t); if (k) try { localStorage.setItem(k, JSON.stringify(draftOf(f))); } catch {} }
function draftDrop(t) { const k = draftKeyOf(t); if (k) try { localStorage.removeItem(k); } catch {} }
function formFromDraft(d, latest) {
  const f = { ...d, evidence: new Set(d.evidence || []), seen: new Set(d.seen || []), errors: [], saving: false, pending: d.supersedes === latest ? d.pending || null : null,
    restored: d.supersedes === latest ? "Your unsaved changes are restored." : "Your unsaved changes are restored. They were based on an earlier saved review, so saving now creates a revision of the latest one." };
  if (d.supersedes !== latest) { f.supersedes = latest; f.submission = newId("cal-review"); }
  return f;
}
// A save belongs to the run, evidence version and revision it was sent for. Its answer updates that
// run only, whatever the page shows by then, and edits made while it was in flight stay as a draft.
async function saveReview() {
  const f = S.form, item = S.item;
  if (!f || !item || f.saving) return;
  const target = { key: item.key, projection_sha256: item.projection_sha256, label: (item.case && item.case.label) || "this run", kind: item.kind };
  // An unconfirmed save is retried byte for byte, as gixrd.js runAnalysis retries S.pending, and only for
  // the same reviewer, run and evidence version. Edits made since stay unsaved until it is confirmed.
  const principal = S.assigned && S.assigned.principal_id;
  const p = f.pending && f.pending.principal === principal && sameRun(f.pending.target, target) ? f.pending : null;
  if (!p) { f.pending = null; f.errors = formErrors(f); if (f.errors.length) { renderForm(); return; } }
  const body = p ? p.body : reviewBody(f), sent = p ? p.sent : contentOf(f);
  f.pending = { principal, target: { key: target.key, projection_sha256: target.projection_sha256 }, body, sent };
  f.saving = true; f.errors = []; if (ownDraft(draftRead(target), body, sent)) draftWrite(target, f); renderForm();  // never over a newer shared draft
  let saved = null, error = "", known = false;
  try { saved = await call("POST", `${API}/review/${target.key}`, body); } catch (err) { error = err.message; known = Boolean(err.status && err.status < 500); }
  f.saving = false;
  const here = sameRun(S.item, target);
  if (error) {
    if (known) f.pending = null;  // a refused save is known not stored; change the review and save again
    else error = "The server did not confirm this save. Retry sends the same review, so it cannot be stored twice; edits made since stay unsaved until then.";
    f.errors = [error];
    // As on success, a newer shared draft (another tab, a reopened form, another submission or base) wins.
    // Only this request's own pending entry changes: kept when uncertain, cleared when refused.
    const latest = here ? S.form : null, kept = draftRead(target);
    const mine = (d) => Boolean(d && d.pending && d.pending.body.submission_id === body.submission_id);
    if (known && latest && mine(latest)) latest.pending = null;
    if (!ownDraft(kept, body, sent)) {
      if (known && mine(kept)) kept.pending = null;
      else if (!known && !kept.pending && kept.submission === body.submission_id && kept.supersedes === body.supersedes) kept.pending = f.pending;
      try { localStorage.setItem(draftKeyOf(target), JSON.stringify(kept)); } catch {}
    } else if (latest && latest !== f && contentOf(latest) !== sent) draftWrite(target, latest);
    else draftWrite(target, f);
    if (here && S.form === f) renderForm(); else status(`Your review of ${target.label} was not saved: ${error}`, true);
    return;
  }
  for (const form of new Set([f, here ? S.form : null])) if (form && form.pending && form.pending.body.submission_id === body.submission_id) form.pending = null;
  const ack = `${saved.replayed ? "Already saved" : "Saved"} at ${saved.record.created_at_utc.slice(11, 19)} UTC. Record ${short(saved.digest)} is stored. `
    + (target.kind === "owner" ? "Owner rehearsal, not counted as expert evidence." : "Not shown to other reviewers.");
  for (const form of new Set([f, here ? S.form : null])) {  // the sent form, and a reopened form of the same run on the same base
    if (form && form.supersedes === body.supersedes) { form.supersedes = saved.digest; form.submission = newId("cal-review"); }
  }
  // As in GIXRD saveJudgment, preserve changed shared storage before this tab's form.
  const latest = here ? S.form : null, kept = draftRead(target);
  if (kept && storedContent(kept) !== sent) {
    if (kept.supersedes === body.supersedes) { kept.supersedes = saved.digest; kept.submission = newId("cal-review"); }
    if (kept.pending && kept.pending.body.submission_id === body.submission_id) kept.pending = null;
    try { localStorage.setItem(draftKeyOf(target), JSON.stringify(kept)); } catch {}
  }
  else if (latest && contentOf(latest) !== sent) draftWrite(target, latest);
  else draftDrop(target);
  const row = S.assigned && S.assigned.items.find((i) => i.key === target.key);
  if (row && (!saved.replayed || p)) { row.saved = saved.record.assessment.verdict; row.revisions = (row.revisions || 0) + 1; }
  $("rail").innerHTML = railHtml();
  if (here) {
    if (!S.item.own.some((o) => o.digest === saved.digest)) S.item.own.push({ digest: saved.digest, record: saved.record });
    S.ack = ack; renderForm();
  } else status(`Your review of ${target.label}: ${ack}`);
}
async function savePermission() {
  const yes = $("perm-part") && $("perm-part").checked && $("perm-eval") && $("perm-eval").checked;
  if (!yes) { S.error = "Both choices are needed to review calibration runs. You can withdraw later."; render(); return; }
  try {
    await call("POST", "/api/attempts/permissions", { permission_text_version: 'gixrd-calibration-permission-v1', participation_and_storage: true, internal_evaluation_and_calibration: true, public_release: false, training: false, public_identity_disclosure: false });
    S.ack = "Permission saved. It allows storing your reviews and internal evaluation only. Not public release or training."; S.error = "";
    await reviewLoad();
  } catch (err) { S.error = err.message; }
  render();
}
function xOfD(d, axis, lambda) {
  if (axis === "q_inv_angstrom") return (2 * Math.PI) / d;
  if (!lambda) return null;
  const s = lambda / (2 * d); return s > 0 && s <= 1 ? (2 * Math.asin(s) * 180) / Math.PI : null;
}
function plotHtml(item) {
  const p = item.profile, xs = p.x, ys = p.intensity;
  if (!xs.length) return '<p class="muted">No profile points.</p>';
  const W = 800, H = 260, L = 50, B = 30, step = Math.max(1, Math.floor(xs.length / 1600));
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(0, ...ys), y1 = Math.max(...ys) || 1;
  const X = (v) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - 10), Y = (v) => H - B - ((v - y0) / (y1 - y0 || 1)) * (H - B - 10);
  let path = ""; for (let i = 0; i < xs.length; i += step) path += `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(ys[i]).toFixed(1)}`;
  const colors = ["var(--gi-a)", "var(--gi-b)", "var(--phase)", "var(--gi-c)", "var(--stop)"];
  const ticks = item.references.phases.map((ph, n) => ph.reflections.map((r) => { const x = xOfD(r.d_angstrom, p.axis, item.case.wavelength_angstrom);
    return x == null || x < x0 || x > x1 ? "" : `<line x1="${X(x).toFixed(1)}" x2="${X(x).toFixed(1)}" y1="${H - B - 2}" y2="${H - B - 14 - 6 * (n % 3)}" stroke="${colors[n % colors.length]}" stroke-width="1.5"><title>${esc(phaseLabel(ph))} ${esc(r.hkl || "")} d = ${r.d_angstrom} Å</title></line>`; }).join("")).join("");
  const label = p.axis === "q_inv_angstrom" ? "q (Å⁻¹)" : "2θ (°)";
  return `<div class="cal-plot"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Measured profile with supplied reference positions"><path d="${path}" fill="none" stroke="var(--fg)" stroke-width="1"/>${ticks}
    <line x1="${L}" x2="${W - 10}" y1="${H - B}" y2="${H - B}" stroke="var(--line)"/><text x="${L}" y="${H - 8}" font-size="11" fill="var(--ink-3)">${x0.toPrecision(4)}</text><text x="${W - 10}" y="${H - 8}" font-size="11" text-anchor="end" fill="var(--ink-3)">${x1.toPrecision(4)} ${label}</text></svg></div>
    <p class="muted">${item.references.phases.map((ph, n) => `<span style="color:${colors[n % colors.length]}">▍</span>${esc(phaseLabel(ph))} (${ph.role === "substrate" ? "substrate" : "film candidate"})`).join(" · ")}</p>
    <details><summary>Reference provenance</summary><dl class="gx-kv">${item.references.phases.map((ph) => `<dt>${esc(phaseLabel(ph))}</dt><dd>${esc(ph.name)} · id <span class="mono">${esc(ph.id)}</span> · ${esc(ph.source)}${ph.generation ? ` · ${esc(ph.generation.method)}` : ""}</dd>`).join("")}</dl></details>`;
}
// ---- readable tool results: only each call's own frozen arguments and result, as the GIXRD review shows them.
const DB_ID = /\s*,?\s*\b(?:COD|ICSD|AMCSD|ICDD|PDF|CCDC|CSD|MP|mp)[\s#:-]*\d[\d-]*\b/g;
function phaseLabel(p) {  // gixrd.js phaseLabel: database ids stay out of the main name
  const label = String((p && p.name) || "").replace(/\s*\(possible FTO comparison\)/gi, "").replace(DB_ID, "").replace(/\s*\(\s*\)/g, "").replace(/[\s,;:]+$/, "").trim();
  return label || "Unnamed reference";
}
const parsed = (raw) => { try { return JSON.parse(raw); } catch { return null; } };
const num = (v, d) => (v == null || !Number.isFinite(Number(v)) ? "–" : Number(v).toFixed(d));
const AXIS = { two_theta_deg: "2θ (°)", q_inv_angstrom: "q (Å⁻¹)" };
// Reference names from the run's own frozen get_references result, else the supplied references the reviewer is shown.
function refNames(item) {
  const names = {};
  for (const p of item.references.phases) names[p.id] = phaseLabel(p);
  for (const t of item.trace) for (const c of t.calls) if (c.function_name === "get_references" && c.outcome === "success") {
    const o = parsed(c.observation); for (const p of (o && o.phases) || []) names[p.id] = phaseLabel(p);
  }
  return names;
}
function targetText(target, names) {
  const [kind, id] = String(target).split(":");
  return kind === "peak" ? `Peak ${id}` : kind === "phase" ? (names[id] || id) : target;
}
function callSummary(c, names) {
  if (c.outcome !== "success") return `<p class="cal-err">Refused: ${esc(String(c.observation).replace(/^error:\s*/, ""))}</p>`;
  const o = parsed(c.observation), a = parsed(c.arguments_raw) || {};
  if (!o) return "";
  switch (c.function_name) {
    case "get_measurement": return `<p>${esc(o.specimen && o.specimen.label)}. Incidence ${o.geometry && o.geometry.incidence_angle_deg != null ? esc(o.geometry.incidence_angle_deg) + "°" : "not supplied"}, axis ${esc(AXIS[o.axis] || o.axis)}, ${o.wavelength_angstrom ? `λ ${esc(o.wavelength_angstrom)} Å` : "wavelength not supplied"}, ${esc(o.points)} points.</p>`;
    case "read_profile": {
      const rows = o.rows || [];
      return `<p>${o.returned_rows} of ${o.selected_rows} selected rows${rows.length ? `, ${esc(AXIS[o.axis] || o.axis)} ${num(rows[0][1], 2)} to ${num(rows[rows.length - 1][1], 2)}` : ""}.${o.message ? ` ${esc(o.message)}` : ""}</p>`;
    }
    case "get_references": return `<ul>${(o.phases || []).map((p) => `<li>${esc(phaseLabel(p))} <span class="muted">${p.role === "substrate" ? "substrate" : "film candidate"} · ${(p.reflections || []).length} positions</span></li>`).join("")}</ul>`;
    case "analyze": {
      const st = o.settings || {}, peaks = o.peaks || [];
      const table = peaks.length ? `<table class="cal"><tr><th class="num">Peak</th><th class="num">q (Å⁻¹)</th><th class="num">d (Å)</th><th class="num">2θ (°)</th><th>Explained by</th></tr>${peaks.map((p) => `<tr><td class="num">${p.index}</td><td class="num">${num(p.q, 4)}</td><td class="num">${num(p.d_angstrom, 4)}</td><td class="num">${num(p.two_theta_deg, 3)}</td><td>${(p.explained_by || []).length ? p.explained_by.map((e) => `${esc(names[e.phase] || e.phase)}${e.hkl ? ` (${esc(e.hkl)})` : ""}, Δq ${num(e.delta_q, 4)} Å⁻¹`).join("; ") : '<span class="muted">Unexplained</span>'}</td></tr>`).join("")}</table>` : "";
      const refs = (o.references || []).map((r) => `${esc(names[r.id] || r.id)}: ${r.matched} of ${r.in_region} positions in the region matched`).join(" · ");
      return `<p>Attempt ${esc(short(o.attempt))}: ${peaks.length} peaks in q ${num(st.q_min, 2)} to ${num(st.q_max, 2)} Å⁻¹, match tolerance ${num(st.match_tolerance_q, 3)} Å⁻¹.${(o.unexplained_peaks || []).length ? ` Unexplained peaks: ${o.unexplained_peaks.join(", ")}.` : ""}</p>${table}${refs ? `<p class="muted">${refs}</p>` : ""}`;
    }
    case "submit": return `<p><b>Submitted conclusions</b> for attempt ${esc(short(a.attempt))}: ${esc(a.summary || "")}</p><ul>${(a.claims || []).map((cl) => `<li>${esc(targetText(cl.target, names))}: ${esc(String(cl.call).replaceAll("_", " "))}${cl.assigned_to ? ` to ${esc(names[cl.assigned_to] || cl.assigned_to)}` : ""}. ${esc(cl.reason)}</li>`).join("")}</ul>`;
    default: return "";
  }
}
function traceHtml(item) {
  const f = S.form, names = refNames(item);
  return `<ol class="cal-trace">${item.trace.map((t) => {
    const who = t.source === "agent" ? `Agent response ${esc(t.response)}` : t.turn_index === 0 ? "Instructions" : esc(t.source === "user" ? "Task" : t.source);
    const msg = t.message && t.message.trim() ? `<pre>${esc(t.message)}</pre><label class="cal-cite"><input type="checkbox" data-cite="${t.turn_index}"${f.evidence.has(String(t.turn_index)) ? " checked" : ""}> Cite this message as evidence</label>` : "";
    const calls = t.calls.map((c) => `<div class="cal-call" data-outcome="${esc(c.outcome)}"><b>${esc(c.function_name)}</b> <span class="muted">${esc(c.outcome)} · call ${esc(t.response)}.${esc(c.call_index)}</span>
      ${callSummary(c, names)}
      <details><summary>Technical details</summary><pre>${esc(c.arguments_raw)}</pre><pre>${esc(c.observation)}</pre></details>
      <label class="cal-cite"><input type="checkbox" data-cite="${t.turn_index}.${c.call_index}"${f.evidence.has(`${t.turn_index}.${c.call_index}`) ? " checked" : ""}> Cite as evidence</label></div>`).join("");
    return `<li><span class="who">${who}</span>${msg}${calls}</li>`; }).join("")}</ol>`;
}
function decisions(item) {
  const out = [];
  for (const t of item.trace) if (t.source === "agent") { if (t.message && t.message.trim()) out.push([String(t.turn_index), `Response ${t.response}, message`]); for (const c of t.calls) out.push([`${t.turn_index}.${c.call_index}`, `Response ${t.response}, call ${c.call_index}: ${c.function_name}`]); }
  return out;
}
function formHtml() {
  const f = S.form, opts = (list, cur) => list.map(([v, l]) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(l)}</option>`).join(""), dec = decisions(S.item);
  return `<form class="cal-form" id="review-form" novalidate>
    <fieldset><legend>Verdict on the run's method</legend>${VERDICTS.map(([v, l]) => `<label><input type="radio" name="verdict" value="${v}"${f.verdict === v ? " checked" : ""}> ${esc(l)}</label>`).join("<br>")}</fieldset>
    <p class="muted">Cited evidence: ${f.evidence.size ? esc([...f.evidence].join(", ")) : "none. Use the checkboxes in the run."}</p>
    <label>Earliest error <select name="error"><option value="">None</option>${opts(dec, f.error)}</select></label>
    <label>Repair <select name="repairStatus">${opts(REPAIRS, f.repairStatus)}</select></label>
    <label>Repair event <select name="repair"><option value="">None</option>${opts(dec, f.repair)}</select></label>
    <label>Proposed repair <input type="text" name="proposed" value="${esc(f.proposed)}"></label>
    <label>Open issue <select name="issue">${opts(ISSUES, f.issue)}</select></label>
    <label>Specific question <input type="text" name="question" value="${esc(f.question)}" placeholder="Only for a scientific question or possible novelty"></label>
    <label>Reason <textarea name="note" rows="4">${esc(f.note)}</textarea></label>
    <fieldset><legend>Before this review, had you seen any of these?</legend>
      <label><input type="radio" name="exposure" value="none"${f.exposure === "none" ? " checked" : ""}> None of them</label><br>
      <label><input type="radio" name="exposure" value="some"${f.exposure === "some" ? " checked" : ""}> Some of them:</label>
      ${EXPOSURE.map(([k, l]) => `<label><input type="checkbox" data-seen="${k}"${f.seen.has(k) ? " checked" : ""}> ${esc(l)}</label>`).join(" ")}
      <p class="muted">A review after any of these is kept but not counted as blind expert evidence.</p></fieldset>
    <div id="form-check">${checkHtml()}</div>
    <p><button type="submit" class="qbtn" id="save-review"${f.saving ? " disabled" : ""}>${esc(saveLabel(f))}</button></p>
    <p class="cal-ok" role="status" id="form-ack">${esc(S.ack || f.restored || "")}</p><div id="form-own">${ownHtml()}</div></form>`;
}
function checkHtml() { const e = S.form.errors; return e.length ? `<ul class="cal-err" role="alert">${e.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""; }
const saveLabel = (f) => (f.saving ? "Saving…" : f.pending ? "Retry the unconfirmed save" : f.supersedes ? "Save a revision" : "Save review");
function ownHtml() {
  const own = S.item ? S.item.own : [];
  return own.length ? `<details><summary>Your saved reviews (${own.length})</summary><ol>${own.map((o) => `<li>${esc((VERDICTS.find(([v]) => v === o.record.assessment.verdict) || [0, o.record.assessment.verdict])[1])} · ${esc(o.record.created_at_utc.slice(0, 19).replace("T", " "))} UTC <span class="mono muted">${esc(short(o.digest))}</span></li>`).join("")}</ol></details>` : "";
}
// Updates the form's status parts in place, so typing keeps focus: errors, the submit button, the acknowledgment and saved reviews.
function renderForm() {
  if (!S.form) return;
  const box = $("form-check"), button = $("save-review"), ack = $("form-ack"), own = $("form-own");
  if (box) box.innerHTML = checkHtml();
  if (button) { button.disabled = Boolean(S.form.saving); button.textContent = saveLabel(S.form); }
  if (ack) ack.textContent = S.ack || S.form.restored || "";
  if (own) own.innerHTML = ownHtml();
}
function itemHtml() {
  const i = S.item, c = i.case;
  return `<h1>${esc(c.label)}</h1>
  ${i.kind === "owner" ? '<div class="cal-banner">Owner rehearsal. These reviews are kept apart and never count as expert evidence.</div>' : ""}
  ${i.synthetic ? '<div class="cal-banner">Synthetic software example. Not a measurement.</div>' : ""}
  <p class="cal-note">${esc(c.question)}</p>
  <p class="muted">${esc(c.source)} · incidence ${c.geometry && c.geometry.incidence_angle_deg != null ? esc(c.geometry.incidence_angle_deg) + "°" : "not supplied"} · ${c.wavelength_angstrom ? `λ ${esc(c.wavelength_angstrom)} Å` : "wavelength not supplied"}${c.instrument ? " · " + esc(c.instrument) : ""}</p>
  ${i.identity_in_trace ? '<p class="cal-banner">The agent model\'s name appears in this run\'s recorded text.</p>' : ""}
  <div class="cal-review"><div>${plotHtml(i)}
    <h2>Task</h2><p>Run ending: ${esc(i.task.detail || i.task.ending || "not recorded")}. ${i.task.submission ? `${i.task.submission.claims.length} submitted conclusions.` : "No conclusions submitted."}</p>
    ${i.task.submission ? `<details><summary>Submitted conclusions</summary><pre class="mono">${esc(JSON.stringify(i.task.submission, null, 1))}</pre></details>` : ""}
    <h2>Recorded run</h2>${traceHtml(i)}
    <details><summary>Evidence and identifiers</summary><p class="muted">${esc(i.evidence_access)}</p><dl class="gx-kv"><dt>Your item key</dt><dd class="mono">${esc(i.key)}</dd><dt>Evidence version of your view</dt><dd class="mono">${esc(i.projection_sha256)}</dd></dl></details></div>
    <aside class="cal-side" aria-label="Your review"><h2>Your review</h2>${formHtml()}</aside></div>`;
}

function railHtml() {
  if (S.mode === "review") {
    const a = S.assigned;
    if (!a) return "<h2>Assigned runs</h2><p class=\"muted\">Loading.</p>";
    const items = a.items.map((i) => `<a class="cal-item" href="/gixrd/calibration?mode=review&amp;k=${esc(i.key)}" data-act="item" data-k="${esc(i.key)}"${S.item && S.item.key === i.key ? ' aria-current="true"' : ""}>${esc(i.case_label)}<small>${i.saved ? `Saved: ${esc((VERDICTS.find(([v]) => v === i.saved) || [0, i.saved])[1])}` : i.available ? "Not reviewed" : "Not available yet"}</small></a>`).join("");
    return `<h2>Assigned runs</h2><p class="muted">${esc(a.note)}</p>${items || '<p class="muted">No run is assigned to you.</p>'}`;
  }
  const list = (S.cohorts ? S.cohorts.items : []).map((c) => `<a class="cal-item" href="/gixrd/calibration?c=${esc(c.cohort)}" data-act="cohort" data-digest="${esc(c.cohort)}"${S.cohort && S.cohort.cohort === c.cohort ? ' aria-current="true"' : ""}>${esc(c.name)}<small>${c.synthetic ? "Synthetic · " : ""}${plural(c.runs, "run", "runs")}, ${plural(c.groups, "specimen group", "specimen groups")} · ${c.decided} decided${c.synthetic ? "" : ` · collection ${esc(c.data_use.replaceAll("_", " "))} · reference ${esc(c.comparison.replaceAll("_", " "))}`}</small></a>`).join("");
  const drafts = ((S.cohorts && S.cohorts.drafts) || []).map((d) => `<a class="cal-item" href="/gixrd/calibration?draft=${encodeURIComponent(d.name)}" data-act="draft" data-name="${esc(d.name)}">${esc(d.name)}<small>Draft, not fixed · ${plural(d.runs.length, "run", "runs")} selected · ${d.raters.length ? `${plural(d.raters.length, "reviewer", "reviewers")} named` : "reviewers pending"}</small></a>`).join("");
  return `<h2>Cohorts</h2><p><button type="button" class="qbtn" data-act="new">New cohort</button></p>${list || '<p class="muted">No cohort yet.</p>'}${drafts ? `<h2>Drafts</h2>${drafts}` : ""}
    <h2>Reviewer view</h2><p class="muted"><a href="/gixrd/calibration?mode=review">Open as reviewer</a>. In this launcher it is your owner rehearsal and never counts as expert evidence.</p>`;
}
function mainHtml() {
  const head = (S.error ? `<p class="cal-err" role="alert">${esc(S.error)}</p>` : "") + (S.ack && S.mode === "owner" ? `<p class="cal-ok" role="status">${esc(S.ack)}</p>` : "");
  if (S.mode === "review") {
    const a = S.assigned;
    if (a && !a.permitted) return head + `<h1>Permission</h1><p class="cal-note">Calibration reviews are stored and compared with model assessments for internal evaluation. Record both choices to continue. Public release and training stay off.</p>
      <form class="cal-form" id="perm-form"><label><input type="checkbox" id="perm-part"> Store my reviews</label><label><input type="checkbox" id="perm-eval"> Use them for internal evaluation and calibration</label><p><button type="submit" class="qbtn">Save permission</button></p></form>`;
    return head + (S.item ? itemHtml() : "<h1>Blind method review</h1><p class=\"cal-note\">Choose an assigned run. Review the agent's recorded method from the run and the measurement. Judge model answers and routes are not shown.</p>");
  }
  if (S.view === "new" && S.candidates) return head + newHtml();
  if (S.view === "cohort" && S.cohort) return head + cohortHtml();
  return head + `<h1>GIXRD judge calibration</h1><p class="muted" id="fresh" aria-live="polite">${esc(freshText())}</p><p class="cal-note">Compare the judge panel's run-level method assessments with blind expert reviews of the same runs. ${esc(S.cohorts ? S.cohorts.scope : "")}</p>`;
}
function render() {
  const main = $("main"), open = main.querySelectorAll ? [...main.querySelectorAll("details")].map((d) => d.open) : [];
  $("rail").innerHTML = railHtml(); main.innerHTML = mainHtml();
  if (main.querySelectorAll) main.querySelectorAll("details").forEach((d, i) => { if (open[i]) d.open = true; });
}

function onInput(t) {
  if (S.mode === "owner" && S.draft) {
    if (t.dataset.draft) S.draft[t.dataset.draft] = t.dataset.draft === "min" ? Number(t.value) : t.value;
    else if (t.dataset.group) S.draft.groups[t.dataset.group].group = t.value.trim();
    else if (t.dataset.basis) S.draft.groups[t.dataset.basis].basis = t.value;
    else if (t.dataset.sel) { if (t.checked) S.draft.selected.add(t.dataset.sel); else S.draft.selected.delete(t.dataset.sel); }
    return;
  }
  const f = S.form; if (!f) return;
  if (t.dataset.cite) { if (t.checked) f.evidence.add(t.dataset.cite); else f.evidence.delete(t.dataset.cite); }
  else if (t.dataset.seen) { if (t.checked) f.seen.add(t.dataset.seen); else f.seen.delete(t.dataset.seen); }
  else if (t.name && t.name in f) f[t.name] = t.value;
  else return;
  draftWrite(S.item, f);
  if (f.errors.length) { f.errors = formErrors(f); renderForm(); }
}
function bind() {
  document.addEventListener("input", (e) => onInput(e.target));
  document.addEventListener("change", (e) => onInput(e.target));
  document.addEventListener("submit", (e) => {
    e.preventDefault();
    if (e.target.id === "fix-form") fixCohort(); else if (e.target.id === "review-form") saveReview(); else if (e.target.id === "perm-form") savePermission();
  });
  document.addEventListener("click", (e) => {
    const t = e.target.closest ? e.target.closest("[data-act], #theme-toggle") : null;
    if (!t) return;
    if (t.id === "theme-toggle") { const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = next; try { localStorage.setItem("phaseeval.theme", next); } catch {} showTheme(); return; }
    e.preventDefault(); S.ack = "";
    const a = t.dataset.act;
    if (a === "new") openNew(); else if (a === "cohort") openCohort(t.dataset.digest); else if (a === "prepare") prepareData(); else if (a === "publish") publish();
    else if (a === "compare") prepareComparison(); else if (a === "save-draft") saveDraft(); else if (a === "draft") openDraft(t.dataset.name);
    else if (a === "saved") openSaved(t.dataset.key); else if (a === "item") openItem(t.dataset.k);
  });
  for (const name of ["pointerdown", "keydown", "scroll", "focus"]) document.addEventListener(name, () => { if (S.timing) { timingAccrue(); S.timing.activity = performance.now(); } }, true);
  setInterval(timingAccrue, 1000);
  setInterval(timingCheckpoint, 30000);
  setInterval(refreshOwner, REFRESH_MS);
  setInterval(refreshReviewer, 2 * REFRESH_MS);
}
function showTheme() {
  const label = document.documentElement.dataset.theme === "dark" ? "Switch to light mode" : "Switch to dark mode", b = $("theme-toggle");
  b.setAttribute("aria-label", label); b.title = label;
}
async function start() {
  bind(); showTheme();
  const q = new URLSearchParams(location.search);
  S.mode = q.get("mode") === "review" ? "review" : "owner";
  const user = await PhaseEvalSession.boot({ mode: S.mode, mount: $("session"), onSignedOut: () => { S.cohort = S.item = S.assigned = S.cohorts = null; S.timing = null; render(); status("Signed out. Open the PhaseEval launcher to sign in.", true); } });
  if (!user) { status("Sign in from the PhaseEval launcher.", true); return; }
  try {
    if (S.mode === "owner" && !(await call("GET", "/api/attempts/whoami")).roles.includes("owner")) {
      S.mode = "review"; setUrl({ mode: "review" });
    }
    if (S.mode === "review") {
      await reviewLoad(); render();
      if (BLIND_KEY.test(q.get("k") || "")) await openItem(q.get("k"));
    } else {
      await ownerLoad(); render();
      if (HEX64.test(q.get("c") || "")) await openCohort(q.get("c")); else if (q.get("draft")) await openDraft(q.get("draft")); else if (q.get("new")) await openNew();
    }
  } catch (err) { S.error = err.message; render(); }
}
if (typeof window !== "undefined" && !window.GIXRD_TEST) start();
