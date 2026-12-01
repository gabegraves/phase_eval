// GIXRD profile workflow (workbench/gixrd_review.py). The expert inspects a measured 1D profile,
// changes the analysis settings, reruns, compares attempts and records judgments with reasons.
// Every number shown comes from the server. A missing value reads "not supplied", never zero.
// Review timing follows model.ReviewTiming: one cumulative session per measurement, counted only
// while the page is visible, focused and within 120 s of the last input.
"use strict";
const API = "/api/attempts/gixrd";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const short = (d) => (d ? String(d).slice(0, 10) : "");
const fmt = (v, digits = 4) => (v == null || !Number.isFinite(Number(v)) ? '<span class="missing">not supplied</span>' : Number(v).toPrecision(digits));
const COLORS = ["var(--gi-a)", "var(--gi-b)", "var(--phase)", "var(--gi-c)", "var(--stop)"];
const PHASE_CALLS = [["supported", "Supported"], ["not_supported", "Not supported"], ["cannot_assess", "Can't assess"]];
const PEAK_CALLS = [["assigned", "Assigned"], ["unresolved", "Unresolved"], ["not_a_reflection", "Not a reflection"], ["cannot_assess", "Can't assess"]];
const PREFERENCES = [["this_attempt", "This attempt"], ["compared_attempt", "Compared attempt"], ["neither", "Neither"], ["no_preference", "No preference"]];
const S = { me: null, list: [], m: null, data: null, attempts: [], cur: null, cmp: null, cmpDiff: null, judgments: [], axis: "q", scale: "sqrt",
  view: null, drafts: {}, pending: null, busy: false, allPeaks: false, timing: null, focus: null,
  queue: { route: "needs_expert", data: null, error: "", loading: false, seq: 0, tried: 0, busy: false, notice: "" }, refSets: {}, refFailed: {},
  agent: { config: null, seq: 0, runs: [], run: null, runId: null, open: new Set(), review: null, fbDrafts: {}, fbBusy: {}, fbError: {}, packetBusy: false } };

// ---- requests ---------------------------------------------------------------------------------
function errorText(body, status) {
  const d = body && body.detail;
  if (Array.isArray(d)) return d.slice(0, 4).map((e) => `${(e.loc || []).filter((x) => x !== "body").join(" › ") || "request"}: ${e.msg}`).join("; ");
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
const newId = (prefix) => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

// ---- review timing ------------------------------------------------------------------------------
const TIMING = { schema: "review-timing.v1", method: "foreground-idle-v1", idleSeconds: 120, idleMs: 120000, gapMs: 5000, everyMs: 15000 };
function timingNew(m) { return { m, review_id: newId("gixrd"), started: null, ended: null, active: 0, saved: null, lastTick: null, lastActivity: null, lastSend: null, sending: false, error: "" }; }
function timingCounting() { return Boolean(S.timing && S.data && document.visibilityState === "visible" && (typeof document.hasFocus !== "function" || document.hasFocus())); }
function timingAccrue() {
  const T = S.timing, now = performance.now();
  if (!T || !timingCounting() || T.lastTick == null) { if (T) T.lastTick = null; return; }
  if (T.lastActivity != null && now - T.lastTick <= TIMING.gapMs) {
    const credit = Math.max(0, Math.min(now, T.lastActivity + TIMING.idleMs) - T.lastTick);
    if (credit > 0) { T.active += credit; T.ended = Math.max(Date.now(), T.ended + credit); }
  } else T.lastActivity = null;
  T.lastTick = now;
}
function timingActivity() {
  const T = S.timing;
  if (!T || !timingCounting()) return;
  timingAccrue();
  const now = performance.now();
  if (T.started == null) { T.started = Date.now(); T.ended = T.started; }
  T.lastActivity = now; T.lastTick = now;
}
function timingBody() {
  const T = S.timing;
  if (!T || T.started == null) return null;
  timingAccrue();
  return { schema_version: TIMING.schema, review_id: T.review_id, snapshot: T.m,
    started_at_utc: new Date(Math.floor(T.started)).toISOString(), ended_at_utc: new Date(Math.ceil(Math.max(T.ended, T.started + T.active))).toISOString(),
    active_seconds: Math.floor(T.active) / 1000, method: TIMING.method, idle_timeout_seconds: TIMING.idleSeconds };
}
function timingAdopt(session) {
  const T = S.timing, t = session && session.timing;
  if (!T || !t || t.snapshot !== T.m) return;
  const active = Math.round(Number(t.active_seconds) * 1000);
  if (T.started == null && t.review_id !== T.review_id) Object.assign(T, { review_id: t.review_id, started: Date.parse(t.started_at_utc), ended: Date.parse(t.ended_at_utc), active });
  if (t.review_id !== T.review_id) return;
  if (active > T.active) T.active = active;
  T.saved = Math.max(T.saved ?? 0, active);
}
async function timingCheckpoint(keepalive = false) {
  const T = S.timing, body = timingBody();
  if (!T || !body || T.sending || (T.saved != null && Math.round(body.active_seconds * 1000) <= T.saved)) return;
  T.sending = true; T.lastSend = performance.now();
  try {
    const response = await PhaseEvalSession.fetch(`${API}/${T.m}/review-session`, { method: "POST", keepalive, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) throw new Error(String(response.status));
    timingAdopt(await response.json()); T.error = "";
  } catch { T.error = "not saved"; }
  T.sending = false; timingShow();
}
function timingShow() {
  const T = S.timing, el = $("timer");
  if (!T) { el.textContent = ""; return; }
  const secs = Math.floor(T.active / 1000), clock = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
  const counting = timingCounting() && T.lastActivity != null && performance.now() - T.lastActivity < TIMING.idleMs;
  const saved = T.started == null ? "not started" : T.error ? "not saved" : T.saved != null && T.saved >= Math.floor(T.active) ? "saved" : "unsaved";
  el.textContent = `Active ${clock} · ${counting ? "counting" : "paused"} · ${saved}`;
  el.title = "Active review time on this measurement, reported by this browser. It counts while the page is visible and focused, until 120 s after your last input. An estimate, not verified working time.";
}
function timingTick() {
  timingAccrue();
  const T = S.timing;
  if (T && T.started != null && (T.lastSend == null || performance.now() - T.lastSend >= TIMING.everyMs)) timingCheckpoint();
  timingShow();
}
async function timingRestore(m) {
  S.timing = timingNew(m);
  try {
    const effort = S.owner ? await call("GET", API + "/effort") : null;
    if (effort && effort.items.some((item) => item.trials.some((t) => t.reviewer === S.me && !t.completion &&
      item.protocol.proposal.assignments.some((a) => a.assignment_id === t.assignment_id && a.measurement === m)))) return;
    const found = await call("GET", `${API}/${m}/review-session`);
    const qualityIds = new Set((effort?.items || []).flatMap((item) => item.trials.filter((t) => t.reviewer === S.me)
      .flatMap((t) => (t.quality_history || []).map((h) => h.record.request.timing?.review_id))));
    const best = (found || []).filter((s) => s && s.timing && !qualityIds.has(s.timing.review_id)).sort((a, b) => b.timing.active_seconds - a.timing.active_seconds)[0];
    if (best) timingAdopt(best);
  } catch {}
}

// ---- loading ------------------------------------------------------------------------------------
function setUrl() {
  const q = new URLSearchParams();
  if (S.m) q.set("m", S.m);
  if (S.cur) q.set("a", S.cur.digest);
  if (S.cmp) q.set("b", S.cmp.digest);
  if (S.agent.runId) q.set("r", S.agent.runId);
  if (S.focus) { q.set("c", S.focus.key); if (S.focus.on) q.set("view", "review"); if (flaggedCalls().length) q.set("calls", S.focus.calls); }
  if (!S.m && S.queue.route !== "needs_expert") q.set("queue", S.queue.route);
  history.replaceState(null, "", "/gixrd" + (q.toString() ? "?" + q : ""));
}
async function loadList() {
  S.list = (await call("GET", `${API}/measurements`)).items;
  renderList();
}
// Every asynchronous answer is bound to the request that asked for it. A newer measurement open
// (S.openSeq) or attempt selection (S.viewSeq) makes older answers stale, and they change nothing.
// Writes stay disabled while a measurement loads (S.loading).
async function openMeasurement(m, wantA = null, wantB = null, wantRun = null, wantCall = null, wantReview = false, wantCalls = null) {
  const seq = (S.openSeq = (S.openSeq || 0) + 1);
  S.viewSeq = (S.viewSeq || 0) + 1;
  if (S.effortQuality) await effortQualityClose();
  if (S.refPage) { S.refPage = false; $("shell").classList.toggle("refview", false); $("refpage").classList.toggle("hidden", true); }
  if (S.timing && S.timing.m !== m) await timingCheckpoint();
  if (seq !== S.openSeq) return;
  status("Loading the measurement…");
  Object.assign(S, { m, data: null, cur: null, cmp: null, cmpDiff: null, view: null, pending: null, attempts: [], judgments: [], loading: true, lib: null, tasks: null, taskNote: null, taskPending: null, taskRuns: null, taskRunPending: null });
  agentReset(wantRun);
  render();
  try {
    const data = await call("GET", `${API}/${m}`);
    if (seq !== S.openSeq) return;
    S.data = data;
    // A measured 2θ scan opens in 2θ, its native axis. q is derived from Kα1 and labeled so.
    S.axis = S.data.measurement.axis === "two_theta_deg" ? "two_theta" : "q";
    S.controlsFor = null; S.controlsKeep = null;
    await timingRestore(m);
    if (seq !== S.openSeq) return;
    await refreshRecords(m);
    if (seq !== S.openSeq) return;
    if (S.owner) await tasksLoad(m);
    if (seq !== S.openSeq) return;
    const pick = S.attempts.find((a) => a.digest === wantA) || S.attempts[S.attempts.length - 1];
    if (pick) await showAttempt(pick.digest, false);
    if (seq !== S.openSeq) return;
    if (wantB && wantB !== (S.cur && S.cur.digest)) await compareWith(wantB, false);
    if (seq !== S.openSeq) return;
    await agentRefresh(m);
    if (seq !== S.openSeq) return;
    // A review link (c, view=review) reopens the focused review of the ended run at that call.
    if (wantRun && (wantCall || wantReview) && S.agent.run && S.agent.run.run_id === wantRun && !agentActive(S.agent.run)) await focusEnter(wantRun, wantCall, wantReview, wantCalls);
    if (seq !== S.openSeq) return;
    status("");
  } catch (err) {
    if (seq !== S.openSeq) return;
    S.data = null;
    status(`The measurement did not open: ${err.message}`, true);
  }
  S.loading = false;
  render();
}
async function refreshRecords(m = S.m) {
  const attempts = (await call("GET", `${API}/${m}/attempts`)).items, judgments = (await call("GET", `${API}/${m}/judgments`)).items;
  if (S.m !== m) return false;
  S.attempts = attempts; S.judgments = judgments;
  return true;
}
const attemptLoads = {};  // one request per attempt in flight, shared by every caller
async function loadAttempt(digest, m = S.m) {
  const k = `${m}/${digest}`;
  const found = await (attemptLoads[k] ||= call("GET", `${API}/${m}/attempts/${digest}`).finally(() => { delete attemptLoads[k]; }));
  if (found && found.references && S.m === m) S.refSets[digest] = found.references;
  return found;
}
async function showAttempt(digest, draw = true) {
  const m = S.m, seq = (S.viewSeq = (S.viewSeq || 0) + 1), cmp = S.cmp && S.cmp.digest !== digest ? S.cmp : null;
  const cur = await loadAttempt(digest, m);
  const diff = cmp ? await call("GET", `${API}/${m}/compare?a=${digest}&b=${cmp.digest}`) : null;
  if (seq !== S.viewSeq || S.m !== m) return;
  Object.assign(S, { cur, cmp, cmpDiff: diff });
  if (draw) render();
}
// Stopping a comparison makes any comparison still loading stale.
function stopComparing() { S.viewSeq = (S.viewSeq || 0) + 1; S.cmp = null; S.cmpDiff = null; }
async function compareWith(digest, draw = true) {
  if (!S.cur || digest === S.cur.digest) return;
  const m = S.m, cur = S.cur, seq = (S.viewSeq = (S.viewSeq || 0) + 1);
  const cmp = await loadAttempt(digest, m);
  const diff = await call("GET", `${API}/${m}/compare?a=${cur.digest}&b=${digest}`);
  if (seq !== S.viewSeq || S.m !== m || S.cur !== cur) return;
  Object.assign(S, { cmp, cmpDiff: diff });
  if (draw) render();
}

// ---- reference line format ------------------------------------------------------------------------
// One phase per line: id | name | film_candidate or substrate | source | d hkl, d hkl
function refLines(refs) {
  return refs.phases.map((p) => [p.id, p.name, p.role, p.source, p.reflections.map((r) => (r.hkl ? `${r.d_angstrom} ${r.hkl}` : String(r.d_angstrom))).join(", ")].join(" | ")).join("\n");
}
function parseRefs(text) {
  const phases = [];
  text.split("\n").forEach((line, i) => {
    if (!line.trim() || line.trim().startsWith("#")) return;
    const parts = line.split("|").map((s) => s.trim());
    const where = `Reference line ${i + 1}`;
    if (parts.length !== 5) throw new Error(`${where}: expected 5 fields separated by "|", found ${parts.length}.`);
    const [id, name, role, source, list] = parts;
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(id)) throw new Error(`${where}: the id uses letters, digits, ".", "_" or "-".`);
    if (role !== "film_candidate" && role !== "substrate") throw new Error(`${where}: the role is film_candidate or substrate.`);
    const reflections = list.split(",").map((s) => s.trim()).filter(Boolean).map((entry) => {
      const [d, ...hkl] = entry.split(/\s+/);
      const value = Number(d);
      if (!Number.isFinite(value) || value <= 0) throw new Error(`${where}: "${entry}" does not start with a d-spacing in Å.`);
      return hkl.length ? { d_angstrom: value, hkl: hkl.join(" ") } : { d_angstrom: value };
    });
    if (!reflections.length) throw new Error(`${where}: list at least one d-spacing.`);
    phases.push({ id, name, role, source, reflections });
  });
  if (!phases.length) throw new Error("List at least one reference phase.");
  return { schema_version: "gixrd-references.v1", phases };
}
// An unedited phase is sent as it was, so it keeps its generation provenance (structure file, hash, tool,
// limitation) and its calculated intensities, which the line format does not show. An edited phase has neither.
function keepProvenance(parsed, shown) {
  const before = new Map(((shown && shown.phases) || []).map((p) => [p.id, p]));
  const same = (a, b) => refLines({ phases: [a] }) === refLines({ phases: [b] });
  return { ...parsed, phases: parsed.phases.map((p) => { const old = before.get(p.id); return old && same(p, old) ? old : p; }) };
}

// ---- structure library: candidate phases by element -------------------------------------------------
// S.lib.chosen maps a library entry id to its role. A run with chosen entries asks the server to calculate
// their lines for this measurement, and those become the references of the new attempt.
const libChosen = () => Object.entries((S.lib && S.lib.chosen) || {});
function libHtml() {
  const L = S.lib || {};
  const rows = (L.items || []).map((e) => `<tr><td><input type="checkbox" data-lib="${esc(e.id)}"${L.chosen[e.id] ? " checked" : ""} aria-label="Use ${esc(e.name)}"></td>
    <td>${esc(e.name)}<br><span class="gx-hint">${esc(e.formula)} · ${esc(e.space_group)}${e.note ? " · " + esc(e.note) : ""}</span></td>
    <td><select data-lib-role="${esc(e.id)}" aria-label="Role of ${esc(e.name)}"><option value="film_candidate"${L.chosen[e.id] !== "substrate" ? " selected" : ""}>Film candidate</option><option value="substrate"${L.chosen[e.id] === "substrate" ? " selected" : ""}>Substrate</option></select></td>
    <td>${sourceLink(e.source)}</td></tr>`).join("");
  const body = L.error ? `<p class="gx-hint">${esc(L.error)}</p>` : L.items == null ? "" : !L.items.length ? '<p class="gx-hint">No library structure is made only of these elements.</p>'
    : `<div class="fx-scroll"><table class="gx"><thead><tr><th></th><th>Structure</th><th>Role</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table></div>
       <p class="gx-hint">Chosen structures replace the reference positions of the next run. Their lines are calculated for this measurement, with powder intensities. A candidate list, not an answer.</p>`;
  return `<div class="row"><label class="field">Structure library, elements <input type="text" name="lib_elements" value="${esc(L.query || "")}" placeholder="Ba, Zr, S, O"></label>
    <label class="field">Leave out lines below (%) <input type="number" name="lib_min" value="${esc(L.min == null ? 1 : L.min)}" min="0.1" max="100" step="any"></label>
    <div class="field"><span aria-hidden="true">&nbsp;</span><button type="button" class="qbtn small" id="lib-find">Find structures</button></div></div>${body}`;
}
function libShow() { const el = $("lib"); if (el) el.innerHTML = libHtml(); showChanges(); }
async function libFind() {
  const f = $("controls").elements, m = S.m;
  S.lib = { ...(S.lib || {}), query: f.lib_elements.value.trim(), min: Number(f.lib_min.value) || 1, chosen: {}, items: null, error: "" };
  const elements = S.lib.query.split(/[\s,]+/).filter(Boolean);
  if (!elements.length) { S.lib.error = "Name the elements, for example Ba, Zr, S, O."; libShow(); return; }
  try {
    const found = await call("GET", `${API}/structures?elements=${encodeURIComponent(elements.join(","))}`);
    if (S.m !== m) return;
    if (found.configured) S.lib.items = found.items; else S.lib.error = "No structure library is configured on this server.";
  } catch (err) { if (S.m !== m) return; S.lib.error = err.message; }
  libShow();
}

// ---- decision tasks (workbench/gixrd_tasks.py) -------------------------------------------------------
// Owner only. A proposed answer key stays closed until the owner opens it, and it grades nothing
// before the owner accepts it. An accept or reject needs a reason and repeats under the same id
// when its answer did not arrive.
const TASK_STAGES = { film_decision: "Film phase and process outcome", candidate_set: "Candidate structures", phase_decision: "Phase decision", discriminating_line: "Discriminating reflection", process_outcome: "Process outcome" };
const TASK_STATUS = { accepted: "Key accepted", rejected: "Key rejected", proposed: "Key proposed, not accepted", no_key: "No key" };
const TASK_CHOICES = { yes: "Yes", no: "No", cannot_assess: "Cannot assess" };
async function tasksLoad(m = S.m) {
  try { const found = await call("GET", `${API}/${m}/tasks`); if (S.m === m) S.tasks = found; }
  catch (err) { if (S.m === m) S.tasks = err.status === 403 ? null : { items: [], structure_names: {}, error: err.message }; }
  if (S.m === m && S.tasks && S.tasks.items.length) await taskRunsLoad(m);
}
// ---- blinded local-model runs on a task (workbench/gixrd_task_runs.py) ----
// Each new run keeps its original grade. Explicit regrades have separate receipts.
// The run rows are written into their task without a rewrite of the panel.
const RUN_GRADES = { pass: "Pass", fail: "Fail", ungraded: "Not graded: no accepted key" };
function taskGradeHtml(grade, stage) {
  if (stage !== "film_decision" || !grade || !grade.phase_correctness) return "";
  return [
    ["Film phase correctness", grade.phase_correctness],
    ["Process outcome correctness", grade.process_correctness],
    ["Phase evidence", grade.evidence_support.phase],
    ["Process evidence", grade.evidence_support.process],
    ["Workflow complete", grade.workflow_completion ? "Yes" : "No"],
    ["Grading eligibility", grade.grading_eligibility],
    ["Proposed scalar", grade.reward === null ? "Unavailable" : grade.reward],
  ].map(([label, value]) => '<br>' + esc(label) + ': ' + esc(String(value).replaceAll('_', ' '))).join("");
}
const taskRunActive = (r) => r.status === "queued" || r.status === "running";
function taskRunsHtml(taskId) {
  const names = (S.tasks && S.tasks.structure_names) || {}, all = S.taskRuns || [];
  const rows = all.filter((r) => r.task_id === taskId).map((r) => `<p class="gx-hint"><a class="mono" href="${API}/${S.m}/task-runs/${esc(r.run_id)}" target="_blank" rel="noopener">${esc(r.run_id)}</a> · ${esc(r.model)} · ${esc((RUN_STATUS[r.status] || [r.status])[0])}${
    r.answer ? ` · Answer: ${taskAnswer(r.answer, names)} · ${esc(r.stage === "film_decision" && r.grade?.result === "ungraded" ? "Not graded" : RUN_GRADES[r.grade?.result] || r.grade?.result || "Grade unavailable")}` : r.ending ? ` · ${esc(ENDINGS[r.ending] || r.ending)}` : ""}${
    taskGradeHtml(r.grade, r.stage)}${
    taskRunActive(r) ? ` <button type="button" class="qbtn small" data-task-stop="${esc(r.run_id)}">Stop</button>` : ""}</p>`).join("");
  return `${rows}<button type="button" class="qbtn small" data-task-run="${esc(taskId)}" ${all.some(taskRunActive) ? "disabled" : ""}>Run the local model on this task</button>
    <span class="gx-hint">The model reads the task text, not the film label.</span>`;
}
function taskRunsShow() {
  const el = $("tasks");
  for (const d of (el && el.querySelectorAll ? el.querySelectorAll("[data-task-runs]") : [])) d.innerHTML = taskRunsHtml(d.dataset.taskRuns);
}
// retry: a refresh that failed is tried again, so a started run gets its row and its Stop control.
function taskRunsPoll(m) {
  if (!S.taskPoll) S.taskPoll = setTimeout(async () => { S.taskPoll = null; if (S.m === m) await taskRunsLoad(m, true); }, 3000);
}
async function taskRunsLoad(m = S.m, retry = false) {
  try { const found = await call("GET", `${API}/${m}/task-runs`); if (S.m !== m) return; S.taskRuns = found.items; }
  catch { if (S.m === m && retry) taskRunsPoll(m); return; }
  taskRunsShow();
  if (S.taskRuns.some(taskRunActive)) taskRunsPoll(m);
}
async function taskRunStart(taskId) {
  const m = S.m, timing = timingBody();
  if (!S.taskRunPending || S.taskRunPending.task !== taskId) S.taskRunPending = { task: taskId, id: newId("taskrun") };
  try {
    await call("POST", `${API}/${m}/tasks/${encodeURIComponent(taskId)}/runs`, { request_id: S.taskRunPending.id, ...(timing ? { timing } : {}) });
    S.taskRunPending = null;
    if (S.m !== m) return;
    taskNoteShow(taskId, "");
    await taskRunsLoad(m, true);
  } catch (err) { if (S.m === m) taskNoteShow(taskId, `The run did not start: ${err.message}`); }
}
async function taskRunStop(runId) {
  const m = S.m, timing = timingBody();
  try { await call("POST", `${API}/${m}/task-runs/${runId}/stop`, timing ? { timing } : {}); } catch (err) { status(`The run did not stop: ${err.message}`, true); }
  if (S.m === m) await taskRunsLoad(m, true);
}
function taskAnswer(a, names) {
  const name = (id) => esc(names[id] || id);
  if (a.kind === "film") return `Film phase: ${taskAnswer(a.phase_identification, names)} · Intended-phase outcome: ${taskAnswer(a.process_outcome, names)}`;
  if (a.kind === "structures") return a.cannot_decide ? "Cannot decide from this evidence" : a.structures.map(name).join(" + ");
  if (a.kind === "line") return `${name(a.structure)}, (${esc(a.hkl)}) ${a.observation === "absent" ? "absent" : "present"}`;
  return TASK_CHOICES[a.choice] || esc(a.choice);
}
function tasksHtml() {
  const T = S.tasks;
  if (!T || (!T.items.length && !T.error)) return "";
  const names = T.structure_names || {}, note = S.taskNote;
  const rows = T.items.map((r) => {
    const t = r.task, last = r.decisions[r.decisions.length - 1];
    const keys = r.keys.map(({ key, record }) => `<details><summary>Proposed key by ${esc(record.proposed_by)}${key === r.accepted_key ? " · accepted" : ""}</summary>
      <ul>${record.accepted.map((a) => `<li>${taskAnswer(a, names)}</li>`).join("")}</ul>
      <p class="gx-hint">Basis: ${esc(record.basis)}</p>
      ${(record.evidence_rules || []).map((rule) => `<p class="gx-hint">Evidence criterion ${esc(rule.criterion_id)}: ${esc(rule.basis)}<br>Supporting observations: ${rule.observation_sha256.map(esc).join(", ")}<br>Contradicting observations: ${(rule.contradicted_observation_sha256 || []).map(esc).join(", ") || "None declared"}</p>`).join("")}
      <label class="field">Reason for your decision <textarea name="task_reason" maxlength="4000"></textarea></label>
      <div class="row"><button type="button" class="qbtn small" data-task-decide="accept" data-task="${esc(t.task_id)}" data-key="${esc(key)}">Accept key</button>
        <button type="button" class="qbtn small" data-task-decide="reject" data-task="${esc(t.task_id)}" data-key="${esc(key)}">Reject key</button></div></details>`).join("");
    return `<article class="gx-card gx-task" data-task-row="${esc(t.task_id)}"><h3>${esc(TASK_STAGES[t.stage] || t.stage)}: ${esc(t.title)} <span class="gx-tag">${esc(TASK_STATUS[r.status] || r.status)}</span></h3>
      <p>${esc(t.question)}${t.max_candidates ? ` <span class="gx-hint">At most ${t.max_candidates} structures.</span>` : ""}</p><p class="gx-hint">${esc(t.context)}</p>
      ${(t.evidence_requirements || []).length ? `<p>Required evidence steps</p><ul>${t.evidence_requirements.map((r) => `<li>${esc(r.decision)}: ${esc(r.description)} (${esc(r.tool)}, ${esc(r.criterion_id)})</li>`).join("")}</ul>` : ""}
      ${t.film_context ? `<dl>${Object.entries(t.film_context).map(([key, value]) => `<dt>${esc(({ chemistry: "Chemistry", intended_process_target: "Intended process target", substrate_material: "Substrate material", substrate_orientation: "Substrate orientation" })[key])}</dt><dd>${value == null ? "Not supplied" : esc(value)}</dd>`).join("")}</dl>` : ""}${keys}
      ${last ? `<p class="gx-hint">${last.decision === "accept" ? "Accepted" : "Rejected"} by ${esc(last.decided_by)}: ${esc(last.reason)}</p>` : ""}
      <div data-task-runs="${esc(t.task_id)}">${taskRunsHtml(t.task_id)}</div>
      <p class="gx-hint err" role="alert" data-task-note="${esc(t.task_id)}">${note && note.task === t.task_id ? esc(note.text) : ""}</p></article>`;
  }).join("");
  return `<h2>Decision tasks</h2><p class="gx-hint">An accepted key grades answers to its task. A proposed key grades nothing. Accepting a key grants no data use.</p>
    ${T.error ? `<p class="gx-hint err" role="alert">The tasks did not load: ${esc(T.error)}</p>` : ""}${rows}`;
}
// Rewritten only when the records change, so an open key and a typed reason stay. A note about a
// decision that was not saved is written into its row without a rewrite, so the reason can be sent again.
function renderTasks() {
  const el = $("tasks"), sig = JSON.stringify([S.m, S.tasks]);
  if (!el || S.tasksShown === sig) return;
  S.tasksShown = sig; el.innerHTML = tasksHtml();
}
function taskNoteShow(task, text) {
  S.taskNote = { task, text };
  const el = $("tasks");
  for (const p of (el && el.querySelectorAll ? el.querySelectorAll("[data-task-note]") : [])) p.textContent = p.dataset.taskNote === task ? text : "";
}
async function taskDecide(taskId, key, decision, reason) {
  const m = S.m, why = String(reason || "").trim();
  if (!why) { taskNoteShow(taskId, "State the reason for this decision."); return; }
  const sig = JSON.stringify([m, taskId, key, decision, why]);
  if (!S.taskPending || S.taskPending.sig !== sig) S.taskPending = { sig, id: newId("decision") };
  const timing = timingBody();
  try {
    await call("POST", `${API}/${m}/tasks/${encodeURIComponent(taskId)}/decisions/${S.taskPending.id}`, { key, decision, reason: why, ...(timing ? { timing } : {}) });
    S.taskPending = null;
    if (S.m !== m) return;
    S.taskNote = null;
    await tasksLoad(m);
  } catch (err) {
    if (S.m !== m) return;
    taskNoteShow(taskId, `The decision was not saved: ${err.message} Use the same button to send it again.`);
    return;
  }
  renderTasks();
}

// ---- unit helpers -----------------------------------------------------------------------------------
const wavelength = () => S.data && S.data.measurement.wavelength_angstrom;
function qToTwoTheta(q) { const l = wavelength(); if (!l) return null; const s = (q * l) / (4 * Math.PI); return s > 0 && s <= 1 ? (2 * Math.asin(s) * 180) / Math.PI : null; }
function twoThetaToQ(t) { const l = wavelength(); return (4 * Math.PI * Math.sin((t * Math.PI) / 360)) / l; }
function profileQ() {
  const p = S.data.profile;
  return p.axis === "q_inv_angstrom" ? p.x : p.x.map(twoThetaToQ);
}
const xOf = (q) => (S.axis === "two_theta" ? qToTwoTheta(q) : q);
const spectrum = () => S.data && S.data.measurement.spectrum;
const axisLabel = () => (S.axis === "two_theta" ? "2θ (°)" : spectrum() ? "q (Å⁻¹, from Kα1)" : "q (Å⁻¹)");
const kalpha2Scale = () => { const s = spectrum(); return s ? s.kalpha2_angstrom / s.kalpha1_angstrom : null; };

// ---- plot ---------------------------------------------------------------------------------------------
// Reference rows label the plot with a short id; the full name is the hover title and in the table.
const plotLabel = (text) => (text.length <= 12 ? text : text.slice(0, 11) + "…");
// Log keeps positive fractions; a nonpositive value has no log and is not drawn (null).
function scaleY(v) { return S.scale === "log" ? (v > 0 ? Math.log10(v) : null) : S.scale === "sqrt" ? Math.sign(v) * Math.sqrt(Math.abs(v)) : v; }
// A path that breaks at undrawn values instead of connecting across them.
function linePath(points, X, Y) {
  let out = "", pen = false;
  for (const [x, v] of points) {
    const y = Y(v);
    if (y == null) { pen = false; continue; }
    out += `${pen ? "L" : "M"}${X(x).toFixed(1)},${y.toFixed(1)}`;
    pen = true;
  }
  return out;
}
// Intensity ticks in data units, placed by the active scale.
function yTicks(lo, hi) {
  if (!(hi > lo)) return [lo];
  if (S.scale !== "log") return ticks(lo, hi, 5);
  const out = [];
  for (let k = Math.floor(Math.log10(lo)); k <= Math.ceil(Math.log10(hi)); k++)
    for (const m of hi / lo < 100 ? [1, 2, 5] : [1]) { const v = m * 10 ** k; if (v >= lo && v <= hi) out.push(Number(v.toPrecision(6))); }
  return out.length ? out : [lo, hi];
}
const tickText = (v) => (Math.abs(v) >= 1e6 || (v !== 0 && Math.abs(v) < 1e-3) ? v.toExponential(1) : String(Number(v.toPrecision(4))));
function ticks(lo, hi, n = 7) {
  const step0 = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(step0))), step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(Number(v.toPrecision(10)));
  return out;
}
function decimate(xs, ys, x0, x1, columns) {
  const pts = [];
  if (xs.length <= columns * 2) { xs.forEach((x, i) => { if (x >= x0 && x <= x1) pts.push([x, ys[i]]); }); return pts; }
  const width = (x1 - x0) / columns;
  let bucket = -1, lo = null, hi = null;
  const flush = () => { if (lo) { pts.push(lo[0] < hi[0] ? lo : hi); pts.push(lo[0] < hi[0] ? hi : lo); } };
  xs.forEach((x, i) => {
    if (x < x0 || x > x1) return;
    const b = Math.floor((x - x0) / width);
    if (b !== bucket) { flush(); bucket = b; lo = hi = [x, ys[i]]; }
    else { if (ys[i] < lo[1]) lo = [x, ys[i]]; if (ys[i] > hi[1]) hi = [x, ys[i]]; }
  });
  flush();
  return pts;
}
// One plot drawing serves the workbench (mainPlot) and the focused call review (focusSpec). A spec
// names its box, the attempt and comparison it draws, the reference set, the analysis region to
// shade (null: none), an optional q band (rows returned by read_profile) and its own zoom.
function mainPlot() {
  return { box: $("plot"), legend: $("legend"), cur: S.cur, cmp: S.cmp, refs: currentRefs(), region: shownSettings(), band: null,
    view: S.view, setView: (v) => { S.view = v; } };
}
function renderPlot(P = mainPlot()) {
  const box = P.box, width = Math.max(480, Math.round(box.clientWidth || 900)), refs = P.refs;
  const rows = refs ? refs.phases.length : 0, H = (P.height || 360) + rows * 16, M = { l: 64, r: 16, t: 14, b: 40 + rows * 16 }, W = width;
  const qs = profileQ(), ys = S.data.profile.intensity;
  const xsAll = qs.map(xOf);
  const valid = xsAll.map((x) => x != null);
  const full = [xsAll.find((x, i) => valid[i]), [...xsAll].reverse().find((x) => x != null)];
  const [x0, x1] = P.view || full;
  const result = P.cur && P.cur.result, settings = P.region;
  const pts = decimate(xsAll.filter((x, i) => valid[i]), ys.filter((y, i) => valid[i]), x0, x1, W - M.l - M.r);
  const bgPts = result ? decimate(result.curve.q.map(xOf), result.curve.background, x0, x1, W - M.l - M.r) : [];
  const drawn = pts.concat(bgPts).map((p) => p[1]).filter((v) => scaleY(v) != null);
  const hidden = S.scale === "log" ? pts.filter((p) => !(p[1] > 0)).length : 0;
  const dataLo = drawn.length ? Math.min(...drawn) : 1, dataHi = drawn.length ? Math.max(...drawn) : 10;
  let y0 = scaleY(dataLo), y1 = scaleY(dataHi);
  if (!(y1 > y0)) { y0 -= 1; y1 += 1; }
  y1 += (y1 - y0) * 0.08;
  const X = (x) => M.l + ((x - x0) / (x1 - x0)) * (W - M.l - M.r);
  const Y = (v) => { const s = scaleY(v); return s == null ? null : M.t + (1 - (s - y0) / (y1 - y0)) * (H - M.t - M.b); };
  const plotBottom = H - M.b;
  const path = (p) => linePath(p, X, Y);
  const parts = [];
  yTicks(dataLo, dataHi).forEach((t) => { const y = Y(t); if (y != null && y >= M.t && y <= plotBottom) parts.push(`<line x1="${M.l - 4}" x2="${M.l}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--ink-3)"/><text x="${M.l - 6}" y="${(y + 3.5).toFixed(1)}" font-size="10.5" text-anchor="end" fill="var(--ink-3)">${tickText(t)}</text>`); });
  const rx0 = settings ? xOf(settings.q_min) : null, rx1 = settings ? xOf(settings.q_max) : null;
  if (rx0 != null && rx0 > x0) parts.push(`<rect x="${M.l}" y="${M.t}" width="${Math.max(0, X(Math.min(rx0, x1)) - M.l)}" height="${plotBottom - M.t}" fill="var(--line-soft)"/>`);
  if (rx1 != null && rx1 < x1) parts.push(`<rect x="${X(Math.max(rx1, x0))}" y="${M.t}" width="${Math.max(0, W - M.r - X(Math.max(rx1, x0)))}" height="${plotBottom - M.t}" fill="var(--line-soft)"/>`);
  const band = P.band && [xOf(P.band[0]), xOf(P.band[1])].sort((a, b) => a - b);
  if (band && band[0] != null && band[1] != null && band[1] >= x0 && band[0] <= x1) {
    const bx0 = X(Math.max(band[0], x0)), bx1 = X(Math.min(band[1], x1));
    parts.push(`<rect x="${bx0.toFixed(1)}" y="${M.t}" width="${Math.max(2, bx1 - bx0).toFixed(1)}" height="${plotBottom - M.t}" fill="var(--accent-soft)"/>`);
  }
  ticks(x0, x1).forEach((t) => parts.push(`<line x1="${X(t)}" x2="${X(t)}" y1="${plotBottom}" y2="${plotBottom + 4}" stroke="var(--ink-3)"/><text x="${X(t)}" y="${plotBottom + 16}" font-size="11" text-anchor="middle" fill="var(--ink-3)">${t}</text>`));
  parts.push(`<text x="${(M.l + W - M.r) / 2}" y="${H - 4}" font-size="12" text-anchor="middle" fill="var(--ink-2)">${axisLabel()}</text>`);
  parts.push(`<text transform="translate(14 ${(M.t + plotBottom) / 2}) rotate(-90)" font-size="12" text-anchor="middle" fill="var(--ink-2)">Intensity (${S.scale === "log" ? "log₁₀" : S.scale === "sqrt" ? "√" : "linear"}, as supplied)</text>`);
  parts.push(`<line x1="${M.l}" x2="${W - M.r}" y1="${plotBottom}" y2="${plotBottom}" stroke="var(--line-strong)"/><line x1="${M.l}" x2="${M.l}" y1="${M.t}" y2="${plotBottom}" stroke="var(--line-strong)"/>`);
  parts.push(`<path d="${path(pts)}" fill="none" stroke="var(--obs)" stroke-width="1.1"/>`);
  if (bgPts.length) parts.push(`<path d="${path(bgPts)}" fill="none" stroke="var(--bgline)" stroke-width="1.4" stroke-dasharray="5 3"/>`);
  if (result) result.peaks.forEach((p) => {
    const x = xOf(p.q);
    if (x == null || x < x0 || x > x1) return;
    const raw = result.curve.intensity[nearest(result.curve.q, p.q)], open = p.status === "unexplained";
    const px = X(x), py = (Y(raw) ?? M.t + 18) - 6;
    parts.push(`<path d="M${px - 5},${py - 9}L${px + 5},${py - 9}L${px},${py}Z" fill="${open ? "var(--hold)" : "var(--fg)"}"/><text x="${px}" y="${py - 12}" font-size="11" text-anchor="middle" fill="${open ? "var(--hold)" : "var(--ink-2)"}">${p.index}${open ? "?" : ""}</text>`);
  });
  if (P.cmp) P.cmp.result.peaks.forEach((p) => {
    const x = xOf(p.q);
    if (x == null || x < x0 || x > x1) return;
    parts.push(`<circle cx="${X(x)}" cy="${M.t + 8}" r="4.5" fill="none" stroke="var(--accent)" stroke-width="1.6"/>`);
  });
  if (refs) refs.phases.forEach((phase, row) => {
    const y = plotBottom + 24 + row * 16, color = phase.role === "substrate" ? "var(--ink-3)" : COLORS[row % COLORS.length];
    const compared = result && result.phases.find((c) => c.id === phase.id);
    phase.reflections.forEach((r, i) => {
      const x = xOf((2 * Math.PI) / r.d_angstrom);
      if (x == null || x < x0 || x > x1) return;
      const matched = compared && compared.reflections[i] && compared.reflections[i].peak != null;
      parts.push(`<line x1="${X(x)}" x2="${X(x)}" y1="${y - 6}" y2="${y + 6}" stroke="${color}" stroke-width="${matched ? 2.6 : 1.2}" ${matched ? "" : 'stroke-dasharray="2 2"'}/>`);
      const k2 = kalpha2Scale() && xOf(((2 * Math.PI) / r.d_angstrom) * kalpha2Scale());
      if (k2 != null && k2 >= x0 && k2 <= x1) parts.push(`<line x1="${X(k2)}" x2="${X(k2)}" y1="${y - 3}" y2="${y + 3}" stroke="${color}" stroke-width="1" opacity=".55"/>`);
    });
    parts.push(`<text x="${M.l - 6}" y="${y + 4}" font-size="10.5" text-anchor="end" fill="${color}"><title>${esc(phaseLabel(phase))}</title>${esc(plotLabel(phaseLabel(phase)))}</text>`);
  });
  parts.push(`<line class="gx-cross" x1="0" x2="0" y1="${M.t}" y2="${plotBottom}" stroke="var(--accent)" stroke-width="1" visibility="hidden"/><rect class="gx-brush" y="${M.t}" height="${plotBottom - M.t}" fill="var(--accent-soft)" opacity=".6" visibility="hidden"/>`);
  const label = `Measured intensity versus ${axisLabel()}, ${result ? result.peaks.length + " detected peaks, " + result.unexplained_peaks.length + " unexplained" : "no analysis yet"}. The peak table below lists every value.`;
  box.innerHTML = `<span class="gx-readout"></span><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${parts.join("")}</svg>`;
  box._geom = { X, x0, x1, M, W, toX: (px) => x0 + ((px - M.l) / (W - M.l - M.r)) * (x1 - x0), full };
  P.legend.innerHTML = `<span><span class="gx-swatch" style="background:var(--obs)"></span>Measured</span>${result ? '<span><span class="gx-swatch" style="background:var(--bgline)"></span>Background (dashed)</span><span>▼ Detected peak · <span style="color:var(--hold)">▼? no reference within tolerance</span></span>' : ""}${P.cmp ? `<span style="color:var(--accent)">○ Peaks of compared attempt #${attemptNumber(P.cmp.digest)}</span>` : ""}${refs ? (result ? "<span>Ticks: reference positions, solid when a peak lies within tolerance, dashed when none does</span>" : "<span>Ticks: reference positions. No analysis is drawn, so no peak is matched to them.</span>") : ""}${refs && kalpha2Scale() ? "<span>Short faint ticks: the same positions for Kα2. Counts hold Kα1 and Kα2 together.</span>" : ""}${settings ? "<span>Shaded: outside the analysis region</span>" : ""}${P.band ? '<span><span class="gx-swatch" style="background:var(--accent-soft);height:10px"></span>Band: the profile rows returned to the agent</span>' : ""}${hidden ? `<span style="color:var(--hold)">Log scale: ${hidden} plotted point${hidden === 1 ? "" : "s"} with zero or negative intensity not drawn; the line breaks there</span>` : ""}`;
}
function nearest(xs, v) { let best = 0; for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i] - v) < Math.abs(xs[best] - v)) best = i; return best; }
// spec: a function returning the box's current plot spec, so zoom applies to the plot it was made on.
function plotEvents(box, spec) {
  let start = null;
  const local = (ev) => { const svg = box.querySelector("svg"), r = svg.getBoundingClientRect(); return ((ev.clientX - r.left) / r.width) * box._geom.W; };
  box.addEventListener("pointermove", (ev) => {
    const g = box._geom; if (!g) return;
    const px = local(ev), x = g.toX(px), cross = box.querySelector(".gx-cross"), readout = box.querySelector(".gx-readout");
    if (px < g.M.l || px > g.W - g.M.r) { cross.setAttribute("visibility", "hidden"); readout.textContent = ""; return; }
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    const q = S.axis === "two_theta" ? twoThetaToQ(x) : x, tt = qToTwoTheta(q), qs = profileQ(), i = nearest(qs, q);
    readout.textContent = `2θ ${tt != null ? tt.toFixed(3) + "°" : "–"} · q ${q.toFixed(4)} Å⁻¹${spectrum() ? " (Kα1)" : ""} · d ${((2 * Math.PI) / q).toFixed(4)} Å · I ${S.data.profile.intensity[i]}${S.data.measurement.intensity_unit ? " " + S.data.measurement.intensity_unit : ""}`;
    if (start != null) { const brush = box.querySelector(".gx-brush"); brush.setAttribute("x", Math.min(start, px)); brush.setAttribute("width", Math.abs(px - start)); brush.setAttribute("visibility", "visible"); }
  });
  box.addEventListener("pointerdown", (ev) => { if (box._geom) { start = local(ev); box.setPointerCapture(ev.pointerId); } });
  box.addEventListener("pointerup", (ev) => {
    if (start == null) return;
    const g = box._geom, end = local(ev), start0 = start, a = g.toX(Math.min(start, end)), b = g.toX(Math.max(start, end));
    start = null;
    if (Math.abs(end - start0) > 8) { const P = spec(); if (P) { P.setView([Math.max(a, g.x0), Math.min(b, g.x1)]); renderPlot(spec()); } }
    else box.querySelector(".gx-brush")?.setAttribute("visibility", "hidden");
  });
  box.addEventListener("pointerleave", () => { const readout = box.querySelector(".gx-readout"); if (readout) readout.textContent = ""; });
  box.addEventListener("dblclick", () => { const P = spec(); if (P) { P.setView(null); renderPlot(spec()); } });
}

// ---- settings form ----------------------------------------------------------------------------------
const currentRefs = () => (S.cur ? S.cur.references : S.data && S.data.references);
const shownSettings = () => (S.cur ? S.cur.attempt.settings : S.data.defaults);
function field(name, label, value, attrs = "", hint = "") {
  return `<label class="field">${label}<input type="number" step="any" name="${name}" value="${esc(value)}" ${attrs}>${hint ? `<span class="gx-hint">${hint}</span>` : ""}</label>`;
}
// The region is entered on the plotted axis. In 2θ it converts to q with the Kα1 wavelength; an
// untouched value keeps its exact stored q, so a display round trip never moves the region.
function regionField(name, label, q) {
  const twoTheta = S.axis === "two_theta" && qToTwoTheta(q) != null, shown = twoTheta ? qToTwoTheta(q) : q;
  const axis = twoTheta ? "two_theta" : "q", title = `${label} ${twoTheta ? "2θ (°)" : "q (Å⁻¹)"}`;
  const attrs = { value: String(shown), dataset: { shown: String(shown), q: String(q), axis, label: title } };
  return `<label class="field">${title}<input type="number" step="any" name="${name}" value="${esc(shown)}" data-shown="${esc(shown)}" data-q="${esc(q)}" data-axis="${axis}" data-label="${esc(title)}"><span class="gx-hint" data-hint="${name}">${esc(regionHint(attrs))}</span></label>`;
}
// The stored q of a region field. Messages name the field as displayed, for example "Start 2θ (°)".
function regionQ(input) {
  const v = input.value.trim(), label = input.dataset.label;
  if (v === input.dataset.shown) return Number(input.dataset.q);
  if (v === "" || !Number.isFinite(Number(v))) throw new Error(`${label} needs a number.`);
  const n = Number(v);
  if (input.dataset.axis === "two_theta") {
    if (!(n > 0 && n < 180)) throw new Error(`${label} must be between 0 and 180°.`);
    return twoThetaToQ(n);
  }
  if (!(n > 0)) throw new Error(`${label} must be greater than 0.`);
  return n;
}
// Every change to a region field, typed or set by the page, refreshes its hint.
function refreshHint(input) { const hint = input.parentNode && input.parentNode.querySelector("[data-hint]"); if (hint) hint.textContent = regionHint(input); }
// The other coordinate of the value now in the field, so the hint never describes an old value.
function regionHint(input) {
  try {
    const q = regionQ(input);
    if (input.dataset.axis === "two_theta") return `q ${q.toFixed(5)} Å⁻¹${spectrum() ? " (Kα1)" : ""}`;
    const t = qToTwoTheta(q);
    return t == null ? "" : `2θ ${t.toFixed(3)}°`;
  } catch (err) { return err.message; }
}
function toleranceHint(s) {
  const mid = (s.q_min + s.q_max) / 2, a = qToTwoTheta(mid - s.match_tolerance_q / 2), b = qToTwoTheta(mid + s.match_tolerance_q / 2);
  return a != null && b != null ? `About ${(b - a).toFixed(3)}° 2θ at the middle of the region` : "";
}
function renderControls(keep = null) {
  const s = keep || shownSettings(), b = s.background, p = s.peaks, refs = currentRefs();
  const a = s.absence || (S.data && S.data.defaults && S.data.defaults.absence) || { min_relative_intensity: 20, detection_sigma: 3 };
  $("controls").innerHTML = `<div class="gx-form">
    <fieldset><legend>Peak region</legend>${regionField("q_min", "Start", s.q_min)}${regionField("q_max", "End", s.q_max)}
      <div class="field"><span aria-hidden="true">&nbsp;</span><button type="button" class="qbtn small" id="use-view">Use the zoomed range</button></div></fieldset>
    <fieldset><legend>Background</legend>
      <label class="field">Method<select name="method">${[["rolling_minimum", "Rolling minimum"], ["polynomial", "Polynomial, clipped"], ["none", "None"]].map(([v, l]) => `<option value="${v}" ${b.method === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      ${field("window_q", "Window (Å⁻¹)", b.window_q, 'min="0" data-bg="rolling_minimum"', "Full width in q, centered on each point")}
      ${field("polynomial_order", "Order", b.polynomial_order, 'min="0" max="6" step="1" data-bg="polynomial"')}
      ${field("clip_iterations", "Clip passes", b.clip_iterations, 'min="0" max="100" step="1" data-bg="polynomial"')}</fieldset>
    <fieldset><legend>Peak detection</legend>
      ${field("prominence", "Min prominence (% of net range)", +(p.min_prominence_fraction * 100).toPrecision(6), 'min="0" max="100"')}
      ${field("min_width_q", "Min width (Å⁻¹)", p.min_width_q, 'min="0"', "Width at half prominence, in q")}
      ${field("min_separation_q", "Min separation (Å⁻¹)", p.min_separation_q, 'min="0"', "Between peak positions, in q")}</fieldset>
    <fieldset><legend>Position match</legend>${field("match_tolerance_q", "Tolerance |Δq| (Å⁻¹)", s.match_tolerance_q, 'min="0" max="0.5"', toleranceHint(s))}</fieldset>
    <fieldset><legend>Absent strong lines</legend>
      ${field("strong_min", "Strong line from (% of strongest)", a.min_relative_intensity, 'min="0" max="100"', "References with calculated intensities only")}
      ${field("strong_sigma", "Detection limit (standard errors)", a.detection_sigma, 'min="0" max="20"')}</fieldset>
  </div>
  <details><summary class="linkbtn">Reference positions (${refs ? refs.phases.length : 0} phases)</summary>
    <label class="field"><textarea name="refs" rows="${Math.min(8, (refs ? refs.phases.length : 1) + 1)}" class="mono" spellcheck="false">${esc(refs ? refLines(refs) : "")}</textarea>
    <span class="gx-hint">id | name | film_candidate or substrate | source | d hkl, d hkl. d-spacings in Å.</span></label>
    <div id="lib">${libHtml()}</div></details>
  <label class="field">Why this change <span class="gx-hint">(optional, saved with the attempt)</span><textarea name="rationale" rows="2" maxlength="2000"></textarea></label>
  <p class="gx-changes" id="changes"></p>
  <div class="row"><button type="submit" class="btn" id="run">${S.pending ? "Retry the same request" : S.cur ? "Run as new attempt" : "Run analysis"}</button><button type="button" class="qbtn" id="reset">Reset to shown attempt</button></div>
  <p class="gx-hint">Defaults are software starting values, not validated scientific thresholds. Every run is stored as a new attempt linked to the one shown.</p>`;
  syncBackgroundFields();
  showChanges();
}
function syncBackgroundFields() {
  const f = $("controls"), method = f.elements.method.value;
  f.querySelectorAll("[data-bg]").forEach((el) => { el.closest("label").classList.toggle("hidden", el.dataset.bg !== method); });
}
function readSettings() {
  const f = $("controls").elements, s = shownSettings(), num = (name) => {
    const v = f[name].value.trim();
    if (v === "" || !Number.isFinite(Number(v))) throw new Error(`${f[name].closest("label").firstChild.textContent.trim()} needs a number.`);
    return Number(v);
  };
  const method = f.method.value;
  const qMin = regionQ(f.q_min), qMax = regionQ(f.q_max);
  if (!(qMax > qMin)) throw new Error(`${f.q_min.dataset.label} must be below ${f.q_max.dataset.label}.`);
  return { schema_version: "gixrd-settings.v1", q_min: qMin, q_max: qMax,
    background: { method, polynomial_order: method === "polynomial" ? Math.round(num("polynomial_order")) : s.background.polynomial_order,
      clip_iterations: method === "polynomial" ? Math.round(num("clip_iterations")) : s.background.clip_iterations,
      window_q: method === "rolling_minimum" ? num("window_q") : s.background.window_q },
    peaks: { min_prominence_fraction: num("prominence") / 100, min_width_q: num("min_width_q"), min_separation_q: num("min_separation_q") },
    match_tolerance_q: num("match_tolerance_q"),
    // The absent-line test of the form, or of the shown attempt when the form has no such fields.
    ...(f.strong_min && f.strong_sigma ? { absence: { min_relative_intensity: num("strong_min"), detection_sigma: num("strong_sigma") } } : s.absence ? { absence: s.absence } : {}) };
}
function flat(o, prefix = "", out = {}) { for (const [k, v] of Object.entries(o)) { const key = prefix ? `${prefix}.${k}` : k; if (v && typeof v === "object" && !Array.isArray(v)) flat(v, key, out); else out[key] = v; } return out; }
function showChanges() {
  const el = $("changes");
  if (!el) return;
  try {
    const a = flat(shownSettings()), b = flat(readSettings()), diff = Object.keys(b).filter((k) => a[k] !== b[k] && !(typeof a[k] === "number" && Math.abs(a[k] - b[k]) < 1e-12));
    const refsChanged = $("controls").elements.refs.value.trim() !== (currentRefs() ? refLines(currentRefs()) : "").trim();
    const lib = libChosen().length;
    el.textContent = diff.length || refsChanged || lib ? `Changed from the shown attempt: ${[...diff.map((k) => `${k} ${a[k]} → ${b[k]}`), ...(lib ? [`references from ${lib} library ${lib === 1 ? "structure" : "structures"}`] : refsChanged ? ["reference positions"] : [])].join("; ")}` : "";
  } catch (err) { el.textContent = err.message; }
}
async function runAnalysis(ev) {
  ev.preventDefault();
  if (S.busy) return;
  if (S.loading || !S.data) { status("Wait until the measurement has loaded.", true); return; }
  const m = S.m;
  let body;
  try {
    const f = $("controls").elements, refsText = f.refs.value.trim();
    const refsChanged = refsText !== (currentRefs() ? refLines(currentRefs()) : "").trim();
    const lib = libChosen();
    body = S.pending || { request_id: newId("run"), parent: S.cur ? S.cur.digest : null, settings: readSettings(),
      ...(lib.length ? { library: { structures: lib.map(([id, role]) => ({ id, role })), min_relative_intensity: (S.lib && S.lib.min) || 1 } }
        : refsChanged ? { references: keepProvenance(parseRefs(refsText), currentRefs()) } : {}), ...(f.rationale.value.trim() ? { rationale: f.rationale.value.trim() } : {}) };
  } catch (err) { status(`Analysis not run: ${err.message}`, true); return; }
  const timing = timingBody();
  S.busy = true; S.pending = body; status("Running the analysis…");
  try {
    const answer = await call("POST", `${API}/${m}/attempts`, { ...body, ...(timing ? { timing } : {}) });
    if (S.m !== m) return; // another measurement opened meanwhile; its own load shows its records
    S.pending = null;
    if (S.lib) S.lib.chosen = {};  // the new attempt now holds those references
    await refreshRecords(m);
    await showAttempt(answer.digest, false);
    if (S.m !== m) return;
    status(answer.replayed ? "This request was already stored. Showing the stored attempt." : `Attempt #${attemptNumber(answer.digest)} stored.`);
  } catch (err) {
    if (S.m !== m) return;
    if (err.status && err.status < 500) S.pending = null; // a refused request is known; change settings and run again
    status(err.status ? `Analysis not run: ${err.message}` : "The server did not confirm the analysis. Retry sends the same request, so it cannot run twice.", true);
  } finally {
    S.busy = false;
  }
  if (S.m === m) render();
}

// ---- attempts, comparison, peaks, references, provenance --------------------------------------------------
const attemptNumber = (digest) => S.attempts.findIndex((a) => a.digest === digest) + 1;
function renderHistory() {
  if (!S.attempts.length) { $("history").innerHTML = '<p class="muted">No attempt yet. Run the analysis to store the first one.</p>'; return; }
  $("history").innerHTML = `<ol class="gx-hist">${[...S.attempts].reverse().map((a) => {
    const n = attemptNumber(a.digest), cur = S.cur && S.cur.digest === a.digest, cmp = S.cmp && S.cmp.digest === a.digest;
    return `<li aria-current="${cur}"><b>#${n}</b> · ${esc(new Date(a.created_at_utc).toLocaleString())} · ${esc(a.actor.principal_id)} (${esc(a.actor.principal_type)})${a.parent ? ` · from #${attemptNumber(a.parent)}` : ""}
      <br>${a.peaks} peaks · ${a.unexplained} unexplained${a.rationale ? `<span class="why">${esc(a.rationale)}</span>` : ""}
      <span class="row">${cur ? '<span class="chip pass">Shown</span>' : `<button type="button" class="qbtn small" data-show="${a.digest}">Show</button>`}${cur ? "" : cmp ? '<span class="chip mark">Compared</span> <button type="button" class="qbtn small" data-uncompare="1">Stop comparing</button>' : `<button type="button" class="qbtn small" data-compare="${a.digest}">Compare with shown</button>`}</span></li>`;
  }).join("")}</ol>`;
}
function renderCompare() {
  const d = S.cmpDiff;
  if (!d) { $("compare").innerHTML = ""; return; }
  const a = attemptNumber(d.a), b = attemptNumber(d.b);
  $("compare").innerHTML = `<h2>Attempt #${a} compared with #${b}</h2><div class="gx-card">
    <p class="gx-hint">${esc(d.note)} Peaks pair when |Δq| ≤ ${d.pairing_tolerance_q} Å⁻¹, the smaller tolerance of the two attempts.</p>
    <table class="gx"><thead><tr><th>Setting</th><th>#${a}</th><th>#${b}</th></tr></thead><tbody>${d.settings_changed.length ? d.settings_changed.map((c) => `<tr><td class="mono">${esc(c.setting)}</td><td class="num">${esc(c.a)}</td><td class="num">${esc(c.b)}</td></tr>`).join("") : '<tr><td colspan="3" class="muted">Same settings</td></tr>'}
      ${d.references_changed ? '<tr><td>Reference positions</td><td colspan="2">Changed</td></tr>' : ""}</tbody></table>
    <p>${d.paired_peaks.length} peaks in both · only in #${a}: ${d.only_a.length ? d.only_a.map((i) => "peak " + i).join(", ") : "none"} · only in #${b}: ${d.only_b.length ? d.only_b.map((i) => "peak " + i).join(", ") : "none"} · unexplained #${a}: ${d.unexplained_a.length}, #${b}: ${d.unexplained_b.length}</p>
    <table class="gx"><thead><tr><th>Reference</th><th class="num">Matched in #${a}</th><th class="num">Matched in #${b}</th></tr></thead><tbody>${d.phases.map((p) => `<tr><td>${phaseLink(phaseOf(S.cur && S.cur.references, p.id) ? S.cur.references : S.cmp && S.cmp.references, p.id, phaseOf(S.cur && S.cur.references, p.id) ? S.cur.digest : S.cmp && S.cmp.digest)}</td><td class="num">${p.a_matched == null ? "absent" : `${p.a_matched} of ${p.a_in_region}`}</td><td class="num">${p.b_matched == null ? "absent" : `${p.b_matched} of ${p.b_in_region}`}</td></tr>`).join("")}</tbody></table></div>`;
}
// ---- reference names ---------------------------------------------------------------------------------
// A phase reads by its reference name, linked to the reference page (IDs, source, reflections,
// provenance). The name comes from the exact reference set of the attempt or call shown. Without that
// set the view shows a loading or unavailable state, never a name from another set.
const phaseOf = (refs, id) => (refs && Array.isArray(refs.phases) ? refs.phases.find((p) => p.id === id) || null : null);
// The label tables, selectors and plots show: the recorded name without database identifiers or
// the legacy FTO comparison annotation. Scientific qualifiers remain. The full
// recorded name, ids and qualifiers are on the reference page. The recorded data is never changed.
const DB_ID = /\s*,?\s*\b(?:COD|ICSD|AMCSD|ICDD|PDF|CCDC|CSD|MP|mp)[\s#:-]*\d[\d-]*\b/g;
function phaseLabel(p) {
  const label = String((p && p.name) || "").replace(/\s*\(possible FTO comparison\)/gi, "").replace(DB_ID, "").replace(/\s*\(\s*\)/g, "").replace(/[\s,;:]+$/, "").trim();
  return label || "Unnamed reference";
}
const refUrl = (id, attempt) => `/gixrd?m=${encodeURIComponent(S.m)}${attempt ? `&a=${encodeURIComponent(attempt)}` : ""}&ref=${encodeURIComponent(id)}`;
// refs is the exact set, or { pending } while it loads, or { failed } / null when it is not available.
// A name that cannot be resolved says so; the recorded id stays in the exact result below.
function phaseLink(refs, id, attempt) {
  const p = phaseOf(refs, id);
  if (p) return `<a class="gx-ref" href="${esc(refUrl(id, attempt))}" target="_blank" rel="noopener">${esc(phaseLabel(p))}</a>`;
  if (refs && refs.pending) return '<span class="gx-hint">Loading name…</span>';
  return `<span class="gx-hint">${refs && refs.phases ? "Not in this reference set" : "Name unavailable"} · see the exact result</span>`;
}
// Whether a claim names a phase, so its attempt's reference set is needed (and fetched) only then.
const namesPhase = (c) => Boolean(c && (String(c.target || "").startsWith("phase:") || c.assigned_to));
// A claim target as a scientist reads it: a linked phase label, or "peak 4".
function claimTarget(target, refs, attempt) {
  const t = String(target || "");
  return t.startsWith("phase:") ? phaseLink(refs, t.slice(6), attempt) : `<span class="mono">${esc(t.replace(/^peak:/, "peak "))}</span>`;
}
const signed = (v, digits = 4) => (v == null || !Number.isFinite(Number(v)) ? "–" : `${Number(v) >= 0 ? "+" : "−"}${Math.abs(Number(v)).toFixed(digits)}`);
const PEAK_STATUS = { unexplained: "No match", one_reference: "Match", several_references: "Multiple matches" };  // plain text: a position match, not an approval
// One peak table for the workbench and the tool-call views: one line per match in Reference, hkl and Δq.
function peakTable(peaks, refs, attempt, full) {
  // One fixed single line per match in Reference, hkl and Δq, so the three columns stay aligned.
  const lines = (p, f) => (p.explained_by.length ? p.explained_by.map((e) => `<div class="gx-m">${f(e)}</div>`).join("") : '<div class="gx-m">–</div>');
  const status = (p) => PEAK_STATUS[p.status] || (p.explained_by.length > 1 ? PEAK_STATUS.several_references : p.explained_by.length ? PEAK_STATUS.one_reference : PEAK_STATUS.unexplained);
  const n = (v, f) => (v == null || !Number.isFinite(Number(v)) ? "–" : f(Number(v)));
  return `<table class="gx gx-peaks"><thead><tr><th class="num">#</th><th class="num">q (Å⁻¹)</th><th class="num">d (Å)</th><th class="num">2θ (°)</th>${full ? '<th class="num">Net height</th><th class="num">Prominence</th><th class="num">Width at ½ prom. (Å⁻¹)</th>' : ""}<th>Reference</th><th>hkl</th><th class="num">Δq (Å⁻¹)</th><th>Status</th></tr></thead><tbody>${peaks.map((p) => `<tr>
    <td class="num">${p.index}</td><td class="num mono">${n(p.q, (v) => v.toFixed(4))}</td><td class="num mono">${n(p.d_angstrom, (v) => v.toFixed(4))}</td><td class="num mono">${n(p.two_theta_deg, (v) => v.toFixed(3))}</td>
    ${full ? `<td class="num mono">${n(p.net_height, (v) => v.toPrecision(4))}</td><td class="num mono">${n(p.prominence, (v) => v.toPrecision(4))}</td><td class="num mono">${n(p.fwhm_q, (v) => v.toFixed(4))}</td>` : ""}
    <td>${lines(p, (e) => `${phaseLink(refs, e.phase, attempt)}${e.line === "kalpha2" ? ' <span class="gx-tag">Kα2</span>' : ""}${e.role === "substrate" ? ' <span class="gx-tag">substrate</span>' : ""}`)}</td>
    <td class="mono">${lines(p, (e) => esc(e.hkl || "–"))}</td><td class="num mono">${lines(p, (e) => signed(e.delta_q))}</td><td class="nowrap">${status(p)}</td></tr>`).join("")}</tbody></table>`;
}
function renderPeaks() {
  const r = S.cur && S.cur.result;
  if (!r) { $("peaks").innerHTML = '<p class="muted">Run the analysis to detect peaks.</p>'; return; }
  if (!r.peaks.length) { $("peaks").innerHTML = '<p class="muted">No peak passed the detection settings in this region.</p>'; return; }
  $("peaks").innerHTML = `<div class="fx-scroll">${peakTable(r.peaks, S.cur.references, S.cur.digest, true)}</div>`;
}
const MATCH_LIMITS = "Positions are a supplied selection, not every reflection. Calculated powder intensities, where a reference has them, only mark its strong lines. Absent: a strong line with no peak and no signal above the detection limit. Texture can suppress reflections, so absent lines weigh against a candidate and do not exclude a textured film. Coverage: share of the analyzed region within the tolerance of a reference position. In region counts only positions inside the measured points of the analyzed region.";
const UNMATCHED_SHOWN = 12;
const pct = (v) => `${Math.round(v * 100)}%`;
const lineName = (x) => esc(x.hkl || `d ${x.d_angstrom} Å`);
function strongCell(c) {
  if (!c || !c.strong) return "–";
  const t = c.strong;
  return `${t.matched} of ${t.in_region} with a peak${t.absent ? ` · <b>${t.absent} absent</b>` : ""}${t.not_assessable ? ` · ${t.not_assessable} not assessable` : ""}`;
}
function unmatchedCell(c) {
  if (!c) return "–";
  const missing = c.reflections.filter((x) => x.in_region && x.peak == null);
  if (!missing.length) return "none";
  if (!c.strong) return missing.slice(0, UNMATCHED_SHOWN).map(lineName).join(", ") + (missing.length > UNMATCHED_SHOWN ? ` and ${missing.length - UNMATCHED_SHOWN} more` : "");
  const absent = missing.filter((x) => x.strong === "absent"), open = missing.filter((x) => x.strong === "not_assessable"), rest = missing.length - absent.length - open.length;
  return [absent.length ? `Absent: ${absent.map(lineName).join(", ")}` : "", open.length ? `Not assessable: ${open.map(lineName).join(", ")}` : "", rest ? `${rest} weaker` : ""].filter(Boolean).join(" · ");
}
function renderRefs() {
  const r = S.cur && S.cur.result, refs = currentRefs();
  if (!refs) { $("refs").innerHTML = ""; return; }
  const cover = r && r.coverage != null ? `<p class="gx-hint"${r.coverage >= 0.5 ? ' role="note"' : ""}>Coverage ${pct(r.coverage)}.${r.coverage >= 0.5 ? " <b>A peak anywhere in this region is likely to lie within the tolerance of some reference position. Weigh absent strong lines.</b>" : ""}</p>` : "";
  $("refs").innerHTML = `${cover}<div class="fx-scroll"><table class="gx"><thead><tr><th>Reference</th><th>Role</th><th class="num">In region</th><th class="num">With a peak</th><th class="num">Coverage</th><th>Strong lines</th><th>No peak at (hkl)</th></tr></thead><tbody>${refs.phases.map((p, row) => {
    const c = r && r.phases.find((x) => x.id === p.id);
    return `<tr><td><span style="color:${p.role === "substrate" ? "var(--ink-3)" : COLORS[row % COLORS.length]}">■</span> ${phaseLink(refs, p.id, S.cur && S.cur.digest)}</td><td>${p.role === "substrate" ? "Substrate" : "Film candidate"}</td>
      <td class="num">${c ? c.in_region : "–"}</td><td class="num">${c ? c.matched : "–"}</td><td class="num">${c && c.coverage != null ? pct(c.coverage) : "–"}</td><td>${strongCell(c)}</td><td class="mono">${unmatchedCell(c)}</td></tr>`;
  }).join("")}</tbody></table></div>
  <details class="gx-prov"><summary>Matching limits</summary><p class="gx-hint">${esc(MATCH_LIMITS)}</p></details>`;
}
// Imported source text becomes a link only as an absolute http or https URL. Anything else, such
// as a javascript: value, is shown as plain text.
function sourceLink(value) {
  let url = null;
  try { url = new URL(String(value)); } catch {}
  return url && (url.protocol === "https:" || url.protocol === "http:") && /^https?:\/\//i.test(String(value).trim())
    ? `<a href="${esc(url.href)}" rel="noreferrer noopener" target="_blank">${esc(value)}</a>` : esc(value);
}
function kv(rows) { return `<dl class="gx-kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`; }
function incidenceText(g) { return g && g.incidence_angle_deg != null ? `${g.incidence_angle_deg}°` : "not supplied"; }
function renderProvenance() {
  const d = S.data, m = d.measurement, a = S.cur && S.cur.attempt, r = S.cur && S.cur.result;
  const resolved = r ? Object.entries(r.resolved).map(([k, v]) => [k, `<span class="mono">${esc(Array.isArray(v) ? v.map((x) => Number(x).toPrecision(5)).join(", ") : v)}</span>`]) : [];
  let html = `<h3>Measurement</h3>${kv([
      ["Measurement", `<span class="mono">${esc(d.digest)}</span>`],
      ["Original file", `${esc(m.original.name)} · ${esc(m.original.format)} · ${m.original.size_bytes} bytes · <span class="mono">${esc(m.original.sha256)}</span> · <a href="${API}/${d.digest}/original" download="${esc(m.original.name)}">Download original</a>`],
      ["Parsed profile", `<span class="mono">${esc(m.profile_sha256)}</span> · ${m.points} points · axis ${m.axis === "two_theta_deg" ? "2θ (°)" : "q (Å⁻¹)"}`],
      ["Imported by", esc(m.imported_by)], ["Specimen source", esc(m.specimen.source)],
      ["Geometry", `${m.geometry && m.geometry.mode === "fixed_incidence_detector_scan" ? "fixed-incidence detector scan" : "scan geometry not supplied"}, incidence ${incidenceText(m.geometry)}`],
      ["Refraction correction", `${{ not_applied: "not applied by the source", applied_by_source: "applied by the source", not_stated: "not stated by the source" }[m.geometry ? m.geometry.source_refraction_correction : "not_stated"]}. PhaseEval applies none.`],
      ["Instrument", m.instrument ? esc(m.instrument) : '<span class="missing">not supplied</span>'],
      ...(m.substrate.notes ? [["Substrate notes", esc(m.substrate.notes)]] : []),
      ...(Object.keys(m.source_ids).length ? [["Source identifiers", esc(Object.entries(m.source_ids).map(([k, v]) => `${k} ${v}`).join(" · "))]] : []),
      ...(m.source_reported_peaks ? [["Source-reported peaks", "Kept in the original file. Not used by this analysis."]] : []),
      ...(m.spectrum ? [["X-ray lines", `Kα1 ${m.spectrum.kalpha1_angstrom} Å, Kα2 ${m.spectrum.kalpha2_angstrom} Å, Kα2/Kα1 ratio ${m.spectrum.kalpha2_to_kalpha1_ratio ?? '<span class="missing">not stated</span>'}. Counts hold both lines; Kα2 is not stripped. q uses Kα1.`]] : []),
      ...(m.intensity_unit ? [["Intensity", `${esc(m.intensity_unit)}, unchanged from the file`]] : []),
      ...(m.conversion ? [["Conversion", esc(m.conversion)]] : []),
      ...Object.entries(m.source_metadata || {}).map(([k, v]) => [`File: ${k}`, esc(v)]),
      ["Not supplied", m.not_supplied.length ? esc(m.not_supplied.join(", ")) : "none"]])}
    ${m.public_source ? `<h3>Public source</h3>${kv([
      ["Dataset", `${sourceLink(m.public_source.url)} · DOI ${esc(m.public_source.doi)} · ${esc(m.public_source.version)}`],
      ["License", esc(m.public_source.license)], ["Attribution", esc(m.public_source.attribution)],
      ["Archive", `${esc(m.public_source.archive)} · <span class="mono">${esc(m.public_source.archive_sha256)}</span> · member ${esc(m.public_source.archive_member)}`],
      ["Publication", sourceLink(m.public_source.publication)],
      ["Specimen context", esc(m.public_source.context)], ["Intended use", esc(m.public_source.intended_use)]])}` : ""}
    ${(m.attachments || []).length ? `<h3>Source files</h3><table class="gx"><thead><tr><th>File</th><th>Role</th><th>SHA-256</th><th>Note</th></tr></thead><tbody>${m.attachments.map((f) => `<tr><td><a href="${API}/${d.digest}/files/${esc(f.sha256)}" download="${esc(f.name)}">${esc(f.name)}</a> <span class="gx-hint">${f.size_bytes} bytes</span></td><td>${esc(f.role.replace(/_/g, " "))}</td><td class="mono">${esc(f.sha256)}</td><td>${esc(f.note || "")}</td></tr>`).join("")}</tbody></table>` : ""}`;
  html += `
    ${a ? `<h3>Attempt #${attemptNumber(S.cur.digest)}</h3>${kv([
      ["Attempt", `<span class="mono">${esc(S.cur.digest)}</span>`], ["Parent", a.parent ? `#${attemptNumber(a.parent)} <span class="mono">${esc(short(a.parent))}</span>` : "none"],
      ["Actor", `${esc(a.actor.principal_id)} (${esc(a.actor.principal_type)})`], ["Created", esc(a.created_at_utc)],
      ["Settings", `<span class="mono">${esc(JSON.stringify(a.settings))}</span>`], ["References", `<span class="mono">${esc(a.references_sha256)}</span>`],
      ["Result", `<span class="mono">${esc(a.result_sha256)}</span>`], ["Tool", esc(Object.entries(a.tool).map(([k, v]) => `${k} ${v}`).join(" · "))], ...resolved])}` : ""}
    <h3>Scope</h3><ul>${d.scope.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>`;
  $("prov").innerHTML = html;
}
function renderHead() {
  if (!S.data) { $("head").innerHTML = S.list.length ? (S.m ? '<p class="muted">Choose a measurement.</p>' : "") : '<h1>GIXRD workflow</h1><p class="gx-question">Import a measured grazing-incidence profile, or open the synthetic example to try the workflow. The public measured demonstration appears here after <span class="mono">python -m phaseeval.gixrd_public</span> installs it (docs/gixrd.md).</p>'; return; }
  // A compact head keeps the plot on the first screen. Instrument, refraction status, licensing and
  // the full source context stay in Provenance and scope.
  const m = S.data.measurement, g = m.geometry, p = m.public_source, s = m.spectrum;
  const lines = s ? `Kα1 ${s.kalpha1_angstrom} + Kα2 ${s.kalpha2_angstrom} Å, q from Kα1`
    : m.wavelength_angstrom == null ? '<span class="missing">not supplied</span>' : m.wavelength_angstrom + " Å";
  const badge = m.specimen.synthetic ? '<span class="chip hold">Synthetic software example · not measured · not for evaluation, training or scientific claims</span>'
    : p ? `<span class="chip mark">Public data · ${esc(p.license)} · demonstration only</span> <span class="gx-hint">${esc(m.specimen.source)} Details in Provenance and scope.</span>`
    : `<span class="gx-hint">${esc(m.specimen.source)}</span>`;
  if (focusOn()) {
    const tag = m.specimen.synthetic ? '<span class="chip hold" title="Not measured. Not for evaluation, training or scientific claims.">Synthetic example</span>'
      : p ? `<span class="chip mark" title="${esc(`${p.license}. Demonstration only. ${m.specimen.source}`)}">Public data</span>` : "";
    $("head").innerHTML = `<div class="fx-head"><h1>${esc(m.specimen.label)}</h1> ${tag}
      <span class="gx-facts"><span><b>Incidence</b> ${incidenceText(g)}</span><span><b>X-ray</b> ${lines}</span></span>
      <details class="fx-more"><summary class="linkbtn">Question and sample</summary><p class="gx-question"><b>Question.</b> ${esc(m.question)}</p>
        <p class="gx-facts"><span><b>Substrate</b> ${m.substrate.material ? esc(m.substrate.material) : '<span class="missing">not supplied</span>'}${m.substrate.orientation ? ` (${esc(m.substrate.orientation)})` : ""}</span><span>${esc(m.specimen.source)}</span></p></details></div>`;
    return;
  }
  $("head").innerHTML = `<p class="gx-facts">${badge}</p><h1>${esc(m.specimen.label)}</h1>
    <p class="gx-question"><b>Question.</b> ${esc(m.question)}</p>
    <p class="gx-facts"><span><b>Incidence</b> ${incidenceText(g)}${g && g.mode === "fixed_incidence_detector_scan" ? ", fixed" : ""}</span><span><b>X-ray lines</b> ${lines}</span>
      <span><b>Substrate</b> ${m.substrate.material ? esc(m.substrate.material) : '<span class="missing">not supplied</span>'}${m.substrate.orientation ? ` (${esc(m.substrate.orientation)})` : ""}</span></p>`;
}
function segButtons(id, options, current, attr) {
  $(id).innerHTML = options.map(([v, l, off]) => `<button type="button" data-${attr}="${v}" aria-pressed="${current === v}" ${off ? 'disabled title="Needs a wavelength"' : ""}>${l}</button>`).join("");
}
// Both plots after a scale, theme or size change. The focused review draws only while it is shown.
function redrawPlots() {
  if (!S.data) return;
  renderPlot(); segButtons("scale-seg", SCALES, S.scale, "scale");
  const P = focusSpec();
  if (P) keepFocus($("fx-main"), renderFocusMain);
}

// ---- judgment ----------------------------------------------------------------------------------------
// A draft lives in this browser per principal, measurement and attempt, so it survives a reload and
// other tabs see it. Its submission id travels with it, so two tabs can never store it twice.
const DRAFT_KEY = "phaseeval.gixrd.draft.";
const draftKey = () => (S.me && S.m && S.cur ? `${DRAFT_KEY}${S.me}|${S.m}|${S.cur.digest}` : null);
function draft() {
  const key = S.cur ? S.cur.digest : "";
  if (!S.drafts[key]) {
    let kept = null;
    try { kept = JSON.parse(localStorage.getItem(draftKey()) || "null"); } catch {}
    S.drafts[key] = kept && typeof kept.submission_id === "string" && kept.claims && typeof kept.claims === "object"
      ? { submission_id: kept.submission_id, claims: kept.claims, reason: String(kept.reason || ""), preference: kept.preference || null,
          preference_for: typeof kept.preference_for === "string" ? kept.preference_for : null }
      : { submission_id: newId("judgment"), claims: {}, reason: "", preference: null, preference_for: null };
  }
  return S.drafts[key];
}
// A preference counts only for the comparison it was chosen in. Comparing another attempt, a reload
// with another comparison, or an older draft without preference_for needs a fresh choice.
const boundPreference = (D) => (S.cmp && D.preference && D.preference_for === S.cmp.digest ? D.preference : null);
function draftSave() { const key = draftKey(); if (key) try { localStorage.setItem(key, JSON.stringify(draft())); } catch {} }
function renderSide() {
  const side = $("side");
  if (!S.data) { side.innerHTML = ""; return; }
  const exportLink = `<p><a href="${API}/${S.m}/export.json">Download the review record (JSON)</a></p>`;
  const saved = S.judgments.length ? `<h2>Saved judgments</h2><ul class="gx-hist">${[...S.judgments].reverse().map(({ judgment: j }) => `<li>Attempt #${attemptNumber(j.attempt)} · ${esc(new Date(j.created_at_utc).toLocaleString())}<span class="why">${j.claims.map((c) => { const refs = S.cur && S.cur.digest === j.attempt ? S.cur.references : namesPhase(c) ? callRefs({ attempt: j.attempt }) : null;
      return `${claimTarget(c.target, refs, j.attempt)}: ${esc(c.call.replace(/_/g, " "))}${c.assigned_to ? ` to ${phaseLink(refs, c.assigned_to, j.attempt)}` : ""}`; }).join(" · ")}</span><span class="why">${esc(j.reason)}</span></li>`).join("")}</ul>` : "";
  if (!S.cur) { side.innerHTML = `<h2>Your judgment</h2><p class="muted">Run the analysis first. A judgment names one stored attempt.</p>${saved}${exportLink}`; return; }
  const D = draft(), r = S.cur.result, refs = S.cur.references;
  const peaks = r.peaks.filter((p) => S.allPeaks || p.status !== "one_reference");
  // title is markup for the eye; label is the plain accessible name of the group and its fields.
  const claim = (target, title, label, options) => {
    const c = D.claims[target] || {};
    return `<div class="gx-claim" data-target="${esc(target)}"><div class="name">${title}</div>
      <span class="seg mini" role="group" aria-label="${esc(label)}">${options.map(([v, l]) => `<button type="button" data-call="${v}" aria-pressed="${c.call === v}">${l}</button>`).join("")}</span>
      ${c.call === "assigned" ? `<select data-assign aria-label="Reference assigned to ${esc(label)}"><option value="">Choose the reference</option>${refs.phases.map((p) => `<option value="${esc(p.id)}" ${c.assigned_to === p.id ? "selected" : ""}>${esc(phaseLabel(p))}</option>`).join("")}</select>` : ""}
      ${c.call ? `<input type="text" data-reason maxlength="4000" placeholder="Reason, citing the evidence" value="${esc(c.reason || "")}" aria-label="Reason for ${esc(label)}">` : ""}</div>`;
  };
  const chosen = Object.entries(D.claims).filter(([, c]) => c.call);
  const incomplete = chosen.some(([, c]) => !(c.reason || "").trim() || (c.call === "assigned" && !c.assigned_to));
  const preference = boundPreference(D);
  const ready = chosen.length && !incomplete && D.reason.trim() && (!S.cmp || preference);
  side.innerHTML = `<h2>Your judgment on attempt #${attemptNumber(S.cur.digest)}</h2>
    <p class="gx-hint">Scientific judgment only. It grants no evaluation or training use. Data use is decided separately in Data review.</p>
    <h2>Reference hypotheses</h2>${refs.phases.map((p) => { const c = r.phases.find((x) => x.id === p.id); return claim(`phase:${p.id}`, `${phaseLink(refs, p.id, S.cur.digest)} <span class="gx-hint">${p.role === "substrate" ? "substrate" : "film candidate"} · ${c ? `${c.matched} of ${c.in_region} positions with a peak` : ""}</span>`, phaseLabel(p), PHASE_CALLS); }).join("")}
    <h2>Peaks ${S.allPeaks ? "" : "without a single reference"}</h2>${peaks.length ? peaks.map((p) => { const tt = p.two_theta_deg == null ? "" : `2θ ${p.two_theta_deg.toFixed(3)}° · `; return claim(`peak:${p.index}`, `Peak ${p.index} <span class="gx-hint mono">${tt}q ${p.q.toFixed(4)} · d ${p.d_angstrom.toFixed(4)} Å</span>`, `Peak ${p.index}, ${tt}d ${p.d_angstrom.toFixed(4)} Å`, PEAK_CALLS); }).join("") : '<p class="muted">None.</p>'}
    <button type="button" class="linkbtn" id="all-peaks">${S.allPeaks ? "Show only peaks without a single reference" : "Show every peak"}</button>
    ${S.cmp ? `<h2>Compared with attempt #${attemptNumber(S.cmp.digest)}</h2><span class="seg mini" role="group" aria-label="Preferred analysis">${PREFERENCES.map(([v, l]) => `<button type="button" data-pref="${v}" aria-pressed="${preference === v}">${l}</button>`).join("")}</span>` : ""}
    <label class="field">Overall reason<textarea id="j-reason" rows="3" maxlength="4000" placeholder="What the evidence shows and what remains unresolved">${esc(D.reason)}</textarea></label>
    <div class="row"><button type="button" class="btn" id="j-save" ${ready ? "" : "disabled"}>Save judgment</button></div>
    <p class="gx-hint">${chosen.length ? "" : "Make at least one call. "}${incomplete ? "Give a reason for every call. " : ""}${D.reason.trim() ? "" : "Give an overall reason. "}${S.cmp && !preference ? `Choose a preference for the comparison with attempt #${attemptNumber(S.cmp.digest)}.` : ""}</p>
    ${saved}${exportLink}`;
}
async function saveJudgment() {
  if (S.loading || !S.cur) { status("Wait until the measurement has loaded.", true); return; }
  // The save is bound to the measurement, attempt and draft version it sent. Its answer clears
  // only that draft, and only if nobody edited it meanwhile.
  const m = S.m, digest = S.cur.digest, key = draftKey(), D = draft(), sent = JSON.stringify(D), timing = timingBody();
  const preference = boundPreference(D);
  if (S.cmp && !preference) { status(`Judgment not saved: choose a preference for the comparison with attempt #${attemptNumber(S.cmp.digest)}.`, true); renderSide(); return; }
  const claims = Object.entries(D.claims).filter(([, c]) => c.call).map(([target, c]) => ({ target, call: c.call, reason: c.reason.trim(), ...(c.call === "assigned" ? { assigned_to: c.assigned_to } : {}) }));
  const body = { submission_id: D.submission_id, attempt: digest, result_sha256: S.cur.attempt.result_sha256, claims, reason: D.reason.trim(),
    ...(S.cmp ? { compared_with: S.cmp.digest, preference } : {}), ...(timing ? { timing } : {}) };
  status("Saving the judgment…");
  try {
    await call("POST", `${API}/${m}/judgments`, body);
    // Newer content, from storage (any tab) first, else this tab's memory, survives as a new judgment.
    const now = S.drafts[digest];
    let kept = null, newer = null;
    try { kept = key ? localStorage.getItem(key) : null; } catch {}
    if (kept !== null && kept !== sent) { try { newer = JSON.parse(kept); } catch {} }
    else if (now && JSON.stringify(now) !== sent) newer = now;
    if (newer) {
      newer = { ...newer, submission_id: newId("judgment") }; // not a replay of the saved one
      S.drafts[digest] = newer;
      try { if (key) localStorage.setItem(key, JSON.stringify(newer)); } catch {}
    } else {
      delete S.drafts[digest];
      try { if (key) localStorage.removeItem(key); } catch {}
    }
    if (S.m !== m) return;
    await refreshRecords(m);
    if (S.m !== m) return;
    if (S.agent.run && !agentActive(S.agent.run)) await agentReviewLoad(m); // the judgment changes what a new packet freezes
    if (S.m !== m) return;
    status("Judgment saved. It grants no evaluation or training use.");
  } catch (err) {
    if (S.m !== m) return;
    status(err.status ? `Judgment not saved: ${err.message}` : "The server did not confirm the judgment. Save again: the same submission cannot be stored twice.", true);
  }
  render();
}

// ---- local model agent (workbench/gixrd_agent.py) ------------------------------------------------------
// The owner starts a development run of the server-configured local model on this measurement. The
// server executes the model's tool calls through the shared analysis path and records each step; the
// page polls the record while a run is active. An answer for an older measurement or run selection
// (S.agent.seq) changes nothing. Tool-call panels keep their open state across refreshes.
const RUN_STATUS = { queued: ["Queued", "mark"], running: ["Running", "mark"], completed: ["Ended", "pass"], failed: ["Failed", "stop"], cancelled: ["Stopped", "hold"], interrupted: ["Interrupted", "hold"] };
const ENDINGS = { submitted: "The model submitted conclusions.", no_submission: "The model answered without a submission.", budget_exhausted: "A budget ran out before a submission.",
  provider_error: "A model request failed.", tool_error: "Stored evidence failed its integrity check.", harness_error: "The harness failed.", stopped_by_owner: "Stopped by the owner.", interrupted: "The server stopped during the run." };
const BUDGET_FIELDS = [["max_turns", "Model responses"], ["max_tool_calls", "Tool calls"], ["max_seconds", "Total time (s)"], ["request_timeout_seconds", "Limit per model request (s)"],
  ["max_output_tokens", "Output tokens per response"], ["max_context_chars", "Context per request (characters)"]];
const CALL_STATE = { success: ["Done", "pass"], rejected: ["Refused", "hold"], failure: ["Failed", "stop"], not_executed: ["Not executed", "hold"] };
const agentActive = (run) => Boolean(run && (run.status === "queued" || run.status === "running"));
const when = (iso) => (iso ? esc(new Date(iso).toLocaleTimeString()) : "");
function agentReset(runId = null) {
  Object.assign(S.agent, { runs: [], run: null, runId, pending: null, busy: false, stopping: false, polling: false, fetchedAt: null, error: "", formFor: null, open: new Set(), recordsDue: false,
    review: null, fbDrafts: {}, fbBusy: {}, fbError: {}, packetBusy: false });
  S.agent.seq += 1;
  S.focus = null;
}
async function agentRefresh(m = S.m) {
  if (!m || !S.agent.config) return false;
  const seq = (S.agent.seq += 1), id = S.agent.runId;
  S.agent.polling = true;
  try {
    const runs = (await call("GET", `${API}/${m}/agent-runs`)).items;
    const run = id ? await call("GET", `${API}/${m}/agent-runs/${id}`) : null;
    if (seq !== S.agent.seq || S.m !== m || S.agent.runId !== id) return false;
    const before = S.agent.run;
    // A run adopted by a refresh whose attempt list then failed was never rendered; render it now.
    const changed = !before || !run || before.updated_at_utc !== run.updated_at_utc || Boolean(S.agent.recordsDue);
    const grew = run && (!before || before.attempts.length !== run.attempts.length || before.status !== run.status);
    Object.assign(S.agent, { runs, run, fetchedAt: Date.now(), error: "" });
    // New agent attempts join the attempt list, so they can be shown, compared and judged. The need
    // stays until an attempt-list refresh succeeds, because the run itself is already adopted.
    if (grew) S.agent.recordsDue = true;
    if (S.agent.recordsDue && (await refreshRecords(m)) && S.m === m) { S.agent.recordsDue = false; if (S.data) renderHistory(); }
    if (seq !== S.agent.seq || S.m !== m) return false;
    // An ended run's feedback and data review status load once per run version.
    const review = run && !agentActive(run) && (changed || !S.agent.review || S.agent.review.for !== run.run_id);
    if (review) await agentReviewLoad(m, id);
    if (seq !== S.agent.seq || S.m !== m) return false;
    renderAgentRuns();
    if (changed || review) renderAgentRun();
    agentFresh();
    return true;
  } catch (err) {
    if (seq === S.agent.seq && S.m === m) { S.agent.error = err.message; agentFresh(); }
    return false;
  } finally {
    if (seq === S.agent.seq) S.agent.polling = false;
  }
}
// Polls while a run is active, while a selected run has not loaded, and while new agent attempts
// still need the attempt list, so a failed refresh is retried.
function agentTick() {
  const a = S.agent;
  if (!S.m && S.me && !S.refPage && !S.queue.loading && Date.now() - S.queue.tried > (queueJobsActive() ? 3000 : 15000)) { queueLoad(); return; }
  if (!S.m || !S.data || a.polling) return;
  if (agentActive(a.run) || a.runs.some(agentActive) || (a.runId && !a.run) || a.recordsDue) agentRefresh();
  else { agentFresh(); agentReviewPoll(); }
}
// An ended run does not change, but feedback or a data-use decision saved in another tab does. The
// same tick reloads the open run's review state and renders only when it changed. While the owner
// types in the run panel the render waits, so focus and the input stay; drafts live in S.agent.
const agentTyping = () => { const el = document.activeElement;
  return Boolean(el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || "") && ["agent-run", "fx-side"].some((id) => { const box = $(id); return box && typeof box.contains === "function" && box.contains(el); })); };
async function agentReviewPoll() {
  const a = S.agent, run = a.run, m = S.m;
  if (!run || agentActive(run) || !a.review || a.review.for !== run.run_id || a.reviewPolling || a.packetBusy || Object.values(a.fbBusy).some(Boolean)) return;
  const before = JSON.stringify(a.review);
  a.reviewPolling = true;
  try { await agentReviewLoad(m, run.run_id, true); } finally { a.reviewPolling = false; }
  if (S.m !== m || a.runId !== run.run_id) return;
  if (JSON.stringify(a.review) !== before) a.reviewDue = true;
  if (a.reviewDue && !agentTyping()) { a.reviewDue = false; renderAgentRun(); }
}
// A poll still in flight for the earlier selection becomes stale and cannot clear polling, so the
// selection change clears it.
async function agentOpen(id) {
  Object.assign(S.agent, { runId: id, run: null, open: new Set(), polling: false, review: null });
  S.agent.seq += 1;
  if (S.focus && S.focus.run !== id) { S.focus = null; if (S.data) renderFocus(); }
  renderAgentRuns(); renderAgentRun(); setUrl();
  if (id) await agentRefresh();
}
function readAgentBudget() {
  const c = S.agent.config, out = {};
  for (const [key, label] of BUDGET_FIELDS) {
    const input = $(`agent-b-${key}`), b = c.budget[key], v = input && input.value != null ? String(input.value).trim() : String(b.default), n = Number(v);
    if (!/^\d+$/.test(v) || n < b.minimum || n > b.maximum) throw new Error(`${label} must be a whole number from ${b.minimum} to ${b.maximum}.`);
    out[key] = n;
  }
  return out;
}
// A start that the server did not confirm is retried with the same request id, so a double click or
// a retry can never start two runs.
async function agentStart() {
  if (S.agent.busy) return;
  if (S.loading || !S.data) { status("Wait until the measurement has loaded.", true); return; }
  const m = S.m;
  let body;
  try {
    const task = $("agent-task") && $("agent-task").value != null ? String($("agent-task").value).trim() : "";
    body = S.agent.pending || { request_id: newId("agent"), budget: readAgentBudget(), ...(task ? { task } : {}) };
  } catch (err) { status(`Agent run not started: ${err.message}`, true); return; }
  // Review timing is current at each send, so a retry carries the newer cumulative time. The server
  // keeps it out of the start's identity.
  const timing = timingBody();
  Object.assign(S.agent, { busy: true, pending: body });
  agentButton(); status("Starting the agent run…");
  try {
    const answer = await call("POST", `${API}/${m}/agent-runs`, { ...body, ...(timing ? { timing } : {}) });
    if (S.m !== m) return;
    S.agent.pending = null;
    await agentOpen(answer.run_id);
    if (S.m !== m) return;
    status(answer.replayed ? "This start was already stored. Showing its run." : "Agent run started. Its calls and results appear here as they arrive.");
  } catch (err) {
    if (S.m !== m) return;
    if (err.status && err.status < 500) S.agent.pending = null; // a refused start is known; change it and start again
    status(err.status ? `Agent run not started: ${err.message}` : "The server did not confirm the start. Retry sends the same request, so it cannot start two runs.", true);
    // A run already active, for example one started before a reload, appears in the list and blocks Start.
    if (err.status === 409) await agentRefresh(m);
  } finally {
    S.agent.busy = false;
  }
  if (S.m === m) agentButton();
}
async function agentStop() {
  const m = S.m, id = S.agent.runId;
  if (!id || S.agent.stopping) return;
  const timing = timingBody();
  S.agent.stopping = true; renderAgentRun();
  try {
    const answer = await call("POST", `${API}/${m}/agent-runs/${id}/stop`, timing ? { timing } : {});
    if (S.m === m) status(answer.message);
  } catch (err) {
    if (S.m === m) status(`The stop was not confirmed: ${err.message}. Press Stop run again.`, true);
  } finally {
    S.agent.stopping = false;
  }
  if (S.m === m && S.agent.runId === id) await agentRefresh(m);
}
function agentFresh() {
  const el = $("agent-fresh"), run = S.agent.run;
  if (!el) return;
  if (!run) { el.textContent = S.agent.error ? `Not refreshed: ${S.agent.error}` : ""; return; }
  const ago = S.agent.fetchedAt == null ? null : Math.max(0, Math.round((Date.now() - S.agent.fetchedAt) / 1000));
  el.textContent = `${S.agent.error ? `Not refreshed: ${S.agent.error}. Retrying. ` : ""}Server record updated ${new Date(run.updated_at_utc).toLocaleTimeString()} · checked ${ago == null ? "never" : `${ago} s ago`}${agentActive(run) ? " · refreshing every 2 s while the run is active" : ""}`;
}
function agentButton() {
  const b = $("agent-start");
  if (!b) return;
  const active = S.agent.runs.find(agentActive);
  b.disabled = Boolean(S.agent.busy || S.loading || active);
  b.textContent = S.agent.busy ? "Starting…" : S.agent.pending ? "Retry the same start" : active ? `Run ${active.run_id} is active` : "Start agent run";
}
function renderAgent() { renderAgentForm(); renderAgentRuns(); renderAgentRun(); agentFresh(); }
// The form keeps the owner's edits until another measurement opens.
function renderAgentForm() {
  const c = S.agent.config, box = $("agent-form");
  if (!c) { box.innerHTML = `<p class="muted">${S.agent.error ? esc(`The agent settings did not load: ${S.agent.error}`) : "Loading the agent settings…"}</p>`; S.agent.formFor = null; return; }
  if (S.agent.formFor === S.m && $("agent-start")) { agentButton(); return; }
  S.agent.formFor = S.m;
  const m = S.data.measurement;
  box.innerHTML = `<p class="gx-facts"><span class="chip mark">Development run</span>${c.configured ? `<span><b>Model</b> <span class="mono">${esc(c.model)}</span></span>` : ""}</p>
    ${c.configured ? '<p class="gx-hint">The agent analyzes this measurement with your analysis tools. Its attempts join the list for your review.</p>' : ""}
    <details><summary class="linkbtn">What the agent reads and the limits of a run</summary>
      <p class="gx-hint">${esc(c.purpose)}</p>${kv([["Reads", esc(c.model_reads.join("; "))], ["Never reads", esc(c.model_never_reads.join("; "))],
        ...(c.endpoint ? [["Endpoint", esc(c.endpoint)]] : []), ...(m.public_source ? [["Public data", "This measurement is public, so it can be in the model's training data. A run on it is not a blind test."]] : [])])}</details>
    ${c.configured ? `<details><summary class="linkbtn">Task and budget</summary>
      <label class="field">Task <span class="gx-hint">(the measurement's question unless you edit it)</span><textarea id="agent-task" rows="3" maxlength="4000">${esc(m.question)}</textarea></label>
      <div class="gx-form">${BUDGET_FIELDS.map(([key, label]) => { const b = c.budget[key]; return `<label class="field">${label}<input type="number" step="1" id="agent-b-${key}" value="${b.default}" min="${b.minimum}" max="${b.maximum}"><span class="gx-hint">${b.minimum} to ${b.maximum}</span></label>`; }).join("")}</div>
      <p class="gx-hint">Defaults are software starting values, not tuned limits. The run ends at the first limit it reaches.</p></details>
      <div class="row"><button type="button" class="btn" id="agent-start">Start agent run</button></div>`
    : `<p class="gx-banner">No local model is configured on this server. ${esc(c.problem || "Set PHASEEVAL_GIXRD_AGENT_BASE_URL and PHASEEVAL_GIXRD_AGENT_MODEL before starting PhaseEval.")}</p>`}`;
  agentButton();
}
function renderAgentRuns() {
  const rows = S.agent.runs;
  $("agent-runs").innerHTML = rows.length ? `<h3>Runs on this measurement</h3><ol class="gx-hist">${[...rows].reverse().map((r) => {
    const [label, chip] = RUN_STATUS[r.status] || [r.status, "hold"], cur = S.agent.runId === r.run_id;
    return `<li aria-current="${cur}"><b class="mono">${esc(r.run_id)}</b> · <span class="chip ${chip}">${esc(label)}</span> · ${esc(new Date(r.created_at_utc).toLocaleString())} · <span class="mono">${esc(r.model)}</span>
      <br>${r.turns} of ${r.max_turns} responses · ${r.tool_calls} tool calls · ${r.attempts.length} attempts${r.submitted ? " · conclusions submitted" : ""}${r.ending ? `<span class="why">${esc(ENDINGS[r.ending] || r.ending)}</span>` : ""}
      <span class="row">${cur ? '<span class="chip pass">Open</span>' : `<button type="button" class="qbtn small" data-agent-run="${esc(r.run_id)}">Open</button>`}${!agentActive(r) && r.tool_calls ? `<button type="button" class="qbtn small" data-fx-enter="${esc(r.run_id)}">Review its calls</button>` : ""}</span></li>`;
  }).join("")}</ol>` : S.agent.config && S.agent.config.configured ? '<p class="muted">No agent run on this measurement yet.</p>' : "";
  agentButton();
}
function renderAgentRun() {
  const run = S.agent.run, box = $("agent-run");
  if (!run) { box.innerHTML = S.agent.runId ? '<p class="muted">Loading the run…</p><p class="gx-hint" id="agent-fresh"></p>' : ""; focusRefreshReview(); return; }
  const [label, chip] = RUN_STATUS[run.status] || [run.status, "hold"], cfg = run.config, active = agentActive(run), served = cfg.served_model;
  const calls = focusCalls(run).length;
  box.innerHTML = `<h3>Run <span class="mono">${esc(run.run_id)}</span> <span class="chip ${chip}">${esc(label)}</span></h3>
    <p class="gx-facts"><span><b>Model</b> <span class="mono">${esc(cfg.model)}</span>${served && served.root_name ? ` (${esc(served.root_name)})` : ""}</span>
      <span><b>Responses</b> ${run.counts.turns} of ${cfg.budget.max_turns}</span><span><b>Tool calls</b> ${run.counts.tool_calls} of ${cfg.budget.max_tool_calls}</span>
      <span><b>Started</b> ${run.started_at_utc ? esc(new Date(run.started_at_utc).toLocaleString()) : "not yet"}</span>${run.ended_at_utc ? `<span><b>Ended</b> ${esc(new Date(run.ended_at_utc).toLocaleString())}</span>` : ""}</p>
    ${run.detail ? `<p class="${run.status === "failed" || run.status === "interrupted" ? "gx-banner" : "gx-hint"}">${esc(run.detail)}</p>` : ""}
    ${run.status === "completed" ? '<p class="gx-hint">Ended under the harness rules. This is not scientific acceptance. Show its attempts in the plot, compare them, rerun with your own settings and save a judgment.</p>' : ""}
    ${!active && calls ? `<p class="row"><button type="button" class="btn" data-fx-enter="${esc(run.run_id)}">Review the ${calls} tool calls one at a time</button><span class="gx-hint">Evidence, call and your feedback side by side.</span></p>` : ""}
    <p class="row">${active ? `<button type="button" class="btn" id="agent-stop" ${S.agent.stopping ? "disabled" : ""}>${S.agent.stopping ? "Stopping…" : "Stop run"}</button>` : ""}<a class="qbtn small" href="${API}/${esc(run.measurement)}/agent-runs/${esc(run.run_id)}/trace.json" download>Download the full trace (JSON)</a>${active ? "" : `<a class="qbtn small" href="${API}/${esc(run.measurement)}/agent-runs/${esc(run.run_id)}/review.json" download>Download your review of this run (JSON)</a>`}<button type="button" class="qbtn small" data-agent-close="1">Close</button></p>
    <p class="gx-hint" id="agent-fresh" aria-live="polite"></p>
    ${agentSubmission(run)}${agentDataUse(run)}
    <h3>Steps</h3>${run.steps.filter((s) => s.source !== "system").map(agentStep).join("")}
    ${active ? '<p class="muted">Waiting for the next model response or tool result…</p>' : ""}
    ${agentConfig(run)}`;
  focusRefreshReview();
}
function agentStep(s) {
  const at = `<span class="when">${when(s.timestamp)}</span>`;
  if (s.source === "user") return `<div class="gx-step"><b>Task</b> ${at}<div class="said">${esc(s.message)}</div></div>`;
  if (s.source === "harness") return `<div class="gx-step gx-notice"><b>Harness notice</b> ${at}<div class="said">${esc(s.message)}</div></div>`;
  const p = S.agent.run.provider_calls.find((c) => c.turn === s.turn) || {};
  const facts = [p.seconds != null ? `${Number(p.seconds).toFixed(1)} s` : "", p.finish_reason ? `finish: ${esc(p.finish_reason)}` : "",
    p.usage && p.usage.completion_tokens != null ? `${p.usage.completion_tokens} output tokens` : "",
    p.reasoning_chars_not_stored ? `private reasoning not stored (${p.reasoning_chars_not_stored} characters)` : ""].filter(Boolean).join(" · ");
  return `<div class="gx-step"><b>Model response ${s.turn}</b> ${at} <span class="gx-hint">${facts}</span>
    ${s.message ? `<div class="said">${esc(s.message)}</div>` : '<div class="gx-hint">No visible text.</div>'}${s.tool_calls.map((c) => agentCall(s, c)).join("")}</div>`;
}
function callResult(c) {
  if (!c.observation || c.observation.startsWith("error:")) return null;
  try { return JSON.parse(c.observation); } catch { return null; }
}
function callLine(c, r) {
  if (c.observation && c.observation.startsWith("error:")) return c.observation.slice(7, 200).trim();
  if (!r) return c.outcome == null && c.started_at_utc ? "running" : "";
  try {
    const n = (d) => attemptNumber(d) || "?";
    switch (c.function_name) {
      case "analyze": return `attempt #${n(r.attempt)} · ${r.peaks.length} peaks · ${r.unexplained_peaks.length} unexplained`;
      case "read_profile": return r.rows.length ? `rows ${r.rows[0][0]} to ${r.rows[r.rows.length - 1][0]} of ${r.selected_rows} selected` : `no rows (${r.selected_rows} selected)`;
      case "compare": return `#${n(r.a)} with #${n(r.b)} · ${r.settings_changed.length} settings changed`;
      case "get_references": return `${r.phases.length} reference phases`;
      case "get_measurement": return "measurement context";
      case "submit": return `conclusions on attempt #${n(r.attempt)}`;
      default: return "";
    }
  } catch { return ""; }
}
// Arguments as readable rows with their units; an edited reference set is summarized here and shown exactly below.
const ARG_UNITS = { q_min: "Å⁻¹", q_max: "Å⁻¹", window_q: "Å⁻¹", min_width_q: "Å⁻¹", min_separation_q: "Å⁻¹", match_tolerance_q: "Å⁻¹", min_prominence_fraction: "fraction of the net range" };
function argUnit(k) {
  const name = k.split(".").pop();
  if (name === "x_min" || name === "x_max") return S.data && S.data.measurement ? (S.data.measurement.axis === "two_theta_deg" ? "° 2θ, file axis" : "Å⁻¹, file axis") : "";
  return ARG_UNITS[name] || "";
}
function callArguments(c) {
  if (!c.arguments) return '<p class="gx-hint">The arguments are not a JSON object.</p>';
  const rows = Object.entries(flat(c.arguments)).map(([k, v]) => [k, Array.isArray(v) ? (k === "references.phases" ? `${v.length} phases (an edited reference set)` : JSON.stringify(v)) : String(v)]);
  return rows.length ? kv(rows.map(([k, v]) => [k, `<span class="mono">${esc(v)}</span>${argUnit(k) ? ` <span class="gx-hint">${esc(argUnit(k))}</span>` : ""}`])) : '<p class="gx-hint">No arguments.</p>';
}
// The exact reference set of the attempt a call made or cited: an attempt already loaded, or the
// measurement's set when the analyze result that made the attempt records the measurement's
// references_sha256. Otherwise, with load, the attempt is fetched once and the call views redraw;
// { pending } until then, { failed } if it could not load. Never a name from another set.
function callRefs(c, load = true) {
  const d = c && c.attempt;
  if (!HEX64.test(d || "")) return null;
  if (S.refSets[d]) return S.refSets[d];
  const own = S.data && S.data.measurement && S.data.measurement.references_sha256;
  for (const step of (S.agent.run && S.agent.run.steps) || []) {
    for (const x of step.tool_calls || []) {
      if (x.function_name !== "analyze" || x.attempt !== d) continue;
      const r = callResult(x);
      if (r && own && r.references_sha256 === own) return S.data.references;
    }
  }
  if (S.refFailed[d]) return { failed: true };
  if (load && S.m) {
    const m = S.m;
    loadAttempt(d, m).catch(() => { S.refFailed[d] = true; }).then(() => { if (S.m === m) callViewsRedraw(); });
  }
  return { pending: true };
}
// After an exact reference set arrives: the focused call pane and the run's expanded calls. Drafts
// live in S.agent, and keepFocus keeps the control and caret; a run panel being typed in waits.
function callViewsRedraw() {
  if (S.data && S.cur) keepFocus($("side"), renderSide);
  if (focusOn()) keepFocus($("fx-side"), renderFocusSide);
  if (S.agent.run && !agentTyping()) renderAgentRun();
}
function callOutput(c, r, load = true) {
  if (!r) return "";
  try {
    if (c.function_name === "analyze") return r.peaks.length ? `<div class="fx-scroll">${peakTable(r.peaks, callRefs(c, load), c.attempt, false)}</div>` : '<p class="gx-hint">No peak passed the settings.</p>';
    if (c.function_name === "compare") return r.settings_changed.length ? kv(r.settings_changed.map((x) => [x.setting, `<span class="mono">${esc(x.a)} → ${esc(x.b)}</span>`])) : '<p class="gx-hint">Same settings.</p>';
  } catch {}
  return "";
}
function agentCall(s, c) {
  const key = `${S.agent.run.run_id}|${s.turn}|${c.index}`;
  const [label, chip] = callState(c, true);
  const r = callResult(c), seconds = c.started_at_utc && c.ended_at_utc ? ` · ${((Date.parse(c.ended_at_utc) - Date.parse(c.started_at_utc)) / 1000).toFixed(2)} s` : "";
  const review = agentActive(S.agent.run) ? "" : `<button type="button" class="qbtn small" data-fx-enter="${esc(S.agent.run.run_id)}" data-fx-key="${s.turn}.${c.index}">Review this call</button>`;
  const shown = (c.attempt && attemptNumber(c.attempt)) || review ? `<p class="row">${c.attempt && attemptNumber(c.attempt) ? `<button type="button" class="qbtn small" data-show="${esc(c.attempt)}">Show attempt #${attemptNumber(c.attempt)} in the plot</button>` : ""}${review}</p>` : "";
  const latest = fbHistory(s.turn, c.index).at(-1), [fbLabel, fbChip] = latest ? FEEDBACK_STATE[latest.feedback.judgment] : [];
  return `<details class="gx-call" data-key="${esc(key)}"${HEX64.test(c.attempt || "") ? ` data-refs="${esc(c.attempt)}"` : ""} ${S.agent.open.has(key) ? "open" : ""}><summary><span class="mono">${esc(c.function_name || "(no name)")}</span> · ${esc(callLine(c, r))} <span class="chip ${chip}">${label}</span>${latest ? ` <span class="chip ${fbChip}">Your feedback: ${fbLabel}</span>` : ""}<span class="gx-hint">${seconds}</span></summary>
    ${callArguments(c)}${callOutput(c, r, S.agent.open.has(key))}${shown}
    <details data-key="${esc(key)}|exact" ${S.agent.open.has(`${key}|exact`) ? "open" : ""}><summary class="linkbtn">Exact arguments and tool result</summary>
      <p class="gx-hint">Arguments as the model sent them</p><pre class="gx-pre">${esc(c.arguments_raw)}</pre>
      <p class="gx-hint">Result as the model received it</p><pre class="gx-pre">${esc(c.observation ?? "(no result yet)")}</pre></details>
    <div class="gx-fb" data-fb="${esc(fbKey(s.turn, c.index))}" data-fb-turn="${s.turn}" data-fb-index="${c.index}">${fbForm(s.turn, c)}</div></details>`;
}

// ---- owner feedback on each tool call, and the run's data review (gixrd_agent feedback, gixrd_data_review) ----
// Feedback opens once the run has ended. The server binds each save to the run file's sha256 from
// the feedback list, the turn and the call; it copies the call's identity and evidence hashes itself.
// A draft lives in this browser per principal, measurement, run and call, so it survives a poll, a
// re-render and a reload. Its submission id travels with it, so a retry cannot store it twice.
const FEEDBACK = [["acceptable", "Acceptable"], ["needs_correction", "Needs correction"], ["cannot_assess", "Can't assess"]];
const FEEDBACK_STATE = { acceptable: ["acceptable", "pass"], needs_correction: ["needs correction", "stop"], cannot_assess: ["can't assess", "hold"] };
const PACKET_STATE = { unreviewed: "Awaiting your decision", hold: "On hold", cannot_assess: "Cannot assess yet", request_changes: "Changes requested", approve_evaluation: "Approved for the stated evaluation use" };
const FB_KEY = "phaseeval.gixrd.callfb.";
const fbKey = (turn, index) => `${S.agent.run ? S.agent.run.run_id : ""}|${turn}|${index}`;
const fbStorageKey = (key) => `${FB_KEY}${S.me}|${S.m}|${key}`;
function fbHistory(turn, index) {
  const R = S.agent.review;
  return R && S.agent.run && R.for === S.agent.run.run_id && R.items ? R.items.filter((i) => i.feedback.turn === turn && i.feedback.call_index === index) : [];
}
function fbDraft(key) {
  if (!S.agent.fbDrafts[key]) {
    let kept = null;
    try { kept = JSON.parse(localStorage.getItem(fbStorageKey(key)) || "null"); } catch {}
    const base = kept && kept.base && typeof kept.base.run_sha256 === "string" ? { run_sha256: kept.base.run_sha256, supersedes: kept.base.supersedes || null } : null;
    S.agent.fbDrafts[key] = kept && typeof kept.submission_id === "string"
      ? { submission_id: kept.submission_id, judgment: kept.judgment || null, reason: String(kept.reason || ""), correction: String(kept.correction || ""), base }
      : { submission_id: newId("callfb"), judgment: null, reason: "", correction: "", base: null };
  }
  return S.agent.fbDrafts[key];
}
function fbKeep(key) { try { localStorage.setItem(fbStorageKey(key), JSON.stringify(fbDraft(key))); } catch {} }
function fbDrop(key) { delete S.agent.fbDrafts[key]; try { localStorage.removeItem(fbStorageKey(key)); } catch {} }
// A confirmed save ({digest, feedback}) of this call's draft, as saveJudgment completes its draft:
// the newer copy, from storage (any tab) first, else this tab's memory, survives. A copy with the
// saved submission id but other content gets a new id. It moves onto the save only when it was based
// on what the save replaced, so no unseen feedback is skipped. Only when no copy differs is it cleared.
function fbSettle(key, saved) {
  const f = saved.feedback, same = (D) => D.judgment === f.judgment && String(D.reason || "").trim() === f.reason && String(D.correction || "").trim() === (f.correction || "");
  let kept = null;
  try { kept = JSON.parse(localStorage.getItem(fbStorageKey(key)) || "null"); } catch {}
  const newer = [kept, S.agent.fbDrafts[key]].find((D) => D && typeof D.submission_id === "string" && (D.submission_id === f.submission_id ? !same(D)
    : Boolean(D.judgment || String(D.reason || "").trim() || String(D.correction || "").trim())));
  if (!newer) { fbDrop(key); return; }
  const onSave = newer.base && newer.base.run_sha256 === f.run_sha256 && (newer.base.supersedes || null) === (f.supersedes || null);
  S.agent.fbDrafts[key] = { judgment: newer.judgment || null, reason: String(newer.reason || ""), correction: String(newer.correction || ""),
    ...(newer.submission_id === f.submission_id ? { submission_id: newId("callfb"), base: onSave ? { run_sha256: f.run_sha256, supersedes: saved.digest } : newer.base || null }
      : { submission_id: newer.submission_id, base: newer.base || null }) };
  fbKeep(key);
}
const fbReady = (D) => Boolean(D.judgment && D.reason.trim());
const fbStarted = (D) => Boolean(D.judgment || D.reason.trim() || D.correction.trim());
// base: the run version and latest feedback on the call that were on screen when the draft began.
// A save names them, so feedback that arrived unseen, for example while a render waited for typing,
// is refused by the server as stale instead of being replaced.
const fbShown = (turn, index) => ({ run_sha256: S.agent.review.run_sha256, supersedes: fbHistory(turn, index).at(-1)?.digest ?? null });
function fbForm(turn, c, focus = false) {
  const run = S.agent.run, R = S.agent.review;
  if (agentActive(run)) return '<p class="gx-hint">Feedback on this call opens when the run has ended.</p>';
  if (!R || R.for !== run.run_id) return '<p class="gx-hint">Loading your feedback…</p>';
  if (R.error) return `<p class="gx-banner">Your feedback did not load: ${esc(R.error)}</p>`;
  const key = fbKey(turn, c.index), saved = fbHistory(turn, c.index), latest = saved.at(-1), D = fbDraft(key), name = `${c.function_name || "call"} ${turn}.${c.index}`;
  if (!D.base || !fbStarted(D)) D.base = fbShown(turn, c.index);  // rendered now, so this is what the owner sees
  const line = (f) => `<span class="chip ${FEEDBACK_STATE[f.judgment][1]}">${FEEDBACK_STATE[f.judgment][0]}</span> ${when(f.created_at_utc)} · ${esc(f.reason)}${f.correction ? `<br><span class="gx-hint">Correction</span> ${esc(f.correction)}` : ""}`;
  const earlier = saved.slice(0, -1).reverse(), hist = `${key}|fbhist`;
  return `<p><b>Your feedback on this call</b> <span class="gx-hint">Method feedback, separate from your scientific judgment. It grants no data use and the model never reads it.</span></p>
    ${latest ? `<p>Saved: ${line(latest.feedback)}</p>${earlier.length ? `<details data-key="${esc(hist)}" ${S.agent.open.has(hist) ? "open" : ""}><summary class="linkbtn">Earlier feedback (${earlier.length})</summary><ul>${earlier.map((i) => `<li>${line(i.feedback)}</li>`).join("")}</ul></details>` : ""}` : ""}
    <span class="seg mini" role="group" aria-label="${esc(`Your feedback on ${name}`)}">${FEEDBACK.map(([v, l]) => `<button type="button" data-fbj="${v}" aria-pressed="${D.judgment === v}">${l}</button>`).join("")}</span>
    <input type="text" data-fb-reason maxlength="4000" placeholder="Reason, citing the arguments or the result" value="${esc(D.reason)}" aria-label="${esc(`Reason for your feedback on ${name}`)}">
    <textarea data-fb-correction rows="2" maxlength="4000" placeholder="Correction (optional): the call or arguments that should have been used" aria-label="${esc(`Correction for ${name}`)}">${esc(D.correction)}</textarea>
    <p class="row"><button type="button" class="qbtn small" data-fb-save="1" ${fbReady(D) && !S.agent.fbBusy[key] ? "" : "disabled"}>${S.agent.fbBusy[key] ? "Saving…" : latest ? "Save as new feedback" : "Save feedback"}</button>${focus && focusVisible().at(-1)?.key !== `${turn}.${c.index}` ? `<button type="button" class="btn" data-fb-save="next" ${fbReady(D) && !S.agent.fbBusy[key] ? "" : "disabled"}>Save and next call</button>` : ""}${latest ? '<span class="gx-hint">A new save replaces the shown feedback. Earlier feedback stays in the history.</span>' : ""}</p>
    ${S.agent.fbError[key] ? `<p class="err">${esc(S.agent.fbError[key])}</p>` : ""}`;
}
function fbRender(box) {
  const turn = Number(box.dataset.fbTurn), index = Number(box.dataset.fbIndex), step = S.agent.run && S.agent.run.steps.find((s) => s.source === "agent" && s.turn === turn);
  const c = step && step.tool_calls.find((x) => x.index === index);
  if (c) keepFocus(box, () => { box.innerHTML = fbForm(turn, c, box.dataset.fbFocus === "1"); });
}
// The run's feedback list (with the run version it binds to) and its data review status.
// poll: a failed reload keeps the review state on screen. Only the newest load is applied.
async function agentReviewLoad(m = S.m, id = S.agent.runId, poll = false) {
  if (!id) return;
  const seq = (S.agent.reviewSeq = (S.agent.reviewSeq || 0) + 1);
  let review;
  try {
    const found = await call("GET", `${API}/${m}/agent-runs/${id}/feedback`);
    let packet = null;
    if (found.status === "completed") {
      try { packet = await call("GET", `/api/attempts/data-review/from-gixrd/${m}/${id}`); } catch (err) { packet = { error: err.message }; }
    }
    review = { for: id, ...found, packet };
  } catch (err) { review = { for: id, error: err.message }; }
  if (S.m !== m || S.agent.runId !== id || seq !== S.agent.reviewSeq) return;
  if (poll && (review.error || (review.packet && review.packet.error))) return;
  S.agent.review = review;
  // A draft whose submission id is already stored was saved, for example by a request whose answer
  // was lost. Unchanged, it is done. Edited since, it becomes new feedback on top of that save.
  for (const [key, D] of Object.entries(S.agent.fbDrafts)) {
    const i = (review.items || []).find((x) => x.feedback.submission_id === D.submission_id);
    if (i) fbSettle(key, i);
  }
}
// Resolves true only when the server acknowledged this save, so Save and next moves only after it.
async function saveFeedback(turn, index) {
  const m = S.m, run = S.agent.run, R = S.agent.review;
  if (!run || agentActive(run) || !R || R.for !== run.run_id || R.error) return false;
  const key = fbKey(turn, index), D = fbDraft(key), c = focusCalls(run).find((x) => x.key === `${turn}.${index}`), name = `${(c && c.c.function_name) || "call"} ${turn}.${index}`;
  if (S.agent.fbBusy[key]) return false;
  if (!fbReady(D)) {
    S.agent.fbError[key] = "Choose Acceptable, Needs correction or Can't assess, and give a reason.";
    status(`Feedback on ${name} not saved: choose Acceptable, Needs correction or Can't assess, and give a reason.`, true);
    renderAgentRun(); return false;
  }
  if (!D.base) D.base = fbShown(turn, index);
  const timing = timingBody();
  // The same draft sends the same body until the owner edits it, so a retry after a lost answer
  // stores it once. A poll never changes base.
  const body = { submission_id: D.submission_id, run_sha256: D.base.run_sha256, turn, call_index: index, supersedes: D.base.supersedes,
    judgment: D.judgment, reason: D.reason.trim(), ...(D.correction.trim() ? { correction: D.correction.trim() } : {}), ...(timing ? { timing } : {}) };
  S.agent.fbBusy[key] = true; status(`Saving the feedback on ${name}…`);
  let refusal = null, saved = false;
  try {
    fbSettle(key, await call("POST", `${API}/${m}/agent-runs/${run.run_id}/feedback`, body));
    saved = true; delete S.agent.fbError[key];
    if (S.m === m && S.agent.runId === run.run_id) await agentReviewLoad(m, run.run_id);
    if (S.m === m) status(`Feedback saved on ${name}. It grants no evaluation or training use.`);
  } catch (err) {
    refusal = err;
    if (!saved) S.agent.fbError[key] = err.status ? `Not saved: ${err.message}` : "Not confirmed by the server. Your draft is kept. Save again: the same feedback cannot be stored twice.";
    if (S.m === m) status(err.status ? `Feedback on ${name} not saved: ${err.message}` : `The server did not confirm the feedback on ${name}. Save again: the same feedback cannot be stored twice.`, true);
  } finally { S.agent.fbBusy[key] = false; }
  // A stale draft: the newer feedback is shown now, and only a second, deliberate save replaces it.
  if (refusal && refusal.status === 409 && S.m === m && S.agent.runId === run.run_id) {
    await agentReviewLoad(m, run.run_id);
    const now = S.agent.fbDrafts[key];
    if (now && S.agent.review && !S.agent.review.error) {
      now.base = fbShown(turn, index); fbKeep(key);
      S.agent.fbError[key] = "Newer feedback on this call is shown above. Review it; save again to replace it.";
      status(`Feedback on ${name} not saved: ${refusal.message} The newer feedback on this call is shown above. Review it; save again to replace it.`, true);
    }
  }
  if (S.m === m && S.agent.runId === run.run_id) renderAgentRun();
  return saved;
}
function agentDataUse(run) {
  if (run.status !== "completed") return "";
  const R = S.agent.review, p = R && R.for === run.run_id ? R.packet : null;
  let body = '<p class="gx-hint">Loading the data review status…</p>';
  if (R && R.for === run.run_id && R.error) body = `<p class="gx-banner">The data review status did not load: ${esc(R.error)}</p>`;
  else if (p && p.error) body = `<p class="gx-banner">The data review status did not load: ${esc(p.error)}</p>`;
  else if (p) {
    const cur = p.packets.find((x) => x.current), older = p.packets.filter((x) => !x.current);
    const link = (x) => `<a href="${esc(x.review_url)}">${esc(short(x.digest))}</a> · ${esc(PACKET_STATE[x.decision] || x.decision)}`;
    body = `${cur ? `<p>Packet ${link(cur)} holds the current run and your current review records. <a class="qbtn small" href="${esc(cur.review_url)}">Open in Data review</a></p>`
      : `<p>No packet holds the current run and your current review records.</p><p class="row"><button type="button" class="btn" id="agent-packet" ${S.agent.packetBusy ? "disabled" : ""}>${S.agent.packetBusy ? "Preparing…" : "Prepare data review packet"}</button></p>`}
      ${older.length ? `<p class="gx-hint">Earlier packets hold earlier review records, and their decisions cover only that frozen content: ${older.map(link).join("; ")}.</p>` : ""}`;
  }
  return `<h3>Data use</h3><div class="gx-card"><p class="gx-hint">A packet freezes the measurement, this run, its attempts and your saved judgments and feedback. You decide its data use in Data review: evaluation use at most. SFT and RL stay on hold. A decision starts no job.</p>${body}</div>`;
}
async function agentPacket() {
  const m = S.m, id = S.agent.runId;
  if (!id || S.agent.packetBusy) return;
  const timing = timingBody();
  S.agent.packetBusy = true; renderAgentRun(); status("Preparing the data review packet…");
  try {
    const answer = await call("POST", `/api/attempts/data-review/from-gixrd/${m}/${id}`, timing ? { timing } : {});
    if (S.m === m && S.agent.runId === id) await agentReviewLoad(m, id);
    if (S.m === m) status(`Packet ${short(answer.digest)} ${answer.replayed ? "was already prepared" : "prepared"}. Decide its data use in Data review. No job started.`);
  } catch (err) {
    if (S.m === m) status(err.status ? `Packet not prepared: ${err.message}` : "The server did not confirm the packet. Prepare again: the same content makes the same packet.", true);
  } finally { S.agent.packetBusy = false; }
  if (S.m === m && S.agent.runId === id) renderAgentRun();
}
function agentSubmission(run) {
  const s = run.submission;
  if (!s) return "";
  const n = attemptNumber(s.attempt);
  return `<h3>Agent conclusions</h3><div class="gx-card"><p class="gx-hint">${esc(s.review)} Save your own judgment on the attempt in the side panel.</p><p>${esc(s.summary)}</p>
    <table class="gx"><thead><tr><th>Target</th><th>Call</th><th>Reason</th></tr></thead><tbody>${s.claims.map((c) => { const refs = namesPhase(c) ? callRefs({ attempt: s.attempt }) : null;
      return `<tr><td>${claimTarget(c.target, refs, s.attempt)}</td><td>${esc(c.call.replace(/_/g, " "))}${c.assigned_to ? ` to ${phaseLink(refs, c.assigned_to, s.attempt)}` : ""}</td><td>${esc(c.reason)}</td></tr>`; }).join("")}</tbody></table>
    ${s.unresolved.length ? `<p><b>Unresolved</b></p><ul>${s.unresolved.map((u) => `<li>${esc(u)}</li>`).join("")}</ul>` : ""}
    <p class="row">${n ? `<button type="button" class="qbtn small" data-show="${esc(s.attempt)}">Show attempt #${n} in the plot</button>` : ""}<span class="gx-hint mono">result ${esc(short(s.result_sha256))}</span></p></div>`;
}
function agentConfig(run) {
  const c = run.config, json = (v) => `<span class="mono">${esc(JSON.stringify(v))}</span>`, key = `${run.run_id}|config`;
  return `<details class="gx-prov" data-key="${esc(key)}" ${S.agent.open.has(key) ? "open" : ""}><summary>Run configuration and provenance</summary>${kv([
    ["Purpose", esc(run.purpose_note)], ["Model", `<span class="mono">${esc(c.model)}</span> · ${esc(c.endpoint)}`],
    ["Served model", c.served_model ? json(c.served_model) : '<span class="missing">not yet probed</span>'], ["Decoding", json(c.decoding)], ["Budget", json(c.budget)],
    ["Task source", esc(c.task_source)], ["Harness", `${esc(c.harness)} ${esc(c.harness_version)} · <span class="mono">${esc(c.harness_source_sha256)}</span> · commit <span class="mono">${esc(c.source_commit)}</span>`],
    ["Analyzer", esc(Object.entries(c.analyzer).map(([k, v]) => `${k} ${v}`).join(" · "))], ["Inputs", json(run.inputs)],
    ["System prompt", `<span class="mono">${esc(c.system_prompt_sha256)}</span>`], ["Tools", `${esc(c.tools.map((t) => t.function.name).join(", "))} · <span class="mono">${esc(c.tools_sha256)}</span>`],
    ["Reasoning", esc(c.reasoning)], ["Native tracking", esc(c.native_tracking)], ["Started by", esc(run.started_by)], ["Agent identity", `<span class="mono">${esc(run.agent_principal_id)}</span>`],
    ["Model usage", `${run.usage.prompt_tokens} prompt and ${run.usage.completion_tokens} output tokens${run.usage.complete ? "" : " (some responses did not report usage)"}`]])}
    <p class="gx-hint">System prompt</p><pre class="gx-pre">${esc(c.system_prompt)}</pre>
    <p class="gx-hint">Tool schemas, exactly as sent</p><pre class="gx-pre">${esc(JSON.stringify(c.tools, null, 1))}</pre></details>`;
}

// ---- focused review of one run's tool calls --------------------------------------------------------------
// The owner reviews an ended run one tool call at a time: the call list with feedback status (left), the
// scientific evidence of the selected call (center), and its name, arguments, readable result and the
// owner's method feedback together (right). The selection lives in S.focus and the URL (c = turn.index,
// view=review). The workbench is one switch away and keeps its own shown attempt. Feedback drafts live in
// S.agent.fbDrafts and browser storage, so switching, polling and navigation never lose them.
//
// Evidence is bound to the call, never to the workbench's attempt or the latest one: analyze draws the
// attempt it made, submit the attempt it cites, compare the two it compared. read_profile, get_references
// and get_measurement draw what they returned over the measured profile. A refused, failed or unfinished
// call draws nothing and says why. A late evidence answer for an earlier selection (S.focus.seq) changes
// nothing. Attempts are content-addressed, so a loaded one is kept in S.focus.cache.
const HEX64 = /^[0-9a-f]{64}$/;
function focusCalls(run = S.agent.run) {
  return run ? run.steps.filter((s) => s.source === "agent").flatMap((s) => s.tool_calls.map((c) => ({ s, c, key: `${s.turn}.${c.index}` }))) : [];
}
const focusItem = () => (S.focus ? focusCalls().find((x) => x.key === S.focus.key) || null : null);
// The run's machine route (gixrd_routing.py), loaded with the run's feedback list and polled with it, so it
// binds the same run version. undefined: not loaded; { error }: not computed. Model output, never an expert label.
const routeState = () => { const R = S.agent.review, run = S.agent.run; return R && run && R.for === run.run_id ? (R.error ? { error: R.error } : R.routing) : undefined; };
const routing = () => { const R = routeState(); return R && !R.error ? R : null; };
const flaggedCalls = () => { const R = routing(); return R ? R.record.flagged_calls : []; };
// Who named a flagged call: the recorded-step checks (step_calls), the judge models whose answers set
// the route, or both. A record without step_calls predates the step checks: its flags are the judges'.
function flagSources(key) {
  const R = routing();
  if (!R) return [];
  const rec = R.record, step = (rec.step_calls || []).includes(key);
  const judge = rec.panel_used !== false && (rec.step_calls ? rec.judges.some((j) => j.error_calls.includes(key) || j.repair_calls.includes(key)) : rec.flagged_calls.includes(key));
  return [step && "Step check", judge && "Model flag"].filter(Boolean);
}
function flagNamers() {
  const kinds = new Set(flaggedCalls().flatMap(flagSources));
  return kinds.has("Step check") && kinds.has("Model flag") ? "step checks and judge models" : kinds.has("Step check") ? "step checks" : "judge models";
}
// The calls the list shows: the calls the judge models named, or all. The selected call always shows.
function focusVisible() {
  const F = S.focus, list = focusCalls(), flagged = flaggedCalls();
  return F && F.calls === "flagged" && flagged.length ? list.filter((x) => flagged.includes(x.key) || x.key === F.key) : list;
}
const fbDone = (x) => fbHistory(x.s.turn, x.c.index).length > 0;
const attemptName = (d) => (attemptNumber(d) ? `attempt #${attemptNumber(d)}` : `attempt ${short(d)}`);
// The call of this run whose analyze made the attempt, or null.
const madeBy = (digest) => focusCalls().find((x) => x.c.function_name === "analyze" && x.c.outcome === "success" && x.c.attempt === digest) || null;
function callState(c, active = agentActive(S.agent.run)) {
  if (c.outcome != null) return CALL_STATE[c.outcome] || [c.outcome, "hold"];
  return active ? (c.started_at_utc ? ["Running", "mark"] : ["Waiting", "hold"]) : ["Not finished", "hold"];
}
// What the selected call's evidence is. attempts: the stored attempts to load and draw.
function evidenceOf(c) {
  const name = c.function_name, args = c.arguments || {}, r = callResult(c);
  if (c.outcome == null) return { kind: "unfinished", attempts: [] };
  if (c.outcome !== "success") return { kind: "refused", attempts: [] };
  if ((name === "analyze" || name === "submit") && HEX64.test(c.attempt || "")) return { kind: name === "analyze" ? "made" : "cited", attempts: [c.attempt], r };
  if (name === "compare" && HEX64.test(args.a || "") && HEX64.test(args.b || "")) return { kind: "compare", attempts: [args.a, args.b], r };
  if (!r) return { kind: "unreadable", attempts: [] };
  if (name === "read_profile" && Array.isArray(r.rows)) return { kind: "rows", attempts: [], r };
  if (name === "get_references" && Array.isArray(r.phases)) return { kind: "references", attempts: [], r };
  if (name === "get_measurement") return { kind: "context", attempts: [], r };
  return { kind: "unreadable", attempts: [] };
}
function focusSpec() {
  const F = S.focus, E = F && F.evidence;
  if (!F || !F.on || !S.data || !E || E.for !== F.key || E.state !== "ready") return null;
  const base = { box: $("fx-plot"), legend: $("fx-legend"), cur: null, cmp: null, refs: null, region: null, band: null, height: 250, view: F.view, setView: (v) => { F.view = v; } };
  if (E.loaded && E.loaded.length) { const [cur, cmp] = E.loaded; return { ...base, cur, cmp: cmp || null, refs: cur.references, region: cur.attempt.settings }; }
  if (E.kind === "rows") { const rows = E.r.rows; return rows.length ? { ...base, band: [Number(rows[0][2]), Number(rows[rows.length - 1][2])] } : null; }
  if (E.kind === "references") return { ...base, refs: { phases: E.r.phases } };
  if (E.kind === "context") return { ...base, region: E.r.default_settings || null };
  return null;
}
async function focusEnter(id, key = null, on = true, calls = null) {
  if (!id) return;
  if (S.agent.runId !== id || !S.agent.run) await agentOpen(id);
  const run = S.agent.run;
  if (!run || run.run_id !== id) return;
  if (agentActive(run)) { status("The review opens when the run has ended.", true); return; }
  const list = focusCalls(run);
  if (!list.length) { status("This run made no tool call to review.", true); return; }
  // Resume where asked, else at the first call without feedback.
  // A run the judge models flagged opens on its flagged calls, unless the link names another call or all.
  const flagged = flaggedCalls(), shown = calls === "all" || calls === "flagged" ? calls : flagged.length && (!key || flagged.includes(key)) ? "flagged" : "all";
  const pick = list.find((x) => x.key === key) || (shown === "flagged" ? list.find((x) => flagged.includes(x.key)) : null) || list.find((x) => !fbDone(x)) || list[0];
  S.focus = { run: id, key: pick.key, on, seq: 0, view: null, cache: {}, evidence: null, calls: shown };
  render();
  await focusLoad(on ? "heading" : null);
}
function focusSelect(key, after = null) {
  const F = S.focus;
  if (!F || !focusCalls().some((x) => x.key === key)) return;
  if (F.key === key) { renderFocus(after); return; }
  F.key = key; F.evidence = null;
  setUrl();
  focusLoad(after);
}
function focusStep(delta, after = null) {
  const list = focusVisible(), i = list.findIndex((x) => x.key === (S.focus && S.focus.key)), next = list[i + delta];
  if (next) focusSelect(next.key, after);
}
async function focusLoad(after = null) {
  const F = S.focus, x = focusItem();
  if (!F || !x) return;
  const m = S.m, key = F.key, seq = (F.seq += 1), need = evidenceOf(x.c);
  F.evidence = { for: key, ...need, state: need.attempts.length ? "loading" : "ready", loaded: [] };
  renderFocus(after);
  if (!need.attempts.length) return;
  let failed = null;
  const loaded = [];
  try {
    for (const d of need.attempts) loaded.push(F.cache[d] || (F.cache[d] = await loadAttempt(d, m)));
  } catch (err) { failed = err; }
  if (S.focus !== F || F.seq !== seq || F.key !== key || S.m !== m) return;
  Object.assign(F.evidence, failed ? { state: "error", error: failed.message } : { state: "ready", loaded });
  if (F.on) { keepFocus($("fx-main"), renderFocusMain); keepFocus($("fx-side"), renderFocusSide); }
}
// A re-render keeps keyboard focus and the caret on the same control, found again by a stable attribute.
const FOCUS_ATTRS = ["id", "data-fx-call", "data-fx", "data-fx-open", "data-fx-calls", "data-fbj", "data-fb-reason", "data-fb-correction", "data-fb-save", "data-axis", "data-scale", "data-queue", "data-q-link", "data-judge-start", "data-judge-cancel"];
function focusMark(el) {
  if (!el || typeof el.getAttribute !== "function") return null;
  for (const a of FOCUS_ATTRS) { const v = el.getAttribute(a); if (v != null) return `[${a}="${String(v).replace(/["\\]/g, "\\$&")}"]`; }
  return null;
}
function keepFocus(box, draw) {
  const el = typeof document !== "undefined" ? document.activeElement : null;
  const inside = Boolean(el && box && typeof box.contains === "function" && box.contains(el));
  const mark = inside ? focusMark(el) : null, caret = inside && typeof el.selectionStart === "number" ? [el.selectionStart, el.selectionEnd] : null;
  draw();
  if (!mark || typeof box.querySelector !== "function") return;
  const again = box.querySelector(mark);
  if (!again || again.disabled || typeof again.focus !== "function") { if (inside) focusHeading(); return; }
  again.focus({ preventScroll: true });
  if (caret && typeof again.setSelectionRange === "function") try { again.setSelectionRange(caret[0], caret[1]); } catch {}
}
function focusHeading() { const h = $("fx-call-h"); if (h && typeof h.focus === "function") h.focus({ preventScroll: true }); }
function focusOn() { const F = S.focus; return Boolean(F && F.on && S.data && S.agent.run && S.agent.run.run_id === F.run); }
function renderFocus(after = null) {
  const on = focusOn();
  $("shell").classList.toggle("reviewing", on);
  $("rail-col").setAttribute("aria-label", on ? "Tool calls" : "Measurements");
  $("side-col").setAttribute("aria-label", on ? "Selected tool call and your feedback" : "Your judgment");
  renderFocusBar();
  if (!on) { for (const id of ["fx-nav", "fx-side", "fx-ev-head", "fx-ev-foot", "fx-outcome"]) $(id).innerHTML = ""; return; }
  keepFocus($("fx-nav"), renderFocusNav); keepFocus($("fx-main"), renderFocusMain); keepFocus($("fx-side"), renderFocusSide); keepFocus($("fx-outcome"), renderFocusOutcome);
  if (after === "heading") focusHeading();
  else if (after === "nav") {
    // A keyboard move keeps the selected call visible in its bounded list, scrolling only as far as needed.
    const b = $("fx-nav").querySelector?.(`[data-fx-call="${S.focus.key}"]`);
    if (b && typeof b.focus === "function") b.focus({ preventScroll: true });
    if (b && typeof b.scrollIntoView === "function") b.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
}
// After saved feedback or a review poll: the status in the bar, list and call pane. The evidence stays.
function focusRefreshReview() {
  if (!focusOn()) { renderFocusBar(); return; }
  renderFocusBar(); keepFocus($("fx-nav"), renderFocusNav); keepFocus($("fx-side"), renderFocusSide); keepFocus($("fx-outcome"), renderFocusOutcome);
}
function renderFocusBar() {
  const F = S.focus, bar = $("fx-bar"), run = S.agent.run;
  if (!F || !S.data || !run || run.run_id !== F.run) { bar.innerHTML = ""; return; }
  const list = focusCalls(), i = list.findIndex((x) => x.key === F.key), x = list[i], done = list.filter(fbDone).length;
  if (!F.on) { bar.innerHTML = `<div class="fx-bar"><span class="fx-id">Review of run <span class="mono">${esc(F.run)}</span> paused at call ${esc(F.key)}. Your drafts are kept.</span> <button type="button" class="qbtn small" data-fx="review">Back to the review</button></div>`; return; }
  const [label, chip] = RUN_STATUS[run.status] || [run.status, "hold"];
  // One compact line: run, call position and progress, the two exits and the hold. Jump links serve narrow screens.
  bar.innerHTML = `<div class="fx-bar">
    <span class="fx-id"><b>Run</b> <span class="mono">${esc(run.run_id)}</span> <span class="chip ${chip}">${esc(label)}</span> <span class="mono gx-hint">${esc(run.config.model)}</span></span>
    <span class="fx-id">${x ? `<b>Call ${i + 1} of ${list.length}</b> (${esc(x.key)}) · ` : ""}${done} of ${list.length} calls have your feedback</span>
    <span class="fx-id">${routeChip()} <a href="/gixrd" data-q-link="1">Review queue</a></span>
    <span class="fx-acts"><button type="button" class="qbtn small" data-fx="workbench">Open the workbench</button><button type="button" class="qbtn small" data-fx="exit">Leave the review</button></span>
    <span class="chip hold" title="Saving feedback or a data-use decision starts no evaluation or training job.">SFT and RL on hold</span>
    <nav class="fx-jump" aria-label="Jump to"><a href="#fx-nav">Calls</a><a href="#fx-main">Evidence</a><a href="#fx-side">Feedback</a></nav></div>`;
}
function renderFocusNav() {
  const F = S.focus, list = focusCalls(), done = list.filter(fbDone).length, flagged = flaggedCalls(), shown = focusVisible();
  const item = (x) => {
    const [label, chip] = callState(x.c, false), latest = fbHistory(x.s.turn, x.c.index).at(-1), cur = x.key === F.key;
    const D = fbDraft(fbKey(x.s.turn, x.c.index)), fb = latest ? `<span class="chip ${FEEDBACK_STATE[latest.feedback.judgment][1]}">Feedback: ${FEEDBACK_STATE[latest.feedback.judgment][0]}</span>` : '<span class="muted">No feedback</span>';
    return `<li><button type="button" class="fx-call" data-fx-call="${esc(x.key)}" aria-current="${cur}" tabindex="${cur ? 0 : -1}">
      <span class="mono fx-n">${esc(x.key)}</span><span class="mono fx-name">${esc(x.c.function_name || "(no name)")}</span>
      <span class="fx-meta"><span class="chip ${chip}">${label}</span> ${fb}${flagSources(x.key).map((f) => ` <span class="chip mark">${f}</span>`).join("")}${fbStarted(D) ? ' <span class="fx-draft">Unsaved draft</span>' : ""}</span></button></li>`;
  };
  // The filter narrows the list only. The run's route and its open questions stay in the bar and under the evidence.
  const filter = flagged.length ? `<span class="seg mini" role="group" aria-label="Calls shown"><button type="button" data-fx-calls="flagged" aria-pressed="${F.calls === "flagged"}">Flagged (${flagged.length})</button><button type="button" data-fx-calls="all" aria-pressed="${F.calls !== "flagged"}">All ${list.length}</button></span>` : "";
  const hidden = list.length - shown.length;
  $("fx-nav").innerHTML = `<h2>Tool calls</h2>${filter}<p class="gx-hint">${done} of ${list.length} with your feedback. Feedback is optional; your judgment on the submitted attempt resolves the run. Arrow keys move.${hidden ? ` ${hidden} calls the ${flagNamers()} did not name are hidden.` : ""}</p>
    <ol class="fx-calls">${shown.map(item).join("")}</ol>`;
}
function renderFocusOutcome() { $("fx-outcome").innerHTML = S.agent.run ? focusOutcome(S.agent.run) : ""; }
// The run's scientific judgment and data use, kept apart from method feedback on its calls.
function focusOutcome(run) {
  const s = run.submission, R = S.agent.review, p = R && R.for === run.run_id && R.packet && !R.packet.error ? R.packet : null, cur = p && p.packets.find((x) => x.current);
  const judged = s ? S.judgments.filter(({ judgment: j }) => j.attempt === s.attempt).length : 0;
  const science = s ? `${judged ? `${judged} saved on the submitted ${attemptName(s.attempt)}` : `None saved on the submitted ${attemptName(s.attempt)}`}. <button type="button" class="linkbtn" data-fx-open="${esc(s.attempt)}">Judge it in the workbench</button>` : "The run made no submission.";
  const use = run.status !== "completed" ? "Only a completed run can be put in a data review packet." : R && R.for === run.run_id && (R.error || (R.packet && R.packet.error)) ? '<span class="err">The data review status did not load.</span>'
    : !p ? "Loading…" : cur ? `${esc(PACKET_STATE[cur.decision] || cur.decision)} · <a href="${esc(cur.review_url)}">Open in Data review</a>`
    : `No packet holds the current records. <button type="button" class="linkbtn" data-agent-packet="1" ${S.agent.packetBusy ? "disabled" : ""}>${S.agent.packetBusy ? "Preparing…" : "Prepare a packet"}</button>`;
  return `<section class="fx-outcome" aria-labelledby="fx-out-h"><h2 id="fx-out-h">Run outcome</h2>
    ${routeOutcome(run, judged)}
    <p><b>Scientific judgment</b> <span class="gx-hint">separate from call feedback</span><br>${science}</p><p><b>Data use</b><br>${use}</p></section>`;
}
function segHtml(attr, options, current, label) {
  return `<span class="seg mini" role="group" aria-label="${esc(label)}">${options.map(([v, l, off]) => `<button type="button" data-${attr}="${v}" aria-pressed="${current === v}" ${off ? 'disabled title="Needs a wavelength"' : ""}>${l}</button>`).join("")}</span>`;
}
const AXES = () => [["two_theta", "2θ (°)", !wavelength()], ["q", spectrum() ? "q (Å⁻¹, from Kα1)" : "q (Å⁻¹)"]];
const SCALES = [["linear", "Linear"], ["sqrt", "Square root"], ["log", "Log"]];
function renderFocusMain() {
  const F = S.focus, x = focusItem(), E = F.evidence, head = $("fx-ev-head"), foot = $("fx-ev-foot");
  if (!x || !E || E.for !== F.key) { head.innerHTML = '<p class="muted">Loading the call…</p>'; foot.innerHTML = ""; $("fx-plot-wrap").classList.toggle("hidden", true); return; }
  const c = x.c, r = E.r, made = (d) => { const by = madeBy(d); return by ? `made by call ${by.key}` : "not made in this run"; };
  const loaded = E.loaded && E.loaded[0], made0 = loaded ? `${attemptName(loaded.digest)}, made ${esc(new Date(loaded.attempt.created_at_utc).toLocaleTimeString())} by ${esc(loaded.attempt.actor.principal_id)}` : "";
  const exact = "Plot: the stored attempt at full precision. The agent received it rounded to 6 significant digits (Returned to the agent).";
  let note;
  if (E.state === "loading") note = `<p class="muted">Loading ${E.attempts.map(attemptName).join(" and ")}…</p>`;
  else if (E.state === "error") note = `<p class="gx-banner" role="alert">The evidence of this call did not load: ${esc(E.error)} <button type="button" class="qbtn small" data-fx="retry">Retry</button></p>`;
  else note = {
    unfinished: () => '<p class="fx-absent">This call did not finish. No result was recorded and the agent received none, so there is no evidence to draw.</p>',
    refused: () => `<p class="fx-absent">${c.outcome === "not_executed" ? "The harness did not execute this call." : c.outcome === "failure" ? "This call failed." : "The harness refused this call."} The agent received only the message under Returned to the agent. No analysis ran, so there is no evidence to draw.</p>`,
    unreadable: () => '<p class="fx-absent">The result of this call is not readable as JSON, for example because it was clipped. The exact text the agent received is with the call.</p>',
    made: () => `<p><b>Made by this call:</b> ${made0}.</p><p class="gx-hint">${exact}${r ? "" : " The text the agent received was clipped."}</p>`,
    cited: () => `<p><b>Cited by this submission:</b> ${made0}, ${made(E.attempts[0])}.</p><p class="gx-hint">${exact}</p>`,
    compare: () => `<p><b>Compared by this call:</b> ${attemptName(E.attempts[0])} (${made(E.attempts[0])}) with ${attemptName(E.attempts[1])} (${made(E.attempts[1])}). Circles mark the peaks of ${attemptName(E.attempts[1])}.</p><p class="gx-hint">${exact}</p>`,
    rows: () => (r.rows.length ? `<p><b>Rows returned to the agent:</b> ${r.returned_rows} rows, ${r.rows[0][0]} to ${r.rows[r.rows.length - 1][0]} (file axis ${r.rows[0][1]} to ${r.rows[r.rows.length - 1][1]}), shown as the band.</p><p class="gx-hint">The rest of the measured profile is drawn for context. This call did not return it. No analysis exists for this call.</p>`
      : `<p class="fx-absent">No rows were returned to the agent, so there is no evidence to draw. ${esc(r.message || "")}</p>`),
    references: () => `<p><b>Reference positions returned to the agent:</b> ${r.phases.length} phases, drawn as ticks.</p><p class="gx-hint">The measured profile is drawn for context. This call returned no profile rows and no analysis.</p>`,
    context: () => '<p><b>Measurement context returned to the agent</b>, with the default settings. Shading marks outside the default region it received.</p><p class="gx-hint">The measured profile is drawn for context. This call returned no profile rows and no analysis.</p>',
  }[E.kind]();
  head.innerHTML = `<h2 id="fx-ev-h">Evidence for call ${esc(x.key)} · <span class="mono">${esc(c.function_name || "(no name)")}</span></h2>${note}`;
  const P = focusSpec();
  $("fx-plot-wrap").classList.toggle("hidden", !P);
  if (P) {
    $("fx-plotbar").innerHTML = `${segHtml("axis", AXES(), S.axis, "Horizontal axis")}${segHtml("scale", SCALES, S.scale, "Intensity scale")}<button type="button" class="qbtn small" data-fx="full">Full range</button><span class="gx-hint">Drag across the plot to zoom.</span>`;
    renderPlot(P);
  }
  // Attempts named in the arguments, for context only, and what the workbench shows now.
  const named = [...new Set(Object.values(flat(c.arguments || {})).filter((v) => typeof v === "string" && HEX64.test(v) && attemptNumber(v)))].filter((d) => !E.attempts.includes(d));
  const shown = S.cur && S.cur.digest;
  const wb = !shown ? "The workbench shows no attempt." : E.attempts.includes(shown) ? `The workbench also shows ${attemptName(shown)}.` : `The workbench shows ${attemptName(shown)}. It is not this call's evidence.`;
  foot.innerHTML = `${named.length ? `<p class="gx-hint">Named in the arguments, not returned by this call: ${named.map((d) => `<button type="button" class="linkbtn" data-fx-open="${esc(d)}">${attemptName(d)}</button>`).join(", ")}.</p>` : ""}
    <p class="fx-wb"><b>Current workbench analysis.</b> ${wb} ${E.attempts.filter((d) => attemptNumber(d)).map((d) => `<button type="button" class="qbtn small" data-fx-open="${esc(d)}">Open ${attemptName(d)} in the workbench</button>`).join("") || '<button type="button" class="qbtn small" data-fx="workbench">Open the workbench</button>'}
      <span class="gx-hint">Rerun, compare and judge there. Your drafts are kept.</span></p>`;
}
// The call's arguments; a submission's claims read as a table.
function focusArguments(c) {
  const a = c.arguments;
  if (c.function_name !== "submit" || !a || !Array.isArray(a.claims)) return callArguments(c);
  const rest = { ...a }; delete rest.claims;
  return `${callArguments({ ...c, arguments: rest })}<div class="fx-scroll"><table class="gx"><thead><tr><th>Target</th><th>Call</th><th>Reason</th></tr></thead><tbody>${a.claims.map((k) => { const refs = callRefs(c), target = (k && k.target) || "";
    return `<tr><td>${claimTarget(target, refs, c.attempt)}</td><td>${esc(String((k && k.call) || "").replace(/_/g, " "))}${k && k.assigned_to ? ` to ${phaseLink(refs, k.assigned_to, c.attempt)}` : ""}</td><td>${esc(k && k.reason)}</td></tr>`; }).join("")}</tbody></table></div>`;
}
// What the agent received, readable. The exact text stays in the disclosure below it.
function callReadable(c, r) {
  if (c.outcome == null) return '<p class="gx-hint">No result was recorded. The call did not finish.</p>';
  if (c.observation && c.observation.startsWith("error:")) return `<p class="fx-error">${esc(c.observation.slice(6).trim())}</p><p class="gx-hint">This message is all the agent received.</p>`;
  if (!r) return `<p class="gx-hint">Not readable as JSON${/\[clipped at/.test(c.observation || "") ? ": the result was clipped and the agent received only part of it" : ""}. The exact text is below.</p>`;
  try {
    switch (c.function_name) {
      case "analyze": return `<p>${attemptName(r.attempt)}${r.parent ? ` from ${attemptName(r.parent)}` : ""} · ${r.peaks.length} peaks · ${r.unexplained_peaks.length} unexplained</p><div class="fx-scroll">${callOutput(c, r)}</div>`;
      case "compare": return `<p>${attemptName(r.a)} with ${attemptName(r.b)} · ${r.paired_peaks.length} peaks in both · only in the first ${r.only_a.length} · only in the second ${r.only_b.length}</p>${callOutput(c, r)}`;
      case "read_profile": {
        const xl = r.axis === "two_theta_deg" ? "2θ (°)" : "q (Å⁻¹)";
        return `<p>${r.returned_rows} of ${r.selected_rows} selected rows from offset ${r.start}${r.next_start != null ? ` · the next page starts at ${r.next_start}` : ""}</p>${r.message ? `<p class="gx-hint">${esc(r.message)}</p>` : ""}
          ${r.rows.length ? `<div class="fx-scroll fx-tall"><table class="gx"><thead><tr><th class="num">Row</th><th class="num">${xl}</th><th class="num">q (Å⁻¹)</th><th class="num">Intensity</th></tr></thead><tbody>${r.rows.map((w) => `<tr>${w.map((v) => `<td class="num mono">${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : ""}`;
      }
      case "get_references": return `<div class="fx-scroll"><table class="gx"><thead><tr><th>Reference</th><th>Role</th><th class="num">Positions</th><th>hkl</th></tr></thead><tbody>${r.phases.map((p) => `<tr><td>${phaseLink({ phases: r.phases }, p.id, null)}</td><td>${p.role === "substrate" ? "Substrate" : "Film candidate"}</td><td class="num">${p.reflections.length}</td><td class="mono">${esc(p.reflections.map((x) => x.hkl || `d ${x.d_angstrom}`).join(", "))}</td></tr>`).join("")}</tbody></table></div>`;
      case "get_measurement": { const d = r.default_settings || {}, mono = (v) => `<span class="mono">${esc(v)}</span>`;
        const axis = r.axis === "two_theta_deg" ? "2θ (°)" : r.axis === "q_inv_angstrom" ? "q (Å⁻¹)" : r.axis;
        return kv([["Specimen", esc(r.specimen && r.specimen.label)], ["Question", esc(r.question)], ["File axis", esc(axis)], ["Points", esc(r.points)],
          [`File axis range, ${axis}`, mono((r.x_range || []).join(" to "))], ["q range (Å⁻¹)", mono((r.q_range_inv_angstrom || []).join(" to "))],
          ["Wavelength (Å)", r.wavelength_angstrom == null ? '<span class="missing">not supplied</span>' : mono(r.wavelength_angstrom)],
          ["Default region q (Å⁻¹)", mono(`${d.q_min} to ${d.q_max}`)], ["Reference phases", (r.reference_phases || []).map((id) => phaseLink(S.data && S.data.references, id, null)).join(", ")],
          ["Not supplied", esc((r.not_supplied || []).join(", ") || "none")]]); }
      case "submit": {
        const s = S.agent.run.submission, own = s && s.tool_call_id === c.tool_call_id;
        const count = (v) => Number.isInteger(v);
        const facts = [HEX64.test(r.attempt || "") ? `Conclusions on ${attemptName(r.attempt)}` : "Conclusions", count(r.claims) ? `${r.claims} claims` : "",
          count(r.region_rows_read) && count(r.region_rows) ? `${r.region_rows_read} of ${r.region_rows} region rows read` : "region rows read: not recorded in this result"].filter(Boolean).join(" · ");
        return `<p>${facts}</p>${own ? `<p>${esc(s.summary)}</p>${s.unresolved.length ? `<p><b>Unresolved</b></p><ul>${s.unresolved.map((u) => `<li>${esc(u)}</li>`).join("")}</ul>` : ""}<p class="gx-hint">${esc(s.review)}</p>` : ""}`;
      }
    }
  } catch {}
  return '<p class="gx-hint">No readable summary for this result. The exact text is below.</p>';
}
// The call's identity and the feedback form come first, so they stay in view; the recorded arguments
// and result follow in their own bounded, scrollable pane.
function renderFocusSide() {
  const x = focusItem(), run = S.agent.run;
  if (!x) { $("fx-side").innerHTML = '<p class="muted">This call is not in the run.</p>'; return; }
  const { s, c } = x, r = callResult(c), [label, chip] = callState(c, false), list = focusVisible(), i = list.findIndex((y) => y.key === x.key), key = `${run.run_id}|${s.turn}|${c.index}`;
  const seconds = c.started_at_utc && c.ended_at_utc ? ` · ${((Date.parse(c.ended_at_utc) - Date.parse(c.started_at_utc)) / 1000).toFixed(2)} s` : "";
  $("fx-side").innerHTML = `<h2 id="fx-call-h" tabindex="-1">Call ${esc(x.key)} · <span class="mono">${esc(c.function_name || "(no name)")}</span> <span class="chip ${chip}">${label}</span></h2>
    <p class="gx-hint">Response ${s.turn}, call ${c.index} of ${s.tool_calls.length} · started ${c.started_at_utc ? when(c.started_at_utc) : "not recorded"}${seconds}</p>
    ${callFlags(x.key)}
    <div class="gx-fb" data-fb="${esc(fbKey(s.turn, c.index))}" data-fb-turn="${s.turn}" data-fb-index="${c.index}" data-fb-focus="1">${fbForm(s.turn, c, true)}</div>
    <p class="row fx-step"><button type="button" class="qbtn small" data-fx="prev" ${i > 0 ? "" : "disabled"}>Previous call</button><button type="button" class="qbtn small" data-fx="next" ${i >= 0 && i < list.length - 1 ? "" : "disabled"}>Next call</button>
      <span class="gx-hint">Moving keeps your draft.${list.length < focusCalls().length ? " Moves through the shown calls." : ""}</span></p>
    <section class="fx-details" id="fx-details" tabindex="0" aria-label="${esc(`Recorded arguments and result of call ${x.key}`)}">
      ${s.message ? `<h3>What the model wrote in response ${s.turn}</h3><div class="said fx-said">${esc(s.message)}</div>` : ""}
      <h3>Arguments</h3>${focusArguments(c)}
      <h3>Returned to the agent</h3>${callReadable(c, r)}
      <details data-key="${esc(key)}|exact" ${S.agent.open.has(`${key}|exact`) ? "open" : ""}><summary class="linkbtn">Exact arguments and result (JSON)</summary>
        <p class="gx-hint">Arguments as the model sent them</p><pre class="gx-pre">${esc(c.arguments_raw)}</pre>
        <p class="gx-hint">Result as the model received it</p><pre class="gx-pre">${esc(c.observation ?? "(no result)")}</pre></details>
    </section>`;
}
async function focusAction(action) {
  const F = S.focus;
  if (!F) return;
  if (action === "prev" || action === "next") focusStep(action === "next" ? 1 : -1);
  else if (action === "workbench") { F.on = false; render(); $("main").focus?.(); }
  else if (action === "review") { F.on = true; render(); focusHeading(); }
  else if (action === "exit") { S.focus = null; render(); $("main").focus?.(); }
  else if (action === "full") { F.view = null; const P = focusSpec(); if (P) renderPlot(P); }
  else if (action === "retry") await focusLoad();
}
// Opens an attempt in the workbench. The review pauses at the same call.
async function focusWorkbench(digest) {
  if (S.focus) S.focus.on = false;
  await showAttempt(digest);
  render(); $("main").focus?.();
}

// ---- model routing and the review queue --------------------------------------------------------------------
// Runs wait in one queue each, decided on the server (gixrd_routing.py) from the run record, the
// recorded-step checks and then uncalibrated judge-model assessments. Model-approved runs not drawn
// for audit are only in All. A route is never scientific acceptance or data-use permission, and an
// empty queue never means that runs passed: the counts of every queue stay on screen.
const ROUTE_TITLE = { needs_expert: "Needs expert review", audit: "Random audit", pending: "Pending model review", method_failure: "Required step missing",
  engineering: "Engineering", stopped: "Stopped by you", model_approved: "Model-approved, not audited" };
const ROUTE_CHIP = { needs_expert: "stop", audit: "mark", pending: "hold", method_failure: "hold", engineering: "hold", stopped: "hold", model_approved: "mark" };
const QUEUE_TABS = [["needs_expert", "Needs expert review"], ["audit", "Random audits"], ["pending", "Pending model review"], ["method_failure", "Missing steps"],
  ["engineering", "Engineering"], ["stopped", "Stopped"], ["all", "All runs"]];
const VERDICT = { pass: "pass", fail: "fail", defer: "defer" };
const JUDGE_NAMES = { "claude-opus-5-5": "Claude Opus 5.5", "gpt-6-astra": "GPT-6-Astra" };
const judgeName = (model) => JUDGE_NAMES[model] || model;
const PROVENANCE = { subscription_cli: "run by PhaseEval through your subscription", operator_attested_import: "operator-attested import" };
const JOB_STATE = { queued: ["Queued", "hold"], running: ["Running", "mark"], completed: ["Completed", "pass"], failed: ["Incomplete", "stop"], cancelled: ["Cancelled", "hold"], interrupted: ["Interrupted", "hold"], unreadable: ["Unreadable", "stop"] };
const SLOT_STATE = { pending: "waiting", running: "running", completed: "answered", existing: "answered earlier", failed: "no answer", cancelled: "cancelled", interrupted: "interrupted" };
const jobActive = (job) => Boolean(job && (job.status === "queued" || job.status === "running"));
// One line per judge review: its state, each judge's state, and the reason a judge has no answer.
function jobLine(job, panel) {
  if (!job) return "";
  const [label, chip] = JOB_STATE[job.status] || [job.status, "hold"];
  const slots = Object.entries(job.judges || {}).map(([key, slot]) => `${esc(judgeName(slot.model || key))} ${esc(SLOT_STATE[slot.status] || slot.status)}${slot.error_kind && slot.status !== "cancelled" ? ` (${esc(slot.error_kind.replace(/_/g, " "))})` : ""}`).join(" · ");
  const errors = Object.entries(job.judges || {}).filter(([, slot]) => slot.error && slot.status !== "cancelled").map(([key, slot]) => `<li>${esc(judgeName(slot.model || key))}: ${esc(slot.error)}</li>`).join("");
  return `<div class="gx-job"><span class="chip ${chip}">Judge review ${esc(label.toLowerCase())}</span> ${slots}${job.status === "unreadable" ? ` ${esc(job.detail)}` : ""}${errors ? `<ul class="gx-hint">${errors}</ul>` : ""}</div>`;
}
function routeChip() {
  const R = routeState();
  if (R === undefined && S.agent.review === null) return '<span class="gx-hint">Route loading…</span>';
  if (!R || R.error) return '<span class="chip hold" title="The run is treated as unrouted.">Route not loaded</span>';
  const r = R.record.route;
  return `<b>Route</b> <span class="chip ${ROUTE_CHIP[r] || "hold"}" title="${esc(R.record.reason)}">${esc(ROUTE_TITLE[r] || r)}</span>`;
}
const STEP_STATE = { received: "received", accepted: "accepted", unbound: "not bound to a stored attempt of this run", after_submit: "seen only in the submitting response", empty: "no such evidence", clipped: "clipped, incomplete",
  outside_region: "rows outside the analyzed region", refused: "refused", failed: "failed", not_executed: "not executed", unfinished: "not finished" };
// The recorded-step checks (gixrd_steps.py): one line per required step, each call a link to it in the
// focused review. Received means the agent got the evidence before it submitted; it is not scientific acceptance.
function stepLines(steps) {
  if (!steps) return "";
  if (steps.status === "unknown") return `<p><b>Required steps</b> <span class="chip hold">Not checked</span> ${esc(steps.reason)}</p>`;
  const link = (k) => `<button type="button" class="linkbtn mono" data-fx-call="${esc(k)}">${esc(k)}</button>`;
  const chip = { pass: ["pass", "Received"], fail: ["stop", "Missing"], not_applicable: ["hold", "Not applicable"] };
  const label = (c) => (c.status === "pass" && c.requirement === "submission" ? "Accepted" : (chip[c.status] || chip.fail)[1]);
  const line = (c) => `<li><span class="chip ${(chip[c.status] || chip.fail)[0]}">${label(c)}</span> ${esc(c.title)}${c.evidence.length ? ` · call ${link(c.evidence[0])}` : ""}${c.status !== "fail" ? ""
    : c.tried.length ? ` · ${c.tried.map((t) => `${link(t.call)} ${esc(STEP_STATE[t.state] || t.state)}`).join(", ")}` : " · never requested"}</li>`;
  return `<div class="fx-steps"><p><b>Required steps</b> <span class="gx-hint">from the run's own prompt</span></p><ul>${steps.checks.map(line).join("")}</ul>
    <details><summary class="linkbtn">How steps are checked</summary><p class="gx-hint">${esc(steps.scope)} The prompt said: "${esc(steps.instruction || "")}" An inspection or analysis counts only when a complete tool result carrying it reached the agent before the submitting response${steps.submitted_in ? ` (call ${esc(steps.submitted_in)})` : ""}. A refused, empty, clipped or unexecuted call, or a mention in the agent's text, does not count. Any tool that returns the same evidence counts. An analysis must name a stored attempt of this run and its result, and the run needs one accepted submission bound to its attempt; a refused submit the agent corrected does not count against it, and comparing attempts is optional. Harness 3 prompts also require profile rows inside the submitted attempt's analyzed region, checked as its submit gate checks them. A missing step is a method failure, not a scientific verdict.</p></details></div>`;
}
function verdicts(judges) {
  return judges.map((j) => `${esc(judgeName(j.execution.model))}: ${esc(VERDICT[j.assessment.verdict] || j.assessment.verdict)}${j.assessment.issue !== "none" ? ` (${esc(j.assessment.issue.replace(/_/g, " "))})` : ""}`).join(" · ");
}
// The run's route under the evidence: what put it there, and whether your own record resolves it.
function routeOutcome(run, judged) {
  const R = routeState();
  if (R === undefined && S.agent.review === null) return '<p><b>Model routing</b><br><span class="muted">Loading…</span></p>';
  if (!R || R.error) return `<p><b>Model routing</b><br><span class="err">The route did not load${R ? `: ${esc(R.error)}` : ""}.</span> The run is treated as unrouted.</p>`;
  // Reviewed: your scientific judgment is saved (on the submitted attempt, or on a run attempt without a
  // submission). Call feedback never reviews a run, and reviewed is not scientific acceptance.
  const rec = R.record, onRun = S.judgments.filter(({ judgment: j }) => run.attempts.includes(j.attempt)).length, reviewed = run.submission ? judged > 0 : onRun > 0;
  const missing = run.submission ? "no judgment of yours on the submitted attempt yet" : run.attempts.length ? "no judgment of yours on an attempt of this run yet"
    : "the run made no attempt, so there is nothing to judge; it stays open, and call feedback does not close it";
  const mine = rec.route === "audit" ? (reviewed ? `Audit reviewed: your judgment is saved (${run.submission ? judged : onRun}). No agreement with the model verdict is computed.` : `Audit open: ${missing}.`)
    : rec.route === "needs_expert" ? (reviewed ? "Reviewed: your judgment is saved. That is not scientific acceptance." : `Open: ${missing}.`) : "";
  // The same question from both judges reads once; each judge's note stays under Model flag and in the details.
  const questions = [...new Set(rec.judges.map((j) => j.assessment.question).filter(Boolean))].map((q) => `<li>${esc(q)}</li>`).join("");
  const history = rec.panel_used === false;
  return `<div class="fx-route"><p><b>Routing</b> <span class="chip ${ROUTE_CHIP[rec.route] || "hold"}">${esc(ROUTE_TITLE[rec.route] || rec.route)}</span> ${esc(rec.reason)}${mine ? `<br><b>${esc(mine)}</b>` : ""}</p>${stepLines(rec.steps)}${jobLine(R.judge_job)}
    ${rec.judges.length ? `<p class="gx-hint">${history ? "Earlier AI model verdicts, kept as history, not used for this route" : "AI model verdicts, uncalibrated"}: ${verdicts(rec.judges)}.</p>` : ""}${questions ? `<ul>${questions}</ul>` : ""}
    ${rec.judges.length ? `<details><summary class="linkbtn">Judge notes and provenance</summary>${rec.judges.map((j) => `<p class="gx-hint">${esc(judgeName(j.execution.model))} <span class="mono">${esc(j.execution.model)}</span>, execution <span class="mono">${esc(j.execution.run_id)}</span>, ${esc(PROVENANCE[j.execution.provenance] || j.execution.provenance)}. ${esc(j.assessment.note)}${j.assessment.question ? ` Question: ${esc(j.assessment.question)}` : ""}</p>`).join("")}</details>` : ""}
    <details><summary class="linkbtn">How this route is decided</summary><p class="gx-hint">${esc(R.scope)}${rec.route_policy ? ` Route policy <span class="mono">${esc(rec.route_policy.version)}</span> checks the run record and the required steps first, then reuses the judge panel unchanged.` : ""} Panel policy <span class="mono">${esc(rec.policy.version)}</span>: ${Math.round(rec.policy.audit_rate * 100)}% of model-approved runs are drawn for audit from the measurement and run id, a configurable operational sample, not a measured safety threshold. Assessments bind run file <span class="mono">${esc(short(rec.run_sha256))}</span>; a changed run makes them stale.${rec.stale_packets ? ` ${rec.stale_packets} stale packets are not used.` : ""} A successful tool call is not a scientifically valid result.</p></details></div>`;
}
// What the judge models said about the selected call, beside your feedback on it.
function callFlags(key) {
  const R = routing();
  if (!R) return "";
  const steps = (R.record.step_calls || []).includes(key) && R.record.steps ? R.record.steps.checks.filter((c) => c.status === "fail" && c.tried.some((t) => t.call === key)) : [];
  const step = (R.record.step_calls || []).includes(key) ? `<p class="fx-flag"><b>Step check.</b> ${steps.length ? steps.map((c) => `${esc(c.title)}: ${esc(STEP_STATE[c.tried.find((t) => t.call === key).state] || "")}`).join(" · ") : "The submitting call. A required step had not reached the agent before it."}</p>` : "";
  const named = R.record.panel_used === false ? [] : R.record.judges.filter((j) => j.error_calls.includes(key) || j.repair_calls.includes(key));
  return step + (named.length ? `<p class="fx-flag"><b>Model flag.</b> ${named.map((j) => `${esc(judgeName(j.execution.model))} names this call as ${j.error_calls.includes(key) ? "the earliest error" : "the observed repair"}: ${esc(j.assessment.note)}`).join(" ")} <span class="gx-hint">Uncalibrated model output, not an expert label.</span></p>` : "");
}
async function queueLoad() {
  const Q = S.queue, seq = (Q.seq += 1);
  Q.loading = true; Q.tried = Date.now();
  if (!S.m) renderQueue();
  try {
    const data = await call("GET", `${API}/routing`);
    if (seq !== Q.seq) return;
    Object.assign(Q, { data, error: "", at: Date.now() });
  } catch (err) { if (seq === Q.seq) Q.error = err.message; }
  finally { if (seq === Q.seq) Q.loading = false; }
  if (seq === Q.seq && !S.m) renderQueue();
}
// Start judge reviews for the shown runs, bound to the run versions the queue loaded. The server
// answers at once; the queue then polls while a review is queued or running.
async function judgeStart(runIds) {
  const Q = S.queue, items = ((Q.data && Q.data.items) || []).filter((i) => runIds.includes(i.run_id) && i.can_start_review && i.run_sha256);
  if (!items.length || Q.busy) return;
  Q.busy = true; Q.notice = ""; renderQueue();
  try {
    const out = await call("POST", `${API}/routing/judge-jobs`, { request_id: newId("judges"), targets: items.map((i) => ({ measurement: i.measurement, run_id: i.run_id, run_sha256: i.run_sha256 })) });
    const queued = out.jobs.filter((j) => j.job_id && !j.reused).length, reused = out.jobs.filter((j) => j.reused).length, done = out.jobs.filter((j) => j.status === "not_needed").length;
    Q.notice = [queued && `${queued} judge review${queued === 1 ? "" : "s"} queued.`, reused && `${reused} already running.`, done && `${done} already have every answer.`].filter(Boolean).join(" ");
  } catch (err) { Q.notice = `Not started: ${err.message}`; }
  Q.busy = false;
  await queueLoad();
}
async function judgeCancel(value) {
  const [m, run, job] = value.split("|"), Q = S.queue;
  if (Q.busy) return;
  Q.busy = true; renderQueue();
  try { Q.notice = (await call("POST", `${API}/${m}/agent-runs/${run}/judge-jobs/${job}/cancel`)).message; }
  catch (err) { Q.notice = `Not cancelled: ${err.message}`; }
  Q.busy = false;
  await queueLoad();
}
const queueJobsActive = () => ((S.queue.data && S.queue.data.items) || []).some((i) => jobActive(i.judge_job));
function queueRows(route) {
  const items = (S.queue.data && S.queue.data.items) || [];
  const open = (i) => !(i.expert && i.expert.reviewed);
  return (route === "all" ? items : items.filter((i) => i.route === route)).map((i, n) => [i, n]).sort(([a, x], [b, y]) => Number(open(b)) - Number(open(a)) || x - y).map(([i]) => i);
}
function queueRow(i) {
  const e = i.expert, mine = !e ? "" : (i.route === "needs_expert" || i.route === "audit") ? (e.reviewed ? '<span class="chip pass">Reviewed: your judgment saved</span>' : `<span class="chip hold" title="${esc(e.open_reason || "")}">Awaiting your judgment</span>`)
    : e.reviewed ? '<span class="gx-hint">Your judgment is saved.</span>' : "";
  const all = `/gixrd?m=${i.measurement}&r=${i.run_id}&view=review&calls=all`;
  return `<li class="q-row"><div><b>${esc(i.case.label)}</b>${i.case.synthetic ? ' <span class="chip hold">Synthetic example</span>' : ""} <span class="gx-hint">${esc(i.case.source)}</span></div>
    <div class="gx-hint"><span class="mono">${esc(i.run_id)}</span>${i.model ? ` · <span class="mono">${esc(i.model)}</span>` : ""}${i.tool_calls != null ? ` · ${i.tool_calls} tool calls` : ""}${i.status ? ` · ${esc((RUN_STATUS[i.status] || [i.status])[0])}` : ""}${i.submitted === false ? " · no submission" : ""}</div>
    <div><span class="chip ${ROUTE_CHIP[i.route] || "hold"}">${esc(ROUTE_TITLE[i.route] || i.route)}</span> ${esc(i.reason)} ${mine}</div>
    ${i.verdicts.length ? `<div class="gx-hint">${i.panel_used === false ? "Earlier AI model verdicts, history only" : "AI model verdicts, uncalibrated"}: ${i.verdicts.map((v) => `${esc(judgeName(v.model))} ${esc(v.verdict)}${v.issue !== "none" ? ` (${esc(v.issue.replace(/_/g, " "))})` : ""}`).join(" · ")}</div>` : ""}
    ${(i.step_calls || []).length ? `<div class="gx-hint">Calls the step checks name: ${i.step_calls.map(esc).join(", ")}</div>` : ""}
    ${(i.judge_calls || (i.step_calls ? [] : i.flagged_calls)).length ? `<div class="gx-hint">Calls the judge models name: ${(i.judge_calls || i.flagged_calls).map(esc).join(", ")}</div>` : ""}
    ${jobLine(i.judge_job)}
    <div class="row">${jobActive(i.judge_job) ? `<button type="button" class="qbtn small" data-judge-cancel="${esc(`${i.measurement}|${i.run_id}|${i.judge_job.job_id}`)}"${S.queue.busy ? " disabled" : ""}>Cancel judge review</button>`
      : i.can_start_review ? `<button type="button" class="qbtn small" data-judge-start="${esc(i.run_id)}"${S.queue.busy ? " disabled" : ""}>${i.judge_job ? "Retry missing judges" : "Run judge review"}</button>` : ""}<a class="qbtn small" data-q-link="${esc(i.run_id)}" href="${esc(i.review_url)}">Open the review${i.flagged_calls.length ? " at the flagged call" : ""}</a><a class="linkbtn" data-q-link="${esc(i.run_id)}-all" href="${esc(all)}">All ${i.tool_calls ?? ""} calls</a></div></li>`;
}
function renderQueue() {
  const box = $("queue"), Q = S.queue;
  if (!box) return;
  box.classList.toggle("hidden", Boolean(S.m));
  $("shell").classList.toggle("queueing", !S.m);
  if (S.m) { box.innerHTML = ""; return; }
  keepFocus(box, () => {
    const D = Q.data, c = D ? D.counts : null;
    const tab = ([v, l]) => `<button type="button" data-queue="${v}" aria-pressed="${Q.route === v}">${esc(l)}${c ? ` <span class="q-count">${v === "all" ? D.total : v === "needs_expert" || v === "audit" ? `${c[v].open} open` : c[v].total}</span>` : ""}</button>`;
    const at = D ? esc(new Date(Q.at).toLocaleTimeString()) : "";
    const banner = Q.error ? `<p class="gx-banner" role="alert">The queue did not refresh: ${esc(Q.error)}${D ? ` Showing the list from ${at}.` : ""} <button type="button" class="qbtn small" id="queue-refresh">Retry</button></p>` : "";
    const fresh = `<div class="q-fresh"><span>${Q.loading ? "Refreshing…" : D ? `Updated ${at}` : ""}</span>${Q.error ? ""
      : `<button type="button" class="qbtn small" id="queue-refresh" ${Q.loading ? "disabled" : ""}><svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2v3h-3"/></svg>Refresh</button>`}</div>`;
    let body;
    if (!D) body = Q.loading || !Q.error ? '<p class="muted">Loading the review queue…</p>' : "";
    else {
      const rows = queueRows(Q.route);
      const others = `${c.pending.total} runs wait for model review, ${c.method_failure.total} miss a required step, ${c.engineering.total} are in engineering, ${c.stopped.total} were stopped by you and ${c.model_approved.total} are model-approved without audit. Model approval is not scientific acceptance.`;
      const empty = { needs_expert: `No run needs your review now. ${others}`, audit: `No model-approved run is drawn for audit now. ${others}`,
        pending: "No run waits for model review.", method_failure: "No completed run misses a step its prompt required.", engineering: "No run is in engineering.",
        stopped: "No run was stopped by you.", all: "No agent run yet. Start one from a measurement." }[Q.route];
      body = rows.length ? `<ol class="q-list">${rows.map(queueRow).join("")}</ol>` : `<p class="fx-absent">${esc(empty)}</p>`;
      if (Q.route === "pending" && rows.length) {
        const ready = rows.filter((i) => i.can_start_review), panel = (D.policy.panel || []).map((j) => judgeName(j.model)).join(" and ");
        body = `<p>These runs have no complete model assessment yet, so they are not routed to you.</p>
        ${ready.length ? `<p class="row"><button type="button" class="qbtn" id="judge-start-all"${Q.busy ? " disabled" : ""}>Run judge review on ${ready.length} run${ready.length === 1 ? "" : "s"}</button> <span class="gx-hint">${esc(panel)} each assess every run independently, through your subscriptions. Runs with a stored answer skip that judge.</span></p>` : ""}${body}
        <details><summary class="linkbtn">How judge reviews run</summary><p class="gx-hint">Each judge reads only the frozen run: its messages, tool calls, results and tool schemas. Neither sees the other's answer or your feedback. Claude Code runs with no tools; Codex runs with no tools, MCP or web search. No API key or paid API is used, and a failed sign-in, rate limit or invalid answer leaves the judge's slot empty for a retry. Opening or refreshing this page calls no model.</p></details>`;
      }
    }
    box.innerHTML = `<div class="q-head"><h1 id="queue-h">Review queue</h1>${fresh}</div>
      <p>Agent runs that need your attention, by route. <span class="chip hold" title="Saving a review or a data-use decision starts no evaluation or training job.">SFT and RL on hold</span></p>
      <details><summary class="linkbtn">How runs are routed</summary><p class="gx-hint">${D ? esc(D.scope) : ""} Deterministic checks come first: a run you stopped, an engineering failure or a completed run that missed a step its own prompt required never comes to you and gets no judge review. Two judge models then assess each remaining run independently; a disagreement, question, defect report or failure comes to you. ${D ? `${Math.round(D.policy.audit_rate * 100)}% of model-approved runs are drawn for a random audit, a configurable operational sample, not a measured safety threshold.` : ""} Runs without a complete model assessment wait in Pending, and engineering failures in Engineering. Model-approved runs not drawn for audit are in All runs.</p></details>
      <div class="q-tabs" role="group" aria-label="Queue">${QUEUE_TABS.map(tab).join("")}</div>${banner}${Q.notice ? `<p class="gx-banner" role="status">${esc(Q.notice)}</p>` : ""}${body}`;
  });
}

// ---- reference page -------------------------------------------------------------------------------------
// /gixrd?m=<measurement>&a=<attempt>&ref=<phase id>: one reference phase of the exact set an attempt used
// (or, without a, of the measurement), with its id, source, positions and how they were made. It reads
// the same owner-only measurement and attempt records as the workbench.
async function referencePage(m, attempt, id) {
  S.refPage = true; S.m = m;
  $("shell").classList.toggle("refview", true);
  const box = $("refpage");
  box.classList.toggle("hidden", false);
  box.innerHTML = '<p class="muted">Loading the reference…</p>';
  try {
    S.data = await call("GET", `${API}/${m}`);
    const found = attempt ? await loadAttempt(attempt, m) : null, refs = found ? found.references : S.data.references, p = phaseOf(refs, id);
    const back = `/gixrd?m=${encodeURIComponent(m)}${attempt ? `&a=${encodeURIComponent(attempt)}` : ""}`;
    const set = found ? `${esc(attemptName(attempt))} · <span class="mono">${esc(found.attempt.references_sha256)}</span>` : `Measurement reference set · <span class="mono">${esc(S.data.measurement.references_sha256 || "")}</span>`;
    if (!p) { box.innerHTML = `<h1>Reference not in this set</h1><p>No reference <span class="mono">${esc(id)}</span> in ${set}.</p><p><a href="${esc(back)}">Back to the analysis</a></p>`; return; }
    const g = p.generation, l = wavelength(), q = (d) => (2 * Math.PI) / d;
    box.innerHTML = `<p><a href="${esc(back)}">Back to ${esc(S.data.measurement.specimen.label)}</a></p><h1>${esc(phaseLabel(p))}</h1>
      ${kv([["Recorded name", esc(p.name)], ["Reference ID", `<span class="mono">${esc(p.id)}</span>`], ["Role", p.role === "substrate" ? "Substrate" : "Film candidate"], ["Source", sourceLink(p.source)], ["Reference set", set]])}
      <h2>Positions</h2><div class="fx-scroll"><table class="gx"><thead><tr><th>hkl</th><th class="num">d (Å)</th><th class="num">q (Å⁻¹)</th><th class="num">2θ (°, Kα1)</th></tr></thead><tbody>${p.reflections.map((x) => `<tr><td class="mono">${esc(x.hkl || "–")}</td><td class="num mono">${Number(x.d_angstrom).toFixed(4)}</td><td class="num mono">${q(x.d_angstrom).toFixed(4)}</td><td class="num mono">${l && qToTwoTheta(q(x.d_angstrom)) != null ? qToTwoTheta(q(x.d_angstrom)).toFixed(3) : "–"}</td></tr>`).join("")}</tbody></table></div>
      ${g ? `<h2>How the positions were made</h2>${kv([["Method", esc(g.method)], ["Structure", `${esc(g.structure_file)} · <span class="mono">${esc(g.structure_sha256)}</span>`],
        ["Structure source", `${sourceLink(g.structure_source)} · ${esc(g.structure_attribution)} · ${esc(g.structure_license)}`],
        ["Tool", `${esc(g.tool)} ${esc(g.tool_version)}, λ ${esc(g.wavelength_angstrom)} Å`], ["Limitation", esc(g.limitation)]])}` : ""}
      <h2>Matching limits</h2><p class="gx-hint">${esc(MATCH_LIMITS)}</p>`;
    document.title = `${phaseLabel(p)} · GIXRD reference`;
  } catch (err) { box.innerHTML = `<p class="err">The reference did not load: ${esc(err.message)}</p>`; }
}

// ---- rendering and events ------------------------------------------------------------------------------
function renderList() {
  $("list").innerHTML = S.list.length ? S.list.map((m) => `<button type="button" class="gx-item" data-open="${m.digest}" aria-current="${m.digest === S.m}">${esc(m.specimen.label)}<small>${m.specimen.synthetic ? "Synthetic example · " : ""}${esc(m.original)} · ${m.points} points</small></button>`).join("") : '<p class="muted">No measurement yet.</p>';
}
function render() {
  renderList(); renderHead(); renderSide(); renderQueue();
  $("workspace").classList.toggle("hidden", !S.data);
  if (!S.data) { renderFocus(); if (!S.m) setUrl(); return; }
  const noWave = !wavelength();
  if (noWave) S.axis = "q";
  segButtons("axis-seg", [["two_theta", "2θ (°)", noWave], ["q", spectrum() ? "q (Å⁻¹, from Kα1)" : "q (Å⁻¹)"]], S.axis, "axis");
  segButtons("scale-seg", SCALES, S.scale, "scale");
  // The settings form keeps the expert's unsaved edits until the shown attempt changes.
  const shown = `${S.m}|${S.cur ? S.cur.digest : ""}`;
  if (S.controlsFor !== shown || !$("controls").elements.q_min) { renderControls(); S.controlsFor = shown; }
  else $("run").textContent = S.pending ? "Retry the same request" : S.cur ? "Run as new attempt" : "Run analysis";
  renderPlot(); renderHistory(); renderCompare(); renderPeaks(); renderRefs(); renderTasks(); renderProvenance(); renderAgent(); renderFocus();
  setUrl();
}
function bind() {
  document.addEventListener("click", async (ev) => {
    const t = ev.target.closest("button, a");
    if (!t) return;
    try {
      if (t.dataset.open) await openMeasurement(t.dataset.open);
      else if (t.id === "example") { status("Installing the synthetic example…"); const { digest } = await call("POST", `${API}/synthetic-example`); await loadList(); await openMeasurement(digest); }
      else if (t.dataset.show) { await showAttempt(t.dataset.show); }
      else if (t.dataset.compare) { await compareWith(t.dataset.compare); }
      else if (t.dataset.uncompare) { stopComparing(); render(); }
      else if (t.dataset.axis) {
        // Unsaved edits carry over to the other axis: settings convert, reference text and rationale
        // stay exactly as typed, even when incomplete. Invalid settings stop the switch instead of
        // being lost.
        const f = $("controls").elements, drafted = f.refs ? { refs: f.refs.value, rationale: f.rationale.value } : null;
        let kept = null;
        if (drafted) {
          try { kept = readSettings(); } catch (err) { status(`Axis not changed: ${err.message}`, true); return; }
        }
        const open = $("controls").querySelector?.("details")?.open;
        S.axis = t.dataset.axis; S.view = null; if (S.focus) S.focus.view = null; render();
        if (kept) {
          renderControls(kept);
          const g = $("controls").elements;
          g.refs.value = drafted.refs; g.rationale.value = drafted.rationale;
          const details = $("controls").querySelector?.("details");
          if (details && open) details.open = true;
          showChanges();
        }
      }
      else if (t.dataset.scale) { S.scale = t.dataset.scale; redrawPlots(); }
      else if (t.id === "zoom-full") { S.view = null; renderPlot(); }
      else if (t.id === "zoom-region") { const s = shownSettings(); const a = xOf(s.q_min), b = xOf(s.q_max); S.view = a != null && b != null ? [a, b] : null; renderPlot(); }
      else if (t.id === "use-view") {
        if (!S.view) { status("Zoom the plot first: drag across the range to use.", true); return; }
        const f = $("controls").elements, value = (input, x) => { const q = S.axis === "two_theta" ? twoThetaToQ(x) : x; input.value = (input.dataset.axis === "two_theta" ? qToTwoTheta(q) : q).toPrecision(6); };
        value(f.q_min, S.view[0]); value(f.q_max, S.view[1]); refreshHint(f.q_min); refreshHint(f.q_max); showChanges();
      }
      else if (t.id === "reset") { S.pending = null; renderControls(); status(""); }
      else if (t.id === "lib-find") await libFind();
      else if (t.dataset.taskRun) await taskRunStart(t.dataset.taskRun);
      else if (t.dataset.taskStop) await taskRunStop(t.dataset.taskStop);
      else if (t.dataset.taskDecide) await taskDecide(t.dataset.task, t.dataset.key, t.dataset.taskDecide, t.closest("details").querySelector("textarea").value);
      else if (t.id === "agent-start") await agentStart();
      else if (t.id === "agent-stop") await agentStop();
      else if (t.dataset.agentRun) await agentOpen(t.dataset.agentRun);
      else if (t.dataset.agentClose) await agentOpen(null);
      else if (t.id === "agent-packet" || t.dataset.agentPacket) await agentPacket();
      else if (t.dataset.fxEnter) await focusEnter(t.dataset.fxEnter, t.dataset.fxKey || null);
      else if (t.dataset.fxCall) focusSelect(t.dataset.fxCall, "nav");
      else if (t.dataset.fxCalls && S.focus) { S.focus.calls = t.dataset.fxCalls; setUrl(); renderFocus(); }
      else if (t.dataset.queue) { S.queue.route = t.dataset.queue; setUrl(); renderQueue(); }
      else if (t.id === "queue-refresh") await queueLoad();
      else if (t.id === "judge-start-all") await judgeStart(queueRows("pending").filter((i) => i.can_start_review).map((i) => i.run_id));
      else if (t.dataset.judgeStart) await judgeStart([t.dataset.judgeStart]);
      else if (t.dataset.judgeCancel) await judgeCancel(t.dataset.judgeCancel);
      else if (t.dataset.fxOpen) await focusWorkbench(t.dataset.fxOpen);
      else if (t.dataset.fx) await focusAction(t.dataset.fx);
      else if (t.dataset.fbj || t.dataset.fbSave) {
        const box = t.closest("[data-fb]"), turn = Number(box.dataset.fbTurn), index = Number(box.dataset.fbIndex);
        if (t.dataset.fbSave) {
          // Save and next moves only after the server acknowledged this save, and only if the owner is
          // still in the same review (measurement, run and review session) on this call. Call keys
          // repeat across runs, and reopening a review makes a new S.focus.
          const m = S.m, runId = S.agent.runId, F = S.focus;
          const saved = await saveFeedback(turn, index);
          if (saved && t.dataset.fbSave === "next" && F && S.focus === F && F.on && S.m === m && S.agent.runId === runId && F.run === runId
              && F.key === `${turn}.${index}`) focusStep(1, "heading");
          return;
        }
        const D = fbDraft(box.dataset.fb);
        D.judgment = D.judgment === t.dataset.fbj ? null : t.dataset.fbj;
        delete S.agent.fbError[box.dataset.fb];
        fbKeep(box.dataset.fb); fbRender(box);
        if (focusOn()) keepFocus($("fx-nav"), renderFocusNav);
      }
      else if (t.closest("#controls")) return; // other form buttons need no action
      else if (t.id === "theme-toggle") { const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = next; try { localStorage.setItem("phaseeval.theme", next); } catch {} showTheme(); redrawPlots(); }
      else if (t.dataset.call) {
        const target = t.closest("[data-target]").dataset.target, D = draft(), c = (D.claims[target] ||= {});
        c.call = c.call === t.dataset.call ? null : t.dataset.call;
        if (c.call !== "assigned") delete c.assigned_to;
        draftSave(); renderSide();
      }
      else if (t.dataset.pref && S.cmp) {
        const D = draft(), off = boundPreference(D) === t.dataset.pref;
        Object.assign(D, { preference: off ? null : t.dataset.pref, preference_for: off ? null : S.cmp.digest });
        draftSave(); renderSide();
      }
      else if (t.id === "all-peaks") { S.allPeaks = !S.allPeaks; renderSide(); }
      else if (t.id === "j-save") await saveJudgment();
    } catch (err) { status(err.message, true); }
  });
  document.addEventListener("input", (ev) => {
    const t = ev.target, fb = t.closest("[data-fb]");
    if (fb && (t.matches("[data-fb-reason]") || t.matches("[data-fb-correction]"))) {
      const D = fbDraft(fb.dataset.fb), started = fbStarted(D);
      D[t.matches("[data-fb-reason]") ? "reason" : "correction"] = t.value;
      fbKeep(fb.dataset.fb);
      fb.querySelectorAll("[data-fb-save]").forEach((button) => { button.disabled = !fbReady(D) || Boolean(S.agent.fbBusy[fb.dataset.fb]); });
      if (started !== fbStarted(D) && focusOn()) keepFocus($("fx-nav"), renderFocusNav);  // the call list shows the draft
      return;
    }
    if (t.closest("#controls")) {
      if (t.name === "method") syncBackgroundFields();
      if (t.dataset.label) refreshHint(t);
      showChanges();
      return;
    }
    if (!S.cur) return;
    const D = draft(), box = t.closest("[data-target]");
    if (t.id === "j-reason") D.reason = t.value;
    else if (box && t.matches("[data-reason]")) (D.claims[box.dataset.target] ||= {}).reason = t.value;
    else if (box && t.matches("[data-assign]")) (D.claims[box.dataset.target] ||= {}).assigned_to = t.value || undefined;
    else return;
    draftSave();
    const button = $("j-save"), chosen = Object.values(D.claims).filter((c) => c.call);
    if (button) button.disabled = !(chosen.length && chosen.every((c) => (c.reason || "").trim() && (c.call !== "assigned" || c.assigned_to)) && D.reason.trim() && (!S.cmp || boundPreference(D)));
  });
  document.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.matches("[data-assign]")) renderSide();
    else if (t.matches("[data-lib]") && S.lib) {
      const role = document.querySelector(`[data-lib-role="${CSS.escape(t.dataset.lib)}"]`);
      if (t.checked) S.lib.chosen[t.dataset.lib] = role ? role.value : "film_candidate"; else delete S.lib.chosen[t.dataset.lib];
      showChanges();
    } else if (t.matches("[data-lib-role]") && S.lib && S.lib.chosen[t.dataset.libRole]) S.lib.chosen[t.dataset.libRole] = t.value;
    else if (t.name === "lib_min" && S.lib) S.lib.min = Number(t.value) || 1;
  });
  // In the call list, arrow keys, Home and End select the neighboring, first or last call.
  document.addEventListener("keydown", (ev) => {
    const t = ev.target, from = t && t.dataset && t.dataset.fxCall;
    if (!from || !S.focus || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    const list = focusVisible(), i = list.findIndex((x) => x.key === from), j = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 }[ev.key];
    if (j == null || j < 0 || j >= list.length) return;
    ev.preventDefault();
    focusSelect(list[j].key, "nav");
  });
  document.addEventListener("submit", (ev) => { if (ev.target.id === "controls") runAnalysis(ev); if (ev.target.id === "import-form") importProfile(ev); });
  for (const name of ["pointerdown", "keydown", "wheel", "focus"]) window.addEventListener(name, timingActivity, { passive: true, capture: true });
  document.addEventListener("scroll", timingActivity, { passive: true, capture: true });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") { timingAccrue(); timingCheckpoint(true); } });
  window.addEventListener("pagehide", () => { timingAccrue(); timingCheckpoint(true); });
  // Another tab of this principal changed the draft on screen, or saved it.
  window.addEventListener("storage", (ev) => { if (ev.key && ev.key === draftKey()) { delete S.drafts[S.cur.digest]; renderSide(); } });
  // toggle does not bubble; capture it so open tool-call panels stay open across refreshes.
  document.addEventListener("toggle", (ev) => { const k = ev.target && ev.target.dataset && ev.target.dataset.key; if (k) { if (ev.target.open) S.agent.open.add(k); else S.agent.open.delete(k); }
    if (ev.target.open && ev.target.dataset && ev.target.dataset.refs && !S.refSets[ev.target.dataset.refs]) callRefs({ attempt: ev.target.dataset.refs }); }, true);
  setInterval(timingTick, 1000);
  setInterval(agentTick, 2000);
  plotEvents($("plot"), mainPlot);
  plotEvents($("fx-plot"), focusSpec);
  window.addEventListener("resize", () => { if (S.data) { renderPlot(); const P = focusSpec(); if (P) renderPlot(P); } });
}
async function importProfile(ev) {
  ev.preventDefault();
  const v = (id) => $(id).value.trim(), file = $("im-file").files[0];
  try {
    if (!file) throw new Error("Choose the profile file.");
    for (const [id, name] of [["im-label", "Specimen"], ["im-source", "Source"], ["im-question", "Question"]]) if (!v(id)) throw new Error(`${name} is required.`);
    if (file.size > 8000000) throw new Error("The file is larger than 8 MB.");
    const body = { filename: file.name, format: v("im-format"), content: await file.text(),
      specimen: { label: v("im-label"), source: v("im-source"), synthetic: false }, question: v("im-question"),
      geometry: v("im-omega") || v("im-refraction") !== "not_stated" ? { mode: v("im-omega") ? "fixed_incidence_detector_scan" : null, incidence_angle_deg: v("im-omega") ? Number(v("im-omega")) : null, source_refraction_correction: v("im-refraction") } : null,
      ...(v("im-wavelength") ? { wavelength_angstrom: Number(v("im-wavelength")) } : {}), ...(v("im-instrument") ? { instrument: v("im-instrument") } : {}),
      substrate: { ...(v("im-substrate") ? { material: v("im-substrate") } : {}), ...(v("im-orientation") ? { orientation: v("im-orientation") } : {}) },
      references: parseRefs($("im-refs").value) };
    status("Importing…");
    const { digest } = await call("POST", `${API}/measurements`, body);
    $("import-box").open = false;
    await loadList(); await openMeasurement(digest);
    status("Imported. The original file is kept byte for byte.");
  } catch (err) { status(`Not imported: ${err.message}`, true); }
}
// The theme button names its action. The page CSS shows a sun on the dark theme (switch to light) and a
// moon on the light theme (switch to dark); the name and tooltip follow the same theme.
function showTheme() {
  const label = document.documentElement.dataset.theme === "dark" ? "Switch to light mode" : "Switch to dark mode", b = $("theme-toggle");
  b.setAttribute("aria-label", label); b.title = label;
}

function effortAssigned(item) {
  const data = item.per_assigned_case;
  if (!data) return '<p>All assigned cases: effort incomplete.</p>';
  const rows = Object.entries(data.arms).map(([condition, a]) => `<tr><th scope="row">${esc(condition)}</th>
    <td>${a.cases_assigned}</td><td>${a.accepted}</td><td>${a.accepted_after_correction}</td>
    <td>${a.manual_completion}</td><td>${a.unresolved}</td><td>${a.wrong_definitive} (${a.wrong_definitive_unknown} unknown)</td>
    <td>${a.total_active_minutes === null ? "Incomplete" : fmt(a.total_active_minutes)}</td>
    <td>${a.median_active_minutes_per_assigned_case === null ? "Incomplete" : fmt(a.median_active_minutes_per_assigned_case)}</td></tr>`).join("");
  const s = data.savings, interval = s.ci95_active_minutes_per_assigned_case;
  return `<p><b>All assigned cases</b></p><div class="fx-scroll" role="region" aria-label="Scientist effort by condition" tabindex="0"><table><caption>Scientist effort by condition</caption>
    <thead><tr><th scope="col">Condition</th><th scope="col">Assigned</th><th scope="col">Accepted</th>
    <th scope="col">Accepted after correction</th><th scope="col">Manual completion</th><th scope="col">Not accepted</th>
    <th scope="col">Wrong definitive</th><th scope="col">Total active minutes</th><th scope="col">Median active minutes per case</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p>${s.active_minutes_per_assigned_case === null ? "Effort incomplete. Record all assigned cases before comparing time." :
      !s.matched_accepted_quality ? `Accepted quality differs or remains unresolved. Time cannot establish a saving.
      Difference (unassisted minus assisted): ${fmt(s.active_minutes_per_assigned_case)} active minutes per assigned case.
      ${interval ? `95% interval of the difference: ${fmt(interval[0])} to ${fmt(interval[1])} minutes.` : "Interval unavailable. At least two measurements are required."}` :
      `All assigned results accepted. ${fmt(Math.abs(s.active_minutes_per_assigned_case))} ${s.active_minutes_per_assigned_case < 0 ? "additional" : "fewer"} active minutes per assigned case.
      Relative reduction: ${s.relative_reduction === null ? "undefined (zero baseline)" : fmt(s.relative_reduction * 100) + "%"}.
      ${interval ? `95% interval: ${fmt(interval[0])} to ${fmt(interval[1])} minutes saved per case.` : "Interval unavailable. At least two measurements are required."}
      `}</p>
    <details><summary>Effort calculation</summary><p>Count inspection, corrections, escalations, manual completion, and quality review in both conditions.</p>
    <p>Not accepted includes rejected and unresolved cases. These cases remain in the assigned count. Missing effort stays unknown. Outcome counts can overlap.</p>
    <p>The interval resamples paired measurements. Tasks from one measurement stay together.</p><p>Separate acquisitions of one specimen need specimen grouping before scientific interpretation.</p>
    ${Object.entries(data.arms).map(([condition, a]) => `<p>${esc(condition)}: ${fmt(a.recorded_active_minutes)} recorded active minutes.
      ${a.cases_with_complete_effort} cases have complete effort. ${a.manual_completion_unknown} manual-completion outcomes are unknown.</p>`).join("")}</details>`;
}

async function effortRefresh() {
  if (!S.owner) return;
  const box = $("effort-box"), seq = S.effortSeq = (S.effortSeq || 0) + 1;
  box.hidden = false;
  try {
    const data = await call("GET", API + "/effort");
    if (seq !== S.effortSeq || !S.owner) return;
    S.effort = data;
    $("effort-status").textContent = S.effort.baseline_status;
    $("effort-items").innerHTML = S.effort.items.map((item) => {
      const p = item.protocol;
      return `<p><b>${esc(p.proposal.title)}</b>${p.synthetic ? " · SYNTHETIC demonstration" : ""}<br>${esc(item.baseline_status)}</p>
        <p>${item.trials.filter((t) => t.completion).length} of ${p.proposal.assignments.length * 2} condition measurements completed. ${item.matched_pair_count} accepted matched pairs.</p>
        ${effortAssigned(item)}
        <details><summary>Accepted pairs only</summary><p>Analysis effort before quality review.</p>
        <p>${item.savings_seconds === null ? "No accepted complete comparison." : `${fmt(Math.abs(item.savings_seconds))} ${item.savings_seconds < 0 ? "additional" : "fewer"} active seconds. Relative reduction: ${item.relative_reduction === null ? "undefined (zero baseline)" : fmt(item.relative_reduction * 100) + "%"}.`}</p>
        <p>Excluded from accepted pairs: ${item.excluded_trials.length} condition measurements.</p>${item.excluded_trials.map((t) => `<p>${esc(t.assignment_id)} · ${esc(t.condition)} · ${esc(t.reason.replaceAll("_", " "))}</p>`).join("")}</details>
        <details><summary>Proposed protocol</summary><p>${esc(p.proposal.full_analysis_scope)}</p><p>Normal tools: ${esc((p.proposal.normal_tools || []).join(", "))}. ${esc(p.proposal.general_assistant)}</p><p>Assisted tools: ${esc((p.proposal.assisted_tools || []).join(", "))}.</p><p>Quality rule: ${esc(p.proposal.accepted_quality_rule)}</p><p>Quality decisions are unblinded self-assessments. The measured reviewer sees the condition and decides quality.</p><p>Reviewer qualification remains unestablished by this software.</p></details>
        ${p.proposal.assignments.filter((a) => a.reviewer === S.me).map((a) => a.order.map((condition) => {
        const t = item.trials.find((t) => t.assignment_id === a.assignment_id && t.condition === condition);
        const base = `${API}/effort/protocols/${p.protocol_id}/${a.assignment_id}/${condition}`;
        const attrs = `data-effort-path="${esc(base)}" data-effort-measurement="${a.measurement}"`;
        return `<div>${esc(a.assignment_id)} · ${condition}<br>${t ? `${fmt(t.browser_active_seconds)} browser active seconds` : "Not started"}
          ${t && t.browser_accounting_incomplete ? "<br>Timing incomplete. Sessions across trial start are excluded." : ""}
          ${t && t.completion ? `<br>${fmt(t.completion.full_analysis_active_seconds)} full active seconds. ${fmt(t.completion.correction_active_seconds)} correction seconds. ${fmt(t.completion.turnaround_seconds)} turnaround seconds.
          <a href="${esc(t.completion.evidence_links.attempt)}">Exact analysis</a>
          <br>Whole-result quality: ${esc(t.quality_outcome)}.
          ${t.quality_history.length ? `<details><summary>Quality-review timing</summary><p>Quality review counts toward effort for all assigned cases.</p>${t.quality_history.map((h) => { const timing = h.record.request.timing; return `<p>${timing ? `${esc(timing.review_id)} · ${fmt(timing.active_seconds)} cumulative active seconds at this decision.` : "Timing not recorded for this decision."}</p>`; }).join("")}<a href="${API}/${a.measurement}/review-session">Latest review sessions</a><p>Count each session once. Do not add the cumulative records.</p></details>` : ""}
          ${t.exclusion_reason ? `Excluded: ${esc(t.exclusion_reason.replaceAll("_", " "))}.` : ""}
          <button type="button" class="qbtn small" ${attrs} data-effort-action="quality">Review whole-result quality</button>` : `<button type="button" class="qbtn small" ${attrs} data-effort-action="${t ? "select" : "start"}">${t ? "Record completion" : "Start condition"}</button>`}</div>`;
      }).join("")).join("")}`;
    }).join("") || '<p class="gx-hint">No proposed measurement protocol. Register a protocol before collection through the owner API.</p>';
  } catch (err) { if (seq === S.effortSeq) $("effort-status").textContent = "Effort status unavailable. " + err.message; }
}

async function effortAction(button) {
  const m = button.dataset.effortMeasurement, path = button.dataset.effortPath;
  if (button.dataset.effortAction === "quality") {
    const current = await call("GET", API + "/effort");
    if (current.items.some((item) => item.trials.some((t) => t.reviewer === S.me && !t.completion &&
      item.protocol.proposal.assignments.some((a) => a.assignment_id === t.assignment_id && a.measurement === m)))) {
      throw new Error("Complete the active effort measurement before quality review.");
    }
    S.effort = current;
    const item = S.effort.items.find((i) => i.protocol.protocol_id === path.split("/").slice(-3)[0]);
    const trial = item.trials.find((t) => t.assignment_id === path.split("/").slice(-2)[0] && t.condition === path.split("/").at(-1));
    await timingCheckpoint();
    if (S.timing && (S.timing.error || S.timing.sending)) throw new Error("Save the review checkpoint before quality review.");
    await openMeasurement(m, trial.completion.request.analysis_attempt);
    if (S.m !== m || S.loading || !S.data || S.cur?.digest !== trial.completion.request.analysis_attempt) throw new Error("Open the completed analysis before quality review.");
    S.timing = timingNew(m);
    timingActivity();
    const evidence = await call("GET", `${API}/${m}/judgments`);
    const judgments = evidence.items.filter((j) => j.judgment.attempt === trial.completion.request.analysis_attempt && j.judgment.result_sha256 === trial.completion.source_sha256.analysis_result);
    const form = $("effort-quality"); form.reset(); form.hidden = false;
    form.elements.judgment.innerHTML = '<option value="">Select recorded judgment evidence</option>' + judgments.map((j) => `<option value="${j.digest}">${esc(j.judgment.reason)}</option>`).join("");
    $("effort-quality-selected").textContent = `Review ${trial.assignment_id} · ${trial.condition}${item.protocol.synthetic ? " · SYNTHETIC" : ""}`;
    $("effort-quality-rule").textContent = item.protocol.proposal.accepted_quality_rule;
    $("effort-quality-analysis").href = `/gixrd?m=${m}&a=${trial.completion.request.analysis_attempt}`;
    $("effort-quality-judgments").href = `${API}/${m}/judgments`;
    S.effortQuality = { m, review_id: S.timing.review_id, path, protocol: item.protocol_sha256, trial };
    return;
  }
  await effortQualityClose();
  if (S.m !== m) await openMeasurement(m);
  await timingCheckpoint();
  if (S.timing && (S.timing.error || S.timing.sending)) throw new Error("Save the review checkpoint before effort collection.");
  if (button.dataset.effortAction === "start") {
    await call("POST", path + "/start");
    S.timing = timingNew(m);
    timingActivity();
    await effortRefresh();
  }
  S.effortSelected = { m, path };
  $("effort-complete").hidden = false;
  $("effort-selected").textContent = "Complete " + path.split("/").slice(-2).join(" · ");
}

async function effortQualityClose() {
  const selected = S.effortQuality;
  if (!selected) return;
  timingAccrue();
  if (S.timing) { S.timing.lastTick = null; S.timing.lastActivity = null; }
  await timingCheckpoint();
  if (S.effortQuality !== selected) return;
  if (S.timing && (S.timing.error || S.timing.sending)) throw new Error("Save the review checkpoint before closing quality review.");
  S.effortQuality = null;
  $("effort-quality").hidden = true;
  S.timing = timingNew(S.m);
  timingActivity();
  timingShow();
}

async function effortQuality(event) {
  event.preventDefault();
  const selected = S.effortQuality, f = event.target.elements;
  try {
    if (!selected || !S.owner) throw new Error("Select the completed result first.");
    if (selected.m !== S.m || S.loading || S.timing?.review_id !== selected.review_id) throw new Error("Reopen quality review for this measurement before saving.");
    const timing = timingBody();
    if (!timing || timing.snapshot !== selected.m) throw new Error("Start review timing before saving quality.");
    const history = selected.trial.quality_history;
    await call("POST", selected.path + "/quality", {
      timing, decision_id: "quality-" + crypto.randomUUID(), protocol_sha256: selected.protocol,
      completion_sha256: selected.trial.completion_sha256,
      result_sha256: selected.trial.completion.source_sha256.analysis_result,
      judgment_evidence: [f.judgment.value], outcome: f.outcome.value, reason: f.reason.value,
      wrong_definitive: f.wrong_definitive.value === "" ? null : f.wrong_definitive.value === "yes",
      supersedes: history.length ? history.at(-1).sha256 : null });
    await effortQualityClose();
    await effortRefresh();
  } catch (err) { $("effort-status").textContent = "Quality decision refused. " + err.message; }
}

async function effortComplete(event) {
  event.preventDefault();
  const selected = S.effortSelected, f = event.target.elements;
  try {
    if (!selected || selected.m !== S.m || !S.cur) throw new Error("Open this measurement and select its final analysis attempt.");
    await timingCheckpoint();
    if (S.timing && (S.timing.error || S.timing.sending)) throw new Error("Save the review checkpoint before completion.");
    const optional = (name) => f[name].value.trim() === "" ? null : Number(f[name].value);
    const external = [];
    if (["external_start", "external_end", "external_seconds", "external_tool", "external_evidence"].some((n) => f[n].value.trim())) {
      external.push({ work_id: "external-1", category: f.external_category.value,
        started_at_utc: new Date(f.external_start.value).toISOString(), ended_at_utc: new Date(f.external_end.value).toISOString(),
        active_seconds: optional("external_seconds"), tool: f.external_tool.value, evidence: f.external_evidence.value });
    }
    await call("POST", selected.path + "/complete", { analysis_attempt: S.cur.digest, quality_judgment: null,
      manual_completion: f.manual_completion.value === "yes",
      browser_correction_seconds: Number(f.correction.value), external_work: external, full_effort_evidence: f.evidence.value,
      compute: { input_tokens: optional("input_tokens"), output_tokens: optional("output_tokens"), gpu_seconds: optional("gpu_seconds"), cost: optional("cost"), evidence: f.compute_evidence.value } });
    event.target.reset();
    event.target.hidden = true;
    await effortRefresh();
  } catch (err) { $("effort-status").textContent = "Effort completion refused. " + err.message; }
}

async function start() {
  bind();
  showTheme();
  const user = await PhaseEvalSession.boot({ mode: "owner", mount: $("session"), onSignedOut: () => { S.data = null; S.list = []; S.timing = null; S.effort = null; S.owner = false; S.effortSeq = (S.effortSeq || 0) + 1; $("effort-box").hidden = true; $("effort-items").innerHTML = ""; $("effort-quality").hidden = true; S.effortQuality = null; render(); status("Signed out. Open the PhaseEval launcher to sign in.", true); } });
  if (!user) { status("Sign in from the PhaseEval launcher to use the GIXRD workflow.", true); return; }
  try {
    const who = await call("GET", "/api/attempts/whoami");
    S.me = who.principal_id;
    S.owner = (who.roles || []).includes("owner");
    if (S.owner) {
      $("effort-refresh").addEventListener("click", effortRefresh);
      $("effort-pause").addEventListener("click", async () => {
        await timingCheckpoint();
        if (S.timing && (S.timing.error || S.timing.sending)) { $("effort-status").textContent = "Wait for the timing checkpoint before pausing."; return; }
        S.timing = null;
        timingShow();
        $("effort-status").textContent = "Browser timing paused. Record external work separately.";
      });
      $("effort-resume").addEventListener("click", () => { if (S.m && S.data && !S.timing) { S.timing = timingNew(S.m); timingActivity(); timingShow(); } });
      setInterval(() => { if (S.owner && $("effort-box").open && document.visibilityState === "visible") effortRefresh(); }, 4000);
      $("effort-items").addEventListener("click", (event) => { const b = event.target.closest("[data-effort-action]"); if (b) effortAction(b).catch((err) => { $("effort-status").textContent = err.message; }); });
      $("effort-complete").addEventListener("submit", effortComplete);
      $("effort-quality").addEventListener("submit", effortQuality);
      const closeQuality = () => effortQualityClose().catch((err) => { $("effort-status").textContent = err.message; });
      $("effort-quality-cancel").addEventListener("click", closeQuality);
      $("effort-box").addEventListener("toggle", () => { if (!$("effort-box").open) closeQuality(); });
      await effortRefresh();
    }
    try { S.agent.config = await call("GET", `${API}/agent-config`); } catch (err) { S.agent.error = err.message; }
    await loadList();
    const q = new URLSearchParams(location.search);
    if (q.get("m") && q.get("ref")) await referencePage(q.get("m"), HEX64.test(q.get("a") || "") ? q.get("a") : null, q.get("ref"));
    else if (q.get("m")) await openMeasurement(q.get("m"), q.get("a"), q.get("b"), q.get("r"), q.get("c"), q.get("view") === "review", q.get("calls"));
    else { if (QUEUE_TABS.some(([v]) => v === q.get("queue"))) S.queue.route = q.get("queue"); render(); await queueLoad(); }
  } catch (err) { status(err.message, true); render(); }
}
if (typeof window !== "undefined" && !window.GIXRD_TEST) start();
