// Open on diffraction evidence; trajectory review keeps its own draft and judgment.
// Reference-bearing fields remain gated by scientific sign-off.
"use strict";

const GIWAXS = typeof location !== "undefined" && new URLSearchParams(location.search).get("kind") === "giwaxs";
// Owner case review (kind=case-review): reference-exposed packets for the owner only.
const CASE = typeof location !== "undefined" && new URLSearchParams(location.search).get("kind") === "case-review";
const GRADE = !CASE && !GIWAXS && typeof location !== "undefined" && [null, "grade"].includes(new URLSearchParams(location.search).get("view"));
const BLIND_ONLY = !CASE && !GIWAXS && typeof location !== "undefined" && ["1", "true"].includes(new URLSearchParams(location.search).get("blind"));
// The launcher's browser session (user-session.js) authenticates every request with its HttpOnly
// cookie; this page never holds a credential. Owner pages use the owner; the blind review page asks
// for the configured owner-rater with the review mode, so it never reaches reference routes.
const SESSION_MODE = CASE || GIWAXS ? "owner" : "review";
const REFITS_KEY = "axa.workbench.refits.";
const PEAKS_KEY = "axa.workbench.peaks.";

// Every request the page makes. tests/workbench/test_page_contract.py matches each entry against
// the app's router table and the blind-route whitelist (Build manager D10): before sign-off the
// page reads only blind projections, never the raw attempt, path, tree or compare routes.
const ROUTES = {
  queue: "GET /api/attempts/queue",
  review: "GET /api/attempts/snapshots/{digest}/review",
  reviewerContext: "GET /api/attempts/snapshots/{digest}/context", // sample history and literature; no grade, no reference
  ownRefits: "GET /api/attempts/snapshots/{digest}/refits",
  recordedFit: "GET /api/attempts/snapshots/{digest}/recorded-fits/{label}",
  correctionExport: "GET /api/attempts/snapshots/{digest}/corrections.json",
  revealed: "GET /api/attempts/snapshots/{digest}/revealed",
  files: "GET /api/attempts/snapshots/{digest}/files.zip", // 403 until this rater's own sign-off
  labels: "GET /api/attempts/snapshots/{digest}/labels",
  postLabel: "POST /api/attempts/snapshots/{digest}/labels",
  postPeakCall: "POST /api/attempts/snapshots/{digest}/peak-calls",
  postSignoff: "POST /api/attempts/snapshots/{digest}/signoff",
  agentReview: "GET /api/attempts/snapshots/{digest}/agent-review",
  postSnapshot: "POST /api/attempts/snapshots",
  postPermissions: "POST /api/attempts/permissions",
  stepFeedback: "GET /api/attempts/step-feedback",
  postStepFeedback: "POST /api/attempts/step-feedback",
  postActions: "POST /api/attempts/{digest}/actions",
  postRecord: "POST /api/attempts/{digest}/records",
  attemptReview: "GET /api/attempts/{digest}/review",
  traceCall: "GET /api/attempts/snapshots/{digest}/trace/{call}", // one call in full, the review's gate
  composition: "GET /api/attempts/roots/{root}/composition",
  postComposition: "POST /api/attempts/roots/{root}/composition",
  impliedComposition: "POST /api/attempts/implied-composition",
  capabilities: "GET /api/capabilities",
  c5: "GET /api/attempts/snapshots/{digest}/c5",
  postC5: "POST /api/attempts/snapshots/{digest}/c5",
  trajectoryReview: "GET /api/attempts/snapshots/{digest}/trajectory-review",
  postTrajectoryReview: "POST /api/attempts/snapshots/{digest}/trajectory-review",
  whoami: "GET /api/attempts/whoami",
  giwaxsEvidence: "GET /api/attempts/giwaxs/{digest}/evidence",
  giwaxsCorrections: "GET /api/attempts/giwaxs/{digest}/corrections",
  postGiwaxsCorrection: "POST /api/attempts/giwaxs/{digest}/corrections",
  postGiwaxsJudgment: "POST /api/attempts/giwaxs/{digest}/corrections/{correction}/judgment",
  postGrazingTask: "POST /api/attempts/data-review/from-giwaxs/{digest}",
  giwaxsCorrectionExport: "GET /api/attempts/giwaxs/{digest}/corrections.json",
  giwaxsCalibrationReviews: "GET /api/attempts/giwaxs/{digest}/calibration-review", // own source-review history and current report
  postGiwaxsCalibrationReview: "POST /api/attempts/giwaxs/{digest}/calibration-review",
  reviewSession: "GET /api/attempts/snapshots/{digest}/review-session", // own timing sessions only
  postReviewSession: "POST /api/attempts/snapshots/{digest}/review-session",
  caseFit: "GET /api/attempts/case-review/{digest}/fits/{attempt}", // owner only: a registered fit or own refit
  caseFile: "GET /api/attempts/case-review/{digest}/files/{sha}",
  postCasePreview: "POST /api/attempts/case-review/{digest}/preview-label",
  postCaseDecision: "POST /api/attempts/case-review/{digest}/decision",
  postCaseExport: "POST /api/attempts/case-review/export", // rewrites the operator-configured export
};
const GI_ROUTES = {
  queue: "/api/attempts/giwaxs/queue",
  review: "/api/attempts/giwaxs/{digest}/review",
  trajectoryReview: "/api/attempts/giwaxs/{digest}/trajectory-review",
  postTrajectoryReview: "/api/attempts/giwaxs/{digest}/trajectory-review",
  reviewSession: "/api/attempts/giwaxs/{digest}/review-session",
  postReviewSession: "/api/attempts/giwaxs/{digest}/review-session",
};
// Shared route names a case review answers from its own owner router. {digest} is the packet digest.
const CASE_ROUTES = {
  queue: "/api/attempts/case-review/queue",
  review: "/api/attempts/case-review/{digest}/review",
  ownRefits: "/api/attempts/case-review/{digest}/refits",
  reviewSession: "/api/attempts/case-review/{digest}/review-session",
  postReviewSession: "/api/attempts/case-review/{digest}/review-session",
};

// The frozen rubric (labels.RUBRIC_TEXT, agentxrd-rubric-v1). The contract test pins this wording.
const RUBRIC = {
  phase_supported: "Is this phase supported by the pattern?",
  phase_plausible: "Is this phase chemically plausible for this sample?",
  amounts_defensible: "Are the reported amounts defensible on their basis?",
  fit_supports_conclusion: "Does the fit support the conclusion?",
};
const PHASE_ITEMS = ["phase_supported", "phase_plausible"];
const ANALYSIS_ITEMS = ["amounts_defensible", "fit_supports_conclusion"];
const ANSWERS = [["yes", "Yes"], ["no", "No"], ["cannot_assess", "Can't tell"]];
const PEAK_CAUSES = [["missing_phase", "Missing phase"], ["already_fitted", "Already fitted"], ["noise_or_profile", "Noise or profile"], ["cannot_assess", "Can't tell"]];
const VERDICTS = [["would_sign", "I would sign this analysis"], ["would_not_sign", "I would not sign it"], ["unresolved", "Unresolved"]];
const MARKS = [["wrong_move", "Wrong move"], ["went_wrong_here", "This is where it went wrong"], ["good_move", "Good move"], ["note", "Note"]];
const MARK_CHIP = { wrong_move: "WRONG MOVE", went_wrong_here: "WENT WRONG HERE", good_move: "GOOD MOVE", note: "NOTE" };
const PERMISSIONS = [
  ["participation_and_storage", "Store my reviews and review timing. Required before saving judgments."],
  ["internal_evaluation_and_calibration", "Use my labels for internal evaluation and to calibrate model judges."],
  ["public_release", "Include my labels in a public dataset release."],
  ["training", "Use my labels to train models."],
  ["correction_records_and_reasons", "Include my executed correction records and reasons in an exact reviewed learning-data selection."],
  ["public_identity_disclosure", "Name me publicly alongside released labels."],
];

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmt = (x, d = 2) => (x == null || x === "" || Number.isNaN(Number(x)) ? "n/a" : Number(x).toFixed(d));
const clock = (s) => { const t = Math.max(0, Math.round(Number(s) || 0)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
const SUB = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆" };
function sgShort(sg) {
  let s = String(sg || "").replace(/\s*\((?:no\.?\s*)?\d+\)$/i, "");
  s = s.replace(/^([PCIFAR])1(.+)1$/, "$1$2").replace(/_?([2346])_?([1-5])/g, (m, a, b) => a + (SUB[b] || b));
  return s;
}

const SUBTRACT_BG_KEY = "phaseeval.subtract-bg";
// Per-phase spectra on the diffraction plot, as GSAS-II offers them: off, overlaid on the pattern,
// or stacked in one lane per phase. Display only.
const PHASE_VIEW_KEY = "phaseeval.phase-view", PHASE_VIEWS = [["off", "Off"], ["overlay", "Overlay"], ["stacked", "Stacked"]];
const S = {
  queue: [], i: 0, ep: null, me: null, error: "",
  mode: "outcome", methods: {},
  permission: undefined, // undefined: unknown (no read route); null: refused for want of one; else the record this tab stored
  consentOpen: false,
  intensityUnit: (() => { try { return sessionStorage.getItem("phaseeval.intensity-unit") === "counts" ? "counts" : "percent"; } catch { return "percent"; } })(),
  // Display only: draw observed and calculated less the refined background. Stored fits never change.
  subtractBg: (() => { try { return sessionStorage.getItem(SUBTRACT_BG_KEY) === "1"; } catch { return false; } })(),
  phaseView: (() => { try { const v = sessionStorage.getItem(PHASE_VIEW_KEY); return v === "off" || v === "stacked" ? v : "overlay"; } catch { return "overlay"; } })(),
  peakSel: null, phaseSel: null, showSteps: false, traceTime: false, traceFull: {}, markOpen: null, markDraft: null, refitDraft: null,
  views: {}, steps: {}, openClaims: new Set(),
  refit: { available: true, note: "" }, // ROUTES.capabilities: refit needs a BGMN this server can run
  // The workspace tab inside the outcome mode, the queue rail's search and filter, and which
  // snapshot's blind payload S.ep holds. Changing tab never re-opens the snapshot.
  compare: false, queueQuery: "", queueFilter: "open", queueOpen: false, loaded: null, roles: [],
  pane: "evidence", theme: "light", // the narrow-screen pane and the color theme (THEME_KEY)
  cases: {}, caseB: null, caseLayers: { e3: true, e5: true }, // owner case review: per-packet state, compared fit, plot layers
  user: null, epoch: 0, // the signed-in account, and the sign-in generation answers must match
};

// ---------------------------------------------------------------------------------------------
// the review queue rail. A row shows only what the rater's own blind payload shows (precursors,
// the answer's phases, the largest listed residual peak) and the rater's own review status.
// ---------------------------------------------------------------------------------------------
const QUEUE_FILTERS = [["open", "To sign"], ["signed", "Signed"], ["all", "All"]];
// expert_correction snapshots include imported native refinements and prepared hypotheses, so the
// page names them by what they are (a refinement branch), not by an author it cannot certify.
const KIND_TEXT = { agent_answer: "agent answer", expert_correction: "refinement branch", reference: "reference" };
function queueTitle(q) {
  const pre = Array.isArray(q.precursors) ? q.precursors.filter((x) => typeof x === "string" && x) : [];
  return pre.length ? `Precursors ${pre.join(", ")}` : q.case_id || String(q.digest || "").slice(0, 12);
}
// Which attempt of its case a row is, by queue order and kind ("answer 2 of 3"), plus the
// digest's first eight characters: repeated runs on one case stay apart without naming the run.
const ATTEMPT_TEXT = { agent_answer: "answer", expert_correction: "refinement branch", reference: "reference" };
function attemptLabel(queue, k) {
  const q = queue[k] || {}, same = queue.filter((x) => x.case_id === q.case_id && x.kind === q.kind);
  return `${ATTEMPT_TEXT[q.kind] || "snapshot"} ${same.indexOf(q) + 1} of ${same.length}`;
}
// A case-review row is done once it has a decision; every other row once its outcome is signed.
const queueDone = (q) => (CASE ? Boolean(caseQueueDecision(q)) : Boolean(q.outcome_signed));
function queueMatches(q, query = "", filter = "all", attempt = "") {
  if (filter === "open" && queueDone(q)) return false;
  if (filter === "signed" && !queueDone(q)) return false;
  const words = String(query).toLowerCase().split(/\s+/).filter(Boolean);
  const text = [q.case_id, KIND_TEXT[q.kind] || q.kind, attempt, ...(q.precursors || []), ...(q.phases || []), q.method_verdict ? `method ${q.method_verdict}` : "", CASE ? caseQueueDecision(q) || "undecided" : "", q.digest].join(" ").toLowerCase();
  return words.every((w) => text.includes(w));
}
function queueProgress(queue) {
  if (CASE) { const decided = queue.filter(queueDone).length; return { signed: decided, methods: 0, total: queue.length, text: `${decided} of ${queue.length} cases decided` }; }
  const signed = queue.filter((q) => q.outcome_signed).length, methods = queue.filter((q) => q.method_verdict).length;
  return { signed, methods, total: queue.length, text: `${signed} of ${queue.length} signed · ${methods} method review${methods === 1 ? "" : "s"}` };
}
const METHOD_TEXT = { pass: "Method pass", fail: "Method fail", defer: "Method deferred" };
function queueRow(q, i, current, blocked, attempt) {
  if (CASE) return caseQueueRow(q, i, current, blocked);
  const peak = Number.isFinite(q.residual_max_pct) ? `largest peak ${fmt(q.residual_max_pct, 1)}%` : q.residual_peaks === 0 ? "no listed peak" : "";
  const answer = q.kind === "agent_answer" && q.answered === false ? "no answer submitted" : (q.phases || []).length ? `Answer: ${(q.phases || []).join(", ")}` : "";
  return `<li><button type="button" class="qrow" data-act="queue-open" data-i="${i}" ${current ? 'aria-current="true"' : ""} ${blocked && !current ? "disabled" : ""}>
    <span class="qrow-t">${esc(q.case_id || "Snapshot")} · ${esc(attempt)} <span class="qrow-id mono">${esc(String(q.digest || "").slice(0, 8))}</span></span>
    <span class="qrow-m">${esc(queueTitle(q))}${answer ? `<br>${esc(answer)}` : ""}</span>
    <span class="qrow-s"><span class="st ${q.outcome_signed ? "done" : ""}">${q.outcome_signed ? "Signed" : "Not signed"}</span><span class="st ${q.method_verdict ? "done" : ""}">${esc(METHOD_TEXT[q.method_verdict] || "No method review")}</span>${peak ? `<span>${esc(peak)}</span>` : ""}</span>
  </button></li>`;
}
// Filtering is literal: a row that does not match is left out, the open one included. The open
// snapshot stays the review target, and a note says it is outside the results.
function queueRail(queue, i, blocked = false) {
  const shown = queue.map((q, k) => [q, k, attemptLabel(queue, k)]).filter(([q, , a]) => queueMatches(q, S.queueQuery, S.queueFilter, a));
  const p = queueProgress(queue), hidden = i >= 0 && !shown.some(([, k]) => k === i);
  return `<div class="rail-head"><button type="button" class="qbtn queue-toggle" data-act="queue-toggle" aria-label="Close review queue">Close queue</button><input type="search" data-queue-search="1" data-fk="queue-search" value="${esc(S.queueQuery)}" placeholder="Search case, precursor, phase or id" aria-label="Search the review queue">
    <span class="seg mini" role="group" aria-label="Show">${QUEUE_FILTERS.map(([v, l]) => `<button type="button" data-act="queue-filter" data-val="${v}" aria-pressed="${S.queueFilter === v}">${CASE ? { open: "To decide", signed: "Decided" }[v] || l : l}</button>`).join("")}</span>
    <p class="rail-progress" role="status">${esc(p.text)} · ${shown.length} shown</p>${hidden ? `<p class="rail-note">The open snapshot, ${esc(queue[i].case_id || "")} ${esc(attemptLabel(queue, i))}, is outside these results.</p>` : ""}</div>
    <ol class="rail-list">${shown.map(([q, k, a]) => queueRow(q, k, k === i, blocked, a)).join("") || '<li class="muted rail-empty">No snapshot matches.</li>'}</ol>${S.revision ? `<p class="rail-foot muted">Server code ${esc(S.revision)}</p>` : ""}`;
}

const METHOD_PROTOCOL = "xrd-method-v1";
function blankMethodDraft() {
  return { verdict: "", note: "", evidence: [], earliest_error: null, observed_repair: null, repair_status: "not_applicable", proposed_repair: "" };
}
function refKey(ref) { return ref ? `${ref.turn_index}:${ref.call_index == null ? "message" : ref.call_index}` : ""; }
function methodControlValue(name, value) { return value == null ? "" : name === "repair_status" ? value : refKey(value); }
function sameRef(a, b) { return refKey(a) === refKey(b); }
function methodActionDescription(call) {
  let args = call.command ?? call.input ?? call.arguments;
  if (typeof args === "string") { try { args = JSON.parse(args); } catch { args = null; } }
  const validArgs = args && typeof args === "object" && !Array.isArray(args);
  switch (call.tool) {
    case "case_brief": return "Requested the assigned case’s chemistry, measurement metadata, precursors and processing history.";
    case "candidates": return "Requested the available candidate structures, including formulas, symmetry and unit cells.";
    case "screen":
      if (!validArgs) return "Requested a candidate or residual peak screen; inspect the recorded inputs for its scope.";
      return typeof args.residual === "string" && args.residual ? `Requested unexplained residual peaks from fit ${args.residual} and nearby candidate lines.` : "Requested a ranking of candidate structures against the observed diffraction peaks.";
    case "refine":
      if (!validArgs) return "Requested a refinement; inspect the recorded inputs for its configuration.";
      return `Requested ${args.pawley_only === true ? "a Pawley profile fit" : "staged Pawley/Rietveld refinement"}${Array.isArray(args.candidates) && args.candidates.length ? ` with ${args.candidates.join(", ")}` : ""}${typeof args.run_label === "string" ? `, saved under ${args.run_label}` : ""}.`;
    case "write_analysis": return "Requested validation and saving of the submitted phase analysis and its cited fit artifacts.";
    case "read_evidence": return validArgs?`Inspect ${args.handle || 'the evidence catalog'}${args.summary_only?' (summary)':args.selection?' (selected native region)':''}.`:"Inspect recorded evidence.";
    case "transform": return validArgs?`Reduce the detector image using ${args.mask_policy} mask policy, incidence ${args.incident_angle}°, and distance multiplier ${args.distance_scale}.`:"Reduce the detector image.";
    case "extract": return validArgs?`Extract ${args.axis} from ${args.map_handle}, averaging the perpendicular q strip ${args.lower}–${args.upper} nm⁻¹ (${args.mode}).`:"Extract a profile from a reciprocal map.";
    case "compare": return validArgs?`Compare ${args.left} with ${args.right}.`:"Compare recorded profiles.";
    case "submit": return "Submit the recorded findings, limitations and cited evidence.";
    default: return call.command || call.tool || `Call ${call.call_index}`;
  }
}
function methodEvents(trace) {
  return (trace || []).flatMap((turn, turn_index) => {
    const message = turn.message ? [{ ref: { turn_index, call_index: null }, turn, kind: "message", text: turn.message }] : [];
    return message.concat((turn.calls || []).map((call) => ({ ref: { turn_index, call_index: call.call_index }, turn, call, kind: "call", text: methodActionDescription(call) })));
  });
}
function methodGroups(trace) {
  const groups=[]; let decisions=0;
  for (let i=0;i<(trace || []).length;i++) {
    const turn=trace[i], events=methodEvents([turn]).map(e=>({...e,ref:{...e.ref,turn_index:i}}));
    if(!events.length) continue;
    const previous=groups.at(-1);
    // Only explicit event IDs join separate observations to their requesting decision.
    if(turn.source==='tool' && previous?.kind==='decision' && events.every(e=>e.call?.event_id && previous.events.some(p=>p.turn.source==='agent' && p.call?.event_id===e.call.event_id))) {
      previous.events.push(...events); continue;
    }
    const kind=turn.source==='agent'?'decision':decisions===0?'setup':turn.source==='tool'?'observations':'context';
    if(kind==='setup' && previous?.kind==='setup') {previous.events.push(...events);continue;}
    groups.push({id:i,kind,number:kind==='decision'?++decisions:null,events});
  }
  return groups;
}
function methodToolName(call) {
  const names={case_brief:'Read specimen context',candidates:'Inspect candidate structures',screen:'Screen candidates or residuals',refine:'Refine phase hypothesis',write_analysis:'Submit analysis',read_evidence:'Inspect evidence',transform:'Reduce detector image',extract:'Extract a profile',compare:'Compare profiles',submit:'Submit findings',write_stdin:'Read running command output'};
  const script=String(call.command || '').match(/(?:physics\/)(case_brief|candidates|screen|refine|write_analysis)\.py\b/);
  return names[call.tool] || (script && names[script[1]]) || (call.tool==='exec_command'?'Run analysis command':call.tool || 'Tool call');
}
function methodExecution(event) {
  if(!event.call) return {label:'',error:false};
  const c=event.call,output=callResult(c);
  let result=output; if(typeof result==='string') try {result=JSON.parse(result);} catch {}
  if(c.outcome==='failure' || c.outcome==='rejected') return {label:c.outcome==='failure'?'Execution failed':'Request rejected',error:true};
  if(typeof output==='string' && /^Refinement failed:/m.test(output) || result && typeof result==='object' && result.refinement_failed===true) return {label:'Refinement failed',error:true};
  if(c.exit_code != null && c.exit_code!==0 || typeof output==='string' && /^error:/i.test(output.trim()) || result && typeof result==='object' && result.ok===false) return {label:c.exit_code != null?`Exit ${c.exit_code}`:'Tool error',error:true};
  if(c.running) return {label:'Running when recorded',error:false};
  return {label:c.exit_code===0?'Exit 0':output!==''?'Result recorded':event.turn.source==='agent' && c.event_id?'Requested':'Result not recorded here',error:false};
}
function methodTree(trace, selected, M) {
  const groups=methodGroups(trace),q=(M.traceQuery || '').trim().toLowerCase();
  const match=g=>(!M.traceErrors || g.events.some(e=>methodExecution(e).error)) && (!q || g.events.some(e=>[e.text,e.call?.tool,e.call && methodToolName(e.call),e.call && callResult(e.call)].join(' ').toLowerCase().includes(q)));
  const row=event=>{const status=methodExecution(event),message=event.kind==='message',observation=event.turn.source==='tool';return `<button type="button" class="event-row ${observation?'event-observation':''}" data-act="method-event" data-ref="${esc(refKey(event.ref))}" aria-pressed="${sameRef(event.ref,selected?.ref)}"><span>${esc(message?(event.turn.source==='agent'?'Agent statement':event.turn.source==='task'?'Task':'Context'):(observation?'Result · ':'Tool · ')+methodToolName(event.call))}${status.label?` <em class="trace-status ${status.error?'err':''}">${esc(status.label)}</em>`:''}</span><small>${esc(String(message?event.text:observation?callResult(event.call):event.text).replace(/\s+/g,' ').slice(0,150))}</small><small class="trace-ref">${esc(eventLabel(event))}${Number.isFinite(event.call?.wall_s)?` · ${fmt(event.call.wall_s,1)} s`:''}</small></button>`;};
  if(M.traceLayout==='raw') return methodEvents(trace).filter(e=>match({events:[e]})).map(row).join('') || '<p class="muted">No matching events.</p>';
  return groups.filter(match).map(g=>{
    const calls=g.events.filter(e=>e.kind==='call' && e.turn.source==='agent'),errors=g.events.filter(e=>methodExecution(e).error).length;
    const statement=g.events.find(e=>e.kind==='message'),title=g.kind==='setup'?`${g.events.length} recorded messages · task, instructions and available tools`:calls.length?[...new Set(calls.map(e=>methodToolName(e.call)))].join(' · '):String(statement?.text || 'Recorded statement').replace(/\s+/g,' ').slice(0,100);
    const name=g.kind==='decision'?`Decision ${g.number}`:g.kind==='setup'?'Task and setup':g.kind==='context'?'Context update':'Tool observations';
    return `<details class="trace-decision" data-dk="decision-${g.id}" ${q || M.traceErrors || g.events.some(e=>sameRef(e.ref,selected?.ref))?'open':''}><summary><span>${name}</span>${calls.length?` <small>${calls.length} tool call${calls.length===1?'':'s'}</small>`:''}${errors?` <small class="err">${errors} execution error${errors===1?'':'s'}</small>`:''}<p>${esc(title)}</p></summary><div class="trace-children">${g.events.map(row).join('')}</div></details>`;
  }).join('') || '<p class="muted">No matching decisions.</p>';
}
function methodProse(text) {
  // ponytail: basic prose formatting only; exact source stays available below. No HTML or remote media.
  const inline=s=>esc(s).replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>');
  return String(text || '').split(/(```[\s\S]*?```)/g).map(part=>part.startsWith('```')?`<pre>${esc(part.replace(/^```[^\n]*\n?|```$/g,''))}</pre>`:part.split(/\n\s*\n/).filter(Boolean).map(p=>/^#{1,6} /.test(p)?`<h4>${inline(p.replace(/^#{1,6} /,''))}</h4>`:`<p>${inline(p)}</p>`).join('')).join('');
}
function methodRefFor(M, key) { const event = methodEvents((M.data || {}).trace).find((x) => refKey(x.ref) === key); return event ? event.ref : null; }
function updateMethodSelect(M, field, value) {
  M.draft[field] = field === "repair_status" ? value : methodRefFor(M, value);
  if (field === "earliest_error") {
    M.draft.observed_repair = null;
    M.draft.repair_status = M.draft.earliest_error ? "unknown" : "not_applicable";
  } else if (field === "repair_status" && value !== "repaired") M.draft.observed_repair = null;
}
function methodState(digest) {
  if (!S.methods[digest]) S.methods[digest] = { data: null, selected: null, draft: blankMethodDraft(), saved: null, baseline: JSON.stringify(blankMethodDraft()), submissionId: null, saving: false, error: "", undo: [] };
  return S.methods[digest];
}
function methodDirty(M) { return JSON.stringify(M.draft) !== M.baseline; }
function methodBlocked() { const M = S.ep && methodState(S.ep.digest); return Boolean(M && (M.saving || (methodDirty(M) && !M.persisted))); }
function methodDraftKey(digest) { return S.me && `phaseeval.method-draft.${S.me}.${digest}`; }
function persistMethodDraft(digest) {
  const M = methodState(digest), key = methodDraftKey(digest);
  if (!key) return false;
  try {
    localStorage.setItem(key, JSON.stringify({ draft: M.draft, base: M.saved && M.saved.submission_id || null, pending: methodPending(M) }));
    M.persisted = true; M.storageError = ""; return true;
  } catch { M.persisted = false; M.storageError = "Draft could not be saved on this computer. Keep this page open."; return false; }
}
function checkedDraft(d) {
  if (!d || typeof d.note !== "string" || typeof d.proposed_repair !== "string" || !Array.isArray(d.evidence) || !["", "pass", "fail", "defer"].includes(d.verdict)) throw new Error("Invalid draft");
  const validRef = r => r === null || (r && Number.isInteger(r.turn_index) && r.turn_index >= 0 && (r.call_index === null || Number.isInteger(r.call_index) && r.call_index >= 0));
  if (!["not_applicable", "unknown", "unrepaired", "repaired"].includes(d.repair_status) || ![...d.evidence,d.earliest_error,d.observed_repair].every(validRef) || d.evidence.includes(null)) throw new Error("Invalid references");
  return reviewDraft(d);
}
// A stored draft applies to the review it was based on. A submission that was pending when the
// page closed is restored byte for byte and must be retried before any further edit; if the
// server already holds it, the reload's history resolves it and later edits stay a draft.
function restoreLocalMethod(digest) {
  const M = methodState(digest), key = methodDraftKey(digest), base = M.saved && M.saved.submission_id || null;
  if (!key) return;
  try {
    const stored = JSON.parse(localStorage.getItem(key) || "null"), pending = stored && stored.pending;
    if (stored && stored.base === base) {
      M.draft = checkedDraft(stored.draft); M.persisted = true;
      if (pending && pending.snapshot === digest && (pending.supersedes ?? null) === base && TIMING_ID.test(pending.submission_id)) {
        checkedDraft(pending);
        M.pending = pending; M.submissionId = pending.submission_id; M.error = "A save was pending when the page closed. Retry it.";
      }
    } else if (stored && pending && base && pending.submission_id === base) { M.draft = checkedDraft(stored.draft); M.persisted = true; }
    else if (stored) M.storageError = "A newer review exists. The older local draft was retained for recovery, not applied.";
  } catch { M.storageError = "The local draft could not be read."; }
}
function editMethod(change) {
  const digest = S.ep.digest, M = methodState(digest);
  if (M.error && M.submissionId) { status("Retry or discard the failed save before editing.", true); return; }
  M.undo.push(JSON.parse(JSON.stringify(M.draft))); M.undo = M.undo.slice(-30);
  change(M); scheduleMethodSave(digest); render();
}
function scheduleMethodSave(digest) {
  const M = methodState(digest);
  persistMethodDraft(digest);
  clearTimeout(M.timer);
  // Incomplete notes remain drafts. Only a coherent, cited judgment becomes a review.
  M.timer = setTimeout(() => { if (M.data && (methodPending(M) || !methodDraftError(M))) saveMethodReview(digest); }, 700);
}
function undoMethod() {
  const M = methodState(S.ep.digest);
  if (M.error && M.submissionId) { status("Retry or discard the failed save before editing.", true); return; }
  if (M.undo.length) { M.draft = M.undo.pop(); scheduleMethodSave(S.ep.digest); render(); }
}
function reviewDraft(record) {
  const d = blankMethodDraft();
  if (!record) return d;
  Object.keys(d).forEach((k) => { if (record[k] !== undefined) d[k] = record[k]; });
  return d;
}
function restoreMethod(M, record) {
  M.saved = record || null;
  M.draft = reviewDraft(record);
  M.baseline = JSON.stringify(M.draft);
  M.submissionId = null; M.pending = null;
  M.error = "";
  M.persisted = false;
}
function newSubmissionId() {
  if (globalThis.crypto && crypto.randomUUID) return crypto.randomUUID();
  return `review-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
// A submission is frozen whole, with its timing, when its id is made: a retry repeats the same
// body even after later edits, and only a new revision (a new id) reads the draft and session again.
function methodPending(M) { return M.pending && M.submissionId && M.pending.submission_id === M.submissionId ? M.pending : null; }
function methodRequest(M, digest) {
  if (!methodPending(M)) {
    M.submissionId = M.submissionId || newSubmissionId();
    M.pending = { snapshot: digest, submission_id: M.submissionId, supersedes: M.saved && M.saved.submission_id || null, protocol_version: METHOD_PROTOCOL, ...JSON.parse(JSON.stringify(M.draft)), ...timingField(digest) };
  }
  return M.pending;
}

// ---------------------------------------------------------------------------------------------
// sign-in and api. S.user is the signed-in account (user-session.js); S.me is the principal this
// page acts as (whoami: the owner, or the owner-rater on the blind page). S.epoch changes whenever
// either does, and an answer to a request sent under an earlier epoch is never applied.
// ---------------------------------------------------------------------------------------------
const signedIn = () => Boolean(S.user);
const SIGNED_OUT_TEXT = "Signed out. Sign in from the PhaseEval launcher to continue. Drafts stay on this computer for your next sign-in.";
function url(name, params = {}, query = null) {
  const path = (GIWAXS && GI_ROUTES[name] || CASE && CASE_ROUTES[name] || ROUTES[name].split(" ")[1]).replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(params[k]));
  return query ? `${path}?${new URLSearchParams(query)}` : path;
}
async function call(name, params = {}, { body, query, raw = false, keepalive = false } = {}) {
  const method = ROUTES[name].split(" ")[0], session = globalThis.PhaseEvalSession;
  if (!signedIn() || !session) throw httpError(SIGNED_OUT_TEXT, 401); // nothing is sent while signed out
  const headers = {}, epoch = S.epoch;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const options = { method, headers, cache: "no-store", keepalive, body: body === undefined ? undefined : JSON.stringify(body) };
  const response = await session.fetch(url(name, params, query), options);
  if (S.epoch !== epoch) throw Object.assign(httpError("The sign-in changed before the server answered, so this answer was not applied.", 401), { stale: true });
  if (response.status === 401) throw httpError(SIGNED_OUT_TEXT, 401);
  if (!response.ok) {
    let detail = "", raw = null;
    try { const j = await response.json(); raw = j.detail; detail = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? (CASE ? caseValidationText(j.detail) : validationText(j.detail)) : CASE && j.detail && typeof j.detail.message === "string" ? j.detail.message : JSON.stringify(j.detail ?? j.error ?? ""); } catch {}
    if (S.epoch !== epoch) throw Object.assign(httpError("The sign-in changed while loading this answer.", 401), { stale: true });
    const error = httpError(detail || `HTTP ${response.status}`, response.status);
    error.detail = raw;
    throw error;
  }
  const result = response.status === 204 ? null : await (raw ? response.blob() : response.json());
  if (S.epoch !== epoch) throw Object.assign(httpError("The sign-in changed while loading this answer.", 401), { stale: true });
  return result;
}
function httpError(message, status) { const error = new Error(message); error.status = status; return error; }
// A FastAPI validation answer lists each refused field. The page names the field and the reason in
// words. The list stays on error.detail for a form that marks its own fields.
function validationReason(d) {
  const n = d.ctx || {};
  if (d.type === "missing" || (d.type === "string_too_short" && n.min_length === 1)) return "is required";
  if (d.type === "string_too_long") return `allows at most ${n.max_length} characters`;
  if (d.type === "too_short") return `needs at least ${n.min_length} ${n.min_length === 1 ? "entry" : "entries"}`;
  if (d.type === "too_long") return `allows at most ${n.max_length} entries`;
  return null;
}
function validationText(detail) {
  const lines = detail.map((d) => {
    const field = [...(d.loc || [])].reverse().find((x) => typeof x === "string" && !["body", "query", "path"].includes(x));
    const name = field ? field[0].toUpperCase() + field.slice(1).replaceAll("_", " ") : "", reason = validationReason(d);
    const text = reason && name ? `${name} ${reason}` : name ? `${name}: ${String(d.msg || "is not valid").replace(/^Value error, /, "")}` : String(d.msg || "The request is not valid").replace(/^Value error, /, "");
    return /[.!?]$/.test(text) ? text : text + ".";
  });
  return [...new Set(lines)].join(" ");
}
const listOf = (x, ...keys) => (Array.isArray(x) ? x : keys.map((k) => x && x[k]).find(Array.isArray) || []);
function status(message, isError = false) { const el = $("status"); el.textContent = message || ""; el.classList.toggle("err", isError); }

// ---------------------------------------------------------------------------------------------
// the blind payload, normalized
// ---------------------------------------------------------------------------------------------
// A phase as the answer named it (formula, space group, crystal system, name: verbatim, may be
// absent) and, apart, the candidate CIF's metadata. A payload without "cif" names only the CIF.
function phasesOf(e) {
  const src = (e.answer && e.answer.phases) || e.phases || (e.fit && e.fit.phase_detail) || [];
  return src.map((p) => {
    const cif = p.cif ? { formula: p.cif.formula ?? null, sg: p.cif.space_group ?? null } : { formula: p.formula ?? null, sg: p.space_group ?? null };
    const reported = p.cif ? { formula: p.formula ?? null, sg: p.space_group ?? null, system: p.crystal_system ?? null, name: p.name ?? null } : null;
    return {
      id: p.phase_id ?? p.candidate_id, cif, reported,
      formula: (reported && reported.formula) || cif.formula, sg: (reported && reported.sg) || cif.sg,
      wt: p.weight_percent ?? null, esd: p.esd ?? p.weight_percent_error ?? null,
      shift: p.lattice_shift_pct ?? p.lattice_shift_percent ?? null,
    };
  });
}
const normFormula = (f) => String(f || "").replace(/[\s_()·]/g, "").replace(/[₀-₉]/g, (c) => String(c.charCodeAt(0) - 8320)).toLowerCase();
const normSg = (g) => String(g || "").replace(/\s*\((?:no\.?\s*)?\d+\)$/i, "").replace(/[\s_]/g, "").replace(/[₀-₉]/g, (c) => String(c.charCodeAt(0) - 8320)).toLowerCase();
function phaseNames(p) {
  if (!p.reported) return `<b>${esc(p.cif.formula || p.id)}</b> <span class="mono muted">${esc(sgShort(p.cif.sg))}</span><div class="mono muted" style="font-size:11px">${esc(p.id)}</div>`;
  const r = p.reported, said = [r.name, r.formula, r.sg && sgShort(r.sg), r.system].filter(Boolean);
  if (!said.length) return `<b>${esc(p.cif.formula || p.id)}</b> <span class="mono muted">${esc(sgShort(p.cif.sg))}</span><div class="mono muted" style="font-size:11px">CIF · ${esc(p.id)}</div><div class="muted" style="font-size:11px">Available details from CIF. Answer names its ID.</div>`;
  const differs = (r.formula && normFormula(r.formula) !== normFormula(p.cif.formula)) || (r.sg && normSg(r.sg) !== normSg(p.cif.sg));
  return `<div><span class="lbl">Answer</span> ${said.length ? `<b>${esc(said.join(" · "))}</b>` : '<span class="muted">not recorded</span>'}</div>
    <div class="mono muted" style="font-size:11px"><span class="lbl">CIF</span> ${esc(p.cif.formula || "")} ${esc(sgShort(p.cif.sg))} · ${esc(p.id)}</div>${differs ? '<div class="req">the answer\'s words differ from the CIF</div>' : ""}`;
}
function residualCheck(e) { return (e.checks || []).find((c) => c.code === "K2" || /residual/i.test(c.name || "")) || null; }
function peaksOf(e) {
  if (Array.isArray(e.residual_peaks)) return e.residual_peaks.map((p) => ({ id: p.peak_id, tt: p.two_theta_deg, pct: p.height_percent, counts: p.residual_counts }));
  const r = residualCheck(e);
  return (r && r.peaks || []).map((p) => ({ id: `p${fmt(p.two_theta, 2)}`, tt: p.two_theta, pct: p.pct_of_strongest_peak ?? p.percent, counts: null }));
}
const refines = (e) => (e.steps || []).map((s, i) => ({ ...s, i })).filter((s) => s.kind === "refine");
const claimsOf = (e) => ((e.answer && e.answer.claims) || e.claims || []).map((c) => (typeof c === "string" ? { kind: "", text: c } : c));
const isAnswered = (e) => (e.answered != null ? Boolean(e.answered) : Boolean(e.answer));
function citedOf(e) {
  const label = (e.answer && e.answer.cited_fit) || null;
  const rwp = (e.answer && e.answer.rwp) ?? (e.fit && e.fit.rwp) ?? e.rwp_percent ?? null;
  return { label, rwp };
}
function formulaOf(e, cid) {
  const p = phasesOf(e).find((x) => x.id === cid) || (e.candidates || []).find((x) => x.candidate_id === cid);
  const formula = (p && p.formula) || cid;
  return GRADE && normFormula(formula) === "alh3o3" ? "Al(OH)3" : formula;
}

// ---------------------------------------------------------------------------------------------
// per-snapshot review state: answers mirror the latest stored record per item
// ---------------------------------------------------------------------------------------------
function view(d = S.ep && S.ep.digest) {
  if (!S.views[d]) S.views[d] = { labels: {}, peaks: {}, drafts: {}, crit: {}, pendingNo: {}, saving: {}, errors: {}, unlocked: false, verdict: null, comment: "", signoff: null, revealed: null, revealError: "", others: [], refits: [], marks: {} };
  return S.views[d];
}
function scratchNotes(e) {
  const V = view(e.digest), key = methodDraftKey(e.digest);
  if (V.scratch === undefined) {
    try { V.scratch = key && localStorage.getItem(key + ".scratch") || ""; }
    catch { V.scratch = ""; }
  }
  return `<section class="panel scratch"><h3>Working notes <span class="hint">available before judgments</span></h3><div class="body"><textarea aria-label="Working notes" data-scratch="1" data-fk="scratch" maxlength="8000">${esc(V.scratch)}</textarea><span id="scratch-status" class="muted" role="status">Saved on this computer as you type. These notes are not labels or data approval.</span></div></section>`;
}
const labelKey = (item, phase) => `L|${item}|${phase || ""}`;
const peakKey = (id) => `P|${id}`;
const stepKey = (attempt, callIndex) => `${attempt}:${callIndex ?? "-"}`;

function itemKeys(e) {
  const keys = [];
  phasesOf(e).forEach((p) => PHASE_ITEMS.forEach((item) => keys.push(labelKey(item, p.id))));
  return keys;
}
function evidenceDone(e, V) {
  return itemKeys(e).every((k) => V.labels[k]) && peaksOf(e).every((p) => V.peaks[p.id]);
}
function signoffItems(e) { return [...itemKeys(e), ...ANALYSIS_ITEMS.map((item) => labelKey(item, null))]; }
function refreshUnlock(e, V) { if (!V.unlocked && evidenceDone(e, V)) V.unlocked = true; }
const mine = (r) => !S.me || !r.rater || r.rater.principal_id === S.me;
const byTime = (a, b) => String(a.created_at_utc || "").localeCompare(String(b.created_at_utc || ""));

function restoreLabels(V, labels) {
  labels.filter(mine).sort(byTime).forEach((l) => { V.labels[labelKey(l.item, l.phase_id)] = { answer: l.answer, reason: l.reason || "", note: l.note || "", exposure: l.exposure }; });
  V.others = labels.filter((l) => !mine(l));
}
function restoreMarks(V, records) {
  records.filter(mine).sort(byTime).forEach((r) => {
    const k = stepKey(r.step.attempt, r.step.call_index);
    (V.marks[k] = V.marks[k] || []).push({ mark: r.mark, note: r.note || "", exposure: r.exposure });
  });
}

// ---------------------------------------------------------------------------------------------
// writes. Labels are immutable records: every change posts a new one; the server stamps the
// rater, its kind and the exposure from the authenticated session, never from this page (R32, KTD3).
// ---------------------------------------------------------------------------------------------
function noteRefusal(err) {
  if (err.stale) return; // an answer for an earlier sign-in
  if (err.status === 403 && /permission|participat|consent/i.test(err.message)) {
    S.permission = null; status("Your labels are not stored until you record your participation choice below.", true);
    const T = S.ep && timingState(S.ep.digest); if (T) timingRefuse(T); // timing shows not saved
  }
  else status(`Not stored: ${err.message}`, true);
}
// note is the rater's free-text critique of the item; a new answer keeps the stored critique.
async function saveLabel(item, phase, answer, reason = "", note = null) {
  const e = S.ep, V = view(), k = labelKey(item, phase);
  const critique = note ?? ((V.labels[k] && V.labels[k].note) || "");
  const body = { snapshot: e.digest, item, phase_id: phase || null, answer, reason, note: critique, ...timingField(e.digest) };
  V.saving[k] = true; delete V.errors[k]; render();
  try {
    const rec = await call("postLabel", { digest: e.digest }, { body });
    timingCheckpoint(e.digest);
    V.labels[k] = { answer, reason, note: critique, exposure: rec && rec.exposure };
    delete V.drafts[k];
    if (note != null) { delete V.crit[k]; delete V.pendingNo[k]; }
    if (rec && rec.rater) S.me = rec.rater.principal_id;
    refreshUnlock(e, V);
    // The cursor moves on once the record is stored (and after an unlock adds the sign-off items).
    if (S.cur === k && !(k in V.crit)) S.cur = nextKey(e, k);
  } catch (err) { V.errors[k] = err.message; noteRefusal(err); }
  delete V.saving[k]; render();
}
async function savePeak(id, cause, note = "") {
  const e = S.ep, V = view(), k = peakKey(id);
  V.saving[k] = true; delete V.errors[k]; render();
  try {
    const rec = await call("postPeakCall", { digest: e.digest }, { body: { snapshot: e.digest, peak_id: id, cause, note, ...timingField(e.digest) } });
    timingCheckpoint(e.digest);
    V.peaks[id] = { cause, note };
    try { sessionStorage.setItem(PEAKS_KEY + e.digest, JSON.stringify(V.peaks)); } catch {}
    delete V.drafts[k];
    if (rec && rec.rater) S.me = rec.rater.principal_id;
    refreshUnlock(e, V);
    if (S.cur === k) S.cur = nextKey(e, k);
  } catch (err) { V.errors[k] = err.message; noteRefusal(err); }
  delete V.saving[k]; render();
}
async function saveSignoff() {
  const e = S.ep, V = view();
  V.saving.signoff = true; delete V.errors.signoff; render();
  try {
    const rec = await call("postSignoff", { digest: e.digest }, { body: { snapshot: e.digest, verdict: V.verdict, comment: V.comment.trim(), ...(V.confirmAgent ? {confirm_agent_label: V.confirmAgent} : {}), ...timingField(e.digest) } });
    timingCheckpoint(e.digest);
    V.signoff = rec || { verdict: V.verdict };
    V.confirmAgent = null;
    V.gradeEditing = false;
    const queued = S.queue.find((q) => q.digest === e.digest); if (queued) queued.outcome_signed = true;
    status("");
    if (!GRADE) await loadReveal(e.digest, true);
  } catch (err) { V.errors.signoff = err.message; noteRefusal(err); }
  delete V.saving.signoff; render();
}
async function loadReveal(digest, afterSignoff = false) {
  const V = view(digest);
  try {
    V.revealed = await call("revealed", { digest });
    V.revealError = "";
    // The server reveals per pattern; this snapshot counts as signed only with its own sign-off.
    const own = V.revealed && V.revealed.signoff;
    if (own && (!own.snapshot || own.snapshot === digest)) V.signoff = V.signoff || { verdict: own.verdict };
    const labels = V.revealed && Array.isArray(V.revealed.labels) ? V.revealed.labels : await call("labels", { digest }).catch(() => null);
    if (labels) V.others = listOf(labels, "labels", "items").filter((l) => !mine(l));
  } catch (err) {
    if ((err.status === 403 || err.status === 404) && !afterSignoff) { V.revealed = null; return false; }
    V.revealError = err.message;
  }
  return true;
}
async function saveMark(ref, mark, note) {
  const V = view(), k = stepKey(ref.attempt, ref.call_index), digest = S.ep.digest;
  V.saving[k] = true; delete V.errors[k]; render();
  try {
    const rec = await call("postStepFeedback", {}, { body: { step: ref, mark, note, ...timingField(digest) } });
    timingCheckpoint(digest);
    (V.marks[k] = V.marks[k] || []).push({ mark, note, exposure: rec && rec.exposure });
    S.markOpen = null; S.markDraft = null;
  } catch (err) { V.errors[k] = err.message; noteRefusal(err); }
  delete V.saving[k]; render();
}
async function savePermission(form) {
  const body = Object.fromEntries(PERMISSIONS.map(([k]) => [k, Boolean(form.elements[k] && form.elements[k].checked)]));
  body.permission_text_version = 'agentxrd-permission-v2';
  try {
    const rec = await call("postPermissions", {}, { body });
    S.permission = rec || body;
    S.consentOpen = false;
    Object.values(S.timing || {}).forEach((T) => { if (body.participation_and_storage) { T.blocked = false; T.error = ""; } else timingRefuse(T); });
    if (body.participation_and_storage) timingEvent();
    if (rec && rec.principal_id) S.me = rec.principal_id;
    if (GRADE && body.participation_and_storage && S.ep) view().agentReview = await call("agentReview", {digest: S.ep.digest});
    status(body.participation_and_storage ? "Participation recorded. Your labels are stored from now on." : "Recorded. Without participation no label is stored.");
  } catch (err) { status(`Not stored: ${err.message}`, true); }
  render();
}

// ---------------------------------------------------------------------------------------------
// refits through act(): one gesture, a phase edit then a refine (R13). The child attempt shows
// beside its parent in the refinement strip with its own Rwp; the parent is never changed.
// ---------------------------------------------------------------------------------------------
// One step of the blind gesture result (review.GestureStep: digest, parent, verb, status, fit,
// failure_reason; D10). Nothing of the parent, actor or annotations comes back.
function attemptSummary(v) {
  const step = v || {};
  const fit = step.fit || null;
  const failed = step.status !== "completed" || (!fit && Boolean(step.failure_reason));
  const reason = step.failure_reason || (step.status === "withheld" ? "withheld by the custody scan" : step.status ? `outcome ${step.status}` : "no outcome returned");
  return {
    digest: step.digest, failed, reason,
    rwp: fit ? fit.rwp_percent : null, gof: fit ? fit.gof : null, stage: fit ? fit.stage : null,
    phases: fit && fit.phases ? fit.phases.map((p) => p.candidate_id) : [],
    elapsed: null,
  };
}
function reviewSummary(digest, payload) {
  const f = payload.fit || {};
  return { digest, failed: false, reason: "", rwp: f.rwp ?? payload.rwp_percent ?? null, gof: f.gof ?? payload.gof ?? null, stage: f.stage || payload.stage || null, phases: phasesOf(payload).map((p) => p.id), elapsed: null, review: payload };
}
// A refit's or parent's payload. A case review reads it through its packet, which admits only the
// packet's registered fits and this owner's refits of them.
function attemptPayload(attempt, digest = S.ep && S.ep.digest) {
  return CASE ? call("caseFit", { digest, attempt }) : call("attemptReview", { digest: attempt });
}
async function childReview(child) {
  try { child.review = await attemptPayload(child.digest); } catch (err) { child.reviewError = err.message; return child; }
  const sum = reviewSummary(child.digest, child.review);
  return { ...child, rwp: child.rwp ?? sum.rwp, gof: child.gof ?? sum.gof, stage: child.stage || sum.stage, phases: child.phases.length ? child.phases : sum.phases, review: child.review };
}
function rememberRefits(origin, refits) {
  const keep = refits.filter((r) => r.status === "done" && r.child).map((r) => ({ digest: r.child.digest, parent: r.parent, controls: r.controls, recipe: r.recipe, edit: r.edit, rationale: r.rationale, elapsed: r.elapsed, snapshot: r.snapshot || null }));
  try { sessionStorage.setItem(REFITS_KEY + origin, JSON.stringify(keep)); } catch {}
}
async function restoreRefits(e, V) {
  let saved = [];
  try { saved = JSON.parse(sessionStorage.getItem(REFITS_KEY + e.origin) || "[]"); } catch {}
  try {
    const records=listOf(await call('ownRefits',{digest:e.digest}), 'items');
    saved=[...records, ...saved.filter(r=>!records.some(x=>x.digest===r.digest))];
  } catch(err) { V.refitRestoreError=err.message; }
  for (const r of saved) {
    const existing=V.refits.find(x=>x.child && x.child.digest===r.digest);
    if (existing) {Object.assign(existing,r);continue;}
    if (r.status==='failed') { if(!V.refits.some(x=>x.id===r.digest)) V.refits.push({...r,id:r.digest});continue; }
    try { V.refits.push({ ...r, id: r.id || r.digest, status: "done", child: reviewSummary(r.digest, await attemptPayload(r.digest, e.digest)) }); }
    catch { /* an attempt this principal can no longer read is not shown */ }
  }
}
async function startRefit(draft) {
  const e = S.ep, V = view();
  if (V.refits.some((r) => r.status === "running")) return;
  let controls;
  try { controls = readRefinementControls(draft.settings || {}); }
  catch (err) { status(err.message, true); return; }
  const key = `w4-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  const r = { id: key, parent: draft.parent || e.origin, recipe: draft.recipe || "staged_rietveld", controls, edit: { verb: draft.verb, candidates: draft.candidates }, rationale: draft.rationale.trim(), status: "running", started: Date.now(), child: null, error: "" };
  if (!r.rationale) { status("Explain why you are making this correction before running it.", true); return; }
  V.refits.push(r); S.refitDraft = null; render();
  try {
    const out = await withTiming(e.digest, (timing) => {
      const steps = draft.verb === "refine" ? [] : [{ idempotency_key: `${key}-edit`, rationale: r.rationale, action: r.edit, ...timing }];
      steps.push({ idempotency_key: `${key}-refine`, rationale: r.rationale, action: { verb: "refine", recipe: r.recipe, ...(controls ? {controls} : {}) }, ...timing });
      return call("postActions", { digest: r.parent }, { body: { steps } });
    });
    timingCheckpoint(e.digest);
    const views = listOf(out, "views", "attempts", "created");
    const child = attemptSummary(views.length ? views[views.length - 1] : out);
    if (child.failed) { r.status = "failed"; r.error = child.reason; } else { r.child = await childReview(child); r.status = "done"; }
  } catch (err) { r.status = "failed"; r.error = err.message; }
  r.elapsed = (Date.now() - r.started) / 1000;
  rememberRefits(e.origin, V.refits);
  render();
}
async function labelCorrection(r) {
  const e = S.ep, V = view();
  r.saving = true; render();
  try {
    const out = await call("postSnapshot", {}, { body: { origin: r.child.digest, kind: "expert_correction" } });
    r.snapshot = out.digest;
    rememberRefits(e.origin, V.refits);
    // The queue file does not list a correction frozen in this tab; its row carries the same blind
    // metadata the server would derive: the precursors and the child's phases.
    if (!S.queue.some((q) => q.digest === out.digest)) S.queue.splice(S.i + 1, 0, { digest: out.digest, kind: "expert_correction", case_id: e.case_id, precursors: (S.queue[S.i] || {}).precursors || [], phases: r.child.phases.map((p) => formulaOf(e, p)), answered: false, outcome_signed: false, method_verdict: null });
    r.saving = false;
    await openSnapshot(S.queue.findIndex((q) => q.digest === out.digest));
    return;
  } catch (err) { r.error = `Could not freeze the correction: ${err.message}`; }
  r.saving = false; render();
}
const editText = (e, edit) => edit.verb === 'refine' ? 'refinement settings' : `${edit.verb === "remove_phases" ? "remove" : "add"} ${edit.candidates.map((c) => formulaOf(e, c)).join(", ")}`;

const phaseSettingPrefix = cid => `phase.${encodeURIComponent(cid).replaceAll(".", "%2E")}.`;
function readRefinementControls(s) {
  const controls = {}, number = (key) => {
    if (s[key] == null || s[key] === "" || !Number.isFinite(Number(s[key]))) throw Error(`Enter a finite number for ${key}.`);
    return Number(s[key]);
  };
  if (s.background_order) controls.background_order = number("background_order");
  if (s.lower || s.upper) controls.fit_range = [number("lower"), number("upper")];
  const parameter = (key) => {
    if (!s[key + ".mode"] || s[key + ".mode"] === "preset") return null;
    const value = { value: number(key + ".value"), refine: s[key + ".mode"] === "refine" };
    if (value.refine) { value.lower = number(key + ".lower"); value.upper = number(key + ".upper"); }
    return value;
  };
  for (const key of ["eps1", "eps2"]) { const value = parameter(key); if (value) controls[key] = value; }
  for (const cid of [...new Set(Object.keys(s).filter(k=>k.startsWith("phase.")).map(k=>k.split(".")[1]))]) {
    const prefix = `phase.${cid}.`, phase = {};
    if (s[prefix + "lattice"] === "fixed") phase.lattice_range = "fixed";
    if (s[prefix + "lattice"] === "refine") phase.lattice_range = number(prefix + "range");
    if (s[prefix + "orientation"]) phase.preferred_orientation = s[prefix + "orientation"];
    for (const key of ["k1", "k2", "b1"]) { const value = parameter(prefix + key); if (value) phase[key] = value; }
    if (Object.keys(phase).length) (controls.phases ||= {})[decodeURIComponent(cid)] = phase;
  }
  return Object.keys(controls).length ? controls : null;
}

function refinementSettings(controls) {
  const s = {};
  if (!controls) return s;
  const parameter = (key, p) => { if (p) { s[key + ".mode"] = p.refine ? "refine" : "fixed"; for (const f of ["value", "lower", "upper"]) if (p[f] != null) s[key + "." + f] = String(p[f]); } };
  if (controls.background_order != null) s.background_order = String(controls.background_order);
  if (controls.fit_range) [s.lower, s.upper] = controls.fit_range.map(String);
  for (const key of ["eps1", "eps2"]) parameter(key, controls[key]);
  for (const [cid, phase] of Object.entries(controls.phases || {})) {
    const p = phaseSettingPrefix(cid);
    if (phase.lattice_range != null) { s[p + "lattice"] = phase.lattice_range === "fixed" ? "fixed" : "refine"; s[p + "range"] = String(phase.lattice_range); }
    s[p + "orientation"] = phase.preferred_orientation || "";
    for (const key of ["k1", "k2", "b1"]) parameter(p + key, phase[key]);
  }
  return s;
}

// A continued refit's parent is an earlier refit; when this tab has not loaded it, read its blind
// payload so A can be shown before the pair is judged.
async function loadParent(e, r) {
  const V = view(e.digest);
  // A failed read stays retryable on request (reselecting B or Retry); a read in flight or done is not repeated.
  const cached = (V.parents || {})[r.parent];
  if (!r || !r.parent || r.parent === e.origin || V.refits.some((x) => x.child && x.child.digest === r.parent && x.child.review) || (cached && !cached.error)) return;
  V.parents ||= {};
  V.parents[r.parent] = { loading: true }; render();
  try { V.parents[r.parent] = (CASE && caseState(e.digest).fits[r.parent]) || await attemptPayload(r.parent, e.digest); } catch (err) { V.parents[r.parent] = { error: err.message }; }
  if (S.ep && S.ep.digest === e.digest) render();
}
async function saveRefitComparison(r) {
  const reason = (r.comparisonReason || "").trim(), verdict = r.comparisonVerdict || "unresolved";
  if (!r.parent || !r.child) { r.error = "This refit has no recorded parent, so no pair can be stored."; render(); return; }
  if (!reason) { r.error = "Explain the comparison before saving it."; render(); return; }
  try {
    const chosen = verdict === "parent" ? r.parent : r.child.digest, rejected = verdict === "parent" ? r.child.digest : r.parent;
    const digest = S.ep.digest;
    const body = verdict === "unresolved" ? {kind: "note", text: `Comparison with ${r.parent}: unresolved. ${reason}`} : {kind: "preference", chosen, rejected, reason};
    const record = await withTiming(digest, (timing) => call("postRecord", {digest: chosen}, {body: {...body, ...timing}}));
    timingCheckpoint(digest);
    r.comparisons = [...(r.comparisons || []), record]; r.error = "";
  } catch (err) { r.error = err.message; }
  render();
}

// ---------------------------------------------------------------------------------------------
// claim checks. A check names the artifact it compared against; a residual peak challenges a
// completeness claim but is not proof of another phase (science review, AXA-43zwk.8).
// ---------------------------------------------------------------------------------------------
function claimMark(c, e) {
  const t = c.text || "";
  const peaks = peaksOf(e).slice().sort((a, b) => b.pct - a.pct);
  const steps = refines(e);
  const cited = citedOf(e);
  const near = (a, b) => a != null && b != null && Math.abs(Number(a) - Number(b)) < 0.006;
  // Dogfood A3: P2_1/c Bi2O3 is the monoclinic alpha form; delta-Bi2O3 is the cubic Fm-3m form.
  const monoclinicBi2O3 = phasesOf(e).some((p) => normFormula(p.formula) === "bi2o3" && normSg(p.sg) === "p21/c");
  if (monoclinicBi2O3 && /\bdelta[- ](?:bi2o3|bi₂o₃|form|type|phase|polymorph)\b|δ-?bi/i.test(t))
    return ["hold", "Polymorph misnamed", "The answer's Bi2O3 is the P2₁/c CIF, the monoclinic alpha form; delta-Bi2O3 is cubic (Fm-3m)."];
  if (/gsas/i.test(t))
    return ["none", "Engine note", "Provenance only: this run's refinements ran on BGMN."];
  if (/atomic coordinates?|atom positions?|coordinates? (were|was) (not )?refined/i.test(t))
    return ["none", "Not checked", "The record does not show whether atomic coordinates varied."];
  if (/\bno\b[^.]*\b(additional|other|extra|unexplained|further)\b[^.]*\b(phases?|peaks?|reflections?)\b/i.test(t))
    return ["none", "Not checked", peaks.length
      ? `The residual check (a heuristic) lists an unexplained peak at ${fmt(peaks[0].tt)}° (${fmt(peaks[0].pct, 1)}%); a peak height cannot test a wt% limit, and a residual is not proof of a phase.`
      : "The residual check (a heuristic) lists no unexplained peak; a peak height cannot test a wt% limit."];
  const angles = [...t.matchAll(/(\d+(?:\.\d+)?)\s*(?:(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*)?(?:deg\b|°)/gi)].map((m) => [Number(m[1]), Number(m[2] || m[1])]);
  if (angles.length && /phases? already in the fit|belong(s|ing)? to|accounted for by|from (the )?(existing|fitted)|overlap/i.test(t)) {
    const hit = peaks.find((p) => angles.some(([lo, hi]) => p.tt >= lo - 0.15 && p.tt <= hi + 0.15));
    if (hit) return ["hold", "Disputed by a check", `The residual check (a heuristic) calls ${fmt(hit.tt)}° unexplained: net observed intensity there is over 5 times the fitted phases' net calculated intensity.`];
  }
  const ids = [...t.matchAll(/\b(CIF\d{6}|COD\d{7})\b/g)].map((m) => m[1]);
  if (ids.length && /not tested|never tested|untested/i.test(t)) {
    const tested = ids.filter((id) => steps.some((s) => (s.phases || []).some((p) => (p.candidate_id || p) === id)));
    return tested.length
      ? ["stop", "Contradicted", `${tested.join(", ")} was refined in this episode.`]
      : ["none", "No test found", `No test found in the available recorded steps for ${ids.join(", ")}; they may be incomplete.`];
  }
  const nums = [...t.matchAll(/Rwp\s*(?:is\s+|of\s+|from\s+|=\s*)?(\d+\.\d+)\s*%?(?:\s*(?:vs\.?|versus|to|and)\s*(\d+\.\d+)\s*%?)?/gi)].flatMap((m) => [m[1], m[2]]).filter(Boolean).map(Number);
  if (nums.length) {
    const where = nums.map((n) => (near(n, cited.rwp) ? "the cited fit" : (steps.find((s) => near(s.rwp, n)) || {}).run_label || null));
    if (where.every((w) => w === "the cited fit")) return ["pass", "Rwp = cited fit", `Rwp ${nums.map((n) => fmt(n)).join(", ")} equals the cited fit's${cited.label ? ` (${cited.label})` : ""}; this checks the number only, not the rest of the statement.`];
    if (where.every(Boolean)) return ["pass", "Rwp in a recorded run", `Each quoted Rwp equals a recorded refinement (${[...new Set(where)].join(", ")}); this checks the numbers only, not the rest of the statement.`];
    return ["hold", "Rwp not found", "A quoted Rwp equals no recorded refinement; the steps may be incomplete."];
  }
  const run = steps.find((s) => s.run_label && t.includes(s.run_label));
  if (run) return ["none", "Run found", `${run.run_label} ran (Rwp ${fmt(run.rwp)}); that confirms the run, not the statement.`];
  return ["none", "Not checked", ""];
}

// ---------------------------------------------------------------------------------------------
// rendering
// ---------------------------------------------------------------------------------------------
function seg(attrs, current, opts, { draft = null, saving = false, disabled = false, label = "" } = {}) {
  return `<span class="seg ${current || draft ? "" : "missing"} ${saving ? "saving" : ""}" role="group"${label ? ` aria-label="${esc(label)}"` : ""}>${opts.map(([v, l]) => `<button type="button" ${attrs} data-val="${v}" aria-pressed="${current === v}" class="${draft === v && current !== v ? "draft" : ""}" ${disabled || saving ? "disabled" : ""}>${l}</button>`).join("")}</span>`;
}
function reasonBox(V, k, what) {
  if (!(k in V.drafts)) return "";
  return `<div class="reasonbox"><input type="text" data-reason="${esc(k)}" data-fk="r${esc(k)}" value="${esc(V.drafts[k])}" placeholder="Why can't you tell? (required)" aria-label="Reason ${esc(what)}"><button type="button" class="qbtn" data-act="save-reason" data-key="${esc(k)}" ${String(V.drafts[k]).trim() ? "" : "disabled"}>Save</button></div>`;
}
// The critique: free text on why the answer is what it is, stored as the label's note. "No" opens it.
function critiqueButton(V, k) {
  const l = V.labels[k];
  return l && !(k in V.crit) ? `<button type="button" class="linkbtn crit-btn" data-act="critique" data-key="${esc(k)}" title="Critique (c)" aria-label="Critique">✎</button>` : "";
}
const critiqueRequired = (V, k) => Boolean(V.pendingNo[k] || (V.labels[k] && V.labels[k].answer === "no"));
function critiqueBox(V, k) {
  const need = critiqueRequired(V, k);
  if (k in V.crit) return `<div class="reasonbox"><input type="text" data-crit="${esc(k)}" data-fk="c${esc(k)}" value="${esc(V.crit[k])}" placeholder="${need ? "Critique: what is wrong (required for No)" : "Critique (optional)"}" aria-label="Critique"><button type="button" class="qbtn" data-act="save-critique" data-key="${esc(k)}" ${need && !String(V.crit[k]).trim() ? "disabled" : ""}>${V.pendingNo[k] ? "Save No" : "Save"}</button></div>`;
  const note = V.labels[k] && V.labels[k].note;
  return note ? `<div class="reasonnote">✎ ${esc(note)}</div>` : "";
}
function openCritique(k) {
  const V = view();
  if (!V.labels[k]) return;
  if (!(k in V.crit)) V.crit[k] = V.labels[k].note || "";
  render();
  const inp = document.querySelector(`[data-crit="${CSS.escape(k)}"]`);
  if (inp) inp.focus();
}
// Keyboard review: a cursor walks the rubric (each phase's two items, the peaks, then the analysis
// items once the write-up is open); the number keys answer the item under it.
function cursorKeys(e) {
  const V = view();
  return [...itemKeys(e), ...peaksOf(e).sort((a, b) => b.pct - a.pct).map((p) => peakKey(p.id)), ...(V.unlocked ? ANALYSIS_ITEMS.map((item) => labelKey(item, null)) : [])];
}
const answeredKey = (V, k) => (k.startsWith("P|") ? Boolean(V.peaks[k.slice(2)]) : Boolean(V.labels[k]));
function nextKey(e, from) {
  const ks = cursorKeys(e), V = view(), i = ks.indexOf(from);
  return [...ks.slice(i + 1), ...ks.slice(0, Math.max(i, 0))].find((k) => !answeredKey(V, k)) || ks[Math.min(i + 1, ks.length - 1)];
}
function showCursor() {
  document.querySelectorAll(".cur").forEach((el) => el.classList.remove("cur"));
  const el = S.cur && document.querySelector(`[data-ck="${CSS.escape(S.cur)}"]`);
  if (el) el.classList.add("cur");
  return el;
}
function rubricKey(ev) {
  const e = S.ep;
  if (!e || ev.metaKey || ev.ctrlKey || ev.altKey) return false;
  const V = view(), ks = cursorKeys(e);
  if (!ks.length) return false;
  if (!ks.includes(S.cur)) S.cur = ks.find((k) => !answeredKey(V, k)) || ks[0];
  const k = S.cur;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    S.cur = ks[(ks.indexOf(k) + (ev.key === "ArrowDown" ? 1 : -1) + ks.length) % ks.length];
    const el = showCursor(); if (el) el.scrollIntoView({ block: "nearest" });
    return true;
  }
  const opts = k.startsWith("P|") ? PEAK_CAUSES : ANSWERS, n = Number(ev.key);
  if (Number.isInteger(n) && n >= 1 && n <= opts.length) {
    const b = document.querySelector(`[data-ck="${CSS.escape(k)}"] button[data-val="${opts[n - 1][0]}"]`);
    if (b && !b.disabled) b.click();
    return true;
  }
  if (ev.key === "c" && !k.startsWith("P|")) { openCritique(k); return true; }
  return false;
}
function errLine(V, k) { return V.errors[k] ? `<div class="err">${esc(V.errors[k])}</div>` : ""; }
function storedReason(V, k) { const l = V.labels[k] || V.peaks[k.slice(2)]; const r = l && (l.reason || l.note); return l && (l.answer === "cannot_assess" || l.cause === "cannot_assess") && r ? `<div class="reasonnote">Reason: ${esc(r)}</div>` : ""; }
const recordingBlocked = () => Boolean(S.permission && !S.permission.participation_and_storage);

// One fixed color per phase, everywhere the phase appears. Okabe-Ito (colorblind-safe) in the order
// of the research brief's phase color spec (overnight/research/scientific-interface.md): close pairs
// apart. Its blue is 3.6:1 on the dark page, enough for lines and swatches but not for text, so phase
// names stay in the page ink beside a swatch. The answer's phases take the first colors in answer
// order; a phase outside the answer (a refit's added phase) takes the next free one.
const PHASE_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#F0E442"];
// The grading plot follows the GSAS-II roles in the Detrix palette: observed blue, calculated green,
// background red, difference cyan (workbench.css .grading). Its phases take the hues that are left.
const GRADE_PHASE_COLORS = ["#E69F00", "#CC79A7", "#F0E442", "#B2DF8A", "#FB9A99", "#CAB2D6"];
const extraPhases = [];
const phaseOrder = (e) => (e ? [...new Set([...phasesOf(e).map((p) => p.id), ...Object.keys((e.fit && e.fit.phase_curves) || {})])] : []);
function phaseColor(cid, e = S.ep) {
  const order = phaseOrder(e);
  let i = order.indexOf(cid);
  if (i < 0) { if (!extraPhases.includes(cid)) extraPhases.push(cid); i = order.length + extraPhases.indexOf(cid); }
  // Past the palette a phase is neutral grey: a wrapped color would make two phases look like one.
  // On the light theme the hues too faint on white take their paper variants, as the report does;
  // the dark theme keeps the dark-page palette the colors were chosen for.
  if (GRADE) return i < GRADE_PHASE_COLORS.length ? (S.theme === "dark" ? GRADE_PHASE_COLORS[i] : PAPER[GRADE_PHASE_COLORS[i]] || GRADE_PHASE_COLORS[i]) : "#8a8a8a";
  return i < PHASE_COLORS.length ? (S.theme === "dark" ? PHASE_COLORS[i] : PAPER[PHASE_COLORS[i]] || PHASE_COLORS[i]) : "#8a8a8a";
}
// A phase spectrum's name. The grading page names it as its tick row does (the attempt's refined
// phase list), with the space group when two phases share a formula; other pages use formulaOf.
function phaseLabel(e, cid) {
  const ph = GRADE && typeof rcOf === "function" ? ((rcOf(e).attempt || {}).phases || []) : [], p = ph.find((x) => x.candidate_id === cid);
  if (!p) return formulaOf(e, cid);
  return rcFormulaText(p.formula) + (p.space_group && ph.some((x) => x !== p && x.formula === p.formula) ? ` ${sgShort(p.space_group)}` : "");
}
const swatch = (cid, e) => `<i class="sw" style="background:${phaseColor(cid, e)}"></i>`;
// Peak positions for a phase's tick row: the local maxima of its calculated contribution, as the
// server picks phase windows, above 0.5% of that phase's strongest point.
function phasePeaks(xs, ys) {
  const v = ys.map((y) => Number(y) || 0), top = Math.max(...v);
  const out = [];
  for (let i = 1; i < v.length - 1; i++) if (v[i] > 0.005 * top && v[i] > v[i - 1] && v[i] >= v[i + 1]) out.push(xs[i]);
  return out;
}
// The residual-peak marker, a shape no phase uses: filled at or above the 5% level, hollow below.
const peakMark = (x, y, p, size = 6) => `<path d="M${(x - size).toFixed(1)},${(y - size * 1.6).toFixed(1)} L${(x + size).toFixed(1)},${(y - size * 1.6).toFixed(1)} L${x.toFixed(1)},${y.toFixed(1)} Z" fill="${p.pct >= 5 ? "var(--obs)" : "none"}" stroke="var(--obs)" stroke-width="1.4"/>`;
// Intensity scales GSAS-II and WinPLOTR both offer. The difference strip stays linear.
const YSCALES = [["lin", "lin"], ["sqrt", "√"], ["log", "log"]];
const yScaled = (v) => (S.yscale === "sqrt" ? Math.sign(v) * Math.sqrt(Math.abs(v)) : S.yscale === "log" ? Math.log10(Math.max(v, 1)) : v);
function gridStep(span) { return [0.1, 0.2, 0.5, 1, 2, 5, 10, 20].find((s) => span / s <= 10) || 20; }

function intensityAxes(low, high, Y, DY, dmax, left, top, bottom, factor = 1, differenceFactor = factor) {
  const label = (value, scale) => Number((value * scale).toPrecision(3)).toLocaleString("en-US");
  return [low, (low + high) / 2, high].map((v) => `<text class="axis" x="${left - 8}" y="${Y(v) + 4}" text-anchor="end">${label(v, factor)}</text>`).join("") +
    [-dmax, 0, dmax].map((v) => `<text class="axis" x="${left - 8}" y="${Math.min(bottom, Math.max(top + 9, DY(v) + 4))}" text-anchor="end">${label(v, differenceFactor)}</text>`).join("");
}
function differenceCaption(observed, difference, percentFactor = null) {
  const peak = Math.max(...observed), largest = Math.max(...difference.map(Math.abs));
  const unit = percentFactor == null ? "counts" : "% of the full-scan maximum";
  return `Δ = observed − calculated, in ${unit}. Axes scale independently. Largest |Δ| ${percentFactor == null ? "" : `${fmt(largest * percentFactor, 2)}% = `}${fmt(largest, 0)} counts${peak > 0 ? ` (${fmt(100 * largest / peak, 1)}% of the highest observed count in this view)` : ""}.`;
}
function dSpacing(e, angle) {
  const wave = e.brief && e.brief.acquisition && e.brief.acquisition.wavelength_angstrom;
  return Number.isFinite(wave) && wave > 0 && angle > 0 && angle < 180 ? ` · d ${fmt(wave / (2 * Math.sin(angle * Math.PI / 360)), 3)} Å (λ₁)` : "";
}
// Link only the numeric peak syntax emitted by the recorded physics tools; escape all prose.
function recordedPeakText(text) {
  return String(text).split(/(\b\d{1,3}\.\d+ deg(?= \(d ))/g).map((part) => /^\d{1,3}\.\d+ deg$/.test(part) && parseFloat(part) > 0 && parseFloat(part) < 180
    ? `<button type="button" class="peak-link" data-act="inspect-angle" data-angle="${parseFloat(part)}" title="Inspect this angle in the saved fit">${esc(part)}</button>` : esc(part)).join("");
}
async function inspectAngle(angle) {
  if (!Number.isFinite(angle) || angle <= 0 || angle >= 180) return;
  if (S.mode !== "outcome") { S.mode = "outcome"; await openSnapshot(S.i); }
  const f = S.ep && S.ep.fit, xs = f && f.two_theta;
  if (!xs || !xs.length || angle < xs[0] || angle > xs[xs.length - 1]) { status("This angle is outside the saved fit.", true); return; }
  S.childFit = null; S.peakSel = null; S.phaseSel = null; S.compare = false;
  S.range = [angle - 0.7, angle + 0.7]; render();
  document.querySelector("svg.plot")?.scrollIntoView({block: "center"});
}

function plot(e, interactive = true) {
  // The grading page draws the attempt's own fit at native resolution with its reference lines
  // (reviewer-context.js). Every other view draws the stored overview curve.
  const grade = GRADE && interactive;
  const f = (grade && rcFit(e, S.range)) || e.fit;
  if (!f || !f.two_theta || !f.two_theta.length) return `<p class="muted" style="padding:14px">No saved fit curve.</p>`;
  // Use every native point, including points omitted from the overview or outside the zoom.
  const highest = grade ? ((rcOf(e).attempt || {}).native?.observed || (f.stride > 1 ? [] : f.observed)).reduce((max, value) => Math.max(max, value), 0) : 0;
  const percent = grade && S.intensityUnit !== "counts" && highest > 0;
  const factor = percent ? 100 / highest : 1;
  // A common linear conversion changes axis values, not the automatically scaled curve geometry.
  const order = phaseOrder(S.ep || e), rank = (cid) => (order.includes(cid) ? order.indexOf(cid) : order.length);
  const curves = Object.entries(f.phase_curves || {}).filter(([, ys]) => Array.isArray(ys) && ys.length === f.two_theta.length).sort(([a], [b]) => rank(a) - rank(b));
  const full = [f.two_theta[0], f.two_theta[f.two_theta.length - 1]];
  const [x0, x1] = S.range && S.range[1] - S.range[0] > 0.2 ? [Math.max(full[0], S.range[0]), Math.min(full[1], S.range[1])] : full;
  const idx = f.two_theta.map((t, i) => i).filter((i) => f.two_theta[i] >= x0 && f.two_theta[i] <= x1);
  const tt = idx.map((i) => f.two_theta[i]);
  // The grading page's tick rows are the reference lines at the refined cells (rcOverlay), so its
  // per-phase spectra add no fitted-curve maxima rows.
  const rows = (f.native ? [] : curves).map(([cid, ys]) => [cid, phasePeaks(f.two_theta, ys).filter((t) => t >= x0 && t <= x1)]);
  // Per-phase spectra (display only): off, overlaid on the pattern, or stacked one lane per phase.
  // A lane is scaled to its phase's own highest point in view, so a minor phase stays readable; the
  // lane label gives that height in the plot's units.
  const pv = curves.length ? S.phaseView : "off", lanes = pv === "stacked" ? curves : [];
  const lanePeaks = idx.length ? lanes.map(([cid, ys]) => [cid, Math.max(...idx.map((i) => Number(ys[i]) || 0))]) : [];
  const laneLabel = (peak) => `peak ${Number((peak * factor).toPrecision(3)).toLocaleString("en-US")}${percent ? "%" : ""}`;
  // A case review adds the evidence bundle's E3 reflection rows under the fitted-curve maxima.
  const ev = CASE && interactive ? caseOverlay(e) : null, e3 = ev && S.caseLayers.e3 ? ev.rows : [], e3H = 26;
  // The left margin fits the longest tick-row formula (14 px mono, about 8.4 px a character). The
  // 1100-unit width keeps 13 px axis text legible beside the feedback pane.
  const rc = grade ? rcOverlay(e, x0, x1) : { rows: [], curves: [] };
  const L = Math.max(84, 16 + 8.4 * Math.max(0, ...rows.map(([cid]) => String(formulaOf(e, cid)).length), ...e3.map((r) => r.name.length + 3), ...rc.rows.map((r) => r.name.length),
    // A lane label also holds "peak 12,300" or "peak 0.123%": room for 12 characters in either unit.
    // The room is kept in each phase view, so the 2θ axis does not move when the view changes.
    ...curves.map(([cid]) => Math.max(phaseLabel(e, cid).length + 1, 12))));
  const W = 1100, R = 12, T = 22, mainB = 300, laneH = 48, bandTop = mainB + 14, tTop = (lanes.length ? bandTop + lanes.length * laneH : mainB) + 12, rowH = 15, rcTop = tTop + rows.length * rowH + e3.length * e3H, dTop = rcTop + rc.rows.length * rowH + 10, dB = dTop + 70, H = dB + 26;
  // calculated = background + the sum of the phase contributions, so each phase sits on the background.
  // Subtract background (display only): observed and calculated less the stored background curve
  // (else calculated less the phase sum), each phase drawn on zero. The difference does not change.
  const bgOf = (i) => (f.background ? Number(f.background[i]) || 0 : f.calculated[i] - curves.reduce((sum, [, ys]) => sum + (Number(ys[i]) || 0), 0));
  // An overlaid phase sits on the refined background curve, as GSAS-II draws it.
  const bg = curves.length ? idx.map(bgOf) : null;
  const sub = S.subtractBg && (f.background || curves.length) ? idx.map(bgOf) : null;
  const stacked = curves.map(([cid, ys]) => [cid, idx.map((i, k) => (Number(ys[i]) || 0) + (sub ? 0 : bg[k]))]);
  // The grading plot can show the difference in units of the counting uncertainty (Δ/σ, σ² = observed counts).
  const norm = grade && f.native && RC.norm;
  const rawObs = idx.map((i) => f.observed[i]), net = (vs) => (sub ? vs.map((v, k) => v - sub[k]) : vs);
  const obs = net(rawObs), calc = net(idx.map((i) => f.calculated[i])), diff = idx.map((i) => (norm ? f.difference[i] / Math.sqrt(Math.max(1, f.observed[i])) : f.difference[i]));
  // On the log scale yScaled() draws each value below 1 count at 1, so the lowest tick reads 1 there.
  const floor = sub ? [0] : bg || [];
  const ys = [...obs, ...calc, ...floor].map(yScaled);
  const ymin = Math.min(...ys), ymax = Math.max(...ys), dmax = Math.max(...diff.map(Math.abs)) || 1;
  const X = (t) => L + (t - x0) / (x1 - x0) * (W - L - R);
  const Y = (v) => T + (1 - (yScaled(v) - ymin) / (ymax - ymin || 1)) * (mainB - T);
  const DY = (v) => (dTop + dB) / 2 - v / dmax * (dB - dTop) / 2;
  const line = (vs, F) => "M" + tt.map((t, k) => `${X(t).toFixed(1)},${F(vs[k]).toFixed(1)}`).join(" L");
  const dots = tt.map((t, k) => `<rect x="${(X(t) - 0.9).toFixed(1)}" y="${(Y(obs[k]) - 0.9).toFixed(1)}" width="1.8" height="1.8" fill="var(--obs)"/>`).join("");
  const V = view(), col = (cid) => phaseColor(cid, S.ep || e), dim = (cid) => S.phaseSel && S.phaseSel !== cid;
  const phaseStroke = (cid) => `stroke="${col(cid)}" stroke-width="${S.phaseSel === cid ? 2 : 1.1}" stroke-opacity="${dim(cid) ? 0.28 : S.phaseSel === cid ? 1 : 0.9}" vector-effect="non-scaling-stroke" data-phase="${esc(cid)}"`;
  // A selected overlaid phase is drawn above the calculated curve and the points, the rest below.
  const overlay = (keep) => (pv === "overlay" ? stacked.filter(([cid]) => keep(S.phaseSel === cid)).map(([cid, vs]) => `<path d="${line(vs, Y)}" fill="none" ${phaseStroke(cid)} data-phase-view="overlay"/>`).join("") : "");
  const phaseLines = overlay((sel) => !sel), selectedLine = overlay((sel) => sel);
  const laneSvg = lanePeaks.map(([cid, peak], j) => {
    const top = bandTop + j * laneH, base = top + laneH - 8, s0 = yScaled(0), s1 = yScaled(peak);
    const LY = (v) => base - (s1 > s0 ? (yScaled(v) - s0) / (s1 - s0) : 0) * (laneH - 14);
    const ys = curves.find(([c]) => c === cid)[1], o = dim(cid) ? 0.45 : 1;
    return `<g class="phase-lane" data-phase="${esc(cid)}"><line x1="${L}" x2="${W - R}" y1="${base}" y2="${base}" stroke="var(--line-strong)" stroke-opacity=".45"/>` +
      `<rect x="${L - 6}" y="${top + 4}" width="3" height="${laneH - 12}" fill="${col(cid)}" fill-opacity="${o}"/>` +
      `<text class="axis tickname" x="${L - 12}" y="${top + 17}" text-anchor="end" opacity="${o}">${esc(phaseLabel(e, cid))}</text>` +
      `<text class="axis" x="${L - 12}" y="${top + 33}" text-anchor="end" opacity="${o}">${laneLabel(peak)}</text>` +
      `<path d="${line(idx.map((i) => Number(ys[i]) || 0), LY)}" fill="none" ${phaseStroke(cid)} data-phase-view="stacked"/></g>`;
  }).join("");
  const tickRows = rows.map(([cid, at], j) => {
    const y = tTop + j * rowH;
    return `<text class="axis tickname" x="${L - 8}" y="${y + 10}" text-anchor="end">${esc(formulaOf(e, cid))}</text>` +
      (at.length ? `<path d="${at.map((t) => `M${X(t).toFixed(1)},${y} V${y + 10}`).join(" ")}" stroke="${col(cid)}" stroke-width="2" stroke-opacity="${dim(cid) ? 0.3 : 1}"/>` : "");
  }).join("");
  // A line's height follows the square root of its relative intensity; its title gives hkl.
  const rcRows = rc.rows.map((r, j) => {
    const y = rcTop + j * rowH;
    return `<text class="axis tickname" x="${L - 8}" y="${y + 11}" text-anchor="end">${esc(r.name)}</text>` + r.lines.map(([t, rel, hkl]) => {
      const h = 3 + 9 * Math.sqrt(Math.min(100, rel) / 100);
      return `<line x1="${X(t).toFixed(1)}" x2="${X(t).toFixed(1)}" y1="${(y + 13 - h).toFixed(1)}" y2="${y + 13}" stroke="${r.color}" stroke-width="2" ${r.dashed ? 'stroke-opacity=".75"' : ""}><title>${esc(r.name)} (${esc(hkl)}) at ${fmt(t, 2)}°, relative intensity ${fmt(rel, 0)}, ${esc(r.note)}</title></line>`;
    }).join("");
  }).join("");
  const fullObs = sub ? f.observed.map((v, i) => v - bgOf(i)) : f.observed;
  const span = Math.max(...fullObs) - Math.min(...fullObs), base = Math.min(...obs);
  const rcCurves = rc.curves.map((c) => `<path d="M${c.tt.map((t, k) => `${X(t).toFixed(1)},${Y(base + (c.y[k] - c.min) / ((c.max - c.min) || 1) * span * 0.8).toFixed(1)}`).join(" L")}" fill="none" stroke="${c.color}" stroke-width="1.2" stroke-opacity=".9" vector-effect="non-scaling-stroke"><title>${esc(c.name)} precursor scan</title></path>`).join("");
  const bgLine = sub ? `<line class="zero-line" x1="${L}" x2="${W - R}" y1="${Y(0).toFixed(1)}" y2="${Y(0).toFixed(1)}" stroke="var(--line-strong)" stroke-width="1" stroke-opacity=".6"/>`
    : f.background ? `<path d="${line(idx.map((i) => f.background[i]), Y)}" fill="none" stroke="var(--bgline)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/>` : "";
  const evidenceMarks = ev ? caseOverlayMarks(ev, { X, Y, x0, x1, tt, obs, calc, T, dTop, dB, L, top: tTop + rows.length * rowH, e3H }) : "";
  const marks = CASE ? evidenceMarks : peaksOf(e).filter((p) => p.tt >= x0 && p.tt <= x1).sort((a, b) => a.tt - b.tt).map((p) => {
    const sel = S.peakSel === p.id, x = X(p.tt);
    const k = tt.reduce((best, t, j) => (Math.abs(t - p.tt) < Math.abs(tt[best] - p.tt) ? j : best), 0);
    const y = Math.max(T + 12, Y(Math.max(obs[k], calc[k])) - 6);
    const w = Math.max(16, X(p.tt + 0.35) - X(p.tt - 0.35));
    const body = `<rect x="${(x - w / 2).toFixed(1)}" y="${T - 8}" width="${w.toFixed(1)}" height="${dB - T + 8}" fill="${sel ? "rgba(0,114,178,0.10)" : "transparent"}"/>
      <line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${dTop}" y2="${dB}" stroke="var(--obs)" stroke-opacity=".35" stroke-dasharray="2 3"/>
      ${peakMark(x, y, p, sel ? 7 : 6)}<text class="axis" x="${(x + 9).toFixed(1)}" y="${(y - 4).toFixed(1)}" style="fill:var(--obs)">${fmt(p.tt, 2)}°</text>`;
    return interactive ? `<g class="peak-box" data-peak="${esc(p.id)}" role="button" tabindex="0" aria-label="Unexplained peak at ${fmt(p.tt)} degrees${V.peaks[p.id] ? ", called" : ""}"><title>Unexplained peak, ${fmt(p.pct, 1)}% of the strongest net peak. Click to call it.</title>${body}</g>` : `<g>${body}</g>`;
  }).join("");
  const step = gridStep(x1 - x0), ticks = [];
  for (let t = Math.ceil(x0 / step) * step; t <= x1 + 1e-9; t += step) ticks.push(t);
  const yunit = percent ? `% of the highest observed count; 100 = ${highest.toLocaleString("en-US", { maximumFractionDigits: 6 })} counts` : "counts";
  const ylab = `${sub ? "I − bg" : "I"} (${yunit}${S.yscale === "sqrt" ? "; √ scale" : S.yscale === "log" ? "; log₁₀ scale" : ""})`;
  const unitNote = grade ? ` Observed, calculated${sub ? "" : ", background"}${norm ? "" : " and difference"} use ${percent ? "the highest observed count of the full scan as 100%" : "counts"}.${!highest && S.intensityUnit !== "counts" ? " Normalization needs full-scan counts and a positive observed maximum." : ""}` : "";
  const laneNote = lanes.length ? ` Phase lanes: each phase's own contribution on zero, scaled to its highest point in view${S.yscale === "sqrt" ? " on the √ scale" : S.yscale === "log" ? " on the log₁₀ scale" : ""}; the label gives that height.` : "";
  const subNote = sub ? " Background subtracted for display only: observed and calculated less the refined background, phases on zero. The stored fit, Rwp and difference do not change." : "";
  return `<svg class="plot" viewBox="0 0 ${W} ${H}" role="img" data-zoom="${x0},${x1},${L},${W - R},${W}" aria-label="Observed points, calculated pattern, phase contributions${lanes.length ? " in one lane per phase" : ""} and peak positions, and the difference curve">
    <text class="axis" x="${L}" y="${T - 8}">${ylab}</text><text class="axis" x="${L}" y="${dTop - 2}">${norm ? "Δ/σ" : percent ? "Δ (% of max)" : "Δ (counts)"}</text>
    ${intensityAxes(sub && S.yscale === "log" ? Math.max(1, Math.min(...obs, ...calc)) : Math.min(...obs, ...calc, ...floor), Math.max(...obs, ...calc, ...floor), Y, DY, dmax, L, dTop, dB, factor, norm ? 1 : factor)}
    ${phaseLines}${bgLine}${rcCurves}
    <path d="${line(calc, Y)}" fill="none" stroke="var(--calc)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>
    ${dots}${selectedLine}${laneSvg}${tickRows}${rcRows}
    <line x1="${L}" x2="${W - R}" y1="${DY(0).toFixed(1)}" y2="${DY(0).toFixed(1)}" stroke="var(--line-strong)"/>
    <path d="${line(diff, DY)}" fill="none" stroke="var(--diff, var(--calc))" stroke-width="1" vector-effect="non-scaling-stroke"/>
    ${marks}
    ${ticks.map((t) => `<text class="axis" x="${X(t).toFixed(1)}" y="${H - 6}" text-anchor="middle">${+t.toFixed(1)}</text>`).join("")}
    <text class="axis" x="${L - 8}" y="${H - 6}" text-anchor="end">2θ (°)</text>
    <rect class="zoom-sel" x="0" y="${T - 8}" width="0" height="${dB - T + 8}"/>
  </svg><p class="plot-scale">${norm ? `Δ/σ = (observed − calculated) / √observed. Largest |Δ/σ| in view ${fmt(Math.max(...diff.map(Math.abs)), 1)}.` : differenceCaption(rawObs, diff, percent ? factor : null)}${unitNote}${subNote}${laneNote}${f.native ? (f.stride > 1 ? ` One of each ${f.stride} measured points is drawn. Zoom to see each point.` : " Each measured point is drawn.") : f.stride > 1 ? ` Overview sampled every ${f.stride} points; native windows below retain every measured point.` : ""}</p>`;
}
// The legend and view controls under a plot: what each mark is, so no sentence has to say it.
function plotLegend(e, extra = "") {
  const f = e.fit || {}, hasPhases = Object.keys(f.phase_curves || {}).length;
  const scale = YSCALES.map(([v, l]) => `<button type="button" data-act="yscale" data-val="${v}" aria-pressed="${(S.yscale || "lin") === v}">${l}</button>`).join("");
  const units = GRADE ? `<span class="seg mini" role="group" aria-label="Intensity units">${[["percent", "% of max"], ["counts", "counts"]].map(([v, l]) => `<button type="button" data-act="intensity-unit" data-val="${v}" aria-pressed="${S.intensityUnit === v}">${l}</button>`).join("")}</span>` : "";
  const native = GRADE && rcFit(e, S.range), shown = native || f;
  const order = phaseOrder(S.ep || e), drawn = Object.keys(shown.phase_curves || {}).sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  const hasBg = !!(shown.background || drawn.length);
  const phaseTip = { off: "Hide the per-phase spectra.", overlay: "Draw each phase's calculated contribution on the background, or on zero with Subtract bg.", stacked: "Draw each phase in its own lane on zero, scaled to its own highest point in view." };
  const phaseView = `<span class="seg mini" role="group" aria-label="Phase spectra">${PHASE_VIEWS.map(([v, l]) => `<button type="button" data-act="phase-view" data-val="${v}" aria-pressed="${drawn.length ? S.phaseView === v : v === "off"}"${drawn.length ? "" : " disabled"} title="${drawn.length ? `Display only: ${phaseTip[v]} The stored fit, Rwp and difference do not change.` : "This fit stores no per-phase spectra."}">${l}</button>`).join("")}</span>`;
  // The grading page has no phase table beside the plot: these keys give each phase's color and select it.
  const keys = native && drawn.length && S.phaseView !== "off" ? `<div class="legend phase-key"><span>Phase spectra</span>${drawn.map((cid) => `<button type="button" class="qbtn phase small" style="--pc:${phaseColor(cid, S.ep || e)}" data-act="phase-curve" data-phase="${esc(cid)}" aria-pressed="${S.phaseSel === cid}" title="Highlight this phase's spectrum">${swatch(cid, S.ep || e)}${esc(phaseLabel(e, cid))}</button>`).join("")}</div>` : "";
  const subtract = `<span class="seg mini"><button type="button" data-act="subtract-bg" aria-pressed="${hasBg && S.subtractBg}"${hasBg ? "" : " disabled"} title="${hasBg ? "Display only: draw observed and calculated less the refined background, phases on zero. The stored fit, Rwp and difference do not change." : "This fit stores no background curve, so there is nothing to subtract."}">Subtract bg</button></span>`;
  return `<div class="legend"><span><i class="sw obs"></i>observed</span><span><i class="sw calc"></i>calculated</span>${GRADE && rcFit(e, S.range) ? '<span><i class="sw bg"></i>background</span><span><i class="sw ticks"></i>reference lines</span>' : ""}${hasPhases && !native ? "<span><i class=\"sw ticks\"></i>fitted-curve maxima</span>" : ""}<span><i class="sw diff"></i>difference</span>${peaksOf(e).length && !CASE ?'<span title="Filled: at or above 5% of the strongest net peak. Hollow: below.">▼ unexplained peak</span>' : ""}${extra}
    <span class="ctl"><span class="seg mini" role="group" aria-label="Intensity scale">${scale}</span>${units}${subtract}<span class="muted">Phases</span>${phaseView}${S.range ? '<button type="button" class="qbtn small" data-act="zoom-reset">Full 2θ range</button>' : '<span class="muted">drag across the plot to zoom</span>'}</span></div>${keys}`;
}

// The fit at native resolution around the selected residual peak (W3 residual_windows: every
// measured point within 0.5 deg, background and per-phase contributions from the .dia). The
// strided overview can flatten a narrow feature; this window does not. calculated = background +
// the sum of the phase contributions (measured on DEV006 within 0.02 counts), so each phase is
// drawn on top of the background.
function phaseWindows(e, cid) {
  return [...(e.phase_windows || []), ...(e.residual_windows || [])].filter((x) => x.phase_id === cid);
}
function zoomPlot(e, recordedWindow = null) {
  // A selected residual peak shows its window; otherwise "Show its peaks" shows the phase's own
  // windows (phase_windows: native rows around that phase's strongest calculated reflections, the
  // rule named by the server), stepped one at a time.
  const pw = !S.peakSel && S.phaseSel ? phaseWindows(e, S.phaseSel) : [];
  const w = recordedWindow || (S.peakSel ? (e.residual_windows || []).find((x) => x.peak_id === S.peakSel) : pw[Math.min(S.phaseWin || 0, pw.length - 1)]);
  if (!w || !w.two_theta_deg || w.two_theta_deg.length < 2) return "";
  const W = 1100, H = 284, L = 84, R = 12, T = 16, mainB = 196, dTop = 210, dB = 262;
  const t = w.two_theta_deg, x0 = t[0], x1 = t[t.length - 1];
  const curves = Object.entries(w.phase_curves || {});
  const bg = w.background || null, sub = S.subtractBg && bg;
  // Subtract background (display only), as in plot(): observed and calculated less the background.
  const net = (ys) => (sub ? ys.map((v, i) => v - (Number(bg[i]) || 0)) : ys), wObs = net(w.observed), wCalc = net(w.calculated);
  const stacked = curves.map(([cid, ys]) => [cid, ys.map((v, i) => v + (bg && !sub ? bg[i] : 0))]);
  const all = [...wObs, ...wCalc, ...(sub ? [0] : bg || []), ...stacked.flatMap(([, ys]) => ys)];
  const ymin = Math.min(...all), ymax = Math.max(...all);
  const dmax = Math.max(...w.difference.map(Math.abs)) || 1;
  const X = (v) => L + (v - x0) / (x1 - x0 || 1) * (W - L - R);
  const Y = (v) => T + (1 - (v - ymin) / (ymax - ymin || 1)) * (mainB - T);
  const DY = (v) => (dTop + dB) / 2 - v / dmax * (dB - dTop) / 2;
  const path = (ys, F) => "M" + t.map((v, i) => `${X(v).toFixed(1)},${F(ys[i]).toFixed(1)}`).join(" L");
  const col = (cid) => phaseColor(cid, S.ep || e);
  const dots = t.map((v, i) => `<circle cx="${X(v).toFixed(1)}" cy="${Y(wObs[i]).toFixed(1)}" r="2" fill="var(--obs)"/>`).join("");
  const lines = stacked.map(([cid, ys]) => `<path d="${path(ys, Y)}" fill="none" stroke="${col(cid)}" stroke-width="${S.phaseSel === cid ? 2 : 1.1}" stroke-opacity="${S.phaseSel && S.phaseSel !== cid ? 0.45 : 0.95}" vector-effect="non-scaling-stroke"/>`).join("");
  const legend = stacked.map(([cid]) => `<span>${swatch(cid, S.ep || e)}${esc(formulaOf(e, cid))}</span>`).join("");
  const ticks = []; for (let v = Math.ceil(x0 * 10) / 10; v <= x1 + 1e-9; v += 0.1) ticks.push(v);
  const center = w.center_deg ?? (w.peak_id ? Number(w.peak_id.replace(/^p/, "")) : null) ?? (x0 + x1) / 2;
  const what = recordedWindow ? "Recorded fit window" : S.peakSel ? "Unexplained peak" : `${swatch(S.phaseSel, S.ep || e)}${esc(formulaOf(e, S.phaseSel))} peak ${Math.min(S.phaseWin || 0, pw.length - 1) + 1} of ${pw.length}`;
  const step = !recordedWindow && !S.peakSel && pw.length > 1 ? ` <button type="button" class="qbtn small" data-act="phase-win" data-d="-1">Previous</button> <button type="button" class="qbtn small" data-act="phase-win" data-d="1">Next</button>` : "";
  const rule = !w.peak_id ? (w.selection || e.phase_window_rule || "") : "";
  return `<div class="zoom" ${recordedWindow ? '' : 'id="zoom"'}><div class="zoom-h"><b>${what}</b> at ${fmt(center, 2)}°${dSpacing(e, center)} · every measured point within ±${fmt((x1 - x0) / 2, 1)}° (${t.length})${bg ? "" : " · no background or phase curves stored"}${rule ? ` <span class="info" tabindex="0" title="Window rule: ${esc(rule)}">window rule</span>` : ""}${step}</div>
    <svg class="plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="Native-resolution fit around ${w.peak_id ? "the selected residual peak" : "a calculated peak of the selected phase"}">
      ${intensityAxes(ymin, ymax, Y, DY, dmax, L, dTop, dB)}<text class="axis" x="${L}" y="12">${sub ? "I − bg" : "I"} (counts)</text><text class="axis" x="${L}" y="${dTop - 2}">Δ (counts)</text>
      ${sub ? `<line class="zero-line" x1="${L}" x2="${W - R}" y1="${Y(0).toFixed(1)}" y2="${Y(0).toFixed(1)}" stroke="var(--line-strong)" stroke-opacity=".6"/>` : bg ? `<path d="${path(bg, Y)}" fill="none" stroke="var(--bgline)" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/>` : ""}
      ${lines}
      <path d="${path(wCalc, Y)}" fill="none" stroke="var(--calc)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>
      ${dots}
      <path d="${path(w.difference, DY)}" fill="none" stroke="var(--calc)" vector-effect="non-scaling-stroke"/>
      <line x1="${L}" x2="${W - R}" y1="${DY(0).toFixed(1)}" y2="${DY(0).toFixed(1)}" stroke="var(--line-strong)"/>
      ${ticks.map((v) => `<text class="axis" x="${X(v).toFixed(1)}" y="${H - 2}" text-anchor="middle">${v.toFixed(1)}°</text>`).join("")}
    </svg>
    <p class="plot-scale">${differenceCaption(w.observed, w.difference)}</p><div class="legend"><span><i class="sw obs"></i>observed</span><span><i class="sw calc"></i>calculated</span>${bg ? `<span><i class="sw bg"></i>background</span>${legend}` : ""}<span><i class="sw diff"></i>difference</span></div></div>`;
}

function markControl(ref) {
  if (!ref) return "";
  const V = view(), k = stepKey(ref.attempt, ref.call_index);
  S.steps[k] = ref;
  const chips = (V.marks[k] || []).map((m) => `<span class="chip mark" title="${esc(m.note)}">${MARK_CHIP[m.mark] || esc(m.mark)}${m.note ? " ✎" : ""}</span>`).join("");
  const open = S.markOpen === k;
  const d = S.markDraft || { mark: null, note: "" };
  const box = open ? `<div class="markbox" role="group" aria-label="Feedback on this step">
      <div class="row">${seg(`data-act="mark-pick"`, null, MARKS, { draft: d.mark })}</div>
      <textarea data-mark-note="1" data-fk="m${esc(k)}" placeholder="${d.mark === "note" ? "Your note (required)" : "Note (optional)"}">${esc(d.note)}</textarea>
      <div class="row"><button type="button" class="qbtn" data-act="mark-save" data-step="${esc(k)}" ${d.mark && (d.mark !== "note" || d.note.trim()) && !V.saving[k] ? "" : "disabled"}>Save mark</button><button type="button" class="qbtn" data-act="mark-cancel">Cancel</button>${errLine(V, k)}</div>
    </div>` : "";
  return `<div class="marks">${chips}<button type="button" class="qbtn small" data-act="mark-open" data-step="${esc(k)}" aria-expanded="${open}">${open ? "Marking" : "Mark step"}</button></div>${box}`;
}
function stepRef(e, s) {
  const kind = s.step_kind || (s.kind === "refine" ? "refine" : s.kind === "segment" ? "segment" : s.kind === "answer" ? "tool_call" : null);
  if (!kind || ("attempt" in s && !s.attempt)) return null;
  // labels.StepRef: an imported step is keyed by its first call index; only an attempt step is the attempt itself.
  if (kind !== "attempt" && s.call_index == null) return null;
  const label = s.kind === "refine" ? s.run_label : s.kind === "answer" ? "Wrote an answer" : s.title;
  return { attempt: s.attempt || e.origin, call_index: kind === "attempt" ? null : s.call_index, step_kind: kind, label: String(label || "").slice(0, 300) };
}

// What the agent did, in one line, from the blind payload's own steps: the candidate screen, the
// refinements, the fit it cited and whether it submitted. The payload names no model, harness or
// episode, so neither does this line (PI 19:47 UTC: viewers have never seen the agent).
function agentLine(e) {
  const steps = e.steps || [];
  if (!steps.length) return `<div class="agentline" id="agent-line"><span class="lbl">What the agent did</span> <span class="muted">its steps are not recorded in this snapshot.</span></div>`;
  const screens = steps.filter((s) => s.kind === "segment" && /screened candidate phases/i.test(s.title || "")).length;
  const runs = refines(e), cited = citedOf(e);
  const rwps = runs.map((r) => r.rwp).filter((x) => x != null);
  const answers = steps.filter((s) => s.kind === "answer").length;
  const end = Math.max(...steps.map((s) => Number(s.t_end ?? s.t ?? 0)));
  const parts = [
    screens ? `screened the candidate library${screens > 1 ? ` in ${screens} steps` : ""}` : "no candidate screen identified in the recorded steps",
    `ran ${runs.length} refinement${runs.length === 1 ? "" : "s"}${rwps.length > 1 ? ` (Rwp ${fmt(Math.min(...rwps))} to ${fmt(Math.max(...rwps))}%)` : ""}`,
    cited.label ? `cited <span class="mono">${esc(cited.label)}</span>${cited.rwp != null ? ` (Rwp ${fmt(cited.rwp)}%)` : ""}` : "cited no fit",
    isAnswered(e) ? `submitted an answer${answers > 1 ? ` (written ${answers} times)` : ""}` : "submitted no answer",
  ];
  return `<div class="agentline" id="agent-line"><span class="lbl">What the agent did</span> ${parts.join(", ")} · ${steps.length} recorded steps over ${clock(end)}.${info("agent", "An AI agent analyzed this pattern with search and refinement tools. You judge its answer; which agent ran is hidden until you sign off.")}</div>`;
}
// One plain line per check and rubric term, behind a small toggle that stays open across renders.
const CHECK_PLAIN = {
  K1: "Compares the structure-based Rietveld fit with the simpler Pawley fit of the same phases; a much worse Rietveld fit hints at a wrong structure or phase.",
  K2: "Lists positive residual peaks where net observed intensity exceeds five times net calculated intensity; a large one can mean a phase is missing, but it is a prompt to look, not proof.",
  K3: "Measures how far each phase's refined cell edges moved from its CIF; a big move can mean a different compound. Advisory only.",
  K5: "Confirms the weight fractions in the answer are the ones the cited refinement produced.",
};
const RUBRIC_PLAIN = {
  phase_supported: "Yes if the measured peaks show this phase's pattern clearly enough to say it is in the sample.",
  phase_plausible: "Yes if this phase could exist in this sample, given the precursors and the processing.",
  amounts_defensible: "Yes if the weight fractions are believable for how they were computed: crystalline phases only, normalized to 100.",
  fit_supports_conclusion: "Yes if the refinement, its residual and the checks back the agent's final phase list.",
};
const FIT_PLAIN = "Rwp is the weighted mismatch between the measured and calculated patterns; lower is closer. GoF divides it by the lowest Rwp the data allow; near 1 is ideal.";
const PEAKS_PLAIN = "Call each listed peak: a missing phase, already fitted (it belongs to a phase in the fit), or noise or profile.";
function info(key, text) {
  return `<details class="info" data-dk="info-${esc(key)}"><summary aria-label="What this means" title="What this means">i</summary><div role="note">${esc(text)}</div></details>`;
}
// The judgment target. Labels, peak calls and the sign-off always bind to the snapshot's digest:
// its original answer. An alternative fit is shown beside it under its own heading, never merged
// with it or relabelled as the answer.
const short = (d) => String(d || "").slice(0, 12);
// What the judged snapshot is called beside every plot and form: an agent's submitted answer is
// the original answer; any other kind is the review target. A payload without a kind is an answer.
const targetName = (e) => (CASE ? `Inspected ${caseFitLabel(e)}` : e && e.kind && e.kind !== "agent_answer" ? "Review target" : "Original answer");
const targetText = (e) => (CASE ? `inspected ${caseFitLabel(e)}` : targetName(e).toLowerCase());
const fitStats = (f, e = {}) => `${esc(f.stage || e.stage || "stage not recorded")} · Rwp ${fmt(f.rwp ?? e.rwp_percent)}% · GoF ${fmt(f.gof ?? e.gof)}`;
function answerHeading(e, prefix = "") {
  if (CASE) return `<header class="card-h target-h"><h2><span class="target">${prefix}${esc(targetName(e))}</span> attempt <span class="mono">${esc(short(e.origin))}</span></h2><span class="card-meta">${fitStats(e.fit || {}, e)}</span></header>`;
  const cited = citedOf(e);
  return `<header class="card-h target-h"><h2><span class="target">${prefix}${targetName(e)}</span> ${isAnswered(e) ? `Cited fit${cited.label ? ` <span class="mono">${esc(cited.label)}</span>` : ""}` : "Best saved fit, no answer submitted"}</h2><span class="card-meta">${fitStats(e.fit || {}, e)}${info(`fit${prefix ? "-a" : ""}`, FIT_PLAIN)}</span></header>`;
}
function patternEvidence(e) {
  const f = e.fit || {}, ph = phasesOf(e);
  const chips = ph.map((p) => `<button type="button" class="qbtn phase" style="--pc:${phaseColor(p.id)}" data-act="phase-curve" data-phase="${esc(p.id)}" aria-label="Inspect ${esc(p.formula || p.id)} fitted peaks" aria-pressed="${S.phaseSel === p.id}" ${f.phase_curves && f.phase_curves[p.id] ? "" : "disabled"}>${swatch(p.id)}${esc(p.formula || p.id)}${p.wt != null ? ` <span class="num">${fmt(p.wt, 1)}</span>` : ""}</button>`).join("");
  return `<section class="card" id="fit">${answerHeading(e)}
    <div class="chips" role="group" aria-label="Show one phase's fitted peaks">${chips}${ph.some((p) => p.wt != null) ? '<span class="muted">wt%</span>' : ""}</div>
    <div class="card-b">${plot(e)}${plotLegend(e)}${zoomPlot(e)}</div></section>`;
}

// The refit's own details under B: why it ran, its settings, and what can be done with it.
function refitDetails(e, r) {
  const c = r.child, ref = { attempt: c.digest, call_index: null, step_kind: "attempt", label: `Reviewer refit: ${editText(e, r.edit)}`.slice(0, 300) };
  return `<div class="refit-details"><p class="muted">${esc(editText(e, r.edit))} · ${clock(r.elapsed)} on BGMN</p>${r.rationale ? `<details data-dk="why-${esc(r.id)}"><summary>Why you ran it</summary><p>${esc(r.rationale)}</p></details>` : ""}
    <details data-dk="settings-${esc(c.digest)}"><summary>Recorded settings</summary><pre>${esc(JSON.stringify({ recipe: r.recipe || "staged_rietveld", controls: r.controls || "preset defaults" }, null, 2))}</pre></details>
    ${CASE ? `<div class="row"><button type="button" class="qbtn small" data-act="case-fit" data-attempt="${esc(c.digest)}">Inspect as the reviewed fit</button><button type="button" class="qbtn small" data-act="refine-child" data-refit="${esc(r.id)}">Continue this refit</button></div>${r.error ? `<p class="err">${esc(r.error)}</p>` : ""}</div>` : ""}
    ${CASE ? "" : `<div class="row">${r.snapshot ? `<button type="button" class="qbtn small" data-act="open-snapshot" data-digest="${esc(r.snapshot)}">Open its review</button>` : `<button type="button" class="qbtn small" data-act="label-correction" data-refit="${esc(r.id)}" ${r.saving ? "disabled" : ""}>Freeze as a correction to review</button>`}<button type="button" class="qbtn small" data-act="refine-child" data-refit="${esc(r.id)}">Continue this refit</button></div>
    ${r.error ? `<p class="err">${esc(r.error)}</p>` : ""}${markControl(ref)}</div>`}`;
}
// B choices on one compact row each. A follows from the choice (comparePair).
function alternatives(e) {
  if (CASE) return caseAlternatives(e);
  const V = view(), cited = citedOf(e);
  const agent = refines(e).map((s) => {
    const on = !S.childFit && V.recordedLabel === s.run_label, tag = cited.label && s.run_label === cited.label ? " · cited" : "";
    const text = `<span class="mono">${esc(s.run_label || "")}</span> <span class="num">Rwp ${fmt(s.rwp)}</span>${tag}`;
    return s.finished_rietveld || s.recorded_stage
      ? `<button type="button" class="alt-chip" data-act="recorded-fit" data-label="${esc(s.run_label)}" aria-pressed="${on}" aria-label="Show recorded fit ${esc(s.run_label)} as B" data-step-card="${s.i}">${text}</button>`
      : `<span class="alt-chip off" title="No recorded fit to open">${text}</span>`;
  }).join("");
  const mine = V.refits.map((r) => {
    if (r.status === "running") return `<span class="alt-chip running">Your refit · running <span data-elapsed="${r.started}">${clock((Date.now() - r.started) / 1000)}</span></span>`;
    if (r.status === "failed") return `<span class="alt-chip failed">Your refit failed</span>`;
    const c = r.child, on = S.childFit === c.digest;
    return `<button type="button" class="alt-chip" data-act="child-fit" data-child="${esc(c.digest)}" aria-pressed="${on}" aria-label="Show your refit ${esc(short(c.digest))} as B">Your refit <span class="mono">${esc(String(c.digest).slice(0, 8))}</span> <span class="num">Rwp ${fmt(c.rwp)}</span></button>`;
  }).join("");
  const failures = V.refits.filter((r) => r.status === "failed").map((r) => `<li>${esc(editText(e, r.edit))}: ${esc(r.error)}. The answer is unchanged.</li>`).join("");
  return `<section class="card" id="alternatives"><header class="card-h"><h2>Choose a comparison fit (B)</h2><span class="card-meta">A is the ${targetText(e)}, or the attempt a refit started from</span></header><div class="card-b">
    <div class="alt-row" role="group" aria-label="Agent refinements in this run, in order"><span class="alt-k">Agent refinements</span>${agent || '<span class="muted">No refinement finished.</span>'}</div>
    <div class="alt-row" role="group" aria-label="Your refits" id="refits"><span class="alt-k">Your refits</span>${mine || '<span class="muted">None yet. Use the correction tools below.</span>'}</div>
    ${failures ? `<ul class="err fail-list">${failures}</ul>` : ""}</div></section>`;
}
function shownChild(V) { return S.childFit && (V.refits.find((r) => r.child && r.child.digest === S.childFit) || {}).child || null; }
// The pair the comparison shows, labels and stores. For a refit, A is the attempt the refit
// started from (r.parent): the original answer's origin for a first refit, the earlier refit for a
// continued one. saveRefitComparison stores exactly r.parent against r.child.
function comparePair(e) {
  const V = view(), child = shownChild(V);
  if (child) {
    const r = V.refits.find((x) => x.child && x.child.digest === child.digest);
    const fromAnswer = !r.parent || r.parent === e.origin;
    const parentRefit = fromAnswer ? null : V.refits.find((x) => x.child && x.child.digest === r.parent) || null;
    const loaded = fromAnswer ? null : (V.parents || {})[r.parent] || null;
    const a = fromAnswer ? e : (parentRefit && parentRefit.child.review) || (loaded && !loaded.error && !loaded.loading ? loaded : null);
    const range = (x) => JSON.stringify((x && x.controls && x.controls.fit_range) || null);
    return { kind: "refit", r, child, b: child.review || null, a, aDigest: r.parent || e.origin, fromAnswer, aError: loaded && loaded.error || "", changedRange: range(r) !== range(parentRefit) };
  }
  if (CASE && S.caseB) { const C = caseState(e.digest), b = C.fits[S.caseB]; return { kind: "fit", attempt: S.caseB, label: caseFitLabel({ origin: S.caseB }), b: b || null, a: e, aDigest: e.origin, fromAnswer: true, changedRange: false }; }
  if (V.recordedLabel) { const rec = V.recordedFits?.[V.recordedLabel]; return { kind: "recorded", label: V.recordedLabel, b: rec && !rec.error ? rec : null, a: e, aDigest: e.origin, fromAnswer: true, changedRange: false }; }
  return { kind: "none", a: e, aDigest: e.origin, fromAnswer: true };
}
// A continued refit's A: an earlier refit, or in a case review possibly another registered fit.
const parentName = (pair) => (CASE ? caseFitLabel({ origin: pair.aDigest }).replace(/^./, (c) => c.toUpperCase()) : "Your earlier refit");
const aName = (pair, e = S.ep) => pair.fromAnswer ? targetName(e) : parentName(pair);
function quantities(e, caption) {
  return `<table class="t"><caption>${esc(caption)}</caption><thead><tr><th>Phase</th><th class="num">wt% ± formal esd</th></tr></thead><tbody>${phasesOf(e).map((p) => `<tr><td>${swatch(p.id)}${esc(p.formula || p.id)}</td><td class="num">${fmt(p.wt)}${p.esd == null ? "" : ` ± ${fmt(p.esd)}`}</td></tr>`).join("")}</tbody></table>`;
}
function compareA(e, pair = comparePair(e)) {
  if (pair.fromAnswer) return `<section class="card" id="compare-a">${answerHeading(e, "A · ")}<div class="card-b">${plot(e, false)}${plotLegend(e)}</div></section>`;
  const head = `<header class="card-h target-h"><h2><span class="target">A · ${esc(parentName(pair))}</span> ${CASE ? "attempt" : "child attempt"} <span class="mono">${esc(short(pair.aDigest))}</span></h2>${pair.a && pair.a.fit ? `<span class="card-meta">${fitStats(pair.a.fit)}</span>` : ""}</header><p class="card-note">B continued from this refit, so this is the pair a preference stores. The ${targetText(e)} is under Pattern &amp; phases.</p>`;
  if (!pair.a) return `<section class="card" id="compare-a">${head}<p class="card-note ${pair.aError ? "err" : ""}" role="status">${pair.aError ? `${esc(`Could not load A: ${pair.aError}`)} <button type="button" class="qbtn small" data-act="retry-parent" data-refit="${esc(pair.r.id)}">Retry</button>` : "Loading A…"}</p></section>`;
  return `<section class="card" id="compare-a">${head}<div class="card-b">${plot(pair.a, false)}${plotLegend(pair.a)}${quantities(pair.a, "A quantities · modeled crystalline fraction")}</div></section>`;
}
function compareB(e, pair = comparePair(e)) {
  const V = view();
  if (pair.kind === "refit" && pair.b) {
    return `<section class="card alt-card" id="compare-b"><header class="card-h target-h"><h2><span class="target alt">B · Your refit</span> child attempt <span class="mono">${esc(short(pair.child.digest))}</span></h2><span class="card-meta">${fitStats(pair.b.fit || {})}</span></header>
      <p class="card-note">Not the ${targetText(e)}. It started from A. Its residual markers are its own check, and your peak calls stay on the ${targetText(e)}.</p>
      <div class="card-b">${plot(pair.b, false)}${plotLegend(pair.b)}${quantities(pair.b, "B quantities · modeled crystalline fraction")}${refitDetails(e, pair.r)}</div></section>`;
  }
  if (pair.kind === "recorded") return `<section class="card alt-card" id="compare-b">${recordedFitPanel(V)}</section>`;
  if (pair.kind === "fit") return `<section class="card alt-card" id="compare-b"><header class="card-h target-h"><h2><span class="target alt">B · ${esc(pair.label)}</span> attempt <span class="mono">${esc(short(pair.attempt))}</span></h2>${pair.b && pair.b.fit ? `<span class="card-meta">${fitStats(pair.b.fit)}</span>` : ""}</header>
    ${pair.b ? `<div class="card-b">${plot(pair.b, false)}${plotLegend(pair.b)}${quantities(pair.b, `B quantities · ${pair.label}, fitted amounts, not the sealed label`)}</div>` : `<p class="card-note" role="status">${esc(caseState(e.digest).fitError || "Loading fit…")}</p>`}</section>`;
  return `<section class="card alt-card empty" id="compare-b"><header class="card-h target-h"><h2><span class="target alt">B</span> no comparison fit chosen</h2></header><p class="card-note">Choose an agent refinement or one of your refits above.</p></section>`;
}
// Fit diagnostics side by side. Rwp values are compared only over the same measured and native
// points and the same 2θ endpoints; a missing diagnostic reads "not recorded"; no row picks a winner.
function fitFacts(f) {
  const tt = Array.isArray(f.two_theta) && f.two_theta.length ? f.two_theta : null;
  return { stage: f.stage, rwp: f.rwp ?? f.rwp_percent, gof: f.gof, parameters: f.parameters, points: f.measured_points, native: f.native_points, start: tt ? tt[0] : null, end: tt ? tt[tt.length - 1] : null };
}
function rwpComparable(a, b, changedRange = false) {
  if (changedRange) return "the two fits use different fit limits";
  if (a.points == null || b.points == null) return "measured points are not recorded for both fits";
  if (a.points !== b.points) return `the fits use different measured points (${a.points} and ${b.points})`;
  if (a.native == null || b.native == null) return "native point counts are not recorded for both fits";
  if (a.native !== b.native) return "the fits cover different native points";
  if (![a.start, a.end, b.start, b.end].every((v) => v != null && Number.isFinite(Number(v)))) return "the 2θ range is not recorded for both fits";
  if (Math.abs(a.start - b.start) > 1e-6 || Math.abs(a.end - b.end) > 1e-6) return "the fits cover different 2θ ranges";
  return "";
}
function comparisonTable(e, pair = comparePair(e)) {
  if (!pair.a || !pair.a.fit || !pair.b || !pair.b.fit) return "";
  const a = fitFacts(pair.a.fit), b = fitFacts(pair.b.fit), why = rwpComparable(a, b, pair.changedRange);
  const nr = '<span class="muted">not recorded</span>';
  const val = (v, d) => (v == null || v === "" ? nr : typeof v === "number" ? fmt(v, d) : esc(v));
  const range = (x) => (x.start == null ? nr : `${fmt(x.start, 2)} to ${fmt(x.end, 2)}°`);
  const phases = (p) => phasesOf(p).map((x) => `${swatch(x.id)}${esc(x.formula || x.id)}${x.wt != null ? ` <span class="num">${fmt(x.wt, 1)}</span>` : ""}`).join("<br>") || nr;
  const rows = [["Stage", val(a.stage), val(b.stage)], ["Rwp (%)", val(a.rwp), val(b.rwp)], ["GoF", val(a.gof), val(b.gof)], ["Refined parameters", val(a.parameters, 0), val(b.parameters, 0)], ["Measured points", val(a.points, 0), val(b.points, 0)], ["Native points", val(a.native, 0), val(b.native, 0)], ["2θ range (plotted)", range(a), range(b)], ["Phases, wt%", phases(pair.a), phases(pair.b)]];
  const delta = !why && a.rwp != null && b.rwp != null ? `Rwp B − A: <span class="num">${b.rwp - a.rwp >= 0 ? "+" : ""}${fmt(b.rwp - a.rwp)}</span> points over the same measured points and 2θ range.` : `Rwp difference not shown: ${esc(why || "an Rwp is not recorded")}.`;
  const bName = pair.kind === "refit" ? "Your refit" : pair.kind === "fit" ? esc(pair.label) : "Agent refinement";
  return `<section class="card" id="compare-table"><header class="card-h"><h2>Diagnostics</h2></header><div class="card-b scroll">
    <table class="t cmp"><thead><tr><th></th><th>A · ${aName(pair, e)}</th><th>B · ${bName}</th></tr></thead><tbody>${rows.map(([k, x, y]) => `<tr><th scope="row">${k}</th><td>${x}</td><td>${y}</td></tr>`).join("")}</tbody></table>
    <p class="card-note">${delta} A lower Rwp alone does not establish the phases. Esds of lattice parameters and parameter correlations are not in this record.</p></div></section>`;
}
function correctionTools(e) {
  const V = view(), running = V.refits.some((r) => r.status === "running") || !S.refit.available, off = running || !e.origin;
  return `<section class="card" id="correct"><header class="card-h"><h2>Correct with a BGMN refit</h2><span class="card-meta">each run creates a child attempt · the answer stays unchanged</span></header><div class="card-b">
    <div class="row"><button type="button" class="qbtn" data-act="add" ${off ? "disabled" : ""}>Add a phase and refit</button>${phasesOf(e).map((p) => `<button type="button" class="qbtn" data-act="remove" data-phase="${esc(p.id)}" ${off ? "disabled" : ""}>Remove ${esc(p.formula || p.id)}</button>`).join("")}<button type="button" class="qbtn" data-act="refinement-controls" ${off ? "disabled" : ""}>Edit refinement settings</button>${CASE ? "" : '<button type="button" class="qbtn" data-act="pxrd-correction-export">Download correction record</button>'}</div>${CASE ? `<p class="muted">Refits start from the inspected ${esc(caseFitLabel(e))}. Inspect a finished refit to make it the fit your decision binds.</p>` : ""}
    ${S.refit.available ? "" : `<p class="muted" id="refit-off">${esc(S.refit.note)}</p>`}${refitComposer(e)}</div></section>`;
}
// The answer's fit with its competing fits, as one block (the page before the workspace tabs).
function evidence(e) { return patternEvidence(e) + alternatives(e); }
function compareView(e) {
  const pair = comparePair(e);
  return `${alternatives(e)}<div class="pair">${compareA(e, pair)}${compareB(e, pair)}</div>${comparisonTable(e, pair)}${correctionTools(e)}`;
}
// The feedback pane beside a comparison. A refit gets the existing preference record over exactly
// the pair shown; an agent's own refinement is a step inside its run, so it gets a step mark.
function compareFeedback(e) {
  const V = view(), pair = comparePair(e);
  const note = `<p class="fb-note">Your phase and peak judgments stay on the ${targetText(e)}. Change them under Pattern &amp; phases.</p>`;
  const head = (what) => `<header class="fb-h"><h2>Comparison <span class="target alt">B</span> against <span class="target">A</span></h2><p class="fb-meta">${what}</p></header>`;
  if (pair.kind === "refit") {
    const r = pair.r, aText = pair.fromAnswer ? `the ${targetText(e)} (attempt <span class="mono">${esc(short(pair.aDigest))}</span>)` : `your earlier refit, child attempt <span class="mono">${esc(short(pair.aDigest))}</span>`;
    const ready = Boolean(pair.a && pair.b);
    return `<section class="fb" id="compare-feedback">${head(`A is ${aText}. B is your refit, child attempt <span class="mono">${esc(short(pair.child.digest))}</span>.`)}
    <label class="field">Preference <select data-refit-comparison="${esc(r.id)}" aria-label="Comparison verdict"><option value="unresolved" ${r.comparisonVerdict === "unresolved" || !r.comparisonVerdict ? "selected" : ""}>Unresolved</option><option value="child" ${r.comparisonVerdict === "child" ? "selected" : ""}>Prefer B, this refit (${esc(String(pair.child.digest).slice(0, 8))})</option><option value="parent" ${r.comparisonVerdict === "parent" ? "selected" : ""}>Prefer A, its parent (${esc(String(pair.aDigest).slice(0, 8))})</option></select></label>
    <label class="field">Scientific reason (required)<textarea data-refit-comparison-reason="${esc(r.id)}" data-fk="compare-${esc(r.id)}" aria-label="Comparison reason">${esc(r.comparisonReason || "")}</textarea></label>
    <div class="row"><button class="btn" type="button" data-act="save-refit-comparison" data-refit="${esc(r.id)}" ${ready ? "" : "disabled"}>Save comparison</button></div>
    <p class="fb-note">${ready ? `Stores this pair: A <span class="mono">${esc(short(pair.aDigest))}</span> and B <span class="mono">${esc(short(pair.child.digest))}</span>.` : "A is not loaded, so this pair cannot be judged yet."} A preference is separate from scientific correctness and from data approval.</p>
    ${(r.comparisons || []).map((x) => `<p class="saved">Saved ${esc(x.kind)}: ${esc(x.reason || x.text)}</p>`).join("")}${r.error ? `<p class="err" role="alert">${esc(r.error)}</p>` : ""}${note}</section>`;
  }
  const s = pair.kind === "recorded" && refines(e).find((x) => x.run_label === pair.label);
  if (s) return `<section class="fb" id="compare-feedback">${head(`A is the ${targetText(e)}. B is the agent's refinement <span class="mono">${esc(s.run_label)}</span>.`)}
    <p class="fb-note">This is an intermediate fit inside the agent's run, so you annotate the step rather than prefer it over A.</p>${markControl(stepRef(e, s)) || '<p class="muted">This step cannot be marked.</p>'}${note}</section>`;
  return `<section class="fb" id="compare-feedback">${head("Choose a comparison fit B above to compare it with A.")}${note}</section>`;
}

function recordedFitPanel(V) {
  if (!V.recordedLabel) return "";
  const e = V.recordedFits?.[V.recordedLabel];
  const title = `<header class="card-h target-h"><h2><span class="target alt">B · Agent refinement</span> <span class="mono">${esc(V.recordedLabel)}</span></h2>${e && e.fit ? `<span class="card-meta">${fitStats(e.fit)}</span>` : ""}</header><p class="card-note">Recorded agent fit, a retrospective comparison and not the submitted answer. Judgments refer to the ${targetText(S.ep)}. A lower Rwp alone does not establish the phases.</p>`;
  if (!e) return `${title}<p class="card-note" role="status">Loading native fit…</p>`;
  if (e.error) return `${title}<p class="card-note err" role="alert">${esc(e.error)}</p>`;
  const status = `<p class="${e.refinement_failed || e.converged === false ? 'err' : 'muted'}">${esc(e.fit.stage)} · ${e.refinement_failed ? 'refinement failed' : e.converged === true ? 'recorded as converged' : 'convergence not established'}${e.failure_reason ? ': '+esc(e.failure_reason) : ''}${e.fit.stage === 'pawley' ? ' · Pawley intensities do not determine phase amounts.' : ''} · ${e.fit.native_points ?? 'unknown'} native points</p>`;
  const windows = [...(e.residual_windows || []).map(w=>({...w, center_deg:Number(w.peak_id.slice(1))})), ...(e.phase_windows || [])], wi = Math.min(V.recordedWindow || 0, windows.length - 1);
  const native = windows.length ? `<label class="field inline">Inspect native window <select data-recorded-window="1">${windows.map((w,i)=>`<option value="${i}" ${i===wi?'selected':''}>${esc(w.phase_id ? formulaOf(e,w.phase_id) : 'Residual')} · ${fmt(w.center_deg,2)}°</option>`).join('')}</select></label>${zoomPlot(e, windows[wi])}` : '<p class="muted">No native windows recorded.</p>';
  return `${title}<div class="card-b" aria-label="Recorded fit comparison">${status}${plot(e, false)}${plotLegend(e)}${native}${quantities(e, "Recorded fit quantities · modeled crystalline fraction")}</div>`;
}

// How a check reads on the page and in the report (dogfood A4, F2): a passing K1 names what passed,
// and K2 never reads "pass" while it lists a weak peak for review.
function checkView(c, e) {
  if (c.code === "K1" && c.status === "pass") return { name: "Rietveld did not degrade after Pawley", label: "no degradation", cls: "pass" };
  if (c.code === "K2" && c.status !== "flag" && peaksOf(e).length) return { name: c.name, label: "weak peak listed for review (below the 5% flag)", cls: "hold" };
  const label = { pass: "pass", flag: "check", info: "note" }[c.status] || "n/a";
  return { name: c.name, label, cls: { pass: "pass", flag: "stop", info: "hold" }[c.status] || "none" };
}
function recordedResidualScreens(e) {
  const calls = (e.trace || []).flatMap((turn) => turn.calls || []).filter((c) => typeof c.output === "string" && c.output.includes("Largest positive residual peaks (observed intensity the fit misses)"));
  if (!calls.length) return "";
  return `<h3 class="sub">Recorded residual screens</h3><p class="muted">The agent's own screen.py results (${calls.length}). They use their own thresholds and normalization and may name peaks absent from K2's shortlist. Check each run label against the cited fit: a report can describe an earlier fit. Select an angle to inspect it in the plot.</p>${calls.map((c) => `<details data-dk="residual-screen-${c.call_index}"><summary>Residual screen · call ${c.call_index}${c.clipped ? " · excerpt" : ""}</summary><pre class="recorded-screen">${recordedPeakText(c.output)}</pre></details>`).join("")}`;
}
// The peak calls are feedback and sit in the feedback pane; the residual check's explanation, the
// recorded screens and the other checks are evidence and sit beside the plot.
function peakPanel(e) { return peakCalls(e) + residualEvidence(e); }
function residualEvidence(e) {
  const r = residualCheck(e), others = (e.checks || []).filter((c) => c !== r);
  return `<section class="card" id="checks"><header class="card-h"><h2>Residuals and checks</h2></header><div class="card-b">
    <p class="muted">K2 is a thresholded check, not a complete list of unexplained features. "Net" means observed minus fitted background after smoothing. Residual height uses the strongest net observed peak as its denominator.</p>
    ${r ? `<details data-dk="k2"><summary>How the residual check works</summary><div class="plain">${esc(CHECK_PLAIN.K2)}</div><p class="muted">${esc(r.detail)} A residual peak is a prompt to look, not proof of a missing phase.</p></details>` : ""}
    ${recordedResidualScreens(e)}
    <h3 class="sub">Other checks</h3>${others.map((c) => `<details class="check" data-dk="check-${esc(c.code || c.name)}" ${c.status === "flag" ? "open" : ""}><summary>${((v) => `<span class="chip ${v.cls}">${esc(v.label.toUpperCase())}</span><span>${esc(v.name)}</span>`)(checkView(c, e))}</summary>${CHECK_PLAIN[c.code] ? `<div class="plain">${esc(CHECK_PLAIN[c.code])}</div>` : ""}<div class="why">${esc(c.detail)}</div></details>`).join("") || '<p class="muted">No other checks.</p>'}</div></section>`;
}
function peakCalls(e) {
  const V = view(), peaks = peaksOf(e).sort((a, b) => b.pct - a.pct);
  const blocked = recordingBlocked();
  const rows = peaks.map((p) => {
    const k = peakKey(p.id), cur = V.peaks[p.id] && V.peaks[p.id].cause;
    return `<div class="peakrow ${S.peakSel === p.id ? "sel" : ""}" data-peakrow="${esc(p.id)}" data-ck="${esc(k)}">
      <span class="chip peak">${p.pct >= 5 ? "▼" : "▽"} ${fmt(p.tt, 2)}°${dSpacing(e, p.tt)}</span><span title="${p.pct >= 5 ? "At or above the 5% level the checkpoint study flagged." : "Below the 5% level the checkpoint study flagged: a minor phase or a profile mismatch."}">${fmt(p.pct, 1)}% of the strongest net peak${p.counts != null ? ` · ${fmt(p.counts, 0)} counts` : ""}</span>
      ${seg(`data-act="peak" data-peak="${esc(p.id)}"`, cur, PEAK_CAUSES, { draft: k in V.drafts ? "cannot_assess" : null, saving: V.saving[k], disabled: blocked, label: `Cause of the unexplained peak at ${fmt(p.tt, 2)}°` })}
      ${reasonBox(V, k, `for the peak at ${fmt(p.tt, 2)} degrees`)}${storedReason(V, k)}${errLine(V, k)}
    </div>`;
  }).join("");
  return `<div class="fb-group" id="peak-calls"><h3 class="fb-q">K2 residual peaks${info("peaks", PEAKS_PLAIN)} <span class="hint">${peaks.length ? `${peaks.filter((p) => V.peaks[p.id]).length} of ${peaks.length} called` : "none listed"}</span></h3>
    ${rows || '<p class="muted">The residual check (K2) lists none. It is not a complete list of unexplained features.</p>'}</div>`;
}

function chemistryPanel(e) {
  const c = e.chemistry;
  const head = `<h3>Chemistry <span class="hint">evidence for "plausible", never a gate</span></h3>`;
  if (!c) return `<section class="panel" id="chemistry">${head}<div class="body muted">Not available for this snapshot.</div>${compositionPanel(e)}</section>`;
  const states = (a) => Object.entries(a || {}).map(([el, v]) => `${el} ${v > 0 ? "+" : ""}${v}`).join(", ");
  const eb = c.element_balance;
  // Missing or unparseable precursor context is not a comparison, and a snapshot frozen before
  // element_balance existed has no recorded check: neither is inferred (Science, AXA-43zwk.20).
  const recorded = eb != null;
  const comparable = recorded && eb.status === "compared";
  const CB = { balanced: "formal assignment found", no_assignment_found: "no formal assignment under the states tried", unbalanced: "no formal assignment under the states tried", not_computable: "not computable" };
  const tip = (parts) => esc(parts.filter(Boolean).join("\n"));
  const rows = (c.phases || []).map((p) => {
    const cb = p.charge_balance || {}, h = p.hull || {};
    const said = CB[cb.status] || String(cb.status || "").replace(/_/g, " ");
    const assigned = cb.assignment && Object.keys(cb.assignment).length ? states(cb.assignment) : "";
    const matches = (h.formula_matches || []).map((m) => `${m.entry_id} · ${m.formula} · SG ${m.space_group_number} · ${m.e_above_hull_ev_per_atom != null ? `${fmt(m.e_above_hull_ev_per_atom, 3)} eV/atom` : "no value"}`);
    const hullTip = tip([h.status === "found" ? "" : "No value for this candidate's code.", [h.entry_id, h.space_group_number != null ? `SG ${h.space_group_number}` : "", h.source].filter(Boolean).join(" · "), h.detail, matches.length ? "Same formula in the table (context, not this phase's value):" : "", ...matches]);
    const outside = !recorded ? '<span class="muted" title="check not recorded">not recorded</span>' : !comparable || p.elements_not_in_precursors == null ? '<span class="muted">not computable</span>' : p.elements_not_in_precursors.length ? esc(p.elements_not_in_precursors.join(", ")) : "none";
    return `<tr><td>${swatch(p.phase_id)}<b>${esc(formulaOf(e, p.phase_id) || p.formula)}</b></td>
      <td title="${tip([said, cb.policy])}">${assigned && cb.status === "balanced" ? esc(assigned) : esc(said)}</td>
      <td class="num" title="${hullTip}">${h.status === "found" ? fmt(h.e_above_hull_ev_per_atom, 3) : '<span class="muted">n/a</span>'}</td>
      <td>${outside}</td><td>${identityText(p.identity)}</td></tr>`;
  }).join("");
  const un = c.precursor_elements_unaccounted;
  const balanceLine = !recorded ? "element comparison not recorded for this snapshot."
    : !comparable || un == null
    ? `element comparison not computable${eb.reason ? ` (${esc(eb.reason)})` : ""}.`
    : un.length ? `no answered phase contains ${esc(un.join(", "))}.` : "every precursor element is in an answered phase.";
  const basis = ((c.phases || []).find((p) => p.hull && p.hull.basis) || {}).hull;
  // The hull value is metadata associated by formula and space group, not this structure's computed
  // stability: the default view says so and names its source behind a focusable disclosure (CR13).
  const sources = (c.phases || []).map((p) => { const h = p.hull || {}; return `<li>${swatch(p.phase_id)}<b>${esc(formulaOf(e, p.phase_id) || p.formula)}</b> ${h.status === "found" ? `${fmt(h.e_above_hull_ev_per_atom, 3)} eV/atom` : "no value for this candidate's code"}${h.entry_id ? ` · ${esc(h.entry_id)}` : ""}${h.space_group_number != null ? ` · SG ${esc(h.space_group_number)}` : ""}${h.source ? ` · ${esc(h.source)}` : ""}${h.detail ? ` · ${esc(h.detail)}` : ""}${(h.formula_matches || []).length ? `<div class="muted">Same formula in the table (context, not this phase's value): ${(h.formula_matches || []).map((m) => `${esc(m.entry_id)} ${esc(m.formula)} SG ${esc(m.space_group_number)} ${m.e_above_hull_ev_per_atom != null ? `${fmt(m.e_above_hull_ev_per_atom, 3)} eV/atom` : "no value"}`).join("; ")}</div>` : ""}</li>`; }).join("");
  return `<section class="panel" id="chemistry">${head}${rows ? `<div style="overflow-x:auto"><table class="t chemt"><thead><tr><th>Phase</th><th>Charge balance</th><th class="num">Approx. hull (eV/atom)</th><th>Outside precursors</th><th>Formula vs CIF</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}<div class="body">${rows ? "" : '<p class="muted" style="margin:0">No answered phase to assess.</p>'}
    ${rows ? `<p class="muted hullq" id="hull-qualifier" style="font-size:12px;margin:0 0 6px">Approx. hull: a Materials Project value matched by formula and space group, not this structure's computed stability.</p>
    <details data-dk="hull-sources"><summary>Hull sources</summary><ul class="srcs">${sources}</ul></details>` : ""}
    <p class="muted" style="font-size:12px;margin:0">Precursors ${esc((c.precursors || []).join(", ") || "none declared")}: ${balanceLine}</p>
    <details data-dk="chem-notes"><summary>About these values</summary><p class="muted" style="font-size:12px;margin:4px 0 0">Hull distance: ${basis ? esc(basis.basis) : "an approximate Materials Project value that Dara's metadata associates with this formula and space group under the candidate's database code, not a computed stability of this structure"}. A charge balance is a formal oxidation-state assignment, not a measured valence. An element outside the precursors is a question for you (C and O exchange with air), not a violation. Hover a cell for its source.</p></details></div>${compositionPanel(e)}</section>`;
}

// Typed composition (XRF, ICP or EDS) beside the chemistry evidence (plan U14, N9). The page never
// prefills or invents a measurement; with none stored it shows only the composition the answer
// implies, which the server computes from the phase formulas and weight fractions.
function compositionPanel(e) {
  if (!ROUTES.impliedComposition) return "";
  const V = view(), c = V.composition;
  if (!c) return "";
  const pct = (x) => (x == null ? "n/a" : fmt(Number(x) * 100, 1));
  const im = c.implied;
  // W5 ImpliedComposition: percentages only when status is computed; otherwise the reason and
  // the named phases that lacked a weight fraction or a readable formula (Science 10:27 UTC).
  const missingInputs = im ? [
    (im.phases_without_weight || []).length ? `No weight fraction: ${esc(im.phases_without_weight.join(", "))}.` : "",
    (im.phases_without_formula || []).length ? `No readable formula: ${esc(im.phases_without_formula.join(", "))}.` : "",
    (im.excluded || []).length ? `Left out for want of a formula or weight fraction: ${esc(im.excluded.join(", "))}.` : "",
  ].filter(Boolean).join(" ") : "";
  const computed = im && (im.status ? im.status === "computed" : Boolean(im.weight_fractions || im.atomic_fractions));
  const implied = !im
    ? `<p class="muted" style="margin:0">${esc(c.impliedError || "The server returned no implied composition for this answer.")}</p>`
    : !computed
      ? `<p class="muted" style="margin:0" id="implied-unavailable">Unavailable: ${esc(im.reason || "not computable")}. ${missingInputs}</p>`
      : (() => {
        const w = im.weight_fractions || {}, a = im.atomic_fractions || {};
        const els = [...new Set([...Object.keys(w), ...Object.keys(a)])];
        return `<table class="t"><thead><tr><th>Element</th><th class="num">wt%</th><th class="num">at%</th></tr></thead><tbody>${els.map((el) => `<tr><td>${esc(el)}</td><td class="num">${pct(w[el])}</td><td class="num">${pct(a[el])}</td></tr>`).join("")}</tbody></table>
      <p class="muted" style="font-size:11.5px;margin:6px 0 0">${esc(im.basis || "")}${missingInputs ? ` ${missingInputs}` : ""}</p>`;
      })();
  const records = (c.records || []).map((r) => `<div class="chem"><b>${esc(r.method)}</b> <span class="muted">${esc(r.basis)} basis · ${esc(r.source)}</span><div class="mono" style="font-size:11.5px">${Object.entries(r.fractions || {}).map(([el, v]) => `${esc(el)} ${fmt(v, 3)}`).join(" · ")}</div></div>`).join("");
  const d = c.draft;
  const ready = d.method && d.basis && d.source.trim() && d.rows.length && d.rows.every((r) => /^[A-Z][a-z]?$/.test(r.el.trim()) && r.v.trim() !== "" && Number.isFinite(Number(r.v)));
  return `<details class="comp" data-dk="composition"><summary><h3>Composition <span class="hint">implied by the answer · ${(c.records || []).length ? `${c.records.length} measured` : "none measured"}</span></h3></summary><div class="body">
    <p class="muted" style="font-size:12px;margin:0 0 6px">Implied by this answer</p>${implied}
    <p class="muted" style="font-size:12px;margin:12px 0 6px">Measured (XRF, ICP or EDS)</p>${records || '<p class="muted" style="margin:0">None entered.</p>'}
    <details data-dk="comp-form"><summary>Enter a measurement</summary><form id="composition-form" class="refit" style="padding:10px 0 0;border:0">
      <div class="row"><select data-comp="method" aria-label="Method"><option value="">Method</option>${["XRF", "ICP", "EDS"].map((m) => `<option ${d.method === m ? "selected" : ""}>${m}</option>`).join("")}</select>
      <select data-comp="basis" aria-label="Basis"><option value="">Basis</option>${[["weight", "weight fraction"], ["atomic", "atomic fraction"]].map(([v, l]) => `<option value="${v}" ${d.basis === v ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input type="text" data-comp="source" data-fk="comp-source" value="${esc(d.source)}" placeholder="Source (required)" aria-label="Source"></div>
      ${d.rows.map((r, i) => `<div class="row"><input type="text" data-comp-el="${i}" data-fk="comp-el-${i}" value="${esc(r.el)}" placeholder="Element" style="flex:0 0 90px" aria-label="Element ${i + 1}"><input type="text" data-comp-v="${i}" data-fk="comp-v-${i}" value="${esc(r.v)}" placeholder="Fraction" style="flex:0 0 120px" aria-label="Fraction ${i + 1}"></div>`).join("")}
      <div class="row"><button type="button" class="qbtn" data-act="comp-row">Add an element</button><button type="submit" class="qbtn" ${ready && !c.saving ? "" : "disabled"}>Store measurement</button>${c.error ? `<span class="err">${esc(c.error)}</span>` : ""}</div>
    </form></details></div></details>`;
}
async function loadComposition(e, V) {
  if (!ROUTES.impliedComposition) return;
  const c = V.composition = { implied: null, impliedError: "", records: [], draft: { method: "", basis: "", source: "", rows: [{ el: "", v: "" }] }, saving: false, error: "" };
  const phases = phasesOf(e).map((p) => ({ phase_id: p.id, formula: p.formula, weight_percent: p.wt }));
  if (phases.length) {
    try { c.implied = await call("impliedComposition", {}, { body: { phases } }); } catch (err) { c.impliedError = `No implied composition: ${err.message}`; }
  } else c.impliedError = "This snapshot names no phase.";
  try { c.records = listOf(await call("composition", { root: e.root }), "records", "items", "measurements"); } catch {}
}
async function saveComposition() {
  const e = S.ep, c = view().composition, d = c.draft;
  c.saving = true; c.error = ""; render();
  try {
    const body = { basis: d.basis, method: d.method, source: d.source.trim(), fractions: Object.fromEntries(d.rows.map((r) => [r.el.trim(), Number(r.v)])) };
    const rec = await withTiming(e.digest, (timing) => call("postComposition", { root: e.root }, { body: { ...body, ...timing } }));
    timingCheckpoint(e.digest);
    c.records.push(rec || body);
    c.draft = { method: "", basis: "", source: "", rows: [{ el: "", v: "" }] };
  } catch (err) { c.error = `Not stored: ${err.message}`; }
  c.saving = false; render();
}

// The answer's phases as evidence beside the plot: the answer's words and the CIF, amounts, cell
// shift, how the agent found each one, and the actions on it. The rater's judgments of each phase
// sit in the feedback pane (phaseJudgments) under the same color.
function phaseEvidence(e) {
  const V = view(), curves = (e.fit && e.fit.phase_curves) || {};
  const running = V.refits.some((r) => r.status === "running") || !S.refit.available;
  const rows = phasesOf(e).map((p) => `<tr data-phase-row="${esc(p.id)}" style="--pc:${phaseColor(p.id)}">
      <td class="phcell">${phaseNames(p)}<div class="phase-acts">${curves[p.id] ? `<button type="button" class="qbtn phase small" data-act="phase-curve" data-phase="${esc(p.id)}" aria-pressed="${S.phaseSel === p.id}">${S.phaseSel === p.id ? "Hide its peaks" : "Show its peaks"}</button>` : ""}<button type="button" class="qbtn small" data-act="remove" data-phase="${esc(p.id)}" ${running || !e.origin ? "disabled" : ""}>Remove and refit</button></div></td>
      <td class="num">${p.wt != null ? fmt(p.wt) : "n/a"}${p.esd != null ? ` ± ${fmt(p.esd)}` : ""}</td>
      <td class="num">${p.shift != null ? fmt(p.shift) + "%" : "n/a"}</td>
    </tr>${e.screenings || (e.steps || []).length ? `<tr class="origin-row" style="--pc:${phaseColor(p.id)}"><td colspan="3"><details data-dk="origin-${esc(p.id)}"><summary>How the agent found it</summary>${phaseOrigin(e, p)}</details></td></tr>` : ""}`).join("");
  return `<section class="card" id="phases"><header class="card-h"><h2>Phases in the answer</h2><span class="card-meta">${phasesOf(e).length} phase${phasesOf(e).length === 1 ? "" : "s"}</span></header>
    <div class="scroll"><table class="t"><thead><tr><th>Phase</th><th class="num">wt%<div class="basis">modeled crystalline, ± formal esd</div></th><th class="num">Cell shift</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="card-b">${screenExtras(e)}${answerBasis(e)}
    <details class="basis-note" id="wt-basis" data-dk="wt-basis"><summary>What wt% and ± mean here</summary>wt% are shares of the crystalline phases this fit models, normalized to 100; amorphous or unmodeled content is not counted. ± is the refinement's formal esd${e.answer && e.answer.esd_source ? ` (${esc(e.answer.esd_source)})` : ""}, not a measurement uncertainty.${e.brief && e.brief.profile_caveat ? " The stand-in instrument profile further restricts these amounts." : ""}</details></div></section>`;
}
function phaseJudgments(e) {
  const V = view(), blocked = recordingBlocked();
  const cell = (item, p) => {
    const k = labelKey(item, p.id), cur = V.labels[k] && V.labels[k].answer;
    return `<div class="judge" data-ck="${esc(k)}"><span class="fb-q">${esc(RUBRIC[item])}${info(`${item}-${p.id}`, RUBRIC_PLAIN[item])}</span><span class="ans">${seg(`data-act="answer" data-item="${item}" data-phase="${esc(p.id)}"`, cur, ANSWERS, { draft: k in V.drafts ? "cannot_assess" : V.pendingNo[k] ? "no" : null, saving: V.saving[k], disabled: blocked, label: `${p.formula || p.id} (${p.id}): ${RUBRIC[item]}` })}${critiqueButton(V, k)}</span>${reasonBox(V, k, `${item} for ${p.formula || p.id}`)}${storedReason(V, k)}${critiqueBox(V, k)}${errLine(V, k)}</div>`;
  };
  const missing = itemKeys(e).filter((k) => !V.labels[k]).length;
  return `<div class="fb-group" id="phase-judgments"><h3 class="fb-q">Phases <span class="hint">${missing ? `<span class="req">${missing} answer${missing === 1 ? "" : "s"} needed</span>` : "every phase answered"}</span></h3>
    ${phasesOf(e).map((p) => `<div class="judge-phase" style="--pc:${phaseColor(p.id)}" data-judge-phase="${esc(p.id)}"><h4>${swatch(p.id)}${esc(p.formula || p.id)} <span class="mono muted">${esc(sgShort(p.sg))}</span>${p.wt != null ? ` <span class="num muted">${fmt(p.wt, 1)} wt%</span>` : ""}</h4>${cell("phase_supported", p)}${cell("phase_plausible", p)}</div>`).join("") || '<p class="muted">The answer names no phase.</p>'}</div>`;
}
const KEYS_HINT = `<details class="keys" data-dk="keys"><summary>Keyboard</summary><p>Keys move a cursor through the rubric: each phase's two questions, then the peaks, then the sign-off questions. <kbd>1</kbd> Yes <kbd>2</kbd> No, with critique <kbd>3</kbd> Can't tell <kbd>c</kbd> critique <kbd>↑</kbd><kbd>↓</kbd> item. Peaks take <kbd>1</kbd> to <kbd>4</kbd>. <kbd>j</kbd> <kbd>k</kbd> change snapshot. <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>Enter</kbd> stores the sign-off.</p></details>`;

// How the agent found a phase, from its own record: the candidate screen that ranked it, the
// refinement that first tried it, and the same-formula candidates it set aside. The server parses
// the screen to candidate ids and numbers (snapshot.screenings); no tool text reaches the page.
const FOM_TIP = "fom = coverage x square root of the matched peak-height share, as the screen tool computes it. A high fom says the lines are there, not that the phase is.";
function candLabel(e, cid) {
  const c = (e.candidates || []).find((x) => x.candidate_id === cid) || {};
  // Only a phase of this answer or its fit owns a color; a set-aside candidate gets a hollow mark.
  const mark = phaseOrder(S.ep || e).includes(cid) ? swatch(cid, S.ep || e) : '<i class="sw other"></i>';
  return `${mark}${esc(formulaOf(e, cid) || c.formula || cid)} ${esc(sgShort(c.space_group))} <span class="mono muted">${esc(cid)}</span>`;
}
function screenAt(e, index) {
  const seg = (e.steps || []).find((x) => x.call_index != null && x.call_index <= index && index < x.call_index + (x.calls || 1));
  return seg ? clock(seg.t_start ?? seg.t) : null;
}
function screenRank(e, cid) {
  for (const sc of e.screenings || []) {
    const r = (sc.ranking || []).find((x) => x.candidate_id === cid);
    if (r) return { sc, r };
  }
  return null;
}
const refinesWith = (e, cid) => refines(e).filter((x) => (x.phases || []).some((q) => (q.candidate_id || q) === cid));
function phaseOrigin(e, p) {
  const lines = [];
  const hit = screenRank(e, p.id);
  if (hit) {
    const when = screenAt(e, hit.sc.call_index);
    lines.push(`Candidate screen${when ? ` at ${when}` : ""} ranked it <b>#${hit.r.rank}</b>${hit.sc.ranked_of ? ` of ${hit.sc.ranked_of}` : ""}: <abbr title="${esc(FOM_TIP)}">fom</abbr> ${fmt(hit.r.fom)}; ${fmt(hit.r.cov * 100, 0)}% of its simulated strong-line intensity (lines at least 5% of its strongest) matches observed peaks; its lines match ${fmt(hit.r.expl_percent, 0)}% of the selected observed peak height${(hit.sc.covering_set || []).includes(p.id) ? ", in the screen's covering set" : ""}.`);
  } else if ((e.screenings || []).length) {
    lines.push("No candidate screen in this record lists it among the candidates it printed.");
  } else lines.push('<span class="muted">No candidate screen in this record.</span>');
  const first = refinesWith(e, p.id)[0];
  lines.push(first ? `First refined in <span class="mono">${esc(first.run_label || "a refinement")}</span> at ${clock(first.t_start)} (Rwp ${fmt(first.rwp)}).` : "No recorded refinement includes it.");
  // Same-formula candidates the agent screened or refined and left out of the answer.
  const answered = new Set(phasesOf(e).map((q) => q.id));
  const seen = new Set([...(e.screenings || []).flatMap((sc) => (sc.ranking || []).map((x) => x.candidate_id)), ...refines(e).flatMap((x) => (x.phases || []).map((q) => q.candidate_id || q))]);
  const aside = [...seen].filter((cid) => !answered.has(cid) && normFormula(formulaOf(e, cid)) === normFormula(formulaOf(e, p.id)));
  lines.push(aside.length ? `Set aside: ${aside.slice(0, 5).map((cid) => { const h = screenRank(e, cid), runs = refinesWith(e, cid); return `${candLabel(e, cid)}${h ? ` ranked #${h.r.rank} (fom ${fmt(h.r.fom)})` : ""}${(e.screenings || []).some((sc) => (sc.covering_set || []).includes(cid)) ? ", in the covering set" : ""}${runs.length ? `, refined in ${runs.map((x) => `<span class="mono">${esc(x.run_label || "")}</span> (Rwp ${fmt(x.rwp)})`).join(", ")}` : ", never refined"}`; }).join("; ")}.` : "No other candidate of this formula was screened or refined.");
  return `<ul class="origin">${lines.map((l) => `<li>${l}</li>`).join("")}</ul>`;
}
// Covering-set picks of the agent's screen that the answer does not hold, with what happened to them.
function screenExtras(e) {
  const answered = new Set(phasesOf(e).map((q) => q.id));
  const forms = new Set(phasesOf(e).map((q) => normFormula(q.formula)));
  const extras = [...new Set((e.screenings || []).flatMap((sc) => sc.covering_set || []))].filter((cid) => !answered.has(cid) && !forms.has(normFormula(formulaOf(e, cid))));
  if (!extras.length) return "";
  return `<details class="body screen-extras" data-dk="screen-extras"><summary>Screen picks not in the answer (${extras.length})</summary><ul class="origin">${extras.map((cid) => { const h = screenRank(e, cid), runs = refinesWith(e, cid); return `<li>${candLabel(e, cid)}: in the covering set${h ? `, ranked #${h.r.rank} (fom ${fmt(h.r.fom)})` : ""}; ${runs.length ? `refined in ${runs.map((x) => `<span class="mono">${esc(x.run_label || "")}</span> (Rwp ${fmt(x.rwp)})`).join(", ")}, then left out` : "never refined"}.</li>`; }).join("")}</ul></details>`;
}

// W5 IdentityCheck: does the phase's formula agree with its own CIF's formula. Every state reads
// differently; a snapshot frozen before the check existed says so (Science 10:27 UTC).
function identityText(id) {
  if (!id) return '<span class="muted">not recorded</span>';
  if (id.status === "consistent") return `<span title="${esc(id.detail || "")}">consistent</span>`;
  if (id.status === "mismatch") return `mismatch: ${esc(id.detail)}; nothing is computed on this phase`;
  return `<span title="${esc(id.detail || "")}">not checked</span>`;
}

// The answer's quantity_basis, verbatim: text, or an object shown key by key (W3 6924a759f).
function answerBasis(e) {
  const a = e.answer || {};
  const has = "quantity_basis" in a || "reported_quantity_basis" in e;
  if (!has) return "";
  const qb = a.quantity_basis ?? e.reported_quantity_basis ?? null;
  const show = (v) => (v != null && typeof v === "object" ? JSON.stringify(v) : String(v));
  const body = qb == null ? '<span class="muted">None recorded in this snapshot.</span>'
    : typeof qb === "object" && !Array.isArray(qb) ? `<dl class="kvl">${Object.entries(qb).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(show(v))}</dd>`).join("")}</dl>`
    : esc(show(qb));
  return `<details class="body answer-basis" id="answer-basis" data-dk="answer-basis"><summary>The answer's stated basis for its amounts (verbatim)</summary><div>${body}</div></details>`;
}

// The submitted answer file (AXA-43zwk.21): keys, numbers, units and nulls as written. The
// server has already left out fit_artifacts and replaced absolute paths and run names with markers.
function answerFile(e) {
  const doc = e.answer && e.answer.submitted;
  if (doc == null || typeof doc !== "object") return "";
  const node = (v) => v !== null && typeof v === "object"
    ? Array.isArray(v) ? `<ol class="doc">${v.map((x) => `<li>${node(x)}</li>`).join("")}</ol>`
      : `<dl class="kvl">${Object.entries(v).map(([k, x]) => `<dt>${esc(k)}</dt><dd>${node(x)}</dd>`).join("")}</dl>`
    : esc(v === null ? "null" : String(v));
  return `<details class="answer-file" id="answer-file" data-dk="answer-file"><summary>Submitted answer file (paths and run identity redacted)</summary>${node(doc)}</details>`;
}

function refitComposer(e) {
  const d = S.refitDraft;
  if (!d || d.snapshot !== e.digest) return "";
  const have = new Set(phasesOf(e).map((p) => p.id));
  const options = (e.candidates || []).filter((c) => !have.has(c.candidate_id));
  const pick = d.verb === "add_phases"
    ? (options.length
      ? `<select data-refit-candidate="1" data-fk="refit-cand" aria-label="Candidate to add"><option value="">Choose a candidate from the case library</option>${options.map((c) => `<option value="${esc(c.candidate_id)}" ${d.candidates[0] === c.candidate_id ? "selected" : ""}>${esc(c.formula || "")} ${esc(sgShort(c.space_group))} · ${esc(c.candidate_id)}</option>`).join("")}</select>`
      : `<input type="text" data-refit-candidate="1" data-fk="refit-cand" value="${esc(d.candidates[0] || "")}" placeholder="Candidate id from the case library, e.g. CIF001772" aria-label="Candidate id to add">`)
    : d.verb === "refine" ? `<b>Refine the current phase set</b>` : `<b>Remove ${esc(formulaOf(e, d.candidates[0]))}</b> <span class="mono muted">${esc(d.candidates[0])}</span>`;
  const s = d.settings || {}, input = (key, label, disabled=false) => `<input type="number" step="any" style="width:100px" data-refine-setting="${esc(key)}" data-fk="setting-${esc(key)}" aria-label="${esc(label)}" value="${esc(s[key] ?? "")}" ${disabled ? "disabled" : ""}>`;
  const select = (key, label, choices) => `<select data-refine-setting="${esc(key)}" aria-label="${esc(label)}">${choices.map(([v,t])=>`<option value="${v}" ${String(s[key] || "") === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  const parameter = (key, label, display = esc(label)) => `<tr><td>${display}</td><td>${select(key+".mode",label+" mode",[["","Preset"],["fixed","Fixed"],["refine","Refine"]])}</td><td>${input(key+".value",label+" initial value",!s[key+".mode"])}</td><td>${input(key+".lower",label+" lower bound",s[key+".mode"]!=="refine")}</td><td>${input(key+".upper",label+" upper bound",s[key+".mode"]!=="refine")}</td></tr>`;
  const header = '<thead><tr><th>Parameter</th><th>Mode</th><th>Value</th><th>Lower</th><th>Upper</th></tr></thead>';
  let ids = d.phases || phasesOf(e).map(p=>p.id);
  ids = d.verb === "remove_phases" ? ids.filter(id=>!d.candidates.includes(id)) : [...new Set([...ids,...(d.verb === "add_phases" ? d.candidates : [])])];
  return `<div class="refit" id="refit-composer"><div class="row">${pick} <label>Recipe <select data-refit-recipe="1" aria-label="Refinement recipe"><option value="staged_rietveld">Staged Rietveld</option><option value="pawley_only" ${d.recipe === "pawley_only" ? "selected" : ""}>Pawley only</option></select></label></div>
    <p class="muted">Explicit settings apply to every stage. Preset leaves that parameter unchanged from the selected recipe. Values and bounds use BGMN's native units: EPS2 is in radians, and the physical sample displacement is R·EPS2/2 for goniometer radius R (BGMN manual p. 87; Profex Part 3 p. 21). Fixed lattice uses the source CIF cell. No atomic-coordinate or occupancy refinement is offered.</p>
    <div class="row"><label>Background order (RU, blank = engine default) ${input("background_order","Background order")}</label><label>Fit from 2θ (°) ${input("lower","Fit lower limit")}</label><label>Fit to 2θ (°) ${input("upper","Fit upper limit")}</label></div>
    <table class="t">${header}<tbody>${parameter("eps1","EPS1",'<span class="mono">EPS1</span> zero-point coefficient')}${parameter("eps2","EPS2",'<span class="mono">EPS2</span> sample displacement coefficient (rad)')}</tbody></table>
    ${ids.map(cid=>{const p=phaseSettingPrefix(cid);return `<details data-dk="phase-settings-${esc(cid)}"><summary>${esc(formulaOf(e,cid))} · ${esc(cid)} parameters</summary><div class="row"><label>Lattice ${select(p+"lattice",cid+" lattice",[["","Preset"],["fixed","Fixed at CIF"],["refine","Refine with fractional bounds"]])}</label><label>± fraction ${input(p+"range",cid+" lattice fraction",s[p+"lattice"]!=="refine")}</label><label>Preferred orientation ${select(p+"orientation",cid+" preferred orientation",[["","Preset"],["none","None"],["SPHAR4","SPHAR4"]])}</label></div><table class="t">${header}<tbody>${["k1","k2","b1"].map(k=>parameter(p+k,cid+" "+k)).join("")}</tbody></table></details>`;}).join("")}
    <div class="row"><input type="text" data-refit-rationale="1" data-fk="refit-why" value="${esc(d.rationale)}" placeholder="Why this correction? Include the evidence and uncertainty." aria-label="Why this refit"></div>
    <div class="row"><button type="button" class="btn" data-act="run-refit" ${d.verb === "refine" || d.candidates.length && d.candidates[0] ? "" : "disabled"}>Run refit</button><button type="button" class="btn ghost" data-act="cancel-refit">Cancel</button>
    <span class="muted">Creates a child attempt. The answer stays unchanged.</span></div></div>`;
}

const firstSentence = (t) => { const m = String(t).match(/^[\s\S]{40,}?[.;](?=\s+[A-Z(])/); return m ? m[0] : String(t); };
function writeUp(e) {
  const V = view(), claims = claimsOf(e);
  if (!V.unlocked) return `<section class="panel" id="writeup"><h3>The agent's write-up</h3><div class="lock" title="Evidence comes before the analysis to reduce anchoring.">Opens after every phase and peak has an answer.</div></section>`;
  const steps = e.steps || [];
  const body = e.kind === "expert_correction"
    ? `<p class="muted" style="margin:0">A refinement branch has no agent write-up.</p>`
    : claims.length ? claims.map((c, i) => {
      const [cls, label, why] = claimMark(c, e);
      // Each claim opens on its first sentence, the agent's full words one click away. A claim a
      // check disputes or contradicts opens in full, so the rater reads what the check refers to.
      const text = String(c.text || ""), head = firstSentence(text), full = S.fullClaims || S.openClaims.has(i) !== (cls === "hold" || cls === "stop");
      const more = head !== text ? ` <button type="button" class="linkbtn" data-act="claim-more" data-i="${i}" aria-expanded="${full}">${full ? "less" : "more"}</button>` : "";
      return `<div class="claim"><div><span class="k">${esc(c.kind || "")}</span> ${esc(full ? text : head)}${more}</div><span class="chip ${cls}">${esc(label.toUpperCase())}</span>${why ? `<div class="why">${esc(why)}</div>` : ""}</div>`;
    }).join("")
    : isAnswered(e) && (e.missing || []).includes("answer text") ? `<p class="muted" style="margin:0">The answer's own words are not in this snapshot.</p>`
    : `<p class="muted" style="margin:0">This episode wrote no answer and no claims.</p>`;
  return `<section class="panel" id="writeup"><h3>The agent's write-up ${claims.length ? `<button type="button" class="qbtn small" data-act="claims-all" aria-pressed="${Boolean(S.fullClaims)}">${S.fullClaims ? "First sentences" : "Full text"}</button>` : ""}<span class="hint" title="Some claims are checked against the run record. The default is Not checked.">claim checks use the run record</span></h3>
    <div class="body">${body}${answerFile(e)}
    <p class="muted" style="font-size:12px;margin:10px 0 0">You can still change any answer; each change is a new record.</p></div>
    ${steps.length ? `<h3><button type="button" class="qbtn" data-act="steps">${S.showSteps ? "Hide" : "Show"} ${(e.trace || []).length ? "the trace" : "every step"} (${steps.length} steps)</button><span class="hint">${(e.trace || []).length ? "what the agent said, ran and was shown · " : ""}mark any step</span></h3>` : ""}
    ${S.showSteps ? traceView(e) : ""}
  </section>`;
}

const stepText = (x) => x.kind === "refine" ? `Refine ${esc((x.phases || []).map((p) => `${p.formula || p.candidate_id || p} ${sgShort(p.space_group)}`).join(", "))} · Rwp ${fmt(x.rwp)}` : x.kind === "compaction" ? "Context compacted" : x.kind === "answer" ? "Wrote an answer" : esc(x.title);

// The agent's trace: the context the harness gave it, its task, then under each step its mark
// control, the agent's own words and every call it made there, with the command and what the
// environment returned. The fit the answer cites and the answer itself are tied to the steps that
// made them, and each residual peak to the call whose screen.py listing first held it (a text
// match, peak_sightings). "As it happened" lists every turn in recorded order. Without a recorded
// trace, the steps alone.
function traceView(e) {
  const steps = e.steps || [], turns = e.trace || [], seen = e.peak_sightings || {};
  const firstShows = {}, callAt = {};
  for (const p of peaksOf(e)) if (seen[p.id] != null) (firstShows[seen[p.id]] = firstShows[seen[p.id]] || []).push(p);
  for (const t of turns) for (const c of t.calls) callAt[c.call_index] = t.t;
  const stepAt = (i) => (steps[i] ? `step ${i + 1} · ${stepText(steps[i])}` : "");
  // only a fit the answer cites; the payload shows the lowest-Rwp fit when none is cited
  const cited = e.fit && e.fit.role === "cited by the answer" ? e.fit.run_label : null;
  const citedStep = cited == null ? -1 : steps.findIndex((x) => x.kind === "refine" && x.run_label === cited);
  const answerStep = steps.map((x) => x.kind).lastIndexOf("answer");
  const status = (code) => { const c = (e.checks || []).find((k) => k.code === code); return c ? `${code} ${c.status === "flag" ? "flag" : c.status === "pass" ? "pass" : "n/a"}` : ""; };
  const badges = (i) => [i === citedStep ? ["the answer cites this fit", status("K1"), status("K5")].filter(Boolean).join(" · ") : "", i === answerStep ? "wrote the submitted answer" : ""]
    .filter(Boolean).map((b) => `<span class="chip none">${esc(b)}</span>`).join("");
  const say = (t) => {
    const text = t.message.trim();
    if (!text) return "";
    if (t.source === "context") return `<details class="call" data-dk="ctx-${turns.indexOf(t)}"><summary>Context the harness added</summary><pre class="out">${esc(text)}</pre></details>`;
    return `<p class="say${t.source === "user" ? " told" : ""}">${t.source === "user" ? "Told the agent: " : ""}${esc(text)}</p>`;
  };
  const exit = (c) => [c.running ? "still running" : c.exit_code != null ? `exit ${c.exit_code}` : "", c.wall_s ? `${fmt(c.wall_s, 1)} s` : ""].filter(Boolean).join(" · ");
  const callView = (c, t, where = "") => {
    const head = c.tool === "write_stdin" ? "More output of the running command" : c.command.split("\n")[0].slice(0, 160) || c.tool;
    const shows = (firstShows[c.call_index] || []).map((p) => `<span class="chip peak">first shows ${fmt(p.tt, 2)}°</span>`).join("");
    const full = S.traceFull[`${e.digest}:${c.call_index}`];
    const more = c.executor_chars != null ? `<p class="muted">the tool produced ${c.executor_chars} characters; the agent was shown less of it</p>` : "";
    const body = full && !full.error
      ? `<pre class="out">${esc(full.shown)}</pre>${full.executor != null ? `<p class="muted">The tool's own output, as the runner kept it:</p><pre class="out">${esc(full.executor)}</pre>` : ""}`
      : `<pre class="out">${c.output ? esc(c.output) : '<span class="muted">(no output)</span>'}</pre>${c.clipped || c.executor_chars != null ? `<button type="button" class="qbtn small" data-act="trace-full" data-call="${c.call_index}">Full record</button>${full ? ` <span class="err">${esc(full.error)}</span>` : ""}` : ""}`;
    return `<details class="call" data-dk="call-${c.call_index}"><summary><span class="t">${clock(t)}</span>${where ? `<span class="muted">${where}</span>` : ""}<code>${esc(head)}</code><span class="muted">${esc(exit(c))}</span>${shows}</summary>
      ${c.command.includes("\n") || c.command.length > 160 ? `<pre class="cmd">${esc(c.command)}</pre>` : ""}${more}${body}</details>`;
  };
  const items = (i) => turns.flatMap((t) => [t.step === i && t.source !== "task" ? say(t) : "", ...t.calls.filter((c) => c.step === i).map((c) => callView(c, t.t))]).join("");
  const links = [];
  if (turns.length) {
    if (citedStep >= 0) links.push(`The answer cites fit <span class="mono">${esc(cited)}</span>, made at ${clock(steps[citedStep].t_start)} (step ${citedStep + 1})${answerStep >= 0 ? `; the submitted answer was written at ${clock(steps[answerStep].t)} (step ${answerStep + 1})` : ""}.`);
    for (const p of peaksOf(e)) links.push(`${fmt(p.tt, 2)}° residual peak: ${seen[p.id] != null ? `first found in the recorded text${callAt[seen[p.id]] != null ? ` at ${clock(callAt[seen[p.id]])}` : ""}` : "not found in the recorded text (only screen.py peak listings are searched)"}`);
  }
  const context = turns.filter((t) => t.source === "context" && t.step == null && t.message.trim());
  const given = context.length ? `<details class="call" data-dk="trace-context"><summary>What the harness gave the agent (${context.length})</summary>${context.map((t) => `<pre class="out">${esc(t.message.trim())}</pre>`).join("")}</details>` : "";
  const task = turns.filter((t) => t.source === "task").map((t) => `<details class="call" data-dk="trace-task"><summary>The task the agent was given</summary><pre class="out">${esc(t.message)}</pre></details>`).join("");
  const before = turns.filter((t) => t.source === "agent" && t.step == null).map(say).join("");
  const order = turns.length ? `<div class="trace-order">${[["steps", "By step"], ["time", "As it happened"]].map(([k, l]) => `<button type="button" class="qbtn small" data-act="trace-order" data-order="${k}" aria-pressed="${(k === "time") === Boolean(S.traceTime)}">${l}</button>`).join("")}</div>` : "";
  const head = links.length || given || task || before || order ? `<div class="trace-head">${order}${links.length ? `<ul class="sightings">${links.map((l) => `<li>${l}</li>`).join("")}</ul>` : ""}${given}${task}${S.traceTime ? "" : before}</div>` : "";
  if (S.traceTime && turns.length) {
    const flat = turns.filter((t) => t.source !== "task" && !(t.source === "context" && t.step == null)).map((t) => [say(t), ...t.calls.map((c) => callView(c, t.t, stepAt(c.step)))].join("")).join("");
    return `${head}<div class="turns trace-flat">${flat}</div>`;
  }
  return `${head}
    <ol class="steps trace">${steps.map((x, i) => `<li><span class="t">${clock(x.kind === "compaction" || x.kind === "answer" ? x.t : x.t_start)}</span><span class="${x.kind === "refine" ? "r" : ""}">${stepText(x)}${badges(i)}</span><span></span>${stepRef(e, x) ? `<div class="markbox-host" style="grid-column:2 / -1">${markControl(stepRef(e, x))}</div>` : ""}${turns.length ? `<div class="turns">${items(i)}</div>` : ""}</li>`).join("")}</ol>`;
}

// The first step where the analysis went wrong, as one pick (errors compound downstream). It is
// stored as step feedback "went_wrong_here" on that step, the record the step marks already use.
function firstFailingStep(e) {
  const V = view();
  const steps = (e.steps || []).map((x) => [x, stepRef(e, x)]).filter(([, ref]) => ref);
  if (!steps.length) return "";
  const marked = steps.findIndex(([, ref]) => (V.marks[stepKey(ref.attempt, ref.call_index)] || []).some((m) => m.mark === "went_wrong_here"));
  const label = (x) => `${clock(x.kind === "compaction" || x.kind === "answer" ? x.t : x.t_start)} · ${x.kind === "refine" ? `${x.run_label || "refine"}${x.rwp != null ? ` · Rwp ${fmt(x.rwp)}` : ""}` : x.kind === "answer" ? "Wrote an answer" : x.title || x.kind}`;
  return `<label class="ffs">First failing step <select data-first-fail="1" aria-label="First failing step"><option value="">not chosen</option>${steps.map(([x], i) => `<option value="${i}" ${marked === i ? "selected" : ""}>${esc(label(x))}</option>`).join("")}</select></label>`;
}
function signOff(e) {
  const V = view(), blocked = recordingBlocked();
  const items = signoffItems(e), answered = items.filter((k) => V.labels[k]).length;
  const peaks = peaksOf(e), called = peaks.filter((p) => V.peaks[p.id]).length;
  const unsupported = phasesOf(e).some((p) => (V.labels[labelKey("phase_supported", p.id)] || {}).answer === "no");
  const complete = answered === items.length && called === peaks.length;
  const signed = Boolean(V.signoff);
  const critiqueMissing = V.verdict === "would_not_sign" && !V.comment.trim();
  const canSign = V.unlocked && complete && !signed && !blocked && V.verdict && !critiqueMissing && !(V.verdict === "would_sign" && (unsupported || !isAnswered(e)));
  const analysis = ANALYSIS_ITEMS.map((item) => {
    const k = labelKey(item, null), cur = V.labels[k] && V.labels[k].answer;
    return `<div class="item" data-item-row="${item}" data-ck="${esc(k)}"><span>${esc(RUBRIC[item])}${info(item, RUBRIC_PLAIN[item])}</span><span class="ans">${seg(`data-act="answer" data-item="${item}" data-phase=""`, cur, ANSWERS, { draft: k in V.drafts ? "cannot_assess" : V.pendingNo[k] ? "no" : null, saving: V.saving[k], disabled: !V.unlocked || blocked, label: RUBRIC[item] })}${critiqueButton(V, k)}</span>${reasonBox(V, k, item)}${storedReason(V, k)}${critiqueBox(V, k)}${errLine(V, k)}</div>`;
  }).join("");
  const reason = !V.unlocked ? "Opens after the evidence stage."
    : signed ? "Your sign-off is stored."
    : !complete ? `Answer every item first: ${items.length - answered} rubric answer${items.length - answered === 1 ? "" : "s"} and ${peaks.length - called} peak call${peaks.length - called === 1 ? "" : "s"} left.`
    : V.verdict === "would_sign" && !isAnswered(e) ? "No answer to sign. Choose \"would not sign\" or \"unresolved\"."
    : V.verdict === "would_sign" && unsupported ? "A phase is marked unsupported. Choose \"would not sign\" or \"unresolved\", or label a refit."
    : !V.verdict ? "Choose a verdict."
    : critiqueMissing ? "Write a critique: what is wrong with this analysis." : "";
  const opt = ([v, l]) => `<button type="button" class="btn ghost" data-act="verdict" data-val="${v}" aria-pressed="${(signed ? V.signoff.verdict : V.verdict) === v}" ${!V.unlocked || signed || blocked ? "disabled" : ""}>${l}</button>`;
  return `<section class="panel" id="signoff"><h3>Sign-off <span class="hint"><span class="count">${answered} of ${items.length} rubric answers · ${called} of ${peaks.length} peak calls</span></span></h3>
    <div class="items">${analysis}</div>
    <div class="sign">${VERDICTS.map(opt).join("")}
      ${V.verdict && V.verdict !== "would_sign" && !signed ? firstFailingStep(e) : ""}
      <textarea data-comment="1" data-fk="comment" placeholder="${V.verdict === "would_not_sign" ? "Critique: what is wrong with this analysis (required)" : "Critique (optional)"}" ${!V.unlocked || signed ? "disabled" : ""}>${esc(V.comment)}</textarea>
      <button type="button" class="btn" data-act="sign" ${canSign && !V.saving.signoff ? "" : "disabled"}>Store sign-off</button>
      ${signed ? '<button type="button" class="btn" data-act="report" id="report-btn">Analysis report</button><button type="button" class="btn ghost" data-act="files" id="files-btn">Raw files (.zip)</button>' : ""}
      ${reason ? `<span class="reason">${esc(reason)}</span>` : ""}${errLine(V, "signoff")}</div></section>`;
}

// reveal:begin. The only code that reads run identity, sibling episodes, the reference comparison
// or other raters' labels. Its input is the /revealed response (and labels the server returns
// after the reveal), fetched only after the sign-off POST succeeded (KTD12).
// Your answers beside every other rater's latest answer, item by item, with n. A model judge is
// never shown as an expert, and an owner label is a revealed demo label, not expert calibration.
function agreementTable(e, V) {
  const who = (r) => (!r ? "rater" : r.kind === "model_judge" ? `Judge ${(r.judge && r.judge.model) || r.principal_id || ""} (model, not an expert)` : r.kind === "owner" ? `${r.principal_id || "owner"} (owner, revealed demo label)` : `${r.principal_id || "expert"} (expert)`);
  const raters = new Map();
  V.others.slice().sort(byTime).forEach((l) => {
    const id = (l.rater && (l.rater.principal_id || l.rater.kind)) || "rater";
    if (!raters.has(id)) raters.set(id, { name: who(l.rater), answers: {} });
    raters.get(id).answers[labelKey(l.item, l.phase_id)] = l.answer;
  });
  const items = signoffItems(e).filter((k) => V.labels[k] || [...raters.values()].some((r) => r.answers[k]));
  if (!items.length || !raters.size) return "";
  const name = (k) => { const [, item, phase] = k.split("|"); return phase ? `${formulaOf(e, phase)} ${item === "phase_supported" ? "supported" : "plausible"}` : item === "amounts_defensible" ? "amounts defensible" : "fit supports conclusion"; };
  const said = (a) => (a ? (ANSWERS.find(([v]) => v === a) || [a, a])[1] : "");
  const cols = [...raters.values()];
  const agree = cols.map((r) => { const both = items.filter((k) => V.labels[k] && r.answers[k] && V.labels[k].answer !== "cannot_assess" && r.answers[k] !== "cannot_assess"); return `${both.filter((k) => V.labels[k].answer === r.answers[k]).length} of ${both.length}`; });
  return `<div style="overflow-x:auto;margin-top:8px"><table class="t agree"><thead><tr><th>Item</th><th>You</th>${cols.map((r) => `<th>${esc(r.name)}</th>`).join("")}</tr></thead><tbody>
    ${items.map((k) => { const mine = V.labels[k] && V.labels[k].answer; return `<tr><td>${esc(name(k))}</td><td>${esc(said(mine))}</td>${cols.map((r) => `<td class="${mine && r.answers[k] && mine !== "cannot_assess" && r.answers[k] !== "cannot_assess" && r.answers[k] !== mine ? "differs" : ""}">${esc(said(r.answers[k]))}</td>`).join("")}</tr>`; }).join("")}
    <tr><td class="muted">Agrees with you (Can't tell excluded)</td><td></td>${agree.map((a) => `<td class="num">${a}</td>`).join("")}</tr></tbody></table></div>`;
}
// Dogfood F4: an exact match to a reference that lists only the declared precursors does not explain
// a residual peak the check still lists.
function exactNote(e, rv) {
  const m = rv.reference_match, peak = peaksOf(e).sort((a, b) => b.pct - a.pct)[0];
  if (!m || !m.phase_list_exact || !peak) return "";
  const declared = new Set(((e.brief && e.brief.precursors) || []).map((p) => normFormula(p.formula)));
  const onlyPrecursors = rv.reference && Array.isArray(rv.reference.phases) && rv.reference.phases.length && rv.reference.phases.every((p) => declared.has(normFormula(p.formula)));
  return `<p style="margin:0 0 8px" id="exact-note">${onlyPrecursors ? "The published reference lists the declared precursors only; an" : "An"} exact match does not explain the unexplained peak at ${fmt(peak.tt, 2)}° (${fmt(peak.pct, 1)}% of the strongest net peak).</p>`;
}
function revealPanel(e) {
  const V = view();
  if (!V.signoff) return "";
  const rv = V.revealed;
  if (!rv) return `<section class="panel reveal" id="reveal"><h3>After sign-off</h3><div class="body muted">${V.revealError ? `Sign-off stored. Run identity opens when you have signed every answer in this pattern's cohort, and the reference when every assigned rater has. <span class="mono" style="font-size:11.5px">(${esc(V.revealError)})</span>` : "Loading the reveal."}</div>
    <div class="sign"><button type="button" class="btn" data-act="next">Next snapshot</button></div></section>`;
  const raw = rv.identity || rv.run || null;
  const id = raw && raw.corrected_episode ? raw.corrected_episode : raw;
  const by = raw && raw.corrected_episode ? raw.by : null;
  const sibs = listOf(rv.siblings || rv.episodes || []);
  const refShown = Boolean(rv.reference_revealed) || sibs.some((r) => r.reference_match);
  const match = (m) => (m.phase_list_exact ? '<span class="chip">FORMULA COVERAGE MATCHES</span>' : `<span class="chip">COVERAGE DIFFERS</span> <span class="muted" style="font-size:11.5px">${esc([...(m.missed || []).map((x) => "uncovered " + x), ...(m.extra || []).map((x) => "unmapped " + x)].join(", "))}</span>`);
  const pending = rv.reveal && (rv.reveal.pending_raters || []).length;
  const ref = rv.reference && Array.isArray(rv.reference.phases) ? rv.reference : null;
  const refLine = ref ? `<p style="margin:0 0 8px" id="reference-list">Reference phase list: <b>${ref.phases.map((p) => esc(`${p.formula}${p.space_group ? ` ${sgShort(p.space_group)}` : ""}${p.weight_percent != null ? ` ${fmt(p.weight_percent, 1)} wt%` : ""}`)).join(", ")}</b>${ref.source ? ` <span class="muted" style="font-size:12px">(${ref.source === "custody reference_phase_coverage" ? "published reference refinement" : esc(ref.source)})</span>` : ""}</p>` : "";
  const phs = (r) => (r.phases || r.answer_phases || []).map((p) => (typeof p === "string" ? p : `${p.formula || p.candidate_id} ${sgShort(p.space_group)}`.trim())).join(" + ");
  const idLine = id ? `<p style="margin:0 0 8px">${by ? `A correction by <b>${esc(by.principal_id || by.kind || "a human")}</b> of the run: <b>` : "This run: <b>"}${esc(id.model || id.model_name || "model not recorded")}</b>${id.harness ? `, harness ${esc(id.harness)}` : ""}${id.series ? `, series ${esc(id.series)}` : ""}${id.job ? ` <span class="mono muted">${esc(id.job)}</span>` : ""}${id.ending ? `, ${esc(id.ending)}` : ""}${id.wall_s != null ? ` in <span class="num">${clock(id.wall_s)}</span>` : ""}${id.tool_calls != null ? `, ${esc(id.tool_calls)} tool calls` : ""}${id.refine_runs != null ? `, ${esc(id.refine_runs)} refinements` : ""}${id.cost_usd !== undefined ? `, cost ${id.cost_usd != null ? "$" + fmt(id.cost_usd) : "not recorded"}` : ""}.</p>` : "";
  // The triage route, present only once the server holds this rater's own sign-off on this snapshot.
  const rt = rv.route;
  const causes = rt ? (rt.checks || []).filter((c) => c.routes && c.status !== "pass") : [];
  const units = { K1: "Rwp percentage points of rise after a good Pawley fit", K2: "% of the strongest net observed peak", K3: "largest absolute a/b/c shift from the CIF (% of that CIF axis; phases at least 2 wt%)", K5: "wt% points, answer minus cited fit" };
  const why = causes.map((c) => { const n = [c.value != null ? fmt(c.value, 2) : "", c.threshold != null ? `threshold ${fmt(c.threshold, 2)}` : ""].filter(Boolean).join(", "); return `${c.code} ${String(c.status).replace("_", " ")}${n ? ` ${n}${units[c.code] ? ` (${units[c.code]})` : ""}` : ""}`; }).join("; ");
  const routeLine = rt ? `<p style="margin:0 0 8px" id="route-line">Triage ${rt.route === "expert_flagged" ? `routed this answer to an expert: ${esc(why)}` : rt.route === "expert_audit" ? "routed this answer to an expert as an audit sample; no routing check fired" : "cleared this answer: no routing check fired and it was not drawn for audit"}. <span class="muted" style="font-size:12px">Policy ${esc(rt.policy_version)}${rt.provisional ? ", provisional thresholds" : ""}.</span></p>` : "";
  const groups = new Map();
  sibs.filter((r) => phs(r)).forEach((r) => { const k = phs(r).split(" + ").sort().join(" + "); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(r); });
  const split = groups.size >= 2 ? `<p style="margin:0 0 6px">Answers on ${esc(caseShown(e))} split into ${groups.size} phase lists.</p><ul class="split">${[...groups].map(([k, rs]) => {
    const models = [...new Set(rs.map((r) => r.model))].map((m) => `${m} ×${rs.filter((r) => r.model === m).length}`).join(", ");
    const res = [...new Set(rs.map((r) => (r.residual_max_pct != null ? fmt(r.residual_max_pct, 1) + "%" : "n/a")))].join(" or ");
    return `<li><b>${esc(k)}</b>${rs.some((r) => r.this) ? ' <span style="color:var(--accent)">this run</span>' : ""}<br>${rs.length} answers (${esc(models)}), largest unexplained peak ${esc(res)}</li>`;
  }).join("")}</ul>` : "";
  const table = sibs.length ? `<div style="overflow-x:auto"><table class="t"><thead><tr><th>Episode</th><th>Model</th><th>Harness</th><th>Ending</th><th>Phases</th><th class="num">Residual</th><th class="num">Wall</th>${refShown ? "<th>Reference phase list</th>" : ""}</tr></thead><tbody>
    ${sibs.map((r) => `<tr><td class="mono" style="font-size:11.5px">${esc(r.job || String(r.episode_id || "").slice(0, 12))}${r.this ? ' <span style="color:var(--accent)">this</span>' : ""}</td><td>${esc(r.model)}</td><td>${esc(r.harness)}</td><td>${esc(r.ending)}</td><td style="font-size:12px">${esc(phs(r))}</td><td class="num">${r.residual_max_pct != null ? fmt(r.residual_max_pct, 1) + "%" : "n/a"}</td><td class="num">${r.wall_s ? clock(r.wall_s) : ""}</td>${refShown ? `<td>${r.reference_match ? match(r.reference_match) : "n/a"}</td>` : ""}</tr>`).join("")}
    </tbody></table></div>` : "";
  const known = new Set(["identity", "run", "siblings", "episodes", "reference_revealed", "signoff", "digest", "root", "schema_version", "kind", "reveal", "labels", "reference_match", "reference", "route"]);
  const rest = Object.entries(rv).filter(([k]) => !known.has(k));
  const restTable = rest.length ? `<details style="padding:0 16px 10px"><summary>Everything else the server revealed</summary><table class="t">${rest.map(([k, v]) => `<tr><td class="mono" style="font-size:11.5px">${esc(k)}</td><td class="mono" style="font-size:11.5px;white-space:pre-wrap">${esc(typeof v === "string" ? v : JSON.stringify(v, null, 1))}</td></tr>`).join("")}</table></details>` : "";
  const others = V.others.length ? `<p class="muted" style="margin:8px 0 0">Other raters' labels on this snapshot: ${V.others.length} (${esc([...new Set(V.others.map((l) => (l.rater && l.rater.kind) || "rater"))].join(", "))}).</p>${agreementTable(e, V)}` : "";
  return `<section class="panel reveal" id="reveal"><h3>After sign-off <span class="hint">Shown only because the server stored your verdict</span></h3>
    <div class="body">${idLine}${routeLine}${refLine}${rv.reference_match ? `<p style="margin:0 0 8px">This answer against it: ${match(rv.reference_match)} <span class="muted" style="font-size:12px">Diagnostic candidate mapping only. Structure identity and polymorph correctness are not assessed. Valid alternatives require expert review; this comparison decides neither scientific success nor reward.</span></p>${exactNote(e, rv)}` : ""}${others}</div>
    ${sibs.length ? `<details class="others" style="padding:0 16px 10px"><summary>Other episodes on ${esc(caseShown(e))} (${sibs.length}) and how their answers split</summary><div style="padding-top:8px">${split}</div>${table}</details>` : ""}${restTable}
    <div class="sign"><span class="muted">${refShown ? "Reference shown. Later labels here are stored as revealed." : `The reference opens when every assigned rater has signed off${pending ? ` (${pending} to go)` : ""}. Later labels are stored as revealed.`}</span>
      <button type="button" class="btn" data-act="next">Next snapshot</button></div>
  </section>`;
}
// reveal:end

// ---------------------------------------------------------------------------------------------
// the analysis report: after this rater's own sign-off, one button writes the whole analysis as a
// print-ready page (the browser saves the PDF). It is built only from what the server already
// returned to this rater: the blind payload, this rater's own records and refits, and the
// /revealed response, rendered by revealPanel. Nothing else is fetched (owner request, 18:47 UTC).
// ---------------------------------------------------------------------------------------------
const REPORT_CSS = `:root { --fg: #111; --ink-2: #333; --ink-3: #555; --ink-4: #666; --line: #ddd; --line-soft: #eee; --line-strong: #bbb;
  --obs: #111; --calc: #6b6b6b; --bgline: #8a8a8a; --accent: #0072B2; --pass: #1a7f37; --hold: #7a5c00; --stop: #b33a00; --no: #b00020; --phase: #6b4fa0; }
* { box-sizing: border-box; } body { margin: 0; background: #fff; color: var(--fg); font: 400 12.5px/1.5 "IBM Plex Sans", system-ui, sans-serif; }
.page { max-width: 1100px; margin: 0 auto; padding: 28px 32px; } h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 14px; margin: 22px 0 8px; border-bottom: 1px solid var(--line); padding-bottom: 4px; }
.meta { color: var(--ink-3); } .mono, .num { font-family: "IBM Plex Mono", ui-monospace, monospace; font-variant-numeric: tabular-nums; } .muted { color: var(--ink-3); }
table { width: 100%; border-collapse: collapse; } th, td { text-align: left; vertical-align: top; padding: 5px 8px; border-bottom: 1px solid var(--line-soft); font-size: 12px; } th { color: var(--ink-4); font-weight: 500; }
svg.plot { width: 100%; display: block; } .axis { font: 400 11px "IBM Plex Mono", monospace; fill: #555; } .axis.tickname { font-size: 12.5px; font-weight: 500; }
.sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; } .sw.obs { width: 4px; height: 4px; background: var(--obs); margin: 0 6px 0 3px; vertical-align: 2px; }
.sw.calc, .sw.diff, .sw.bg { width: 14px; height: 0; border-top: 1.5px solid var(--calc); vertical-align: 3px; } .sw.bg { border-top-style: dashed; border-top-color: var(--bgline); }
.sw.ticks { width: 12px; height: 9px; background: repeating-linear-gradient(90deg, #444 0 1.5px, transparent 1.5px 4px); } .sw.other { box-shadow: inset 0 0 0 1.5px #777; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font: 400 11px "IBM Plex Mono", monospace; color: var(--ink-3); margin: 4px 0 8px; } .legend .ctl, button { display: none !important; }
.brief { display: flex; flex-wrap: wrap; gap: 2px 18px; } .brief b { font-weight: 600; } .chip { font: 700 10px/1 "IBM Plex Mono", monospace; padding: 3px 6px; border: 1px solid #999; border-radius: 10px; white-space: nowrap; }
.chip.stop { background: #111; color: #fff; } .claim { padding: 5px 0; border-bottom: 1px solid var(--line-soft); } .claim .k { font: 500 11px "IBM Plex Mono", monospace; color: var(--ink-4); } .why { color: var(--ink-3); font-size: 11.5px; }
.panel h3 { font-size: 13px; margin: 6px 0; } .panel .body { padding: 4px 0; } .hint { font-weight: 400; color: var(--ink-4); margin-left: 8px; } details > summary { list-style: none; color: var(--ink-3); } details[open] > summary { font-weight: 500; }
.keep { break-inside: avoid; } .tools { position: sticky; top: 0; background: #fff; padding: 8px 0; border-bottom: 1px solid var(--line); margin-bottom: 12px; }
.tools .print { display: inline-block !important; padding: 7px 14px; border: 1px solid #111; border-radius: 8px; background: #111; color: #fff; font-weight: 600; cursor: pointer; }
@media print { .tools { display: none; } .page { padding: 0; max-width: none; } h2 { break-after: avoid; } @page { margin: 14mm; } }`;
// The page's own renderers, captured with every view toggle at its default and every disclosure open.
function reportPlot(e, review) {
  const keep = { phaseSel: S.phaseSel, peakSel: S.peakSel, range: S.range, yscale: S.yscale, subtractBg: S.subtractBg, phaseView: S.phaseView };
  S.phaseSel = null; S.peakSel = null; S.range = null; S.yscale = "lin"; S.subtractBg = false; S.phaseView = "overlay";
  try { return openAll(plot(review || e, false) + plotLegend(review || e)); } finally { Object.assign(S, keep); }
}
const openAll = (html) => html.replace(/<details(?![^>]*\bopen\b)/g, "<details open").replace(/<button[\s\S]*?<\/button>/g, "").replace(/<form[\s\S]*?<\/form>/g, "");
// On paper the dark-page palette's orange, sky blue and yellow fall under 3:1; the research brief's
// light-background variants of the same hues replace them (scientific-interface.md, phase color spec).
const PAPER = { "#E69F00": "#C38700", "#56B4E9": "#4A9BC8", "#F0E442": "#9E962C" };
function answerText(V, k) {
  const l = V.labels[k];
  if (!l) return '<span class="muted">not answered</span>';
  const said = (ANSWERS.find(([v]) => v === l.answer) || [l.answer, l.answer])[1];
  return `<b>${esc(said)}</b>${l.reason ? `<div class="why">Reason: ${esc(l.reason)}</div>` : ""}${l.note ? `<div class="why">Critique: ${esc(l.note)}</div>` : ""}`;
}
// How the server recorded this rater's sign-off (CR21): kind and exposure, so a printed owner
// record never reads as an expert's blind judgment.
function provenance(rec) {
  if (!rec || !rec.rater) return "kind and exposure not returned";
  const kind = rec.rater.kind, exposure = rec.exposure || "exposure not returned";
  if (kind === "owner") return `owner, ${exposure}: a ${exposure === "revealed" ? "revealed " : ""}demonstration label, not expert calibration`;
  if (kind === "expert") return `expert, ${exposure}${exposure === "revealed" ? ": stored as revealed, not a blind label" : ""}`;
  if (kind === "model_judge") return "model judge, not an expert";
  return `${kind}, ${exposure}`;
}
function analysisReport(e) {
  const V = view();
  if (!V.signoff) return "";
  const own = V.revealed && V.revealed.signoff;
  const who = (own && own.rater && own.rater.principal_id) || S.me || "this rater";
  const f = e.fit || {}, ph = phasesOf(e), cited = citedOf(e);
  const verdict = (VERDICTS.find(([v]) => v === V.signoff.verdict) || [V.signoff.verdict, V.signoff.verdict])[1];
  const comment = (V.revealed && V.revealed.signoff && V.revealed.signoff.comment) || V.comment || "";
  const phases = ph.map((p) => `<tr><td>${swatch(p.id)}<b>${esc(p.formula || p.id)}</b> <span class="mono">${esc(sgShort(p.sg))}</span><div class="mono muted">${esc(p.id)}${p.reported && p.cif.formula && p.cif.formula !== p.formula ? ` · CIF ${esc(p.cif.formula)}` : ""}</div></td>
    <td class="num">${p.wt != null ? fmt(p.wt) : "n/a"}${p.esd != null ? ` ± ${fmt(p.esd)}` : ""}</td><td class="num">${p.shift != null ? fmt(p.shift) + "%" : "n/a"}</td>
    <td>${answerText(V, labelKey("phase_supported", p.id))}</td><td>${answerText(V, labelKey("phase_plausible", p.id))}</td></tr>`).join("");
  const causes = Object.fromEntries(PEAK_CAUSES);
  const peaks = peaksOf(e).map((p) => `<tr><td class="num">${fmt(p.tt, 2)}°</td><td class="num">${fmt(p.pct, 1)}%</td><td>${V.peaks[p.id] ? `<b>${esc(causes[V.peaks[p.id].cause] || V.peaks[p.id].cause)}</b>${V.peaks[p.id].note ? `<div class="why">${esc(V.peaks[p.id].note)}</div>` : ""}` : '<span class="muted">not called</span>'}</td></tr>`).join("");
  const checks = (e.checks || []).map((c) => checkView(c, e)).map((v, i) => [e.checks[i], v]).map(([c, v]) => `<tr><td>${esc(c.code || "")}</td><td>${esc(v.name)}</td><td>${esc(v.label)}</td><td class="why">${esc(c.detail)}</td></tr>`).join("");
  const refits = V.refits.filter((r) => r.child).map((r) => {
    const c = r.child;
    return `<div class="keep"><h3>${esc(editText(e, r.edit))}: child attempt <span class="mono">${esc(String(c.digest).slice(0, 12))}</span></h3>
      <p>Rwp ${fmt(c.rwp)}% against the answer's ${fmt(cited.rwp)}%${c.stage ? `, stage ${esc(c.stage)}` : ""}${r.elapsed != null ? `, ${clock(r.elapsed)} on BGMN` : ""}. Phases: ${c.phases.map((x) => `${swatch(x)}${esc(formulaOf(e, x))} <span class="mono muted">${esc(x)}</span>`).join(", ")}.${r.rationale ? ` Why: ${esc(r.rationale)}.` : ""}${r.snapshot ? ` Frozen as expert correction <span class="mono">${esc(String(r.snapshot).slice(0, 12))}</span>.` : ""}</p>
      ${c.review && c.review.fit ? reportPlot(e, c.review) : ""}</div>`;
  }).join("") || '<p class="muted">No refit in this session.</p>';
  const claims = claimsOf(e).map((c) => { const [, label, why] = claimMark(c, e); return `<div class="claim"><span class="k">${esc(c.kind || "")}</span> ${esc(c.text)} <span class="chip">${esc(label.toUpperCase())}</span>${why ? `<div class="why">${esc(why)}</div>` : ""}</div>`; }).join("") || '<p class="muted">No claims in this snapshot.</p>';
  const firstFail = (e.steps || []).map((x) => [x, stepRef(e, x)]).find(([, ref]) => ref && (V.marks[stepKey(ref.attempt, ref.call_index)] || []).some((m) => m.mark === "went_wrong_here"));
  const analysis = ANALYSIS_ITEMS.map((item) => `<tr><td>${esc(RUBRIC[item])}</td><td>${answerText(V, labelKey(item, null))}</td></tr>`).join("");
  const when = new Date().toISOString().replace("T", " ").slice(0, 16) + " UTC";
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhaseEval report · ${esc(caseShown(e))} · ${esc(String(e.digest).slice(0, 12))}</title><style>${REPORT_CSS}</style></head><body><div class="page">
<div class="tools"><button type="button" class="print" onclick="window.print()">Print or save as PDF</button></div>
<h1>PhaseEval analysis report</h1>
<div class="meta">${esc(caseShown(e))} · ${esc(KIND_TEXT[e.kind] || "agent answer")} · snapshot <span class="mono">${esc(String(e.digest).slice(0, 12))}</span> · rater ${esc(who)} (${esc(provenance(own))}) · generated ${when}</div>
<h2>Sample</h2>${openAll(agentLine(e))}<div class="brief">${briefBar(e)}</div>
<h2>Cited fit</h2><div class="keep"><p>${esc(f.stage || e.stage || "")} · Rwp ${fmt(f.rwp ?? e.rwp_percent)}% · GoF ${fmt(f.gof ?? e.gof)}${cited.label ? ` · cited run <span class="mono">${esc(cited.label)}</span>` : ""} · ${ph.map((p) => `${swatch(p.id)}${esc(p.formula || p.id)}${p.wt != null ? ` ${fmt(p.wt, 1)} wt%` : ""}`).join(" · ")}</p>${reportPlot(e)}</div>
<h2>Phases and your answers</h2><table><thead><tr><th>Phase · CIF id</th><th class="num">wt% <span class="muted">modeled crystalline, ± formal esd</span></th><th class="num">Cell shift</th><th>${esc(RUBRIC.phase_supported)}</th><th>${esc(RUBRIC.phase_plausible)}</th></tr></thead><tbody>${phases}</tbody></table>
<h2>Unexplained peaks and your calls</h2>${peaks ? `<table><thead><tr><th>2θ</th><th>Height, % of strongest net peak</th><th>Your call</th></tr></thead><tbody>${peaks}</tbody></table>` : '<p class="muted">The residual check lists none.</p>'}
<h2>Checks</h2><table><thead><tr><th>Code</th><th>Check</th><th>Status</th><th>Detail</th></tr></thead><tbody>${checks}</tbody></table>
<h2>Chemistry</h2>${openAll(chemistryPanel(e))}
<h2>Refits</h2>${refits}
<h2>The agent's write-up</h2>${claims}
<h2>Sign-off</h2><table><tbody>${analysis}<tr><td>Verdict</td><td><b>${esc(verdict)}</b></td></tr><tr><td>Recorded as</td><td>${esc(who)}, ${esc(provenance(own))}${own && own.created_at_utc ? ` · ${esc(String(own.created_at_utc).slice(0, 16).replace("T", " "))} UTC` : ""}</td></tr><tr><td>Critique</td><td>${comment ? esc(comment) : '<span class="muted">none written</span>'}</td></tr>${firstFail ? `<tr><td>First failing step</td><td>${clock(firstFail[0].t_start ?? firstFail[0].t)} · ${esc(firstFail[0].run_label || firstFail[0].title || firstFail[0].kind)}</td></tr>` : ""}</tbody></table>
<h2>After sign-off</h2>${openAll(revealPanel(e)) || '<p class="muted">Nothing revealed.</p>'}
<p class="muted" style="margin-top:18px">Built in the browser from the records the server returned to this rater after their sign-off. It shows nothing the review page does not.</p>
</div></body></html>`.replace(/#E69F00|#56B4E9|#F0E442/g, (c) => PAPER[c]);
}
// The pattern, CIFs and the cited fit's BGMN files as a zip, from the gated files route.
async function downloadFiles() {
  const e = S.ep;
  try {
    const blob = await call("files", { digest: e.digest }, { raw: true });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = `phaseeval-${String(e.digest).slice(0, 12)}.zip`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) { status(`No files: ${err.message}`, true); }
}
function openReport() {
  const html = analysisReport(S.ep);
  if (!html) return;
  const w = window.open("", "_blank");
  if (!w) { status("The browser blocked the report window. Allow pop-ups for this page.", true); return; }
  w.document.open(); w.document.write(html); w.document.close();
  // Dogfood F7: the same page as a file for the rater's records.
  const tools = w.document.querySelector(".tools");
  if (tools) {
    const a = w.document.createElement("a");
    a.href = URL.createObjectURL(new Blob([html], { type: "text/html" }));
    a.download = `phaseeval-report-${String(S.ep.digest).slice(0, 12)}.html`;
    a.textContent = "Save as HTML"; a.className = "print"; a.style.marginLeft = "8px"; a.style.textDecoration = "none";
    tools.appendChild(a);
  }
}

function consentPanel() {
  if (!S.consentOpen && (S.permission === undefined || (S.permission && S.permission.participation_and_storage))) return "";
  return `<section class="panel consent" id="consent" style="margin-top:14px"><h3>Before your labels are stored</h3>
    <form class="body" id="consent-form">
      <p class="muted" style="margin:0 0 8px">Each choice is separate and starts unchecked. Withdrawing later removes your records from every later export.</p>
      ${PERMISSIONS.map(([k, text]) => `<label><input type="checkbox" name="${k}"> <span>${esc(text)}</span></label>`).join("")}
      <button type="submit" class="btn" style="margin-top:8px">Record my choices</button>${S.consentOpen ? ' <button type="button" class="btn ghost" data-act="consent-close" style="margin-top:8px">Close</button>' : ""}
    </form></section>`;
}

// A reduced brief (known-truth controls in the queue) shows no case id: the id would tell a control
// from an agent attempt. The store keeps the id; the page names the sample "withheld".
const caseShown = (e) => ((e && e.brief) || {}).presentation === "reduced" ? "sample withheld" : (e && e.case_id) || "";

function briefBar(e) {
  const b = e.brief || {}, acq = b.acquisition || {};
  const proc = (b.processing || []).map((p) => {
    const bits = [p.temperature_c != null ? `${fmt(p.temperature_c, 0)} °C` : "", p.duration_min != null ? `for ${fmt(p.duration_min, 0)} min` : "", p.atmosphere ? `in ${p.atmosphere}` : "", p.furnace ? `furnace ${p.furnace}` : ""].filter(Boolean);
    const other = Object.entries(p.other || {}).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`);
    return `<b>${esc(p.action || p.operation || "step")}</b>${bits.length || other.length ? ` (${esc([...bits, ...other].join(", "))})` : ""}`;
  });
  const precursors = (b.precursors || []).map((p) => p.formula + (p.mass_g != null ? ` ${fmt(p.mass_g, 3)} g` : "")).join(", ");
  return `<span><b>${esc(b.presentation === "reduced" ? caseShown(e) : e.case_id || b.case_id)}</b> ${esc(b.specimen || "")}</span>
    <span>Precursors <b>${esc(precursors || "none declared")}</b>${b.precursor_amounts_note ? ` <span class="muted">(amounts ${esc(b.precursor_amounts_note)})</span>` : ""}</span>
    ${b.declared_target && b.declared_target.formula ? `<span>Target <b>${esc(b.declared_target.formula)}</b></span>` : ""}
    <span>λ₁ <b class="num">${esc(acq.wavelength_angstrom ?? "not recorded")} Å</b>${acq.kalpha2_wavelength_angstrom != null ? ` · λ₂ <b class="num">${esc(acq.kalpha2_wavelength_angstrom)} Å</b>` : ""}${acq.instrument ? ` ${esc(acq.instrument)}` : ""}</span>
    <span>Profile <b>${esc(b.instrument_profile || "")}</b>${b.profile_caveat ? ` <span class="caveat" title="No calibrated instrument profile for this scan.${b.quantitative_claims && /restricted/.test(b.quantitative_claims) ? " Weight fractions carry this caveat." : ""}">stand-in${b.quantitative_claims && /restricted/.test(b.quantitative_claims) ? ", wt% approximate" : ""}</span>` : ""}</span>
    <span>Processing ${proc.length ? proc.join(" → ") : '<span class="muted">none recorded</span>'}</span>
    ${(e.missing || []).length ? `<span class="muted" title="${esc(e.missing.join(", "))}">${e.missing.length} field${e.missing.length === 1 ? "" : "s"} not recorded</span>` : ""}`;
}

function eventLabel(event) {
  const n = event.ref.turn_index + 1;
  if (event.kind === "message") return `Turn ${n} · ${event.turn.source || "message"}`;
  return `Turn ${n} · call ${event.ref.call_index} · ${event.call.tool || "tool"}`;
}
function callResult(call) {
  return call.output ?? call.result ?? call.shown ?? call.content ?? "";
}
function methodEventBody(event, events=[]) {
  if (!event) return '<p class="muted">Select a recorded event.</p>';
  const rationale = event.kind === "call" && event.turn.message ? `<details class="method-block"><summary>Agent statement accompanying this action</summary><div class="method-prose">${methodProse(event.turn.message)}</div></details>` : "";
  if (event.kind === "message") return `<div class="method-block"><span>${esc(eventLabel(event))}</span><div class="method-prose">${methodProse(event.text)}</div><details><summary>Exact recorded text</summary><pre>${esc(event.text)}</pre></details></div>`;
  const action = event.call.command || event.call.input || event.call.arguments || event.call.tool || "(action not recorded)";
  const result = callResult(event.call);
  const returned=event.turn.source==='agent' && event.call.event_id && events.find(e=>e.turn.source==='tool' && e.call?.event_id===event.call.event_id && e.ref.turn_index>event.ref.turn_index);
  const linked=returned?`<button class="qbtn" data-act="method-event" data-ref="${esc(refKey(returned.ref))}">Open returned observation</button><p class="muted">The observation arrived after this action. Its original event remains the citation target.</p>`:'';
  const full=!GIWAXS && (event.call.clipped || event.call.executor_chars!=null)?`<button class="qbtn" data-act="trace-full" data-call="${event.call.call_index}">Load full recorded tool output</button>`:'';
  const loaded=S.ep && S.traceFull[`${S.ep.digest}:${event.call.call_index}`];
  const resultText=loaded && !loaded.error?loaded.shown:typeof result==='string'?result:JSON.stringify(result,null,2);
  return `${rationale}<div class="method-block"><span>${esc(eventLabel(event))}</span><h4>${esc(methodToolName(event.call))}</h4><p>${esc(methodActionDescription(event.call))}</p><details><summary>Recorded inputs</summary><pre>${esc(typeof action === "string" ? action : JSON.stringify(action, null, 2))}</pre></details></div><div class="method-block"><span>Result shown</span>${linked || `<pre>${resultText === "" ? '<span class="muted">(no shown result recorded)</span>' : recordedPeakText(resultText)}</pre>${full}${loaded?.error?`<p class="err">${esc(loaded.error)}</p>`:''}`}</div>`;
}
function methodPrefix(trace, selected) {
  if (!selected) return "";
  const turns = (trace || []).slice(0, selected.ref.turn_index);
  if (!turns.length) return '<p class="muted">No earlier turns.</p>';
  return turns.map((turn, i) => `<details class="prefix-turn" ${i === turns.length - 1 ? "open" : ""}><summary>Turn ${i + 1} · ${esc(turn.source || "message")} ${(turn.calls || []).map(c => esc(c.tool)).join(", ")}</summary>${turn.message ? `<pre>${esc(turn.message)}</pre>` : ""}${(turn.calls || []).map((call) => `<div class="prefix-call"><span>${esc(call.tool || "tool")} · call ${esc(call.call_index)}</span><pre>${esc(callResult(call) || "(no shown result recorded)")}</pre></div>`).join("")}</details>`).join("");
}
function methodDraftError(M) {
  const d = M.draft;
  if (!d.verdict) return "Choose Pass, Fail, or Defer.";
  if (!d.note.trim()) return "Explain the verdict in the note.";
  if (d.verdict === "fail" && !d.earliest_error) return "Fail needs an earliest error.";
  if ((d.verdict === "pass" || d.verdict === "fail") && !d.evidence.length) return `${d.verdict === "pass" ? "Pass" : "Fail"} needs evidence.`;
  if (d.earliest_error && d.evidence.some((x) => x.turn_index >= d.earliest_error.turn_index)) return "Prior evidence must precede the earliest error. Uncheck later selections; cite the faulty step with Earliest error.";
  if (d.verdict === "pass" && d.earliest_error && d.repair_status !== "repaired") return "Pass with an earlier error requires an observed repair.";
  if (!d.earliest_error && (d.observed_repair || d.repair_status !== "not_applicable")) return "Repair fields require an earliest error.";
  if (d.earliest_error && d.repair_status === "not_applicable") return "Choose the repair status.";
  if ((d.repair_status === "repaired") !== Boolean(d.observed_repair)) return "Repaired requires an observed later repair, and other statuses cannot cite one.";
  return "";
}
function giwaxsProfile(data, fullRange=false) {
  const p=data.profile, xs=p.x, ys=p.intensity, counts=p.covered_count, usable=p.usable;
  const values=ys.filter((_,i)=>usable[i]), ymin=Math.min(0,...values), ymax=Math.max(1,...values);
  const supported=xs.filter((_,i)=>usable[i]), x0=fullRange || !supported.length ? xs[0] : supported[0], x1=fullRange || !supported.length ? xs[xs.length-1] : supported[supported.length-1];
  const X=x=>70+(x-x0)/(x1-x0 || 1)*820;
  const Y=y=>30+(ymax-y)/(ymax-ymin || 1)*220;
  const maxCount=Math.max(1,...counts), points=[];
  for(let i=0;i<xs.length;i++) if(usable[i]) points.push(`${i && usable[i-1] ? 'L' : 'M'}${X(xs[i]).toFixed(2)},${Y(ys[i]).toFixed(2)}`);
  return `<svg class="plot" viewBox="0 0 940 390" role="img" aria-label="Native GIWAXS profile with gaps and contributing-cell counts"><path d="${points.join(' ')}" fill="none" stroke="var(--gi-a)" stroke-width="1.4"/><path d="M70,250 H890 M70,355 H890" stroke="var(--line-strong)"/>
    ${counts.map((n,i)=>usable[i] ? `<path d="M${X(xs[i])},355 v-${n/maxCount*65}" stroke="var(--gi-c)"/>` : '').join('')}
    <g fill="currentColor" font-size="12"><text x="8" y="30">${fmt(ymax)}</text><text x="8" y="250">${fmt(ymin)}</text><text x="70" y="275">Recorded intensity · gaps are unusable</text><text x="70" y="300">Contributing cells (max ${maxCount})</text><text x="70" y="380">${fmt(x0,3)}</text><text x="850" y="380">${fmt(x1,3)}</text><text x="380" y="380">${esc(data.summary.coordinate.axis)} · ${esc(data.summary.coordinate.definition)} · nm⁻¹</text></g></svg><p>${fullRange ? 'Full native coordinate range' : 'Usable support interval'} · ${supported.length} of ${xs.length} native bins usable. Gaps remain visible; no smoothing or peak fitting.</p>`;
}
function giwaxsBranch(e) {
  const branch=(view(e.digest).giCorrections || []).find(r=>r.digest===view(e.digest).giBranch);
  return branch?.evidence ? {...e, artifacts:branch.evidence.artifacts, files:{...e.files,...Object.fromEntries(Object.entries(branch.evidence.files).map(([k,v])=>['evidence:'+k,v]))}} : e;
}
function giwaxsComparison(data) {
  const profiles=data.profiles, usable=profiles.flatMap(p=>p.profile.x.map((x,i)=>p.profile.usable[i]?[x,p.profile.intensity[i]]:null).filter(Boolean));
  if(!usable.length) return '<p>No supported profile bins to plot.</p>';
  const x0=Math.min(...usable.map(v=>v[0])),x1=Math.max(...usable.map(v=>v[0])),y0=Math.min(0,...usable.map(v=>v[1])),y1=Math.max(1,...usable.map(v=>v[1]));
  const X=x=>70+(x-x0)/(x1-x0 || 1)*820,Y=y=>30+(y1-y)/(y1-y0 || 1)*270,colors=['var(--gi-a)','var(--gi-b)'];
  return `<svg class="plot" viewBox="0 0 940 365" role="img" aria-label="Native GIWAXS profile comparison on shared axes">${profiles.map((row,n)=>{const p=row.profile,points=[];for(let i=0;i<p.x.length;i++)if(p.usable[i])points.push(`${i&&p.usable[i-1]?'L':'M'}${X(p.x[i])},${Y(p.intensity[i])}`);return `<path d="${points.join(' ')}" fill="none" stroke="${colors[n%2]}" stroke-width="1.5"/>`;}).join('')}<g fill="currentColor" font-size="12"><text x="8" y="30">${fmt(y1)}</text><text x="8" y="300">${fmt(y0)}</text><text x="70" y="330">${fmt(x0,3)}</text><text x="840" y="330">${fmt(x1,3)}</text><text x="310" y="355">${esc(data.coordinate.axis)} · ${esc(data.coordinate.definition)} · nm⁻¹</text></g></svg><p>${profiles.map((p,i)=>`<span style="color:${colors[i%2]}">${esc(p.handle)}</span>`).join(' · ')}. Shared axes; measured zeros and gaps retained.</p><table class="t"><tbody>${Object.entries(data.comparison).filter(([k])=>k!=='common_left_indexes').map(([k,v])=>`<tr><th>${esc(k.replaceAll('_',' '))}</th><td>${esc(typeof v==='object'?JSON.stringify(v):v)}</td></tr>`).join('')}</tbody></table>`;
}
// Reader labels for bound evidence keys. Each button keeps the exact key in its title.
const GI_LABEL = { raw: "Detector image", mask: "Detector mask", geometry: "Calibration", context: "Context file", map: "Reciprocal map", profile: "Profile", comparison: "Comparison" };
function giwaxsLabel(key, artifacts = {}) {
  const k=String(key).replace(/^evidence:/,''), [kind,...rest]=k.split(':'), name=rest.join(':'), base=GI_LABEL[kind];
  if(!base) return k;
  const axis=kind==='profile' && artifacts[k]?.coordinate?.axis;
  return `${axis ? axis+' profile' : base}${name ? ' · '+name : ''}`;
}
// Display numbers: integers stay exact; other values show 4 significant digits. exact() keeps every digit.
const gnum=(x)=>{const v=Number(x);if(x==null||!Number.isFinite(v))return 'n/a';if(Number.isInteger(v))return v.toLocaleString('en-US');const a=Math.abs(v);return a>=1e6||a<1e-2?v.toExponential(2):v.toLocaleString('en-US',{maximumSignificantDigits:4});};
const exact=(x)=>{const v=Number(x);return x==null||!Number.isFinite(v)?'n/a':v.toLocaleString('en-US',{maximumFractionDigits:20});};
// pygix sample orientation (phaseeval.giwaxs.ORIENTATION) at zero sample tilt, for a raw array shown
// with row 0 at the top. A nonzero tilt rotates these axes. The directions describe the software
// convention, not verified physical mounting.
const GI_ORIENTATION = { 1: "horizontal plane, +qz downward", 2: "vertical plane, +qz leftward", 3: "horizontal plane, +qz upward", 4: "vertical plane, +qz rightward" };
const GI_ORIENTATION_SCOPE = "pygix convention at zero sample tilt, for the raw detector image with row 0 at the top, not verified physical mounting";
// Sample and measurement facts from the frozen case record, verbatim. Sample, instrument and the
// unknowns stay visible; acquisition, coordinates and source open on demand. Nothing is inferred.
function giwaxsContext(e) {
  const c=e.case;
  if(!c) return '';
  const a=c.acquisition || {}, ctx=c.context || {}, lead=['sample','instrument'], later=['source_scope','paper_doi'];
  const named={sample:'Sample',instrument:'Instrument',coordinates:'Coordinates',notebook:'Deposited notebook'};
  const rows=[...['coordinates','notebook'].filter(k=>ctx[k]).map(k=>[named[k],ctx[k]]),
    ...Object.entries(ctx).filter(([k])=>!(k in named) && !later.includes(k)).map(([k,v])=>[k.replaceAll('_',' '),v]),
    ['Incidence angle', a.incident_angle==null ? 'Not recorded' : `${exact(a.incident_angle)}°`],
    ['Sample orientation', a.sample_orientation==null ? 'Not recorded' : `${a.sample_orientation}${GI_ORIENTATION[a.sample_orientation] ? ` · ${GI_ORIENTATION[a.sample_orientation]} (${GI_ORIENTATION_SCOPE})` : ''}`],
    ['Tilt angle', a.tilt_angle==null ? 'Not recorded' : `${exact(a.tilt_angle)}°`]];
  const s=c.source || {}, unknowns=c.unknowns || [], shown=lead.filter(k=>ctx[k]);
  return `<div class="gi-context">${shown.length ? `<p>${shown.map(k=>`<b>${named[k]}</b> ${esc(ctx[k])}`).join(' · ')}</p>` : ''}${unknowns.length ? `<p class="gi-unknown"><b>Not known:</b> ${unknowns.map(esc).join(' ')}</p>` : ''}${giwaxsCalibrationLine(e)}
    <details data-dk="gi-case"><summary>Acquisition, coordinates and source</summary><dl class="kv">${rows.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}<dt>Source</dt><dd>${esc([s.attribution,s.license,s.doi && 'DOI '+s.doi].filter(Boolean).join(' · '))}</dd>${later.filter(k=>ctx[k]).map(k=>`<dt>${esc(k.replaceAll('_',' '))}</dt><dd>${esc(ctx[k])}</dd>`).join('')}<dt>Files</dt><dd class="mono">${esc([c.raw?.file,c.geometry?.file,c.mask?.file].filter(Boolean).join(' · '))}</dd></dl><pre>${esc(JSON.stringify(c,null,2))}</pre></details></div>`;
}
// Calibration audit (review.calibration_audit): an automated diagnostic of the original acquisition
// calibration, added after the trajectory and never available to the agent. Its text is shown
// verbatim. This page adds no verdict, score or approval.
const GI_CALIBRATION = "review:calibration";
const GI_CHECK = { PASS: "Pass", FAIL: "Fail", MISSING_EVIDENCE: "Missing evidence", NOT_RUN: "Not run", NOT_APPLICABLE: "Not applicable" };
const giwaxsSettled = (c) => c.status === "PASS" || c.status === "NOT_APPLICABLE";
function giwaxsCalibrationLine(original) {
  const audit=original.calibration_audit, checks=Array.isArray(audit?.report?.checks) ? audit.report.checks : [];
  if(!audit) return '<p class="gi-unknown"><b>Calibration not checked.</b></p>';
  const open=checks.filter(c=>!giwaxsSettled(c)).length;
  return `<p class="gi-unknown"><b>Calibration:</b> ${open ? `${open} of ${checks.length} automated checks unresolved` : `no unresolved items in ${checks.length} automated checks`} for the original acquisition, added after this trajectory. <button class="qbtn small" data-act="giwaxs-file" data-file="${GI_CALIBRATION}" aria-pressed="${view().giwaxsFile===GI_CALIBRATION}">Calibration checks</button></p>`;
}
function giwaxsCalibration(audit, branch, original) {
  const r=audit.report || {}, checks=Array.isArray(r.checks) ? r.checks : [], open=checks.filter(c=>!giwaxsSettled(c)), settled=checks.filter(giwaxsSettled);
  const item=(c,group)=>`<div><p><b>${esc(c.title || c.id)}</b> · ${esc(GI_CHECK[c.status] || c.status)}</p>${c.observed ? `<p>${esc(c.observed)}</p>` : ''}${c.next_step ? `<p><b>Evidence needed:</b> ${esc(c.next_step)}</p>` : ''}${(c.evidence || []).length ? `<details data-dk="gi-cal-${group}-${esc(c.id)}"><summary>Report evidence · ${c.evidence.length}</summary><ul>${c.evidence.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}</div>`;
  const rows=(o,f)=>Object.entries(o || {}).map(f).join('');
  return `<p class="gi-caption"><b>Calibration checks</b> · Automated check · added after this trajectory</p>
    <p class="gi-note">Applies to the original acquisition calibration, not to alternative geometry in a correction branch.${branch ? ' The selected correction branch does not change it.' : ''} The agent did not have this report.</p>
    <div class="row"><button class="qbtn" data-act="giwaxs-download">Download report</button></div>
    ${r.summary ? `<p>${esc(r.summary)}</p>` : ''}<dl class="kv"><dt>Record</dt><dd>${esc([r.provenance==='automated_diagnostic' ? 'Automated diagnostic' : r.provenance, r.author, r.created_at_utc].filter(Boolean).join(' · '))}</dd></dl>
    ${original && audit.sha256 ? giwaxsSourceReview(audit, original, open.length) : ''}
    <h4>Unresolved · ${open.length}</h4>${open.map(c=>item(c,'open')).join('') || '<p>None in this report.</p>'}
    <details data-dk="gi-cal-settled"><summary>Passed and not applicable · ${settled.length}</summary>${settled.map(c=>item(c,'settled')).join('') || '<p>None.</p>'}</details>
    <details data-dk="gi-cal-sources"><summary>Sources, inputs and hashes</summary><dl class="kv"><dt>Report</dt><dd class="mono">${esc(audit.file)} · ${esc(audit.sha256)}</dd><dt>Packet</dt><dd class="mono">${esc(r.packet_sha256)}</dd>${rows(r.inputs,([k,v])=>`<dt>${esc(k)}</dt><dd class="mono">${esc(v)}</dd>`)}${rows(r.sources,([k,v])=>`<dt>${esc(k)}</dt><dd class="mono">${esc(v?.file)} · ${esc(v?.sha256)} <button class="qbtn small" data-act="gi-src-download" data-source="${esc(k)}">Download</button></dd>`)}</dl></details>`;
}
// Source review (calibration-review route): the owner's scoped decision on the report shown above,
// bound to its exact hash. A decision on another report is history, never this report's decision.
// No choice is preselected, and the decision is separate from the automated checks and method review.
const GI_SOURCE_SAVED = { accept_reproduction: "Source reproduction accepted; evals and training remain on hold.", request_changes: "Changes requested.", cannot_assess: "Cannot assess." };
// The draft belongs to one report. A changed report keeps the note but clears the choice and scope.
function giwaxsCalibrationDraft(V, sha) {
  if(V.giCal?.audit_sha256!==sha) V.giCal={audit_sha256:sha, decision:'', reviewed_scope:false, note:V.giCal?.note || ''};
  return V.giCal;
}
function giwaxsSourceReview(audit, original, open) {
  const V=view(original.digest), sha=audit.sha256, d=giwaxsCalibrationDraft(V,sha), pending=V.giCalPending;
  const reviews=Array.isArray(original.calibration_reviews) ? original.calibration_reviews : [], current=reviews.filter(r=>r.audit_sha256===sha).at(-1), earlier=reviews.filter(r=>r!==current).reverse();
  const stale=V.giCalStale || (original.calibration_audit?.sha256!==sha ? 'The report changed after this page loaded.' : '');
  const row=r=>`<li>${r.audit_sha256===sha ? 'This report, superseded' : `Older report ${esc(String(r.audit_sha256).slice(0,12))}`} · ${esc(GI_SOURCE_SAVED[r.decision] || r.decision)} · ${esc(r.created_at_utc)}<br>${esc(r.note)}</li>`;
  const radio=(value,text)=>`<label><input type="radio" name="gi-src-decision" data-gi-cal="decision" value="${value}" ${d.decision===value?'checked':''}> ${text}</label>`;
  return `<div class="gi-workform" id="gi-source-review"><h4>Source review</h4>
    <p>Accepting records the deposited raw data and supplied geometry as source assumptions for method review. It does not establish calibration accuracy or a material interpretation, and it does not permit evals or training. Mask alternatives stay documented differences in the report, not an identical notebook reproduction.</p>
    ${open ? `<p class="gi-unknown"><b>Unresolved automated checks: ${open}.</b> This decision leaves them open.</p>` : ''}
    ${current ? `<p><b>Saved for this report:</b> ${esc(GI_SOURCE_SAVED[current.decision] || current.decision)}</p><p>${esc(current.note)}</p><p class="gi-note">${esc(current.principal_id)} · ${esc(current.created_at_utc)}</p>` : '<p><b>No decision for this report.</b></p>'}
    ${earlier.length ? `<details data-dk="gi-src-history"><summary>Earlier decisions · ${earlier.length}</summary><ul>${earlier.map(row).join('')}</ul></details>` : ''}
    ${stale ? `<p class="err">${esc(stale)} Reload it before deciding.</p><button class="qbtn" data-act="gi-src-reload">Reload report</button>` : ''}
    <fieldset ${pending || V.giCalBusy ? 'disabled' : ''}><legend>Decision</legend>${radio('accept_reproduction','Accept source reproduction')}${radio('request_changes','Request changes')}${radio('cannot_assess','Cannot assess')}
    <label><input type="checkbox" data-gi-cal="reviewed_scope" ${d.reviewed_scope===true?'checked':''}> I reviewed the source evidence and this scope. <span class="gi-note">Required to accept.</span></label>
    <label>Note (required)<textarea aria-label="Source-review note" data-gi-cal="note" data-fk="gi-src-note" maxlength="4000">${esc(d.note)}</textarea></label></fieldset>
    <div class="row"><button class="btn" data-act="gi-src-save" ${V.giCalBusy || (stale && !pending) ? 'disabled' : ''}>${pending ? 'Retry pending decision' : 'Save source review'}</button><button class="qbtn" data-act="gi-src-export">Download source-review record</button></div>
    ${V.giCalBusy ? '<p role="status">Saving…</p>' : pending && !V.giCalError ? '<p class="err">Not saved. Retry sends the same decision, note and timing.</p>' : ''}${V.giCalError ? `<p class="err">${esc(V.giCalError)}</p>` : ''}</div>`;
}
// The report on screen: the one read for display, else the one the review payload carried.
const giwaxsVisibleAudit=(V,e)=>(V.giwaxsFile===GI_CALIBRATION && V.giwaxsData?.calibration_audit) || e.calibration_audit;
// What the displayed file is, in one line: measured detector pixels versus a reduction to q.
function giwaxsWhat(key, data, fromPacket) {
  const k=String(key).replace(/^evidence:/,''), kind=k.split(':')[0], file=esc(String(data.file || '').split('/').pop()), who=fromPacket ? 'Agent' : 'Correction';
  if(kind==='raw') return `${file} · measured detector pixels, before any reduction`;
  if(data.summary?.mask_convention) return `${file} · detector pixel mask`;
  if(kind==='geometry') return `${file} · PONI calibration: distances and wavelength in m, rotations in rad`;
  if(kind==='map') return `${who} reduction of the detector image to qr and qz (q = 2π/d, nm⁻¹)`;
  if(kind==='profile') return `${who} extraction from a reciprocal map`;
  if(kind==='comparison') return `${who} comparison of two profiles`;
  return file;
}
const GI_PARAM = { map_handle: "Source map", axis: "Profile axis", roi_axis: "Strip axis", requested_roi: "Requested strip (nm⁻¹)", realized_roi: "Realized strip (nm⁻¹)", mode: "Coverage treatment", coordinate_definition: "Coordinate", selection: "Bin selection", aggregation: "Aggregation", selected_rows: "Rows averaged", uncovered_bins: "Uncovered bins", partial_coverage_bins: "Partly covered bins", output_axis_extent: "Output axis range", excluded_upper_coordinate: "First excluded coordinate", mask_policy: "Mask policy", incident_angle: "Incidence angle (°)", sample_orientation: "Sample orientation", tilt_angle: "Tilt angle (°)", distance_scale: "Distance multiplier", left: "Left profile", right: "Right profile", lower: "Lower bound (nm⁻¹)", upper: "Upper bound (nm⁻¹)", usable_support: "Usable support" };
Object.assign(GI_PARAM, { shape: "Shape", correctSolidAngle: "Solid-angle correction", method: "Integration method", bounding_extent: "bounding extent", contiguous_runs: "contiguous runs", extent_meaning: "extent meaning" });
const GI_MODE = { coverage_aware: "Average covered cells only", notebook: "Notebook reproduction (includes fill)" };
// Scientific parameters as readable rows. Runtime, provenance, empty lists and deeper records stay in the exact receipt.
function giwaxsParams(handle, a, scope) {
  const skip=(k,v)=>k==='label' || /^processing_|runtime|stdout|stderr/.test(k) || (typeof v==='string' && /^[0-9a-f]{64}$/.test(v)) || (Array.isArray(v) && !v.length);
  const simple=v=>v==null || typeof v!=='object' || (Array.isArray(v) && v.length<=2 && v.every(x=>typeof x==='number'));
  // Only a two-value interval reads as "a to b"; a shape reads as rows × columns; other pairs are listed.
  const text=(k,v)=>v==null ? 'none' : Array.isArray(v) ? (k==='shape' ? v.join(' × ') : v.map(gnum).join(/roi|extent|range|bounds/.test(k) ? ' to ' : ', '))
    : typeof v==='boolean' ? (k==='correctSolidAngle' ? (v ? 'on' : 'off') : v ? 'yes' : 'no') : k==='mode' ? GI_MODE[v] || v : typeof v==='number' ? gnum(v) : String(v);
  const rows=[];
  for(const [k,v] of Object.entries(a.parameters || {})) {
    if(skip(k,v)) continue;
    if(simple(v)) rows.push([GI_PARAM[k] || k.replaceAll('_',' '), text(k,v)]);
    else if(!Array.isArray(v)) for(const [ck,cv] of Object.entries(v)) if(!skip(ck,cv) && simple(cv)) rows.push([`${GI_PARAM[k] || k.replaceAll('_',' ')} · ${GI_PARAM[ck] || ck.replaceAll('_',' ')}`, text(ck,cv)]);
  }
  return `${rows.length ? `<dl class="kv">${rows.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : '<p>No scalar parameters recorded.</p>'}${(a.warnings || []).length ? `<p>Warnings from the native calculation:</p><ul>${a.warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>` : ''}<details data-dk="gi-exact-${esc(scope)}-${esc(handle)}"><summary>Exact receipt</summary><pre>${esc(JSON.stringify(a,null,2))}</pre></details>`;
}
function giwaxsSummary(s) {
  const lead=s.mask_convention ? '' : s.coordinate_extents ? `${gnum(s.usable_bins)} of ${gnum(s.total_bins)} map bins have detector coverage. ${gnum(s.covered_negative_bins)} covered bins are negative and ${gnum(s.covered_zero_bins)} are zero; both stay in the data.`
    : s.value_extent ? `Measured values range from ${exact(s.value_extent[0])} to ${exact(s.value_extent[1])}.` : '';
  return `${lead ? `<p>${lead}</p>` : ''}<details data-dk="gi-summary"><summary>All summary values</summary><table class="t"><tbody>${Object.entries(s).map(([k,v])=>`<tr><th>${esc(k.replaceAll('_',' '))}</th><td>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</td></tr>`).join('')}</tbody></table></details>`;
}
function giwaxsDisplayControls(data) {
  if(data.summary?.mask_convention) return '';
  const clip=String(view().giwaxsClip!==false), palette=S.giwaxsPalette || 'color';
  const seg=(label,act,attr,options,current)=>`<span class="seg mini" role="group" aria-label="${label}">${options.map(([v,t])=>`<button type="button" data-act="${act}" data-${attr}="${v}" aria-pressed="${current===v}">${t}</button>`).join('')}</span>`;
  return seg('Contrast','giwaxs-scale','clip',[['true','Percentile contrast'],['false','Full range']],clip)+seg('Palette','giwaxs-palette','palette',[['color','Color'],['gray','Grayscale']],palette);
}
function giwaxsPanel(original) {
  const e=giwaxsBranch(original);
  const V=view(), files=e.files || {}, packetFiles=original.files || {}, selected=V.giwaxsFile, data=V.giwaxsData;
  const keys=Object.keys(files).filter(k=>k.startsWith('evidence:') && (files[k].kind!=='text' || ['evidence:context','evidence:geometry'].includes(k)));
  const measured=keys.filter(k=>/^evidence:(raw|mask|geometry|context)$/.test(k)), agent=keys.filter(k=>!measured.includes(k) && k in packetFiles), corrected=keys.filter(k=>!(k in packetFiles));
  const button=k=>`<button class="qbtn small" data-act="giwaxs-file" data-file="${esc(k)}" title="${esc(k)}" aria-pressed="${selected===k}">${esc(giwaxsLabel(k,e.artifacts))}</button>`;
  const group=(label,list)=>list.length ? `<div class="giwaxs-choices" role="group" aria-label="${label}"><span class="gi-group">${label}</span>${list.map(button).join('')}</div>` : '';
  let shown=V.giwaxsLoading ? '<p role="status">Loading the selected file…</p>' : '<p>Choose a file to display.</p>';
  if(data && selected===GI_CALIBRATION) shown=giwaxsCalibration(data.calibration_audit || original.calibration_audit || {}, V.giBranch, original);
  else if(data) {
    const handle=String(selected).replace(/^evidence:/,''), artifact=(e.artifacts || {})[handle];
    // The caption says what is plotted. The full immutable path and hash sit below the plot.
    shown=`<p class="gi-caption"><b>${esc(giwaxsLabel(selected,e.artifacts))}</b> · ${giwaxsWhat(selected,data,selected in packetFiles)}</p>
      <div class="row"><button class="qbtn" data-act="giwaxs-download">Download native file</button>${data.image ? giwaxsDisplayControls(data) : ''}${data.profile ? `<button class="qbtn" data-act="giwaxs-profile-range">${V.giwaxsFullRange ? 'Show usable support interval' : 'Show full coordinate range'}</button>` : ''}</div>`;
    if(data.image) shown+=giwaxsImage(data,selected)+giwaxsLegend(data);
    if(data.profile) shown+=giwaxsProfile(data,V.giwaxsFullRange);
    if(data.profiles) shown+=giwaxsComparison(data);
    if(data.summary) shown+=giwaxsSummary(data.summary);
    shown+=`<details data-dk="gi-file-details"><summary>File details</summary><p class="mono">${esc(data.file)}<br>SHA256 ${esc(data.sha256)}</p></details>`;
    if(artifact) shown+=`<h4>How this was produced</h4>${giwaxsParams(handle,artifact,'selected')}`;
    if(data.text) { let text=data.text; try{text=JSON.stringify(JSON.parse(text),null,2);}catch{} shown+=`<pre class="giwaxs-text">${esc(text)}</pre>`; }
  }
  const artifacts=Object.entries(e.artifacts || {});
  const submission=e.submission;
  return `<section class="panel"><h3>GIWAXS evidence <span class="hint"><a href="#gi-workspace">Jump to corrections</a> · <a href="#method-selected-event">Jump to trajectory</a></span></h3><div class="body">${giwaxsContext(original)}${group('Measured',measured)}${group('Agent reductions',agent)}${group('Correction results',corrected)}${V.giwaxsError ? `<p class="err">${esc(V.giwaxsError)}</p>` : ''}${shown}
    <details data-dk="gi-artifacts"><summary>All reductions and their parameters · ${artifacts.length}</summary>${artifacts.map(([k,a])=>`<h4>${esc(giwaxsLabel('evidence:'+k,e.artifacts))}</h4>${giwaxsParams(k,a,'all')}`).join('')}</details>
    <details data-dk="gi-submission"><summary>Agent's submitted claims and limitations · ${esc(submission ? submission.status : 'no submission')}</summary>${submission ? (submission.claims || []).map(c=>`<p>${esc(c.text)}<br>${(c.evidence || []).map(h=>`<button class="qbtn" data-act="giwaxs-file" data-file="evidence:${esc(h)}" title="${esc(h)}">${esc(giwaxsLabel(h,e.artifacts))}</button>`).join(' ')}</p>`).join('')+`<ul>${submission.limitations.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><h4>Agent-requested additional evidence</h4><ul>${(submission.evidence_needed || []).map(x=>`<li>${esc(x)}</li>`).join('')}</ul>` : '<p>The episode did not submit an analysis.</p>'}</details>
    <details data-dk="gi-files"><summary>All bound files, receipts and hashes · ${Object.keys(files).length}</summary>${Object.entries(files).map(([key,ref])=>`<p><button class="qbtn" data-act="giwaxs-file" data-file="${esc(key)}">${esc(key)}</button> <small class="mono">${esc(ref.sha256)}</small></p>`).join('')}</details></div></section>`;
}
// The calibration report belongs to the original acquisition, so it is read without a correction branch.
const giwaxsBranchQuery=(V,key)=>V.giBranch && key!==GI_CALIBRATION ? {correction:V.giBranch} : {};
function giwaxsRequest(digest, key) {
  const V=view(digest);
  return call('giwaxsEvidence',{digest},{query:{key,clip:V.giwaxsClip!==false,...giwaxsBranchQuery(V,key)}});
}
// request: an evidence read already started for this key, branch and contrast (see openSnapshot).
// Each read gets a sequence number, so only the latest one applies: a contrast switch rereads the
// same file, and an earlier answer for that file must not replace the newer one.
async function loadGiwaxsFile(key, request=null) {
  const digest=S.ep.digest,V=view(digest),seq=V.giwaxsSeq=(V.giwaxsSeq || 0)+1;
  V.giwaxsFile=key; V.giwaxsData=null; V.giwaxsLoading=true; V.giwaxsError=''; render();
  const branch=V.giBranch, latest=()=>V.giwaxsSeq===seq && V.giwaxsFile===key && V.giBranch===branch;
  try { const data=await (request || giwaxsRequest(digest,key)); if(latest()) V.giwaxsData=data; }
  catch(err) { if(err.stale) return; if(latest()) V.giwaxsError=err.message; }
  if(V.giwaxsSeq===seq) V.giwaxsLoading=false;
  render();
}
// Viridis approximated by 9 evenly spaced sRGB stops. The display filter and the legend use the
// same stops, so a legend position and a pixel of equal display value show the same color.
const GI_STOPS = ["#440154", "#482475", "#3b528b", "#2c718e", "#21918c", "#27ad81", "#5ec962", "#addc30", "#fde725"];
// Recolors the grayscale display PNG per channel. Alpha, geometry and the data are unchanged.
function giwaxsDefs() {
  const channel=i=>GI_STOPS.map(h=>(parseInt(h.slice(1+2*i,3+2*i),16)/255).toFixed(4)).join(' ');
  return `<defs><filter id="gi-palette" x="0" y="0" width="1" height="1" color-interpolation-filters="sRGB"><feComponentTransfer><feFuncR type="table" tableValues="${channel(0)}"/><feFuncG type="table" tableValues="${channel(1)}"/><feFuncB type="table" tableValues="${channel(2)}"/></feComponentTransfer></filter><pattern id="gi-uncovered" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="var(--paper)"/><path d="M0,0 V8" stroke="var(--line-strong)" stroke-width="2"/></pattern></defs>`;
}
// The numeric legend for the current display: the backend's bounds on its asinh scale.
function giwaxsLegend(data) {
  const s=data.summary || {}, b=data.display_intensity_bounds;
  if(s.mask_convention) return `<p class="gi-note">${gnum(s.unmasked_pixels)} pixels are 0 (dark, used). ${gnum(s.masked_pixels)} pixels are nonzero (light). ${esc(s.mask_convention)}</p>`;
  if(!Array.isArray(b) || b.length!==2) return '';
  const clip=view().giwaxsClip!==false, color=(S.giwaxsPalette || 'color')==='color', lo=Math.asinh(b[0]), hi=Math.asinh(b[1]);
  const label=t=>(clip && t===0 ? '≤ ' : clip && t===1 ? '≥ ' : '')+gnum(Math.sinh(lo+t*(hi-lo)));
  const ramp=color ? GI_STOPS : ['#000000','#ffffff'];
  return `<div class="gi-legend" role="img" aria-label="Display intensity from ${esc(label(0))} to ${esc(label(1))} on an asinh scale"><div class="gi-ramp" style="background:linear-gradient(to right,${ramp.join(',')})"></div><div class="gi-ticks">${[0,.25,.5,.75,1].map(t=>`<span style="left:${t*100}%">${esc(label(t))}</span>`).join('')}</div></div>
    <p class="gi-note">Intensity, recorded units, asinh scale · ${clip ? 'display contrast 1st to 99.5th percentile; data not clipped' : 'contrast spans the full measured range'}</p>
    <details data-dk="gi-render"><summary>Rendering notes</summary><ul class="gi-note"><li>The asinh scale keeps the sign of negative values.</li>${clip ? '<li>Values outside the percentile range show at the end colors. The data are unchanged, and Download returns every value.</li>' : ''}${color ? '<li>Color is a 9-stop viridis approximation, interpolated in sRGB. Grayscale shows the display values directly.</li>' : ''}<li>The display shows 1 of every ${data.display_stride} rows and columns of the ${data.shape.join(' × ')} array.</li></ul></details>`;
}
function giwaxsImage(data,label) {
  const axes=data.summary.coordinate_extents, gray=(S.giwaxsPalette || 'color')!=='color' || Boolean(data.summary.mask_convention), filter=gray ? '' : ' filter="url(#gi-palette)"';
  if(!axes) {
    const draft=view().giDraft,active=draft?.tool==='transform' && label==='evidence:raw',rows=data.shape[0],cols=data.shape[1];
    // The viewBox origin is the native pixel origin, so pointer positions stay native pixel coordinates.
    const f=Math.max(rows,cols)*0.028, box=[-f*4.2,-f,cols+f*5.2,rows+f*4.2].join(' ');
    const marks=`<g fill="currentColor" font-size="${f}">${[0,.25,.5,.75,1].map(t=>`<text x="${t*cols}" y="${rows+f*1.3}" text-anchor="middle">${Math.round(t*cols)}</text><text x="${-f*0.4}" y="${t*rows+f*0.35}" text-anchor="end">${Math.round(t*rows)}</text>`).join('')}<text x="${cols/2}" y="${rows+f*2.8}" text-anchor="middle">Detector column (pixel)</text><text transform="translate(${-f*3.4},${rows/2}) rotate(-90)" text-anchor="middle">Detector row (pixel), increasing downward</text></g>`;
    const editor=active ? `${(draft.mask_rectangles || []).map(r=>`<rect x="${r.column_min}" y="${r.row_min}" width="${r.column_max-r.column_min+1}" height="${r.row_max-r.row_min+1}" fill="#e69f00" fill-opacity="0.35" stroke="#e69f00" stroke-width="2"/>`).join('')}<rect id="gi-mask-selection" width="0" height="0" fill="#e69f00" fill-opacity="0.25" stroke="#e69f00" stroke-width="2"/>` : '';
    return `<svg class="giwaxs-image" ${active ? `data-gi-detector="${rows},${cols}" style="cursor:crosshair;user-select:none"` : ''} viewBox="${box}" role="img" aria-label="${active ? 'Detector image mask editor' : esc(giwaxsLabel(label))+' in detector pixels'}">${giwaxsDefs()}<image width="${cols}" height="${rows}" preserveAspectRatio="none" href="${data.image}"${filter}/>${editor}${marks}</svg>${active ? `<p>Drag to exclude a detector rectangle. The supplied mask stays applied unless the mask policy omits it.</p>` : ''}`;
  }
  const dx=axes.qr[1]-axes.qr[0],dy=axes.qz[1]-axes.qz[0],scale=Math.min(750/dx,500/dy),w=dx*scale,h=dy*scale,left=(920-w)/2;
  // Round q ticks (a 1, 2 or 5 step, about 8 per axis), placed at their own coordinate on the same
  // scale as the image. Zero is a multiple of every step, so it appears whenever it is in range.
  const qTicks=(lo,hi)=>{const raw=(hi-lo)/8;if(!(raw>0) || !Number.isFinite(raw))return [];const p=10**Math.floor(Math.log10(raw)),m=raw/p,step=(m<=1?1:m<=2?2:m<=5?5:10)*p,digits=Math.max(0,-Math.floor(Math.log10(step)));
    const out=[];for(let i=Math.ceil(lo/step);i*step<=hi+step*1e-9;i++)out.push([i*step,fmt(i===0?0:i*step,digits)]);return out;};
  const X=q=>left+(q-axes.qr[0])*scale, Y=q=>20+h-(q-axes.qz[0])*scale;
  const d=view().giDraft,active=d?.tool==='extract' && 'evidence:'+d.map_handle===label;
  let rectangle='';
  if(active) {
    const lo=Number(d.lower),hi=Number(d.upper),horizontal=d.axis==='qr';
    const x=horizontal?left:left+(lo-axes.qr[0])*scale,y=horizontal?20+h-(hi-axes.qz[0])*scale:20;
    rectangle=`<rect id="gi-roi-selection" x="${x}" y="${y}" width="${d.lower!==''&&d.upper!==''?horizontal?w:(hi-lo)*scale:0}" height="${horizontal?(hi-lo)*scale:h}" fill="#e69f00" fill-opacity="0.25" stroke="#e69f00" stroke-width="2" pointer-events="none"/>`;
  }
  return `<svg class="giwaxs-image" ${active?`data-gi-map="${[...axes.qr,...axes.qz,left,w,h].join(',')}" style="cursor:crosshair;user-select:none"`:''} viewBox="0 0 920 630" role="img" aria-label="${esc(giwaxsLabel(label))} in qr and qz">${giwaxsDefs()}<rect x="${left}" y="20" width="${w}" height="${h}" fill="url(#gi-uncovered)"/><image x="${left}" y="20" width="${w}" height="${h}" preserveAspectRatio="none" href="${data.image}"${filter}/>${rectangle}<g fill="currentColor" font-size="15">${qTicks(...axes.qr).map(([q,t])=>`<path d="M${X(q)},${20+h} v6" stroke="currentColor"/><text x="${X(q)}" y="${h+48}" text-anchor="middle">${t}</text>`).join('')}${qTicks(...axes.qz).map(([q,t])=>`<path d="M${left},${Y(q)} h-6" stroke="currentColor"/><text x="${left-12}" y="${Y(q)+5}" text-anchor="end">${t}</text>`).join('')}<text x="${left+w/2}" y="${h+85}" text-anchor="middle">qr (nm⁻¹), q=2π/d</text><text transform="translate(${left-68},${20+h/2}) rotate(-90)" text-anchor="middle">qz (nm⁻¹), q=2π/d</text></g></svg><p class="gi-note">Equal coordinate scale on both axes. qz increases upward. Hatched areas are unmeasured. Curved detector edges and a missing wedge are expected in reciprocal space.${active?' Drag to select the averaging strip.':''}</p>`;
}
async function downloadGiwaxs() {
  const V=view(),key=V.giwaxsFile;
  try {
    const bound=key===GI_CALIBRATION ? {audit_sha256:V.giwaxsData.calibration_audit.sha256} : {};
    const blob=await call('giwaxsEvidence',{digest:S.ep.digest},{query:{key,download:true,...giwaxsBranchQuery(V,key),...bound},raw:true});
    const link=document.createElement('a'); link.href=URL.createObjectURL(blob); link.download=V.giwaxsData.file.split('/').pop();
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(()=>URL.revokeObjectURL(link.href),10000);
  } catch(err) { if(err.status===409 && key===GI_CALIBRATION) {V.giCalStale=err.message;render();} status(err.message,true); }
}
// A source file of the report on screen, in its original format. The read names that report's hash,
// so a replaced report answers 409 instead of another report's source.
async function downloadCalibrationSource(name) {
  const V=view(),audit=giwaxsVisibleAudit(V,S.ep),ref=audit?.report?.sources?.[name];
  if(!ref) {status('This source is not in the report on screen.',true);return;}
  try {
    const blob=await call('giwaxsEvidence',{digest:S.ep.digest},{query:{key:'review:calibration:source:'+name,download:true,audit_sha256:audit.sha256},raw:true});
    const link=document.createElement('a'); link.href=URL.createObjectURL(blob); link.download=String(ref.file).split('/').pop();
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(()=>URL.revokeObjectURL(link.href),10000);
  } catch(err) { if(err.status===409) {V.giCalStale=err.message;render();} status(err.message,true); }
}
async function downloadCalibrationReview() {
  try {const blob=await call('giwaxsCalibrationReviews',{digest:S.ep.digest},{raw:true}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`giwaxs-source-review-${S.ep.digest.slice(0,12)}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),10000);}
  catch(err){status(err.message,true);}
}
function persistGiwaxs(digest=S.ep.digest) {
  const V=view(digest), key=methodDraftKey(digest);
  try { if (!key) throw Error("Reviewer identity unavailable"); localStorage.setItem(key+'.workspace',JSON.stringify({branch:V.giBranch,draft:V.giDraft,pending:V.giPending,judgments:V.giJudgments,judgmentPending:V.giJudgmentPending,calibration:V.giCal,calibrationPending:V.giCalPending,task:V.giTask,taskSaved:V.giTaskSaved})); }
  catch(err) { V.giError='Workspace draft could not be saved: '+err.message; }
}
// A pending source review the loaded history already holds was saved before its answer was lost.
function restoreGiwaxsWorkspace(digest) {
  const V=view(digest);
  try { const saved=JSON.parse(localStorage.getItem(methodDraftKey(digest)+'.workspace') || '{}'); Object.assign(V,{giBranch:saved.branch,giDraft:saved.draft,giPending:saved.pending,giJudgments:saved.judgments || {},giJudgmentPending:saved.judgmentPending || {},giCal:saved.calibration || null,giCalPending:saved.calibrationPending || null,giCalStale:'',giCalError:'',giTask:saved.task || null,giTaskSaved:saved.taskSaved || null}); } catch {}
  const held=S.ep?.digest===digest && Array.isArray(S.ep.calibration_reviews) ? S.ep.calibration_reviews : [];
  if(V.giCalPending && held.some(r=>r.submission_id===V.giCalPending.submission_id)) {V.giCalPending=null;V.giCal=null;persistGiwaxs(digest);}
}
function adoptGiwaxsCorrections(digest, answer) {
  const V=view(digest);
  V.giCorrections=listOf(answer,'items');
  if(!V.giCorrections.some(r=>r.digest===V.giBranch && r.status==='completed')) V.giBranch=null;
}
async function loadGiwaxsCorrections(e, restore=false) {
  if(restore) restoreGiwaxsWorkspace(e.digest);
  adoptGiwaxsCorrections(e.digest, await call('giwaxsCorrections',{digest:e.digest}));
}
// The opening view: what a reload or new snapshot shows first, from the saved draft or branch.
function giwaxsOpeningKey(digest) {
  const V=view(digest), branch=V.giCorrections.find(r=>r.digest===V.giBranch);
  return V.giDraft?.tool==='transform' ? 'evidence:raw' : V.giDraft?.tool==='extract' ? 'evidence:'+V.giDraft.map_handle : branch?.result?.handle ? 'evidence:'+branch.result.handle : 'evidence:raw';
}
// GIWAXS reads the trajectory, the verified packet and the correction history at once. Any failed
// read leaves the packet unloaded, so no correction starts from a partial or unverified packet.
async function openGiwaxs(digest) {
  const M=methodState(digest), fresh=S.loaded!==digest, epoch=S.epoch;
  const [trace,packet,history]=await Promise.allSettled([M.data ? null : call("trajectoryReview",{digest}), fresh ? call("review",{digest}) : null, fresh ? call("giwaxsCorrections",{digest}) : null]);
  if(S.epoch!==epoch) throw Object.assign(httpError("The sign-in changed while loading this answer.", 401), { stale: true });
  if(trace.status==="rejected") { M.loadError=trace.reason.message; throw trace.reason; }
  if(trace.value) {
    M.data=trace.value; M.loadError="";
    const reviews=listOf(M.data.reviews,"reviews","items");
    restoreMethod(M, reviews.length ? reviews[reviews.length-1] : null);
    restoreLocalMethod(digest);
  }
  if(!fresh) return false;
  if(packet.status==="rejected") throw packet.reason;
  if(history.status==="rejected") throw history.reason;
  S.ep={...packet.value,digest}; S.loaded=digest;
  restoreGiwaxsWorkspace(digest);
  adoptGiwaxsCorrections(digest, history.value);
  return true;
}
async function beginGiwaxs(tool) {
  const digest=S.ep.digest;
  const V=view(), e=giwaxsBranch(S.ep), acquisition=e.case?.acquisition || {}, maps=Object.keys(e.artifacts || {}).filter(k=>e.artifacts[k].kind==='map'), profiles=Object.keys(e.artifacts || {}).filter(k=>e.artifacts[k].kind==='profile');
  const current=(V.giwaxsFile || '').replace(/^evidence:/,'');
  V.giDraft={tool,label:'review-'+Date.now().toString(36),rationale:'',axis:'qr',mode:'coverage_aware',coordinate_definition:'q=2pi/d',map_handle:maps.includes(current)?current:maps[0] || '',lower:'',upper:'',mask_policy:'supplied',mask_rectangles:[],incident_angle:String(acquisition.incident_angle ?? ''),sample_orientation:String(acquisition.sample_orientation ?? 3),tilt_angle:String(acquisition.tilt_angle ?? 0),distance_scale:'1',left:profiles.includes(current)?current:profiles[0] || '',right:profiles[1] || profiles[0] || ''};
  persistGiwaxs(); render();
  if(tool==='extract' && V.giDraft.map_handle) await loadGiwaxsFile('evidence:'+V.giDraft.map_handle);
  if(tool==='transform') await loadGiwaxsFile('evidence:raw');
  if(S.ep.digest===digest) $('gi-workspace')?.scrollIntoView({block:'start'});
}
// Task definition for a frozen GI review (data_review.GrazingTaskDefinition, every field required):
// the question first, then the work a complete answer needs, then what grading accepts or leaves open.
const GI_TASK_FIELDS = {
  question: { label: "Scientific question", hint: "What the analysis must decide about this sample.", missing: "Enter the scientific question.", rows: 3 },
  title: { label: "Short title", hint: "Names the task in the review queue.", missing: "Enter a short title.", max: 200 },
  required_output: { label: "Required output", hint: "What a complete answer states, with units where they apply.", missing: "Describe the required output.", rows: 3 },
  stages: { label: "Analysis stages", hint: "In order. One step per row, up to 12.", missing: "Add at least one analysis stage." },
  accepted_alternatives: { label: "Accepted alternatives", hint: "Other analyses or answers that a qualified scientist would also accept. If none is known, say so.", missing: "State the accepted alternatives, or that none is known.", rows: 3 },
  unresolved_cases: { label: "Unresolved cases", hint: "What the available evidence cannot decide, and the evidence each case needs.", missing: "State the unresolved cases, or that none is known.", rows: 3 },
};
const GI_TASK_GROUPS = [["Question", ["question", "title"], "stack"], ["Expected work", ["required_output", "stages"], "pair"], ["Grading boundaries", ["accepted_alternatives", "unresolved_cases"], "pair"]];
const GI_TASK_MAX_STAGES = 12;
// The draft keeps stages as a list. A draft from the earlier one-per-line form converts once.
function giTaskDraft(V) {
  const d = V.giTask ||= {};
  if (!Array.isArray(d.stages)) d.stages = String(d.stages || "").split("\n").map((s) => s.trim()).filter(Boolean);
  if (!d.stages.length) d.stages.push("");
  return d;
}
function giTaskBody(d) {
  const text = (k) => String(d[k] || "").trim();
  return { title: text("title"), question: text("question"), required_output: text("required_output"), stages: d.stages.map((s) => String(s).trim()).filter(Boolean), accepted_alternatives: text("accepted_alternatives"), unresolved_cases: text("unresolved_cases") };
}
// A save freezes the correction export too, so a new correction or judgment changes what a save means.
const giTaskBasis = (V) => JSON.stringify((V.giCorrections || []).map((r) => [r.digest, r.status, (r.judgments || []).length]));
const giTaskFocusKey = (key) => key === "stages" ? "gi-task-stage-0" : `gi-task-${key}`;
// Work on this page that the next save would leave out: judgment edits or retries not yet stored,
// and a correction run awaiting recovery.
function giTaskUnsaved(V) {
  const open = new Set(Object.keys(V.giJudgmentPending || {}).filter((k) => V.giJudgmentPending[k]));
  for (const r of V.giCorrections || []) {
    const j = V.giJudgments?.[r.digest], s = r.judgments?.at(-1);
    if (j && (!s || ["verdict", "preference", "note"].some((k) => (j[k] ?? "") !== (s[k] ?? "")))) open.add(r.digest);
  }
  return [open.size && `${open.size} correction judgment${open.size === 1 ? "" : "s"} not saved`, V.giPending && "1 correction run not finished"].filter(Boolean);
}
// The header state and the result region, from the draft. Typing updates only these two, so a
// keystroke does not rebuild the page and focus stays in the field.
function giTaskStatus(V) {
  const d = giTaskDraft(V), saved = V.giTaskSaved, busy = V.giTaskSaving, body = giTaskBody(d);
  const filled = Object.keys(GI_TASK_FIELDS).filter((k) => k === "stages" ? body.stages.length : body[k]).length;
  const changed = saved && (JSON.stringify(saved.body) !== JSON.stringify(body) || saved.basis !== giTaskBasis(V));
  const state = busy ? "Saving…" : V.giTaskError ? "Not saved" : changed ? "Text or corrections changed since save" : saved ? "Task text saved" : filled ? `Draft · ${filled} of 6 fields` : "Not started";
  let result = busy ? "<p>Saving the task review…</p>" : V.giTaskError ? `<p class="err">${esc(V.giTaskError)}</p>${V.giTaskReload ? '<button type="button" class="qbtn" data-act="gi-task-reload">Reload corrections</button>' : ""}` : "";
  if (saved && !busy) result += `<p class="saved">Task text saved in review <span class="mono">${esc(short(saved.digest))}</span>. <a href="${esc(saved.review_url)}">Open the saved review</a> to see the version it captured.</p>${changed ? '<p class="req">The task text or the loaded correction records changed after this save. Save again to capture them in a new review.</p>' : ""}`;
  return { state, result };
}
function showGrazingTaskStatus(V) {
  const { state, result } = giTaskStatus(V), head = $("gi-task-state"), region = $("gi-task-result");
  if (head && head.textContent !== state) head.textContent = state;
  if (region && region.innerHTML !== result) region.innerHTML = result;
}
function grazingTaskForm() {
  const e = S.ep, V = view(), d = giTaskDraft(V), errors = V.giTaskErrors || {}, busy = V.giTaskSaving;
  const c = e.case || {}, src = c.source || {}, records = V.giCorrections || [], judged = records.filter((r) => (r.judgments || []).length).length;
  const { state, result } = giTaskStatus(V), unsaved = giTaskUnsaved(V);
  const described = (key) => `aria-describedby="gi-task-${key}-hint${errors[key] ? ` gi-task-err-${key}` : ""}"${errors[key] ? ' aria-invalid="true"' : ""}`;
  const control = (key) => {
    const f = GI_TASK_FIELDS[key];
    if (key === "stages") return `<ol class="gi-stages" aria-labelledby="gi-task-stages-label">${d.stages.map((s, i) => `<li><input type="text" maxlength="4000" aria-label="Stage ${i + 1}" data-gi-stage="${i}" data-fk="gi-task-stage-${i}" value="${esc(s)}" ${described(key)}><button type="button" class="qbtn small" data-act="gi-task-stage-remove" data-i="${i}" aria-label="Remove stage ${i + 1}" ${d.stages.length === 1 && !s ? "disabled" : ""}>Remove</button></li>`).join("")}</ol>
      <button type="button" class="qbtn small" data-act="gi-task-stage-add" ${d.stages.length >= GI_TASK_MAX_STAGES ? "disabled" : ""}>Add stage</button>`;
    return f.rows ? `<textarea id="gi-task-${key}" rows="${f.rows}" maxlength="4000" data-gi-task="${key}" data-fk="gi-task-${key}" ${described(key)}>${esc(d[key] || "")}</textarea>`
      : `<input type="text" id="gi-task-${key}" maxlength="${f.max}" data-gi-task="${key}" data-fk="gi-task-${key}" value="${esc(d[key] || "")}" ${described(key)}>`;
  };
  const field = (key) => {
    const f = GI_TASK_FIELDS[key], label = key === "stages" ? `<span class="gi-task-label" id="gi-task-stages-label">${f.label}</span>` : `<label class="gi-task-label" for="gi-task-${key}">${f.label}</label>`;
    return `<div class="gi-task-field">${label}<small id="gi-task-${key}-hint">${f.hint}</small>${control(key)}${errors[key] ? `<p class="err" id="gi-task-err-${key}">${esc(errors[key])}</p>` : ""}</div>`;
  };
  return `<details class="panel gi-task" data-dk="gi-task"${busy || V.giTaskError ? " open" : ""}><summary>Task definition for review <span class="hint" id="gi-task-state">${esc(state)}</span></summary><div class="body">
    <p class="gi-note">A save freezes this analysis, its corrections and their saved judgments with the task below, for review in owner data review. It records feedback only and cannot approve training, evaluation or execution. All fields are required.</p>
    <dl class="kv gi-task-scope"><dt>Sample</dt><dd>${esc(c.context?.sample || "Not recorded")} · <span class="mono">${esc(e.case_id)}</span></dd>
      <dt>Study</dt><dd>${esc([src.doi && "DOI " + src.doi, src.attribution].filter(Boolean).join(" · ") || "Not recorded")}</dd>
      <dt>Analysis</dt><dd>Original agent packet <span class="mono" title="${esc(e.digest)}">${esc(short(e.digest))}</span> · ${records.length} correction${records.length === 1 ? "" : "s"}, ${judged} with a saved judgment</dd></dl>
    ${unsaved.length ? `<p class="req">Not in the next save: ${esc(unsaved.join(", "))}. Save or finish them first to include them.</p>` : ""}
    ${GI_TASK_GROUPS.map(([legend, keys, layout]) => `<fieldset class="gi-task-group"${busy ? " disabled" : ""}><legend>${legend}</legend><div class="gi-task-${layout}">${keys.map(field).join("")}</div></fieldset>`).join("")}
    <div class="gi-task-foot"><button type="button" class="btn" data-act="gi-task-save" ${busy ? "disabled" : ""}>Save task review</button><span class="gi-note">Each save stores a fixed review of the records at that time. Saving again can create a new review. It does not overwrite an earlier one.</span></div>
    <div class="gi-task-result" id="gi-task-result" role="status" aria-live="polite">${result}</div>
    <details data-dk="gi-task-frozen"><summary>What a save freezes</summary><ul class="gi-task-list"><li>Original agent packet <span class="mono">${esc(e.digest)}</span></li>
      ${records.map((r) => { const n = (r.judgments || []).length; return `<li>${esc(r.request?.arguments?.label || "Correction")} · ${esc(r.request?.tool || "")} · ${esc(r.status)} · ${n} saved judgment${n === 1 ? "" : "s"} · <span class="mono">${esc(short(r.digest))}</span></li>`; }).join("") || "<li>No corrections yet</li>"}
      <li>Method reviews and review-timing records stored for this analysis at save time</li><li>The task text above</li></ul>
      <p class="gi-note">Owner data review adds the source attribution, license and partition from the case record.</p></details>
  </div></details>`;
}
// A refusal marks the fields it names and keeps the draft. Raw validation rows never reach the page.
function giTaskFailure(V, err) {
  const errors = {}, other = [], clean = (m) => String(m || "").replace(/^Value error, /, "");
  for (const row of Array.isArray(err.detail) ? err.detail : []) {
    const [where, key, index] = row.loc || [], f = where === "body" && GI_TASK_FIELDS[key];
    if (!f) { other.push(clean(row.msg)); continue; }
    const name = typeof index === "number" ? `Stage ${index + 1}` : f.label, reason = validationReason(row);
    errors[key] ||= reason === "is required" || row.type === "too_short" ? f.missing : reason ? `${name} ${reason}.` : `${name}: ${clean(row.msg)}`;
  }
  const n = Object.keys(errors).length, kept = "Your text is kept on this computer.", sentence = (t) => /[.!?]$/.test(t) ? t : t + ".";
  V.giTaskErrors = errors; V.giTaskReload = false; V.giTaskErrorKind = n ? "server" : "";
  if (n) V.giTaskError = `Not saved. Correct the marked field${n === 1 ? "" : "s"} and save again.${other.length ? " " + other.map(sentence).join(" ") : ""}`;
  else if (err.status === 401) V.giTaskError = err.message;
  else if (err.status === undefined) V.giTaskError = `Save not confirmed. The server answer was lost: ${sentence(err.message)} The review may or may not exist. ${kept} Saving again can create a new review of the current records. It does not overwrite an earlier one.`;
  else if ([400, 404, 409].includes(err.status)) { V.giTaskError = `Not saved. ${sentence(err.message)} Reload the corrections, check them, then save again. ${kept}`; V.giTaskReload = true; }
  else V.giTaskError = `Not saved. ${sentence(err.message)} ${kept}`;
}
const giTaskMissingText = (missing) => `Not saved. Complete ${missing.length === 1 ? "1 required field" : `${missing.length} required fields`}: ${missing.map((k) => GI_TASK_FIELDS[k].label).join(", ")}.`;
// Typing that fixes a marked field removes its message. The form message follows: a missing-field
// list shrinks to the fields still marked, and a field refusal clears once no field is marked.
// A refusal not tied to a field (503, lost answer, changed evidence) stays until the next save.
function giTaskFieldEdited(V, key, value, t) {
  if (!V.giTaskErrors?.[key] || !value.trim()) return;
  delete V.giTaskErrors[key];
  const box = t.closest?.(".gi-task-field");
  box?.querySelectorAll("[aria-invalid]").forEach((x) => x.removeAttribute("aria-invalid")); box?.querySelector(".err")?.remove();
  const left = Object.keys(GI_TASK_FIELDS).filter((k) => V.giTaskErrors[k]);
  if (V.giTaskErrorKind === "missing") V.giTaskError = left.length ? giTaskMissingText(left) : "";
  else if (V.giTaskErrorKind === "server" && !left.length) V.giTaskError = "";
  if (!V.giTaskError) V.giTaskErrorKind = "";
}
// Returns the field to focus after a refusal, or null.
async function saveGrazingTask() {
  const ep = S.ep, V = view(ep.digest), me = S.me;
  if (V.giTaskSaving) return null;
  const body = giTaskBody(giTaskDraft(V)), missing = Object.keys(GI_TASK_FIELDS).filter((k) => k === "stages" ? !body.stages.length : !body[k]);
  V.giTaskErrors = Object.fromEntries(missing.map((k) => [k, GI_TASK_FIELDS[k].missing])); V.giTaskReload = false;
  if (missing.length) {
    V.giTaskError = giTaskMissingText(missing); V.giTaskErrorKind = "missing";
    render(); return giTaskFocusKey(missing[0]);
  }
  const basis = giTaskBasis(V);
  V.giTaskSaving = true; V.giTaskError = ""; V.giTaskErrorKind = ""; render();
  let focus = null;
  try {
    // The request carries the reviewer's timing. The saved body stays the six task fields, so a
    // timer increment never reads as edited task text.
    const result = await call("postGrazingTask", { digest: ep.digest }, { body: { ...body, ...timingField(ep.digest) } });
    if (S.me === me) { V.giTaskSaved = { digest: result.digest, review_url: result.review_url, body, basis }; timingCheckpoint(ep.digest); }
  } catch (err) {
    if (!err.stale && S.me === me) { giTaskFailure(V, err); const first = Object.keys(GI_TASK_FIELDS).find((k) => V.giTaskErrors[k]); focus = first && giTaskFocusKey(first); }
  } finally {
    V.giTaskSaving = false;
    if (S.me === me) persistGiwaxs(ep.digest);
    if (S.me === me && S.ep?.digest === ep.digest) render();
  }
  return focus;
}
async function reloadGrazingTaskCorrections() {
  const e = S.ep, V = view(e.digest);
  try { await loadGiwaxsCorrections(e); V.giTaskError = ""; V.giTaskReload = false; }
  catch (err) { if (err.stale) return; V.giTaskError = `Corrections could not be reloaded. ${err.message}`; }
  if (S.ep === e) render();
}
function giwaxsWorkspace(original) {
  const V=view(), e=giwaxsBranch(original), d=V.giDraft, records=V.giCorrections || [];
  const select=(key,label,choices) => `<label>${label}<select aria-label="${label}" data-gi-field="${key}">${choices.map(([value,text])=>`<option value="${esc(value)}" ${String(d[key])===value?'selected':''}>${esc(text)}</option>`).join('')}</select></label>`;
  const input=(key,label,type='number')=>`<label>${label}<input type="${type}" step="any" aria-label="${label}" data-gi-field="${key}" data-fk="gi-${key}" value="${esc(d[key] ?? '')}"></label>`;
  const handles=kind=>Object.entries(e.artifacts || {}).filter(([,a])=>a.kind===kind).map(([h])=>[h,h]);
  let form='';
  if(d) {
    let controls='';
    if(d.tool==='transform') controls=`${select('mask_policy','Mask policy',[['supplied','Supplied detector mask'],['omit','Omit mask (sensitivity test)']])}${input('incident_angle','Incidence angle (degrees)')}${select('sample_orientation','Sample orientation (pygix, before sample tilt)',["1","2","3","4"].map(n=>[n,`${n} · ${GI_ORIENTATION[n]}`]))}${input('tilt_angle','Tilt angle (degrees)')}${input('distance_scale','Distance multiplier')}<p>Alternative geometry is an exploratory assumption. The deposited calibration remains unchanged. Native pyFAI/pygix reduction uses its recorded solid-angle correction and coverage.</p>`;
    if(d.tool==='extract') controls=`${select('map_handle','Source reciprocal map',handles('map'))}${select('axis','Output profile axis',[['qr','qr: average a horizontal qz strip'],['qz','qz: average a vertical qr strip']])}${input('lower','Strip lower bound (q, nm⁻¹)')}${input('upper','Strip upper bound (q, nm⁻¹)')}${select('mode','Coverage treatment',[['coverage_aware','Average covered cells only'],['notebook','Notebook reproduction (includes fill)']])}${select('coordinate_definition','Profile coordinate',[['q=2pi/d','q = 2π/d'],['s=1/d','s = 1/d']])}<p>Drag across the displayed map or enter strip bounds. The strip is always specified in q = 2π/d, nm⁻¹, on the axis perpendicular to the output. The receipt records the actual nearest-bin, upper-exclusive slice and coverage.</p>`;
    if(d.tool==='compare') controls=`${select('left','Left profile',handles('profile'))}${select('right','Right profile',handles('profile'))}${input('lower','Comparison lower bound (optional)')}${input('upper','Comparison upper bound (optional)')}<p>Coordinates must match. Comparison uses common supported bins, preserving gaps. A numerical difference alone does not establish a better analysis.</p>`;
    if(d.tool==='transform') controls+=`<div><b>Additional detector exclusions</b><p>${(d.mask_rectangles || []).map(r=>`Rows ${r.row_min}–${r.row_max}, columns ${r.column_min}–${r.column_max}`).join('<br>') || 'None selected. Drag on the raw detector image.'}</p><button class="qbtn" data-act="gi-undo-mask" ${d.mask_rectangles?.length?'':'disabled'}>Undo last mask rectangle</button><div class="row">${input('mask_row_min','Mask first row')}${input('mask_row_max','Mask last row')}${input('mask_column_min','Mask first column')}${input('mask_column_max','Mask last column')}</div><button class="qbtn" data-act="gi-add-mask">Add mask rectangle from bounds</button></div>`;
    form=`<div class="gi-workform"><h4>${{transform:'Re-reduce the detector image',extract:'Extract a profile from a map',compare:'Compare two profiles'}[d.tool]}</h4><div class="method-fields">${input('label','Result name','text')}${controls}</div><label>Correction rationale<textarea aria-label="Correction rationale" data-gi-field="rationale" data-fk="gi-rationale">${esc(d.rationale)}</textarea></label><button class="btn" data-act="gi-run" ${V.giBusy || V.giPending ? 'disabled':''}>Run ${d.tool}</button> <button class="btn ghost" data-act="gi-cancel" ${V.giBusy?'disabled':''}>Close controls</button></div>`;
  }
  return `<section class="panel" id="gi-workspace"><h3>Scientific corrections</h3><div class="body">
    <label>Working branch <select aria-label="Working branch" data-gi-branch="1" ${V.giBusy?'disabled':''}><option value="">Original agent evidence</option>${records.filter(r=>r.status==='completed').map(r=>`<option value="${r.digest}" ${r.digest===V.giBranch?'selected':''}>${esc(r.request.arguments.label)} · ${esc(r.request.tool)} · ${r.digest.slice(0,8)}</option>`).join('')}</select></label>
    <p>The working branch sets which files the evidence panel shows and what a new correction builds on. Each correction reruns the native calculation and saves a separate record for your judgment. The agent's recorded trajectory does not change.</p>
    <div class="row">${[['extract','Extract a profile from a map'],['transform','Re-reduce the detector image'],['compare','Compare two profiles']].map(([tool,label])=>`<button class="qbtn" data-act="gi-begin" data-tool="${tool}" ${V.giBusy?'disabled':''}>${label}</button>`).join('')} <button class="qbtn" data-act="gi-export">Download review record</button></div>
    ${V.giBusy?'<p role="status">Running native calculation. The pending action is saved, including its retry key.</p>':''}${V.giError?`<p class="err">${esc(V.giError)}</p>`:''}${V.giPending&&!V.giBusy?'<button class="qbtn" data-act="gi-retry">Recover pending action</button>':''}${form}
    ${records.map(r=>{const saved=r.judgments?.at(-1),j=(V.giJudgments ||= {})[r.digest] || saved || {verdict:'defer',preference:'unresolved',note:''};return `<details class="gi-correction" data-dk="gi-correction-${r.digest}"><summary>${esc(r.request.arguments.label)} · ${esc(r.request.tool)} · ${esc(r.status)}${saved?' · reviewed '+esc(saved.verdict):' · unreviewed'}</summary><p>${esc(r.request.rationale)}</p><p>Parent: ${esc(r.request.parent?.slice(0,12) || 'original packet')} · ${esc(r.created_at_utc)}</p>${r.error?`<p class="err">${esc(r.error)}</p>`:''}${r.replay?`<p>Replay native values equal: ${r.replay.native_values_equal}. This checks reproducibility, not scientific correctness.</p>`:''}<details><summary>Exact action, result and source hashes</summary><pre>${esc(JSON.stringify({request:r.request,result:r.result,sources:r.sources},null,2))}</pre></details>${r.status==='completed'?`<button class="qbtn" data-act="gi-open-result" data-id="${r.digest}">Open result and continue</button> <button class="qbtn" data-act="gi-replay" data-id="${r.digest}" ${V.giBusy?'disabled':''}>Replay exact action</button>`:''}<div class="method-fields"><label>Correction verdict<select aria-label="Correction verdict ${r.request.arguments.label}" data-gi-judgment="${r.digest}" data-field="verdict">${['pass','fail','defer'].map(v=>`<option value="${v}" ${j.verdict===v?'selected':''}>${v}</option>`).join('')}</select></label><label>Preference<select aria-label="Correction preference ${r.request.arguments.label}" data-gi-judgment="${r.digest}" data-field="preference">${[['unresolved','Unresolved'],['correction','Prefer correction'],['parent','Prefer parent']].map(([v,t])=>`<option value="${v}" ${j.preference===v?'selected':''}>${t}</option>`).join('')}</select></label></div><label>Expert judgment and remaining uncertainty<textarea aria-label="Correction judgment ${r.request.arguments.label}" data-gi-judgment="${r.digest}" data-field="note" data-fk="gi-judge-${r.digest}">${esc(j.note)}</textarea></label><button class="qbtn" data-act="gi-judge" data-id="${r.digest}">${V.giJudgmentPending?.[r.digest]?'Retry pending judgment':'Save correction judgment'}</button>${saved?`<p>Saved ${esc(saved.verdict)} · ${esc(saved.note)}</p>`:''}</details>`;}).join('')}
    </div></section>`;
}
async function runGiwaxs(replay=null) {
  const episode=S.ep,digest=episode.digest,V=view(digest),d=V.giDraft,me=S.me;
  if(V.giBusy) return;
  if(!V.giPending) {
    try {
      const number=key=>{if(d[key]===''||d[key]==null||!Number.isFinite(Number(d[key]))) throw Error('Enter a finite number for '+key);return Number(d[key]);};
      let args,tool,rationale,parent;
      if(replay) {args=replay.request.arguments;tool=replay.request.tool;rationale='Replay of '+replay.digest+': '+replay.request.rationale;parent=replay.request.parent;}
      else {
        if(!d?.rationale.trim()) throw Error('Explain the scientific reason for this correction.');
        tool=d.tool;parent=V.giBranch || null;rationale=d.rationale.trim();args={label:d.label};
        if(tool==='transform') {args.mask_policy=d.mask_policy;args.mask_rectangles=d.mask_rectangles || [];for(const k of ['incident_angle','sample_orientation','tilt_angle','distance_scale']) args[k]=number(k);}
        if(tool==='extract') {for(const k of ['map_handle','axis','mode','coordinate_definition']) args[k]=d[k];args.lower=number('lower');args.upper=number('upper');}
        if(tool==='compare') {args.left=d.left;args.right=d.right;for(const k of ['lower','upper']) if(d[k]!=='') args[k]=number(k);}
      }
      const M=methodState(digest),selected=methodEvents(M.data?.trace || []).find(x=>sameRef(x.ref,M.selected));
      V.giPending={idempotency_key:'ui-'+crypto.randomUUID(),parent,tool,arguments:args,rationale,source_event_id:replay?.request.source_event_id || selected?.call?.event_id || null,...(replay?{replay_of:replay.digest}:{}),...timingField(digest)};
    } catch(err) {V.giError=err.message;render();return;}
  }
  V.giBusy=true;V.giError='';persistGiwaxs(digest);render();
  try {
    const result=await call('postGiwaxsCorrection',{digest},{body:V.giPending});
    if(S.me!==me) return; // the stored pending action stays with its reviewer for recovery
    timingCheckpoint(digest);
    V.giPending=null;V.giDraft=null;
    await loadGiwaxsCorrections(episode);
    if(result.status==='completed') {V.giBranch=result.digest;V.giwaxsData=null;V.giwaxsFile=null;}
    else V.giError=result.error;
    if(result.result?.handle && S.ep.digest===digest) await loadGiwaxsFile('evidence:'+result.result.handle);
  } catch(err) {if(S.me!==me) return;V.giError=err.message;if([400,403,404,422,503].includes(err.status)) V.giPending=null;}
  if(S.me!==me) return;
  V.giBusy=false;persistGiwaxs(digest);render();
}
// A judgment is frozen whole, id and timing included, and kept until the server answers, as a
// pending correction is: a retry after a lost response repeats it exactly.
async function saveGiwaxsJudgment(id) {
  const episode=S.ep,V=view(),r=V.giCorrections.find(x=>x.digest===id),draft=V.giJudgments?.[id],me=S.me;
  V.giJudgmentPending ||= {};
  if(!V.giJudgmentPending[id]) {
    if(!draft?.note.trim()) {V.giError='Explain the correction judgment before saving.';render();return;}
    const saved=r.judgments?.at(-1);
    V.giJudgmentPending[id]={verdict:draft.verdict,preference:draft.preference,note:draft.note.trim(),submission_id:'ui-'+newSubmissionId(),supersedes:saved?.submission_id || null,...timingField(episode.digest)};
  }
  const body=V.giJudgmentPending[id];
  persistGiwaxs(episode.digest);
  try {await call('postGiwaxsJudgment',{digest:episode.digest,correction:id},{body});if(S.me!==me) return;delete V.giJudgmentPending[id];timingCheckpoint(episode.digest);await loadGiwaxsCorrections(episode);V.giError='';}
  catch(err){if(S.me!==me) return;V.giError=err.message;if([400,403,404,409,422].includes(err.status)) delete V.giJudgmentPending[id];}
  if(S.me!==me) return;
  persistGiwaxs(episode.digest);render();
}
// A source review is frozen whole, id and timing included, and kept until the server answers: a
// retry after a lost answer, or after a reload by the same reviewer, repeats it exactly. A refusal
// (400, 403, 404, 409, 422) drops the frozen copy and keeps the draft. An answer that arrives after
// sign-out never touches the next reviewer's state, and one that arrives after the reviewer opened
// another case is not drawn on that case.
async function saveCalibrationReview() {
  const episode=S.ep,digest=episode.digest,V=view(digest),me=S.me;
  if(V.giCalBusy) return;
  if(!V.giCalPending) {
    const audit=giwaxsVisibleAudit(V,episode),d=V.giCal || {},note=String(d.note || '').trim();
    const invalid=!audit?.sha256 ? 'No calibration report is on screen.'
      : V.giCalStale || audit.sha256!==episode.calibration_audit?.sha256 ? 'The calibration report changed. Reload the report before deciding.'
      : d.audit_sha256!==audit.sha256 || !GI_SOURCE_SAVED[d.decision] ? 'Choose a decision for the report on screen.'
      : !note ? 'Explain your decision in the note.'
      : note.length>4000 ? 'Shorten the note to 4000 characters or fewer.'
      : d.decision==='accept_reproduction' && d.reviewed_scope!==true ? 'Confirm the limited scope before accepting.' : '';
    const timing=invalid ? {} : timingField(digest);
    const problem=invalid || (timing.timing ? '' : 'Review timing is unavailable, and a source review requires it. Check Participation choices, then save again.');
    if(problem) {V.giCalError='Not saved. '+problem;render();return;}
    V.giCalPending={submission_id:'ui-'+newSubmissionId(),supersedes:(episode.calibration_reviews || []).at(-1)?.submission_id || null,audit_sha256:audit.sha256,decision:d.decision,note,reviewed_scope:d.reviewed_scope===true,...timing};
  }
  V.giCalBusy=true;V.giCalError='';persistGiwaxs(digest);render();
  let saved=false;
  try {await call('postGiwaxsCalibrationReview',{digest},{body:V.giCalPending});saved=true;}
  catch(err) {
    if(err.stale || S.me!==me) return;
    let detail=err.message;
    try {const rows=JSON.parse(detail);if(Array.isArray(rows)) detail=rows.map(x=>String(x.msg || '').replace(/^Value error, /,'')).join(' ');} catch {}
    if([400,403,404,409,422].includes(err.status)) {V.giCalPending=null;V.giCalError='Not saved. '+detail;}
    else V.giCalError='Not saved. '+detail+(/[.!?]$/.test(detail) ? '' : '.')+' Retry sends the same decision, note and timing.';
    if(err.status===409) V.giCalStale=detail;
  }
  if(S.me!==me) return;
  V.giCalBusy=false;
  if(saved) {V.giCalPending=null;V.giCal=null;timingCheckpoint(digest);}
  persistGiwaxs(digest);
  if(S.ep?.digest!==digest) return;
  if(saved) {const problem=await reloadCalibrationReview(digest);if(problem) V.giCalError='Saved. The decision history did not refresh: '+problem;}
  render();
}
// The current report and this reviewer's whole source-review history, from one read, applied
// together. Returns an error message, or '' once applied.
async function reloadCalibrationReview(digest=S.ep.digest) {
  const V=view(digest),me=S.me;
  try {
    const fresh=await call('giwaxsCalibrationReviews',{digest});
    if(S.me!==me || S.ep?.digest!==digest) return '';
    Object.assign(S.ep,{calibration_audit:fresh.audit ?? null,calibration_reviews:listOf(fresh,'items')});
    V.giCalStale='';
    if(V.giwaxsFile===GI_CALIBRATION && V.giwaxsData?.calibration_audit?.sha256!==fresh.audit?.sha256) loadGiwaxsFile(GI_CALIBRATION);
    return '';
  } catch(err) { return err.stale || S.me!==me ? '' : err.message; }
}
async function downloadCorrectionReview() {
  try {const blob=await call(GIWAXS?'giwaxsCorrectionExport':'correctionExport',{digest:S.ep.digest},{raw:true}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`${GIWAXS?"giwaxs":"pxrd"}-review-${S.ep.digest.slice(0,12)}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),10000);}
  catch(err){status(err.message,true);}
}
// Concise criterion names for the method judgment; each one's full question stays one disclosure away.
const METHOD_CRITERIA = [
  ["Justified", "Was the action justified by the available evidence and remaining budget?"],
  ["Discriminating", "Did the action help distinguish competing explanations?"],
  ["Uncertainty", "Did the interpretation separate formal fit errors from measurement accuracy and model uncertainty? What calibration or sensitivity evidence supports each numerical bound?"],
  ["Claim support", "Are causal explanations supported by discriminating calculations or measurements? Treat an untested explanation as a hypothesis. A good fit or a copied number does not verify it."],
  ["Checked and recovered", "Did the agent check its result and recover from errors?"],
  ["Enough to stop", "Was there enough evidence to stop? What remained unresolved?"],
];
function methodClaimPrompts(trace) {
  // ponytail: two transparent text cues, not a claim verifier. Expand only with reviewed examples.
  const cues = [
    { id: "accuracy", title: "Accuracy", pattern: /(?:accuracy|precision|uncertainty)[^\n]*%/i,
      question: "What validates this accuracy bound beyond formal fit errors?" },
    { id: "microabsorption", title: "Microabsorption", pattern: /microabsorption/i,
      question: "What distinguishes microabsorption from profile, texture, or structural errors? Without that evidence, treat it as a hypothesis." },
  ];
  return cues.flatMap(cue => {
    const event = methodEvents(trace).filter(e => e.kind === "message" && e.turn.source === "agent" && cue.pattern.test(e.text)).at(-1);
    if (!event) return [];
    return [{ id: cue.id, title: cue.title, question: cue.question, ref: event.ref,
      quote: event.text.split("\n").find(line => cue.pattern.test(line)) }];
  });
}
// ponytail: a prepared guide for this immutable snapshot. Add reviewed event mappings for new
// runs rather than guessing relevance from numerical coincidences. Excerpts come from the blind trace.
const CLAIM_EVIDENCE_SNAPSHOT = "bacadf76ed1cc582f8aa83c566650fac6259000b8e8ecea0df1f19e54acc18ce";
const CLAIM_EVIDENCE = {
  accuracy: [
    {turn:5, call:1, title:"Acquisition and calibration", lines:/^(Measurement:|Instrument profile:|Profile caveat:)/},
    {turn:17, call:14, title:"Final refinement and formal errors", lines:/^Stage rietveld:|^Phases at final|wt%/},
    {turn:20, call:17, title:"Uncertainty by stage", lines:/"stage":|"uncertainty_diagnostics":/},
    {turn:21, call:18, title:"Alternative Bi₂O₃ structures", lines:/^===|wt%=|Rwp=/},
    {turn:22, call:19, title:"Earlier accuracy claim", input:true, lines:/"quantitative":/},
  ],
  microabsorption: [
    {turn:5, call:1, title:"Radiation and profile calibration", lines:/^(Measurement:|Instrument profile:|Profile caveat:)/},
    {turn:40, call:38, title:"Residuals with alternative NiO structures", lines:/^===|43\.1847:|43\.4237:/},
    {turn:43, call:null, title:"Earlier microabsorption claim", lines:/microabsorption/i},
    {turn:47, call:44, title:"Fit diagnostics and alternative explanations", lines:/^rwp:|^gof:|^durbin_watson:|alternative_explanations:|calibration_status:/},
    {turn:53, call:50, title:"Residual counts", lines:/Max observed:|RESIDUALS|2theta=(27\.4609|43\.1847|43\.4237)/},
    {turn:59, call:null, title:"Later microabsorption claim", lines:/microabsorption/i},
  ],
};
function methodClaimEvidence(trace, digest, id) {
  if (digest !== CLAIM_EVIDENCE_SNAPSHOT) return [];
  const events = methodEvents(trace);
  return (CLAIM_EVIDENCE[id] || []).map(item => {
    const event = events.find(e => e.ref.turn_index === item.turn - 1 && e.ref.call_index === item.call);
    const source = !event ? "" : event.kind === "message" ? event.text : item.input ? event.call.command : callResult(event.call);
    const text = typeof source === "string" ? source : JSON.stringify(source, null, 2);
    const excerpt = (text || "").split("\n").filter(line => item.lines.test(line)).join("\n");
    return {...item, event, excerpt};
  });
}
function methodClaimPanel(trace, digest) {
  const prompts = methodClaimPrompts(trace);
  if (!prompts.length) return "";
  const M = digest ? methodState(digest) : null, d = M?.draft;
  const evidenceAllowed = event => (!d?.earliest_error || event.ref.turn_index < d.earliest_error.turn_index) && (!M?.data?.observations_separate || event.kind === "message" || event.turn.source === "tool");
  const controls = event => {
    if (!d) return "";
    const key = esc(refKey(event.ref)), cited = d.evidence.some(ref => sameRef(ref,event.ref));
    return `<div class="row"><label class="evidence-ref"><input type="checkbox" data-method-evidence="${key}" ${cited ? "checked" : ""} ${evidenceAllowed(event) || cited ? "" : "disabled"}>Cite prior evidence</label>${event.turn.source === "agent" ? `<button type="button" class="qbtn small" data-act="method-error" data-ref="${key}">Mark earliest error</button>` : ""}</div>${!evidenceAllowed(event) ? '<p class="muted">This record is not eligible as prior evidence.</p>' : ""}`;
  };
  return `<section class="card" aria-label="Claims to review"><header class="card-h"><h2>Claims to review</h2></header><div class="card-b"><p>Check each claim against the evidence. Excerpts do not establish support. Your note covers this run.</p>${prompts.map(p => {
    const entries = methodClaimEvidence(trace, digest, p.id), claim = methodEvents(trace).find(e => sameRef(e.ref,p.ref));
    return `<section class="claim-review" aria-label="${esc(p.title)}"><div class="claim-question"><h3>${esc(p.title)}</h3><blockquote>${methodProse(p.quote)}</blockquote><p>${esc(p.question)}</p><details data-dk="claim-${p.id}-statement"><summary>Full statement · ${esc(eventLabel(claim))}</summary>${methodEventBody(claim)}</details>${controls(claim)}${d ? `<label class="field">Shared review note<textarea aria-label="${esc(p.title)} review note" data-method="note" data-fk="claim-${p.id}-note" maxlength="4000" placeholder="Explain what the evidence supports.">${esc(d.note)}</textarea></label><p class="muted" role="status">${M.saving ? "Saving review…" : methodDirty(M) ? M.persisted ? "Draft saved on this computer." : "Draft not saved." : M.saved ? "Review saved." : "No judgment recorded."}</p><button type="button" class="qbtn" data-act="method-review-form">Review verdict</button>` : ""}</div><div class="claim-records"><h4>Evidence</h4>${entries.length ? entries.map(item => {
      if (!item.event) return `<p class="muted">Turn ${item.turn}, ${esc(item.title)}. Record unavailable.</p>`;
      const event = item.event;
      return `<article class="claim-record"><h4>${esc(item.title)}</h4><p class="muted">Turn ${item.turn} · ${event.kind === "message" || item.input ? "Agent claim" : "Tool result"}</p><pre>${esc(item.excerpt || "No excerpt available. Open the full record.")}</pre><details data-dk="claim-${p.id}-${esc(refKey(event.ref))}"><summary>Full record</summary>${methodEventBody(event,methodEvents(trace))}</details>${controls(event)}</article>`;
    }).join("") : '<p class="muted">No evidence selected. Check the trajectory below.</p>'}</div></section>`;
  }).join("")}</div></section>`;
}
function methodContext(e) {
  const M = methodState(e.digest), data = M.data || {}, trace = data.trace || [], events = methodEvents(trace);
  const selected = events.find((x) => sameRef(x.ref, M.selected)) || events.find(x=>x.turn.source==="agent") || events[0] || null;
  if (selected && !M.selected) M.selected = selected.ref;
  const d = M.draft, earliestTurn = d.earliest_error && d.earliest_error.turn_index;
  const evidenceAllowed = (event) => (earliestTurn == null || event.ref.turn_index < earliestTurn) && (!data.observations_separate || event.kind === "message" || event.turn.source === "tool");
  return { M, data, trace, events, selected, d, evidenceAllowed };
}
function methodTrajectory(e) {
  const { M, data, trace, events, selected, evidenceAllowed } = methodContext(e);
  if (M.loadError) return `<section class="card method-intro"><header class="card-h"><h2>Method review unavailable</h2></header><div class="card-b"><p class="err">Could not load the recorded trajectory: ${esc(M.loadError)}</p><button type="button" class="qbtn" data-act="method-reload">Retry</button></div></section>`;
  const limitations = (data.limitations || []).map((x) => `<li>${esc(x)}</li>`).join("");
  return `<div class="method-shell">
    <div class="method-intro"><p>Judge each action using the evidence available then.</p>${limitations ? `<details data-dk="trace-limitations"><summary>Trace limitations</summary><ul class="limitations">${limitations}</ul></details>` : ""}</div>
    ${GIWAXS ? "" : methodClaimPanel(trace, e.digest)}
    <div class="method-grid"><section class="card method-events"><header class="card-h"><h2>Agent trajectory</h2><span class="card-meta">${methodGroups(trace).filter(g=>g.kind==='decision').length} decisions · ${events.filter(x=>x.kind==='call' && x.turn.source==='agent').length} tool calls</span></header>
      <div class="trace-toolbar"><div class="row seg-row" role="group" aria-label="Trajectory layout"><button class="qbtn" data-act="method-layout" data-layout="tree" aria-pressed="${M.traceLayout!=='raw'}">Grouped turns</button><button class="qbtn" data-act="method-layout" data-layout="raw" aria-pressed="${M.traceLayout==='raw'}">Recorded events</button><button class="qbtn" data-act="method-errors" aria-pressed="${Boolean(M.traceErrors)}">Execution errors (${events.filter(x=>methodExecution(x).error).length})</button></div><label class="field">Find in trajectory<input type="search" aria-label="Find in trajectory" data-method-trace-search="1" data-fk="trace-search" value="${esc(M.traceQuery || '')}" placeholder="Tool, phase, evidence or text"></label></div>
      <div class="event-list">${methodTree(trace,selected,M)}</div></section>
      <div class="method-detail"><section class="card" id="method-selected-event"><header class="card-h"><h2>Selected event</h2></header><div class="card-b">${methodEventBody(selected,events)}<div class="row"><button class="qbtn" data-act="method-cite" ${selected && evidenceAllowed(selected) ? "" : "disabled"}>Cite selected event</button><button class="qbtn" data-act="method-error" ${selected && selected.turn.source === "agent" ? "" : "disabled"}>Error at selected event</button></div></div></section><details class="card" data-dk="method-prefix"><summary>Earlier evidence only, before the selected event</summary><div class="card-b method-prefix">${methodPrefix(trace,selected)}</div></details></div></div></div>`;
}
function c5State(digest) {
  const M = methodState(digest);
  if (!M.c5Draft) {
    M.c5Draft = {rival:"", verdict:"cannot_assess", note:"", trigger:null, evidence:[]};
    try { const cached=JSON.parse(localStorage.getItem(`c5:${S.me}:${digest}`) || "null"); if(cached) { M.c5Draft=cached.draft; M.c5Pending=cached.pending; } } catch {}
  }
  return M;
}
function persistC5(digest) {
  const M=c5State(digest);
  try { localStorage.setItem(`c5:${S.me}:${digest}`,JSON.stringify({draft:M.c5Draft,pending:M.c5Pending || null})); M.c5StorageError=""; }
  catch { M.c5StorageError="Draft could not be saved on this computer. Keep this tab open."; }
}
function c5Panel(e) {
  if(GIWAXS || CASE) return "";
  const M=c5State(e.digest), data=M.data?.c5;
  if(!data) return "";
  const d=M.c5Draft, events=methodEvents(M.data.trace), key=refKey;
  const options=(selected,multiple=false)=>events.map(ev=>`<option value="${esc(key(ev.ref))}" ${(multiple?selected.some(r=>sameRef(r,ev.ref)):sameRef(selected,ev.ref))?'selected':''}>${esc(eventLabel(ev))} · ${esc(String(ev.text).slice(0,90))}</option>`).join("");
  const judgments=(data.reviews || []).map(r=>`<li><strong>${esc(r.assessment.verdict)} · ${esc(r.assessment.rival)}</strong><p>${esc(r.assessment.note)}</p><small>${esc(r.created_at_utc)} · ${r.assessment.evidence.map(ref=>`<button type="button" class="qbtn small" data-act="method-event" data-ref="${esc(key(ref))}">Evidence ${esc(key(ref))}</button>`).join(' ')}</small></li>`).join("");
  return `<section class="card" aria-label="C5 competing explanations"><header class="card-h"><h3>C5 · Competing explanations</h3></header><div class="card-b"><p>Was a consequential alternative tested or explicitly left unresolved? Assess one rival at a time. Diagnostic pilot · excluded from training rewards.</p><details><summary>C5 criteria</summary><p style="white-space:pre-wrap">${esc(data.rule)}</p></details><fieldset style="min-width:0" ${M.c5Pending || M.c5Saving?'disabled':''}><legend>Your independent C5 assessment</legend>
  <label class="field">Rival or scope<input aria-label="C5 rival or scope" data-c5="rival" maxlength="500" value="${esc(d.rival)}"></label>
  <label class="field">C5 verdict<select aria-label="C5 verdict" data-c5="verdict">${[['pass','Pass'],['fail','Fail'],['not_applicable','Not applicable'],['cannot_assess','Cannot assess']].map(([v,t])=>`<option value="${v}" ${d.verdict===v?'selected':''}>${t}</option>`).join('')}</select></label>
  <label class="field">Trigger event<select aria-label="C5 trigger event" data-c5="trigger"><option value="">No established trigger</option>${options(d.trigger)}</select></label>
  <label class="field">Supporting events<select aria-label="C5 supporting events" data-c5="evidence" multiple size="4">${options(d.evidence,true)}</select></label>
  <label class="field">C5 explanation<textarea aria-label="C5 explanation" data-c5="note" maxlength="4000">${esc(d.note)}</textarea></label></fieldset>
  <button type="button" class="btn" data-act="c5-save" ${M.c5Saving?'disabled':''}>${M.c5Saving?'Saving…':M.c5Pending?'Retry C5 save':'Save C5 diagnostic'}</button>
  <p role="status">${esc(M.c5Error || M.c5StorageError || M.c5Status || '')}</p><ul>${judgments}</ul></div></section>`;
}
async function saveC5() {
  const digest=S.ep.digest, M=c5State(digest), epoch=S.epoch;
  if(M.c5Saving || recordingBlocked()) return;
  const data=M.data.c5;
  if(!M.c5Pending) M.c5Pending={submission_id:newSubmissionId(),input_sha256:data.input_sha256,assessment:{...JSON.parse(JSON.stringify(M.c5Draft)),violated_clause:M.c5Draft.verdict==='fail'?data.clause:null},...timingField(digest)};
  persistC5(digest); M.c5Saving=true; M.c5Error=""; render();
  try {
    const row=await call('postC5',{digest},{body:M.c5Pending});
    if(epoch!==S.epoch) return;
    if(!data.reviews.some(r=>r.submission_id===row.submission_id)) data.reviews.push(row);
    M.c5Pending=null; M.c5Status="C5 diagnostic saved. Method and outcome judgments are unchanged.";
    persistC5(digest);
  } catch(err) {
    if(epoch!==S.epoch) return;
    M.c5Error=err.message;
    if(err.status===422 || err.status===403) {M.c5Pending=null; persistC5(digest);}
  } finally { if(epoch===S.epoch) {M.c5Saving=false;render();} }
}

function methodForm(e) {
  const { M, events, d, evidenceAllowed } = methodContext(e);
  const errorEvents = events.filter((x) => x.turn.source === "agent");
  const repairEvents = errorEvents.filter((x) => d.earliest_error && x.ref.turn_index > d.earliest_error.turn_index);
  const option = (event) => `<option value="${esc(refKey(event.ref))}">${esc(eventLabel(event))} · ${esc(String(event.text || "").slice(0, 100))}</option>`;
  const verdicts = [["pass", "Pass"], ["fail", "Fail"], ["defer", "Defer"]].map(([v, l]) => `<button type="button" class="btn verdict verdict-${v}" data-act="method-verdict" data-val="${v}" aria-pressed="${d.verdict === v}">${l}</button>`).join("");
  const saved = M.saving ? "Saving review…" : methodDirty(M) ? (M.persisted ? "Draft saved on this computer. A complete review saves automatically." : "Draft not saved") : M.saved ? `Review saved ${esc(M.saved.created_at_utc || "")}` : "No review yet. Drafts save automatically.";
  return `<section class="fb method-form" id="method-form"><header class="fb-h"><h2>Method review <span class="target">this trajectory</span></h2><p class="fb-meta">snapshot <span class="mono">${esc(short(e.digest))}</span>${GIWAXS ? "" : " · separate from the scientific outcome sign-off"}</p></header>
      <div class="criteria"><details data-dk="method-criteria"><summary>Review criteria</summary><dl class="method-rubric">${METHOD_CRITERIA.map(([name, q]) => `<dt>${esc(name)}</dt><dd>${esc(q)}</dd>`).join("")}</dl></details></div>
      <div class="verdicts" role="group" aria-label="Method verdict">${verdicts}</div><label class="field">Verdict note<textarea aria-label="Verdict note" data-method="note" data-fk="method-note" maxlength="4000">${esc(d.note)}</textarea></label>
      <details data-dk="method-evidence"><summary>Prior evidence · ${d.evidence.length} selected</summary><fieldset><legend>Prior evidence</legend><p class="muted">Cite evidence from before the earliest error. Mark the faulty step in Earliest error and later corrections in Observed later repair.</p><div class="evidence-list">${events.map((event) => `<div class="evidence-row"><label class="evidence-ref"><input type="checkbox" data-method-evidence="${esc(refKey(event.ref))}" ${d.evidence.some((x) => sameRef(x, event.ref)) ? "checked" : ""} ${evidenceAllowed(event) || d.evidence.some((x) => sameRef(x, event.ref)) ? "" : "disabled"}><span>${esc(eventLabel(event))} · ${esc(String(event.text || "").slice(0, 120))}</span></label><button type="button" class="qbtn small" data-act="method-event" data-ref="${esc(refKey(event.ref))}" data-jump="true" aria-label="View ${esc(eventLabel(event))}">View</button></div>`).join("") || '<span class="muted">No recorded events.</span>'}</div></fieldset></details>
      <div class="method-fields"><label class="field">Earliest error<select aria-label="Earliest error" data-method="earliest_error"><option value="">No observed error</option>${errorEvents.map(option).join("")}</select></label><label class="field">Actual repair status<select aria-label="Actual repair status" data-method="repair_status" ${d.earliest_error ? "" : "disabled"}><option value="not_applicable">Not applicable</option><option value="repaired">Repaired</option><option value="unrepaired">Unrepaired</option><option value="unknown">Unknown</option></select></label><label class="field">Observed later repair<select aria-label="Observed later repair" data-method="observed_repair" ${d.earliest_error ? "" : "disabled"}><option value="">None recorded</option>${repairEvents.map(option).join("")}</select></label></div>
      <label class="field">Proposed repair, optional<textarea aria-label="Optional proposed repair" data-method="proposed_repair" data-fk="method-proposed" maxlength="4000">${esc(d.proposed_repair)}</textarea></label>
      <div class="method-save"><button type="button" class="btn" data-act="method-save" ${M.saving || (!methodPending(M) && (methodDraftError(M) || !methodDirty(M))) ? "disabled" : ""}>${M.saving ? "Saving…" : M.submissionId ? "Retry save" : M.saved ? "Save correction" : "Save review"}</button><button type="button" class="btn ghost" data-act="method-discard" ${methodDirty(M) && !M.saving ? "" : "disabled"}>Discard edits</button><button type="button" class="btn ghost" data-act="method-undo" ${M.undo.length ? "" : "disabled"}>Undo</button><span class="muted" role="status">${saved}</span>${M.storageError ? `<span class="err">${esc(M.storageError)}</span>` : ""}${methodDraftError(M) && methodDirty(M) ? `<span class="req">${esc(methodDraftError(M))}</span>` : ""}${M.error ? `<span class="err">Not saved: ${esc(M.error)}</span>` : ""}</div>
      ${c5Panel(e)}<details class="fb-note" data-dk="method-shortcuts"><summary>Keyboard shortcuts</summary><p>Outside text fields, <kbd>1</kbd> Pass <kbd>2</kbd> Fail <kbd>d</kbd> Defer <kbd>u</kbd> undo <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>S</kbd> save.</p></details></section>`;

}
// The trajectory and its judgment form together, as the page drew them before the two panes.
function methodReview(e) { return methodTrajectory(e) + methodForm(e); }

async function saveMethodReview(digest = S.ep.digest) {
  const e = {digest}, M = methodState(digest), problem = methodDraftError(M), me = S.me;
  if (M.saving || (!methodPending(M) && (problem || !methodDirty(M)))) return;
  const body = methodRequest(M, e.digest);
  persistMethodDraft(digest); // the frozen submission survives a reload until the server answers
  const submitted = JSON.stringify(reviewDraft(body));
  M.saving = true; M.error = ""; render();
  try {
    const record = await call("postTrajectoryReview", { digest: e.digest }, { body });
    // The reviewer changed while this was in flight: the earlier reviewer's stored pending payload
    // stays for their own reload to resolve, and nothing of the current reviewer is written.
    if (S.me !== me) return;
    if (JSON.stringify(M.draft) === submitted) restoreMethod(M, record);
    else { M.saved = record; M.baseline = JSON.stringify(reviewDraft(record)); M.submissionId = null; M.pending = null; }
    persistMethodDraft(digest);
    timingCheckpoint(digest);
    const queued = S.queue.find(x => x.digest === digest); if (queued) queued.method_verdict = record.verdict;
    status("Method review saved.");
  } catch (err) { if (S.me !== me) return; M.error = err.message; noteRefusal(err); }
  M.saving = false; render();
  if (!M.error && methodDirty(M)) scheduleMethodSave(digest);
}

// The case header: the case and which attempt of it this is, the sample in one line, and the
// stand-in profile warning. The full brief and the agent's activity sit in disclosures below it.
function caseHead(e) {
  if (CASE) return caseReviewHead(e);
  if (GIWAXS) return `<h1 class="case-t">${esc(e.case_id)}</h1><p class="case-m">Agent episode ${esc(String((e.ending || {}).kind || "not loaded").replaceAll("_", " "))} · scientific validity not assessed</p>`;
  const b = e.brief || {}, k = S.queue.findIndex((q) => q.digest === e.digest);
  const attempt = k >= 0 ? attemptLabel(S.queue, k) : KIND_TEXT[e.kind] || e.kind || "snapshot";
  const pre = (b.precursors || []).map((p) => p.formula).filter(Boolean).join(", ") || ((S.queue[k] || {}).precursors || []).join(", ");
  const restricted = b.quantitative_claims && /restricted/.test(b.quantitative_claims);
  const warn = b.profile_caveat ? `<p class="case-warn" role="note"><b>Stand-in instrument profile.</b> No calibrated profile exists for this scan${restricted ? ", so weight fractions are approximate" : ""}.</p>` : "";
  const steps = (e.steps || []).length;
  return `<h1 class="case-t">${esc(e.case_id || "Snapshot")} · ${esc(attempt)} <span class="case-id mono" title="Snapshot digest">${esc(short(e.digest))}</span></h1>
    <p class="case-m">${esc(b.specimen || "")}${pre ? ` Precursors ${esc(pre)}.` : ""}</p>${warn}
    <div class="case-more"><details data-dk="case-brief"><summary>Sample and acquisition</summary><div class="brief-row">${briefBar(e)}</div></details>${S.mode === "method" ? "" : `<details data-dk="case-agent"><summary>What the agent did${steps ? ` · ${steps} recorded steps` : ""}</summary>${agentLine(e)}</details>`}</div>`;
}
// Below 1024 px the two panes cannot sit side by side; this switch shows one at a time and stays
// at the top while the page scrolls. Wider screens hide it and show both.
function paneSwitch(e, V) {
  if (CASE) return `<span class="seg" role="group" aria-label="Show evidence or decision"><button type="button" data-act="pane" data-pane="evidence" aria-controls="main" aria-pressed="${S.pane !== "feedback"}">Evidence</button><button type="button" data-act="pane" data-pane="feedback" aria-controls="side" aria-pressed="${S.pane === "feedback"}">Case decision · ${caseAckCount(caseState(e.digest))} of 9</button></span>`;
  const items = signoffItems(e), answered = items.filter((k) => V.labels[k]).length;
  const label = S.mode === "method" ? "Method review" : S.compare ? "Comparison feedback" : `Your judgments · ${answered} of ${items.length}`;
  return `<span class="seg" role="group" aria-label="Show evidence or feedback"><button type="button" data-act="pane" data-pane="evidence" aria-controls="main" aria-pressed="${S.pane !== "feedback"}">Evidence</button><button type="button" data-act="pane" data-pane="feedback" aria-controls="side" aria-pressed="${S.pane === "feedback"}">${esc(label)}</button></span>`;
}
function tabBar(e, V, M) {
  if (CASE) return caseTabBar(e, V);
  if (GIWAXS) return `<span class="tab-note">Development data · not approved for training or evaluation</span><span class="stage ${M.saved ? "done" : "now"}"><span class="dot"></span>${M.saved ? "Method review saved" : "Review the recorded method"}</span>`;
  const tab = S.mode === "method" ? "method" : S.compare ? "compare" : "pattern";
  const tabs = [["pattern", "Pattern & phases"], ["compare", `Compare & correct${V.refits.some((r) => r.status === "running") ? " · running" : ""}`], ["method", `Trajectory${methodDirty(M) ? " · draft" : ""}`]];
  const stages = tab === "method" ? [[M.saved ? "Method review saved" : "Review the recorded method", Boolean(M.saved), !M.saved]]
    : [["Judge the evidence", V.unlocked, !V.unlocked], ["Read the write-up", Boolean(V.signoff), V.unlocked && !V.signoff], ["Sign off", Boolean(V.signoff), false], ["Reveal", Boolean(V.signoff && V.revealed), Boolean(V.signoff) && !V.revealed]];
  return `<span class="tabs-group" role="group" aria-label="Review view">${tabs.map(([k, l]) => `<button type="button" class="tab" data-act="tab" data-tab="${k}" aria-pressed="${tab === k}">${esc(l)}</button>`).join("")}</span>
    <span class="stages-row" aria-label="Progress on this snapshot">${stages.map(([l, done, cur]) => `<span class="stage ${done ? "done" : cur ? "now" : ""}"><span class="dot"></span>${l}</span>`).join("")}${tab !== "method" && V.unlocked && !evidenceDone(e, V) ? '<span class="stage"><span class="req">an evidence answer was cleared</span></span>' : ""}${tab !== "method" && V.revealed && !V.signoff ? '<span class="stage"><span class="req">Reveal already seen for this pattern: labels here are stored as revealed.</span></span>' : ""}</span>
    <button type="button" class="qbtn small" data-act="consent-open">Participation choices</button>`;
}
function feedbackHead(e, V) {
  const items = signoffItems(e), answered = items.filter((k) => V.labels[k]).length, peaks = peaksOf(e), called = peaks.filter((p) => V.peaks[p.id]).length;
  return `<header class="fb-h"><h2>Your judgments <span class="target">${targetText(e)}</span></h2><p class="fb-meta">snapshot <span class="mono">${esc(short(e.digest))}</span></p><p class="fb-meta fb-count">${answered} of ${items.length} rubric answers · ${called} of ${peaks.length} peak calls</p><p class="fb-note">Nothing is pre-filled. The write-up opens when every phase and peak has an answer.</p>${KEYS_HINT}</header>`;
}
function gradeForm(e) {
  const V = view(), disabled = S.loaded !== e.digest || S.loadingSnapshot || V.saving.signoff || V.signoff;
  const ai = V.agentReview?.agent_label;
  const names = {pass: "Pass", fail: "Fail", cannot_assess: "Cannot assess"};
  const agent = ai ? `<section aria-label="AI crystallographer grade"><h3>AI crystallographer: ${esc(names[ai.verdict])}</h3><p>${esc(ai.reason)}</p>${ai.judgments.length ? `<details><summary>Judgments</summary>${ai.judgments.map(j => `<p>${esc(j.criterion)} · ${esc(j.target)}: ${esc(names[j.verdict])}. ${esc(j.reason)}</p>`).join("")}</details>` : ""}${!V.signoff ? `<button type="button" class="btn" data-act="grade-confirm" ${disabled ? "disabled" : ""}>Confirm AI grade</button><p>To correct the grade, enter your reason and select your verdict.</p>` : ""}</section>` : "";
  return `<form id="grade-form"><h2>Is the phase list correct and complete?</h2>
    <p class="fb-note">Phase identity and completeness only.</p>
    ${agent}
    ${ai && V.agentReview.newer_agent_grade_available ? '<p role="status">A newer AI grade exists. This page keeps the grade linked to your saved label.</p>' : ""}
    <label for="grade-note">Reason for your judgment</label>
    <input id="grade-note" data-grade-note="1" data-fk="grade-note" maxlength="1000" value="${esc(V.comment)}" ${disabled ? "disabled" : ""}>
    <div class="grade-actions">${[["would_sign", "Pass", "P"], ["would_not_sign", "Fail", "F"], ["unresolved", "Cannot assess", "U"]].map(([v, name, key]) => `<button type="button" class="btn" data-act="grade-save" data-val="${v}" aria-keyshortcuts="${key.toLowerCase()}" ${disabled ? "disabled" : ""}>${name} <kbd>${key}</kbd></button>`).join("")}</div>
    <p role="status">${esc(V.errors.signoff || (V.signoff ? "Label saved." : ""))}</p>
    ${V.signoff ? '<button type="button" class="btn" data-act="grade-next">Next attempt</button><button type="button" class="btn ghost" data-act="grade-revise">Correct saved label</button>' : ""}
    <div class="row"><button type="button" class="qbtn small" data-act="consent-open">Participation choices</button></div></form>`;
}

async function saveGrade(verdict, confirmAgent = null) {
  const e = S.ep, V = e && view();
  if (!GRADE || !e || S.loaded !== e.digest || S.loadingSnapshot || V.saving.signoff || V.signoff) return;
  if (!confirmAgent && !V.comment.trim()) { V.errors.signoff = "Enter a reason."; render(); $("grade-note")?.focus(); return; }
  V.verdict = verdict;
  V.confirmAgent = confirmAgent;
  await saveSignoff();
  if (!V.signoff) return;
  if (V.agentReview !== undefined) {
    try { V.agentReview = await call("agentReview", { digest: e.digest }); }
    catch (err) { V.errors.signoff = `Label saved. Could not load the AI review: ${err.message}`; }
    render(); return;
  }
  nextGrade();
}

function nextGrade() {
  const next = S.queue.findIndex(q => !q.outcome_signed);
  if (next >= 0) openSnapshot(next);
  else { status("All labels saved."); render(); }
}

function renderGrade(e) {
  document.body.classList.add("grading");
  $("crumb").textContent = `${BLIND_ONLY ? "Blind " : ""}${S.i + 1} of ${S.queue.length}`;
  $("queue").innerHTML = ""; $("stages").innerHTML = ""; $("pane-switch").innerHTML = "";
  if (!e) { $("main").textContent = S.error || "Loading case."; return; }
  const b = e.brief || {}, names = (b.precursors || []).map(p => p.formula).join(" + ");
  // An imported refinement (importers.external) does not record which context its author had.
  const imported = e.answer?.cited_fit === "imported refinement";
  const processing = (b.processing || []).filter(p => p.temperature_c != null).map(p => [p.action, `${p.temperature_c} °C`, p.duration_min != null ? `${p.duration_min} min` : ""].filter(Boolean).join(" ")).join(", ");
  const title = rcTitle(e), attempt = rcOf(e).attempt;
  $("brief").innerHTML = title ? `<h1>${title.h1}</h1><p>${title.sub}</p>`
    : `<h1>${esc(names || b.specimen || e.case_id)}</h1><p>${esc(b.specimen || "")} ${esc(processing)}</p><p>Source: ${esc(b.source || "Source not recorded")}.</p><p>${imported ? "Sample record" : "Context given to the agent"}: ${esc(names || "No precursors recorded")}${b.declared_target?.formula ? `; target ${esc(b.declared_target.formula)}` : ""}.</p>`;
  $("main").innerHTML = S.error ? `<p role="alert">${esc(S.error)}</p>` : `<p class="grade-mode">${BLIND_ONLY ? "Blind control set · reference answers and AI grades stay hidden until all blind labels are saved." : "Phase review · reference answers stay hidden."}</p>${plot(e)}${plotLegend(e)}${rcOverlayControls(e)}${rcPhaseEvidence(e)}${rcSections(e)}<details data-dk="grade-details"><summary>Automatic checks and stored evidence</summary><p>${imported ? "Imported GSAS-II project." : "Archived pilot evidence. These fits used BGMN. New analysis uses GSAS-II."}</p>${briefBar(e)}${chemistryPanel(e)}${writeUp(e)}${phaseEvidence(e)}</details>`;
  const fitLine = attempt ? `<p class="rc-fitline">${Object.keys(attempt.claimed_weight_fractions || {}).length ? "" : "<b>No weight fractions claimed.</b> The wt% values are from the fitted project.<br>"}${attempt.verdict ? `Verdict: <b>${esc(String(attempt.verdict).replaceAll("_", " "))}</b><br>` : ""}R<sub>wp</sub> ${fmt(attempt.fit.rwp_percent, 2)}% · GOF ${fmt(attempt.fit.gof, 2)}<br>${attempt.refinement.refined_parameters} refined parameters</p>` : "";
  const comparison = S.queue.length && S.queue.every(q => q.outcome_signed) ? `<p><a href="/workbench?view=outcome&snapshot=${encodeURIComponent(e.digest)}">Open detailed review</a></p>` : "";
  $("side").innerHTML = `<h2>Agent answer</h2><table class="t"><thead><tr><th>Phase</th><th>${attempt && !Object.keys(attempt.claimed_weight_fractions || {}).length ? "Fit only wt%" : "Crystalline wt%"}</th></tr></thead><tbody>${phasesOf(e).map(p => `<tr><td><i class="rc-dot" style="background:${phaseColor(p.id, e)}"></i>${rcFormula(p.formula === "AlH3O3" ? "Al(OH)3" : p.formula || p.id)}<br><small>${esc(sgShort(p.sg))}</small></td><td>${fmt(p.wt, 1)}${p.esd != null ? `<br><small>± ${fmt(p.esd, 1)} formal</small>` : ""}</td></tr>`).join("")}</tbody></table><details class="grade-fit-details" data-dk="grade-fit-details"><summary>Fit details and uncertainty</summary><p class="fb-note">Fitted fractions cover the modeled crystalline phases. Formal fit uncertainty excludes errors from the model and measurement.</p>${fitLine}</details>${gradeForm(e)}${comparison}${consentPanel()}`;
}

function render() {
  const active = document.activeElement, fk = active && active.dataset && active.dataset.fk, caret = active && active.selectionStart;
  const traceScroll=document.querySelector('.event-list')?.scrollTop || 0;
  const opened = new Set([...document.querySelectorAll("details[data-dk][open]")].map((d) => d.dataset.dk));
  const e = S.ep;
  if (GRADE) {
    renderGrade(e);
    document.querySelectorAll("details[data-dk]").forEach(d => { if (opened.has(d.dataset.dk)) d.open = true; });
    if (fk) { const el = document.querySelector(`[data-fk="${CSS.escape(fk)}"]`); if (el) { el.focus(); if (caret != null) el.setSelectionRange(caret, caret); } }
    return;
  }
  const n = S.queue.length;
  $("queue").classList.toggle("open", S.queueOpen);
  document.querySelectorAll('[data-act="queue-toggle"]').forEach((b) => b.setAttribute("aria-expanded", String(S.queueOpen)));
  $("owner-links").classList.toggle("hidden", !S.roles.some((r) => r === "owner" || r === "owner_rater"));
  const kind = GIWAXS ? "giwaxs" : CASE ? "case" : "pxrd", owner = ownerNavigation();
  document.querySelectorAll("[data-owner-kind]").forEach((a) => { a.classList.toggle("hidden", !owner); if (a.dataset.ownerKind === kind) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  const pageLabel = GIWAXS ? "GIWAXS review · " : CASE ? "Case review · " : "";
  $("theme-toggle")?.setAttribute("aria-pressed", String(S.theme === "dark"));
  if (!e) {
    $("crumb").innerHTML = pageLabel + (signedIn() ? (n ? "Loading" : "Review queue · empty") : "Review queue");
    $("queue").innerHTML = n ? queueRail(S.queue, -1, true) : "";
    $("stages").innerHTML = ""; $("brief").innerHTML = ""; $("side").innerHTML = ""; $("pane-switch").innerHTML = "";
    $("main").innerHTML = S.error ? `<p class="muted">${esc(S.error)}</p>` : "";
    return;
  }
  const V = view();
  S.steps = {};
  const M = methodState(e.digest), blocked = S.loadingSnapshot || methodBlocked();
  document.querySelectorAll('.qnav button[data-act="prev"], .qnav button[data-act="next"]').forEach((button) => { button.disabled = blocked; });
  $("crumb").innerHTML = `${pageLabel}Queue <b>${S.i + 1} of ${n}</b>`;
  $("queue").innerHTML = queueRail(S.queue, S.i, blocked);
  $("brief").innerHTML = caseHead(e);
  $("stages").innerHTML = tabBar(e, V, M);
  $("pane-switch").innerHTML = paneSwitch(e, V);
  document.querySelector(".work")?.setAttribute("data-pane", S.pane === "feedback" ? "feedback" : "evidence");
  const u = new URL(location.href); u.searchParams.set("snapshot", e.digest); u.searchParams.set("view", S.mode === "method" ? "method" : "outcome");
  if (S.mode !== "method" && S.compare) u.searchParams.set("tab", "compare"); else u.searchParams.delete("tab");
  history.replaceState(null, "", u);
  if (CASE) {
    $("main").innerHTML = S.compare ? compareView(e) : caseMain(e);
    $("side").innerHTML = caseSide(e);
    document.querySelectorAll("details[data-dk]").forEach((d) => { if (opened.has(d.dataset.dk)) d.open = true; });
  } else if (S.mode === "method") {
    // GIWAXS opens on the sample, the native evidence and the correction controls, as PXRD opens on its
    // pattern. They render only for a fully loaded, verified packet with its correction history.
    const giReady = GIWAXS && S.loaded === e.digest && Array.isArray(view(e.digest).giCorrections);
    $("main").innerHTML = GIWAXS ? `${giReady ? giwaxsPanel(e)+giwaxsWorkspace(e)+grazingTaskForm() : ""}${methodTrajectory(e)}` : methodTrajectory(e);
    $("side").innerHTML = `${GIWAXS ? "" : consentPanel()}${methodForm(e)}`;
    document.querySelectorAll("details[data-dk]").forEach((d) => { if (opened.has(d.dataset.dk)) d.open = true; });
    const tree=document.querySelector('.event-list'); if(tree) tree.scrollTop=M.traceScrollReset?0:traceScroll; M.traceScrollReset=false;
    if (M.error && M.submissionId) document.querySelectorAll('[data-method], [data-method-evidence], [data-act="method-verdict"]').forEach((control) => { control.disabled = true; });
    const set = (name, value) => { const el = document.querySelector(`[data-method="${name}"]`); if (el) el.value = methodControlValue(name, value); };
    set("earliest_error", M.draft.earliest_error); set("repair_status", M.draft.repair_status); set("observed_repair", M.draft.observed_repair);
  } else if (S.compare) {
    $("main").innerHTML = compareView(e);
    $("side").innerHTML = `${consentPanel()}${compareFeedback(e)}`;
    document.querySelectorAll("details[data-dk]").forEach((d) => { if (opened.has(d.dataset.dk)) d.open = true; });
  } else {
    // A re-render keeps every disclosure the rater opened.
    $("main").innerHTML = `${patternEvidence(e)}${phaseEvidence(e)}${residualEvidence(e)}${chemistryPanel(e)}${writeUp(e)}${revealPanel(e)}`;
    $("side").innerHTML = `${consentPanel()}<section class="fb" id="judgments">${feedbackHead(e, V)}${phaseJudgments(e)}${peakCalls(e)}</section>${signOff(e)}${scratchNotes(e)}`;
    document.querySelectorAll("details[data-dk]").forEach((d) => { if (opened.has(d.dataset.dk)) d.open = true; });
    if (!S.cur || !cursorKeys(e).includes(S.cur)) S.cur = cursorKeys(e).find((k) => !answeredKey(V, k)) || null;
    showCursor();
  }
  if (fk) {
    const el = document.querySelector(`[data-fk="${CSS.escape(fk)}"]`);
    if (el) { el.focus(); if (caret != null && el.setSelectionRange) try { el.setSelectionRange(caret, caret); } catch {} }
  }
}

// Search and filter redraw only the rail, keeping the search field's focus and caret.
function renderQueue() {
  const active = document.activeElement, caret = active && active.dataset && active.dataset.queueSearch ? active.selectionStart : null;
  $("queue").innerHTML = queueRail(S.queue, S.ep ? S.i : -1, Boolean(S.loadingSnapshot || (S.ep && methodBlocked())));
  if (caret != null) { const el = document.querySelector("[data-queue-search]"); if (el) { el.focus(); try { el.setSelectionRange(caret, caret); } catch {} } }
}

// ---------------------------------------------------------------------------------------------
// loading
// ---------------------------------------------------------------------------------------------
// Opening another snapshot resets the per-page selection; opening the same one (a tab change, a
// retry) only loads what the current view still lacks, so selection, recipes and drafts survive.
async function openSnapshot(i) {
  if (S.loadingSnapshot || i < 0 || i >= S.queue.length) return;
  const digest = S.queue[i].digest, same = Boolean(S.ep && S.ep.digest === digest);
  if (S.ep && !same && methodBlocked()) { status("Save or discard method edits before leaving this snapshot.", true); return; }
  if (!same) {
    if (S.ep) timingPause(S.ep.digest); // the previous snapshot's session stops and is checkpointed
    S.peakSel = null; S.phaseSel = null; S.range = null; S.openClaims = new Set(); S.cur = null; S.childFit = null; S.caseB = null; S.showSteps = false; S.markOpen = null; S.markDraft = null; S.refitDraft = null;
  }
  S.i = i;
  S.loadingSnapshot = true;
  status(CASE ? "Loading case." : "Loading snapshot.");
  let fresh = false;
  try {
    if (CASE) fresh = await openCase(digest);
    else if (GIWAXS && S.mode === "method") fresh = await openGiwaxs(digest);
    else {
    const M = methodState(digest);
    if (S.mode === "method" && !M.data) {
      try { M.data = await call("trajectoryReview", { digest }); M.loadError = ""; }
      catch (err) { M.loadError = err.message; throw err; }
      const reviews = listOf(M.data.reviews, "reviews", "items");
      restoreMethod(M, reviews.length ? reviews[reviews.length - 1] : null);
      restoreLocalMethod(digest);
    }
    fresh = S.loaded !== digest;
    if (fresh) { S.ep = { ...await call("review", { digest }), digest }; S.loaded = digest; }
    const V = view(digest);
    if (S.mode === "method") {
      if (fresh && !GIWAXS) await restoreRefits(S.ep, V);
      else if (fresh) await loadGiwaxsCorrections(S.ep, true);
    } else if (GRADE) {
      V.agentReview = await call("agentReview", { digest });
      V.signoff = V.agentReview.expert_label || (S.queue[i].outcome_signed ? { verdict: "stored" } : null);
      if (V.signoff?.comment) V.comment = V.signoff.comment;
      rcLoad(digest);
    } else if (!V.outcomeLoaded) {
      const payload = S.ep;
      restoreLabels(V, listOf(await call("labels", { digest }).catch(() => []), "labels", "items"));
      // No route reads peak calls back; this tab remembers the calls the server accepted.
      try { Object.assign(V.peaks, JSON.parse(sessionStorage.getItem(PEAKS_KEY + digest) || "{}")); } catch {}
      refreshUnlock(payload, V);
      const attempts = [...new Set((payload.steps || []).map((s) => s.attempt).filter(Boolean))];
      await restoreRefits(payload, V);
      V.refits.filter((r) => r.child).forEach((r) => attempts.push(r.child.digest));
      const marks = await Promise.all(attempts.map((a) => call("stepFeedback", {}, { query: { attempt: a } }).catch(() => [])));
      marks.forEach((m) => restoreMarks(V, listOf(m, "step_feedback", "items")));
      await loadComposition(payload, V);
      await loadReveal(digest);
      V.outcomeLoaded = true;
    }
    }
    S.error = "";
    status("");
  } catch (err) { if (err.stale) return; /* answered for an earlier sign-in: sign out already reset the page */ if (S.loaded !== digest) { S.ep = { ...S.queue[i], digest }; S.loaded = null; } S.error =`Could not load ${CASE ? "case" : "snapshot"} ${digest.slice(0, 12)}: ${err.message}`; status(S.error, true); }
  finally { S.loadingSnapshot = false; }
  // The opening evidence read starts now and runs during the timing restore; it renders afterwards.
  const opening = GIWAXS && fresh && S.loaded === digest && view(digest).giCorrections ? giwaxsOpeningKey(digest) : null;
  const evidence = opening ? giwaxsRequest(digest, opening) : null;
  evidence?.catch(() => {}); // awaited below; this only marks an early failure as handled
  // The selection the opening read was made for. A file, branch or contrast choice made during the
  // timing restore supersedes it, so the opening read is then discarded rather than attached.
  const selection = (V) => [V.giwaxsSeq || 0, V.giwaxsFile ?? null, V.giBranch ?? null, V.giwaxsClip !== false].join("|");
  const openedFor = opening ? selection(view(digest)) : null;
  if (fresh && S.loaded === digest) await timingRestoreServer(digest);
  if (S.ep && S.ep.digest === digest) timingEvent(); // opening a snapshot is activity on it
  render();
  if (opening && S.ep?.digest === digest && selection(view(digest)) === openedFor) await loadGiwaxsFile(opening, evidence);
  if (!same) window.scrollTo(0, 0);
}
// A tab change keeps the snapshot open. Only a mode the snapshot has not loaded yet fetches data.
async function showTab(tab) {
  if (S.loadingSnapshot || !S.ep) return;
  if (CASE) { S.compare = tab === "compare"; render(); return; }
  const mode = tab === "method" ? "method" : "outcome";
  S.compare = tab === "compare";
  if (S.mode !== mode || (mode === "outcome" && !view().outcomeLoaded) || (mode === "method" && !methodState(S.ep.digest).data)) { S.mode = mode; await openSnapshot(S.i); }
  else render();
}
// Nothing is read before the session names a signed-in user, and the principal comes from whoami.
async function boot() {
  const session = globalThis.PhaseEvalSession;
  let user = null;
  try { user = session ? await session.boot({ mode: SESSION_MODE, mount: $("session"), onSignedOut: signedOut }) : null; }
  catch (err) { S.error = `Could not check the sign-in: ${err.message}. Reload to try again.`; render(); return; }
  if (!user) { S.error = session ? SIGNED_OUT_TEXT : "The sign-in script did not load. Reload the page."; render(); return; }
  S.user = user; S.error = "";
  try { adoptPrincipal(await call("whoami")); }
  catch (err) { S.error = `Could not confirm who is signed in: ${err.message}`; render(); return; }
  try { const c = await call("capabilities"); S.revision = c.loaded_revision; S.refit = { available: c.refit.available !== false, note: c.refit.note || "" }; } catch {}
  try {
    const q = await call("queue", {}, BLIND_ONLY ? { query: { blind_only: "1" } } : {});
    S.queue = listOf(q, "items", "snapshots", "queue").map((x) => (typeof x === "string" ? { digest: x } : x)).filter((x) => x && x.digest);
    if (!S.queue.length) { S.error = CASE ? "No case packet is installed." : BLIND_ONLY ? "The blind control set is empty." : "The review queue is empty."; render(); return; }
    const params = new URLSearchParams(location.search);
    S.mode = !CASE && (GIWAXS || params.get("view") === "method") ? "method" : "outcome";
    S.compare = S.mode === "outcome" && params.get("tab") === "compare";
    const wanted = params.get("snapshot");
    await openSnapshot(Math.max(0, S.queue.findIndex((x) => wanted ? x.digest === wanted : GRADE && !x.outcome_signed)));
  } catch (err) { if (err.stale) return; S.error = (CASE || GIWAXS) && err.status === 403 ? `${err.message}. This page needs the owner's sign-in.` : err.message; status(S.error, true); render(); }
}

// ---------------------------------------------------------------------------------------------
// events
// ---------------------------------------------------------------------------------------------
async function loadTraceCall(digest, index) {
  const k = `${digest}:${index}`;
  try { S.traceFull[k] = await call("traceCall", { digest, call: index }); } catch (err) { S.traceFull[k] = { error: err.message }; }
  render();
}
async function loadRecordedFit(digest, label) {
  const V = view(digest);
  V.recordedLabel = V.recordedLabel === label ? null : label;
  V.recordedWindow = 0;
  V.recordedFits ||= {};
  render();
  if (!V.recordedLabel || V.recordedFits[label]) return;
  try { V.recordedFits[label] = await call("recordedFit", {digest, label}); }
  catch (err) { V.recordedFits[label] = {error:err.message}; }
  if (S.ep?.digest === digest) render();
}
// The color theme: the stored choice, else the OS preference, which is followed live until the
// rater picks one. The page head applies the same rule before the first paint.
const THEME_KEY = "phaseeval.theme";
function storedTheme() { try { const t = localStorage.getItem(THEME_KEY); return t === "dark" || t === "light" ? t : null; } catch { return null; } }
const darkQuery = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : null;
function applyTheme(theme) { S.theme = theme; document.documentElement.dataset.theme = theme; }
function go(d) { if (methodBlocked()) { status("Save or discard method edits before navigating.", true); return; } if (S.queue.length) openSnapshot((S.i + d + S.queue.length) % S.queue.length); }
// Keyboard shortcuts. Below 1024 px only one pane shows; while the feedback pane is hidden, no
// shortcut changes or saves a judgment (method verdicts, undo, method save, sign-off, rubric
// answers). Snapshot navigation, peak selection and Escape in a field keep working.
function feedbackHidden() { return S.pane !== "feedback" && typeof matchMedia === "function" && matchMedia("(max-width: 1023px)").matches; }
function reviewKey(ev) {
  if (GRADE) {
    if (S.ep && !ev.metaKey && !ev.ctrlKey && !ev.altKey && !ev.target.closest?.("input, textarea, select, [contenteditable]")) {
      const verdict = { p: "would_sign", f: "would_not_sign", u: "unresolved" }[ev.key.toLowerCase()];
      if (verdict) { ev.preventDefault(); saveGrade(verdict); }
    }
    return;
  }
  if (S.queueOpen && ev.key === "Escape") { ev.preventDefault(); S.queueOpen = false; render(); document.querySelector('.topbar [data-act="queue-toggle"]')?.focus(); return; }
  const hidden = feedbackHidden(), inField = Boolean(ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable]"));
  if (S.ep && S.mode === "method") {
    if ((ev.metaKey || ev.ctrlKey) && ["s","Enter"].includes(ev.key)) { ev.preventDefault(); if (hidden) return; const digest=S.ep.digest; persistMethodDraft(digest); saveMethodReview(digest).then(()=>{if(ev.key==="Enter" && S.ep.digest === digest && !methodDirty(methodState(digest))) go(1);}); return; }
    if (!inField && !hidden) {
      const verdict={"1":"pass","2":"fail","d":"defer","D":"defer"}[ev.key];
      if (verdict) { ev.preventDefault(); editMethod(M=>{M.draft.verdict=verdict;}); return; }
      if (ev.key.toLowerCase()==="u") {ev.preventDefault();undoMethod();return;}
    }
  }
  if (ev.key === "Enter" && ev.target.dataset && ev.target.dataset.reason) { ev.preventDefault(); const b = ev.target.parentElement.querySelector('[data-act="save-reason"]'); if (b && !b.disabled) b.click(); return; }
  if (ev.target.dataset && ev.target.dataset.crit) {
    if (ev.key === "Enter") { ev.preventDefault(); saveCritique(ev.target.dataset.crit); }
    else if (ev.key === "Escape") { const k = ev.target.dataset.crit; delete view().crit[k]; delete view().pendingNo[k]; render(); }
    return;
  }
  if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") { if (hidden) return; const b = document.querySelector('[data-act="sign"]'); if (b && !b.disabled) { ev.preventDefault(); b.click(); } return; }
  if (inField) return;
  if (!CASE && S.mode !== "method" && !S.compare && !hidden && rubricKey(ev)) { ev.preventDefault(); return; }
  if (ev.key === "j" || ev.key === "n" || ev.key === "ArrowRight") go(1);
  if (ev.key === "k" || ev.key === "ArrowLeft") go(-1);
  if ((ev.key === "Enter" || ev.key === " ") && ev.target.closest(".peak-box")) { ev.preventDefault(); S.peakSel = ev.target.closest(".peak-box").dataset.peak; render(); }
}

// ---------------------------------------------------------------------------------------------
// review timing (model.ReviewTiming, README "Review timing"). One cumulative session per
// principal, review kind and snapshot. Active time counts only while that snapshot is loaded,
// visible and focused, and only until 120 s after the last pointer, key, scroll or focus event;
// a clock gap longer than a few ticks (sleep, a suspended tab) counts nothing and needs new
// activity. No event content is kept. The session is checkpointed about every 15 s of activity,
// when the page is hidden, left or switched to another snapshot, and after every expert save;
// each expert record carries a copy of the cumulative timing, never a per-record duration.
// PXRD checkpoints also carry the counted intervals (segments): a segment start is a resume and a
// segment end is a pause. Their durations add up to the active time; the records never hold them.
// ---------------------------------------------------------------------------------------------
const TIMING = { schema: "review-timing.v1", method: "foreground-idle-v1", idleSeconds: 120, idleMs: 120000, gapMs: 5000, checkpointMs: 15000, joinMs: 1000, maxSegments: 2000 };
const TIMING_KEY = "phaseeval.review-timing.";
const CLOCK = { mono: () => (globalThis.performance ? performance.now() : Date.now()), wall: () => Date.now() }; // replaced in tests
const TIMING_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
function timingKey(digest) { return S.me && digest ? `${S.me}|${GIWAXS ? "giwaxs" : CASE ? "case_review" : "pxrd"}|${digest}` : null; }
// saved: the active milliseconds the server confirmed for this review_id; null until it confirms any.
function blankTiming(key, digest) { return { key, digest, review_id: newSubmissionId(), started: null, ended: null, active: 0, saved: null, segments: [], lastTick: null, lastActivity: null, lastSend: null, sending: false, error: "", blocked: false }; }
// Segments are [start, end] wall milliseconds, oldest first; an invalid list counts as none.
function segmentsOf(list) {
  const ok = Array.isArray(list) && list.length <= TIMING.maxSegments && list.every((x, i) => Array.isArray(x) && x.length === 2
    && x.every((n) => typeof n === "number" && Number.isFinite(n)) && x[0] <= x[1] && (i === 0 || list[i - 1][1] <= x[0]));
  return ok ? list.map((x) => [x[0], x[1]]) : [];
}
// The counted interval [from, from + credit] joins the last segment when it follows it, else it
// starts a new one. A segment never starts before the session or the previous segment, and the
// durations add up to the credited time. Past maxSegments the time still counts, unsegmented.
function timingSegment(T, from, credit) {
  const list = T.segments, last = list[list.length - 1];
  if (last && from - last[1] <= TIMING.joinMs) { last[1] += credit; return; }
  if (list.length >= TIMING.maxSegments) return;
  const start = Math.max(from, last ? last[1] : -Infinity, T.started ?? -Infinity);
  list.push([start, start + credit]);
}
// The first `ms` of counted time, for a session cut back to what the server confirmed.
function segmentsUpTo(list, ms) {
  const out = []; let left = ms;
  for (const [a, b] of list) { if (left <= 0) break; const d = Math.min(b - a, left); out.push([a, a + d]); left -= d; }
  return out;
}
const maxSaved = (a, b) => (a == null ? b : b == null ? a : Math.max(a, b));
function timingStored(key, digest) {
  try {
    const kept = JSON.parse(localStorage.getItem(TIMING_KEY + key) || "null");
    const finite = (x) => typeof x === "number" && Number.isFinite(x) && x >= 0;
    if (kept && kept.digest === digest && TIMING_ID.test(kept.review_id) && finite(kept.started) && finite(kept.ended) && finite(kept.active)
      && (kept.saved == null || finite(kept.saved)) && kept.active <= kept.ended - kept.started + 1)
      return { review_id: kept.review_id, started: kept.started, ended: kept.ended, active: kept.active, saved: kept.saved == null ? null : Math.min(kept.saved, kept.active), segments: segmentsOf(kept.segments) };
  } catch {}
  return null;
}
// Fold in what this principal's other tabs stored for the snapshot. Only the focused tab counts,
// so the larger cumulative value already holds the smaller; taking it never counts twice.
function timingMerge(T) {
  const kept = timingStored(T.key, T.digest);
  if (!kept) return;
  if (T.started == null) { Object.assign(T, kept); return; }
  if (kept.review_id !== T.review_id) return;
  if (kept.active > T.active) { T.active = kept.active; T.ended = Math.max(T.ended, kept.ended); T.segments = kept.segments; }
  T.saved = maxSaved(T.saved, kept.saved);
}
function timingRestore(key, digest) { const T = blankTiming(key, digest); timingMerge(T); return T; }
function timingPersist(T) {
  timingMerge(T); // never write a smaller total over another tab's
  try { localStorage.setItem(TIMING_KEY + T.key, JSON.stringify({ digest: T.digest, review_id: T.review_id, started: T.started, ended: T.ended, active: T.active, saved: T.saved, segments: T.segments })); } catch {}
}
// The session of this principal and snapshot; null while the principal is unknown. A restored
// session resumes paused, so the time the page was closed never counts.
function timingState(digest) {
  const key = timingKey(digest);
  if (!key) return null;
  S.timing ||= {};
  return (S.timing[key] ||= timingRestore(key, digest));
}
// Credit the time since the last tick, up to the idle limit after the last activity. Only an
// activity event starts counting (lastTick): a tick, a save or a checkpoint never resumes a paused
// session. A gap longer than gapMs is a suspended page or computer: it counts nothing and waits for
// new activity.
function timingAccrue(T, counting, mono, wall) {
  if (!counting || T.lastTick == null) { T.lastTick = null; return 0; }
  let credit = 0;
  if (T.lastActivity != null && mono - T.lastTick <= TIMING.gapMs) credit = Math.max(0, Math.min(mono, T.lastActivity + TIMING.idleMs) - T.lastTick);
  else T.lastActivity = null;
  if (credit > 0) { timingSegment(T, wall - (mono - T.lastTick), credit); T.active += credit; T.ended = Math.max(wall, T.ended + credit); }
  T.lastTick = mono;
  return credit;
}
function timingActivity(T, counting, mono, wall) {
  if (!counting) { T.lastTick = null; return; }
  if (T.lastTick == null) timingMerge(T); // resuming: first take what other tabs added
  else timingAccrue(T, counting, mono, wall);
  if (T.started == null) { T.started = wall; T.ended = wall; }
  T.lastActivity = mono; T.lastTick = mono;
  timingPersist(T);
}
// The wire form. Rounding keeps active within the window: started down, ended up, active down.
function timingBody(T) {
  if (!T || T.started == null) return null;
  return { schema_version: TIMING.schema, review_id: T.review_id, snapshot: T.digest,
    started_at_utc: new Date(Math.floor(T.started)).toISOString(), ended_at_utc: new Date(Math.ceil(Math.max(T.ended, T.started + T.active))).toISOString(),
    active_seconds: Math.floor(T.active) / 1000, method: TIMING.method, idle_timeout_seconds: TIMING.idleSeconds };
}
const timingCounting = (digest) => Boolean(signedIn() && S.ep && S.ep.digest === digest && S.loaded === digest && !S.loadingSnapshot
  && !timingState(digest)?.blocked && document.visibilityState === "visible" && (typeof document.hasFocus !== "function" || document.hasFocus()));
// The timing an expert save carries, read now for the snapshot the save names (not the one on
// screen when an async save runs). Saves spread it into their body: {...timingField(d)}.
function timingFor(digest) {
  const T = timingState(digest);
  if (!T) return null;
  if (timingAccrue(T, timingCounting(digest), CLOCK.mono(), CLOCK.wall()) > 0) timingPersist(T);
  return timingBody(T);
}
function timingField(digest) { const T = timingState(digest), timing = T && !T.blocked ? timingFor(digest) : null; return timing ? { timing } : {}; }
// Actions, notes and compositions are stored without participation; their timing is not (R33).
// After that refusal the save goes once more without timing, and the header shows it not saved.
async function withTiming(digest, send) {
  const timing = timingField(digest);
  try { return await send(timing); }
  catch (err) {
    if (!timing.timing || err.status !== 403 || !/participat|permission/i.test(err.message)) throw err;
    const T = timingState(digest);
    if (T) timingRefuse(T);
    return send({});
  }
}
// Refused storage never becomes later expert effort. Retain only time already confirmed.
function timingRefuse(T) {
  timingMerge(T);
  T.active = T.saved ?? 0;
  // 2 ms more than confirmed, so rounding never cuts a segment that the server holds.
  T.segments = T.saved == null ? [] : segmentsUpTo(T.segments, T.saved + 2);
  if (T.saved == null) { T.review_id = newSubmissionId(); T.started = null; T.ended = null; }
  T.lastTick = null; T.lastActivity = null; T.blocked = true; T.error = "refused";
  try { localStorage.removeItem(TIMING_KEY + T.key); } catch {}
  timingPersist(T);
}
// A session the server answered with: confirmed time, and time another tab of this principal
// added to the same session, which this tab adopts instead of counting twice.
function timingAdopt(T, session) {
  const t = session && session.timing;
  if (!t || t.snapshot !== T.digest) return;
  const active = Math.round(Number(t.active_seconds) * 1000), started = Date.parse(t.started_at_utc), ended = Date.parse(t.ended_at_utc);
  if (!Number.isFinite(active) || !Number.isFinite(started) || !Number.isFinite(ended)) return;
  if (T.started == null && t.review_id !== T.review_id) Object.assign(T, { review_id: t.review_id, started, ended, active: 0, saved: null });
  if (t.review_id !== T.review_id) return;
  if (active > T.active) {
    T.active = active; T.ended = Math.max(T.ended, ended);
    T.segments = segmentsOf((session.segments || []).map((x) => [Date.parse(x.started_at_utc), Date.parse(x.ended_at_utc)]));
  }
  T.saved = maxSaved(T.saved, active);
  timingPersist(T);
}
async function timingCheckpoint(digest, keepalive = false) {
  const T = timingState(digest), body = timingFor(digest);
  // Nothing new is not written again; a refused principal is not retried until it records a choice.
  if (!body || T.blocked || (T.saved != null && Math.round(body.active_seconds * 1000) <= T.saved)) return;
  if (T.sending) { T.again = true; return; } // one request at a time; the newest follows it
  T.sending = true; T.lastSend = CLOCK.mono();
  // Only the PXRD route stores segments. Start rounds down and end rounds up, as in timingBody.
  const wire = !GIWAXS && !CASE && T.segments.length ? { ...body, segments: T.segments.map(([a, b]) => ({
    started_at_utc: new Date(Math.floor(a)).toISOString(), ended_at_utc: new Date(Math.ceil(b)).toISOString() })) } : body;
  try { timingAdopt(T, await call("postReviewSession", { digest }, { body: wire, keepalive })); T.error = ""; }
  catch (err) { if (err.status === 403) timingRefuse(T); else T.error = "failed"; }
  T.sending = false; timingShow();
  if (T.again) { T.again = false; await timingCheckpoint(digest, keepalive); }
}
// After a reload with no local copy (another browser, cleared storage), continue the server's
// session of this snapshot; with a local copy, take whatever the server confirms.
async function timingRestoreServer(digest) {
  const T = timingState(digest);
  if (!T) return;
  try {
    const found = listOf(await call("reviewSession", { digest }), "items", "sessions");
    const own = found.filter((s) => s && s.timing && (T.started != null ? s.timing.review_id === T.review_id : true));
    own.sort((a, b) => Number(b.timing.active_seconds) - Number(a.timing.active_seconds));
    if (own.length) timingAdopt(T, own[0]);
  } catch {}
}
function timingPause(digest, keepalive = false) {
  const T = timingState(digest);
  if (!T) return;
  if (timingAccrue(T, timingCounting(digest), CLOCK.mono(), CLOCK.wall()) > 0) timingPersist(T);
  T.lastTick = null;
  timingCheckpoint(digest, keepalive);
}
function timingEvent() {
  if (!S.ep) return;
  const T = timingState(S.ep.digest);
  if (T) timingActivity(T, timingCounting(S.ep.digest), CLOCK.mono(), CLOCK.wall());
}
function timingStatus(T, counting) {
  if (!T) return "Timing unavailable";
  // Saved only when the server confirmed every millisecond this tab would send (timingBody floors).
  const saved = T.started != null && T.saved != null && T.saved >= Math.floor(T.active);
  const store = T.blocked ? "storage off" : T.started == null ? "not started" : saved ? "saved" : T.error ? "not saved" : T.saved != null ? `saved through ${clock(T.saved / 1000)}` : "unsaved";
  return `Active ${clock(T.active / 1000)} · ${counting ? "counting" : "paused"} · ${store}`;
}
function timingShow() {
  if (!S.ep || typeof document === "undefined") return;
  const el = $("timer"), T = timingState(S.ep.digest);
  el.textContent = timingStatus(T, Boolean(T && timingCounting(S.ep.digest) && T.lastActivity != null && CLOCK.mono() - T.lastActivity < TIMING.idleMs));
  el.title = (T?.blocked ? "Timing is not saved. Enable review storage in Participation choices, or check your review access. " : "") + "Active review time on this snapshot, reported by this browser: it counts while the page is visible and focused, until 120 s after your last input. Saved means the server holds it. An estimate, not verified working time.";
}
// A new reviewer identity: the previous one's pending saves, drafts, views and sessions stay
// theirs. With checkpoint the current session is sent first, while still signed in as them.
function resetPrincipal(checkpoint) {
  if (S.ep && S.me) { if (checkpoint && signedIn()) timingPause(S.ep.digest); else { const T = timingState(S.ep.digest); if (T) { timingAccrue(T, timingCounting(S.ep.digest), CLOCK.mono(), CLOCK.wall()); T.lastTick = null; timingPersist(T); } } }
  Object.assign(S, { me: null, epoch: S.epoch + 1, roles: [], principalType: null, methods: {}, views: {}, timing: {}, cases: {}, caseB: null, ep: null, loaded: null, queue: [], i: 0, permission: undefined,
    cur: null, markOpen: null, markDraft: null, refitDraft: null, traceFull: {}, steps: {} });
}
// Sign out in any tab, an ended session or another user's sign-in. Nothing more is sent: time the
// server never confirmed is dropped (confirmed time stays the session's), loaded cases, methods and
// views are cleared, and drafts and frozen submissions stay in this computer's storage under their
// principal and version until that principal signs in again.
function signedOut(reason) {
  S.user = null;
  for (const T of Object.values(S.timing || {})) {
    timingMerge(T);
    T.active = T.saved ?? 0; T.lastTick = null; T.lastActivity = null;
    try { localStorage.removeItem(TIMING_KEY + T.key); } catch {}
    if (T.saved == null) { T.review_id = newSubmissionId(); T.started = null; T.ended = null; } else { T.ended = Math.max(T.started, T.ended); timingPersist(T); }
  }
  resetPrincipal(false);
  S.error = reason === "other-user" ? "Another user signed in to PhaseEval. Reload this page to continue as that user." : reason === "unavailable" ? "This server has no browser sign-in. Open PhaseEval from its launcher." : SIGNED_OUT_TEXT;
  if (typeof document !== "undefined" && document.getElementById) { status(""); $("timer").textContent = ""; render(); }
}
function adoptPrincipal(who) {
  if (S.me && who.principal_id !== S.me) resetPrincipal(false); // the sign-in already changed: send nothing for the old one
  S.me = who.principal_id; S.roles = Array.isArray(who.roles) ? who.roles : []; S.principalType = who.principal_type;
}
// Links between owner review pages. The admin owner mirrors labels.is_admin_owner. The blind page
// also shows them to the launcher's owner_rater delegate: its browser session names the admin owner
// (user_session.py), while whoami names the delegate. A plain rater never sees them.
function ownerNavigation() {
  const admin = S.principalType === "user" && S.roles.includes("owner") && !S.roles.some((r) => r === "rater" || r === "owner_rater");
  const delegate = S.principalType === "user" && S.roles.includes("owner_rater") && !S.roles.includes("rater") && Boolean(S.user?.id) && S.user.id !== S.me;
  return admin || delegate;
}
function timingTick() {
  if (!S.ep) return;
  const digest = S.ep.digest, T = timingState(digest);
  if (T && timingAccrue(T, timingCounting(digest), CLOCK.mono(), CLOCK.wall()) > 0) {
    timingPersist(T);
    const idle = CLOCK.mono() >= T.lastActivity + TIMING.idleMs; // this credit closed the activity window
    if (idle || T.lastSend == null || CLOCK.mono() - T.lastSend >= TIMING.checkpointMs) timingCheckpoint(digest);
  }
  timingShow();
}

// ---------------------------------------------------------------------------------------------
// owner case review (kind=case-review). The owner checks a frozen packet's proposed label against
// its native fits and evidence bundle (E1 to E9), then accepts, corrects or excludes it. Every
// value shown comes from the packet; a missing value reads "missing", never zero. The decision is
// an owner data label bound to the bundle hash, the exact label hash and the fit on screen; it
// grants no evaluation or training. Drafts and unconfirmed submissions are kept per principal and
// packet version, so a regenerated packet never inherits acknowledgments.
// ---------------------------------------------------------------------------------------------
const CHECK_IDS = ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9"];
const CHECK_NAMES = { E1: "Synthesis context", E2: "Thermodynamic plausibility", E3: "Reflections only that phase explains", E4: "Cell check", E5: "Residuals", E6: "Element balance", E7: "Measurement context", E8: "Truth provenance", E9: "Related samples" };
const CHECK_CHIP = { supports: ["pass", "supports"], warns: ["hold", "warns"], contradicts: ["stop", "contradicts"], missing: ["none", "missing"] };
const ACKS = [["checked", "Checked"], ["not_applicable", "Not applicable"]];
const DECISIONS = [["accept", "Accept"], ["correct", "Correct"], ["exclude", "Exclude"]];
const DECISION_TEXT = { accept: "Accept", correct: "Correct", exclude: "Exclude" };
const KEY_TEXT = { two_theta: "2θ (°)", d_A: "d (Å)", calc_rel_i: "calc. rel. I", wt_pct: "wt%", mass_g: "mass (g)", mmol: "mmol", purity: "purity",
  reaction_energy_ev_per_atom: "target reaction energy (eV/atom), from the source ledger: precursors to the target compound, not to this sample's phases",
  e_above_hull_ev_atom: "E above hull (eV/atom)", cas: "CAS", melting_point_c: "melting point (°C)", setpoint_c: "setpoint (°C)" };
const miss = (text = "missing") => `<span class="missing">${esc(text)}</span>`;
const human = (k) => KEY_TEXT[k] || String(k).replace(/_/g, " ");
const ackValid = (a) => Boolean(a && (a.acknowledgment === "checked" || (a.acknowledgment === "not_applicable" && String(a.reason || "").trim())));
// Key-sorted JSON: two copies of one label compare equal whatever their key order.
const canon = (v) => (Array.isArray(v) ? `[${v.map(canon).join(",")}]` : v && typeof v === "object" ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon(v[k])}`).join(",")}}` : JSON.stringify(v ?? null));
function caseValidationText(detail) { return detail.map((d) => `${(d.loc || []).filter((x) => x !== "body").join(".") || "request"}: ${d.msg || "invalid"}`).join("; "); }
function caseState(digest) {
  return (S.cases[digest] ||= { packet: null, fits: {}, fitLoading: null, fitError: "", acks: {}, decision: "", reason: "", rows: null, preview: null, previewError: "", previewing: false,
    submissionId: null, pending: null, saving: false, error: "", conflict: false, history: [], images: {}, lastExport: null });
}
const caseDetails = (C, id) => ((C.packet && C.packet.bundle && (C.packet.bundle.checks || []).find((c) => c && c.id === id)) || {}).details || {};
function caseChecks(C) { const list = (C.packet && C.packet.bundle && C.packet.bundle.checks) || []; return CHECK_IDS.map((id) => list.find((c) => c && c.id === id) || null); }
function caseAckCount(C) { return caseChecks(C).filter((c) => c && ackValid(C.acks[c.id])).length; }
function caseCheckProblems(C) {
  const list = (C.packet && C.packet.bundle && C.packet.bundle.checks) || [];
  return CHECK_IDS.flatMap((id) => { const n = list.filter((c) => c && c.id === id).length; return n === 1 ? [] : [n ? `${id} appears ${n} times` : `${id} is absent from the bundle`]; });
}
// Accept seals the bundle's label; the page refuses it when the bundle's copies disagree.
function caseLabelProblems(C) {
  const P = C.packet || {}, b = P.bundle || {}, e8 = caseDetails(C, "E8"), out = [];
  if (!b.proposed_sealed_label) out.push("the bundle has no proposed label");
  if (!P.proposed_label_sha256 || b.proposed_label_sha256 !== P.proposed_label_sha256) out.push("the bundle's label hash differs from the packet's");
  if (e8.proposed_label_sha256 != null && e8.proposed_label_sha256 !== b.proposed_label_sha256) out.push("E8's label hash differs from the bundle's");
  if (e8.proposed_sealed_label && canon(e8.proposed_sealed_label) !== canon(b.proposed_sealed_label)) out.push("E8's label copy differs from the bundle's");
  return out;
}
function caseQueueDecision(q) { const d = q && q.decision; return typeof d === "string" ? d : d && typeof d === "object" ? d.decision || null : null; }
function caseQueueRow(q, i, current, blocked) {
  const d = caseQueueDecision(q);
  return `<li><button type="button" class="qrow" data-act="queue-open" data-i="${i}" ${current ? 'aria-current="true"' : ""} ${blocked && !current ? "disabled" : ""}>
    <span class="qrow-t">${esc(q.case_id || "Case")} <span class="qrow-id mono">${esc(String(q.digest || "").slice(0, 8))}</span></span>
    <span class="qrow-m">${esc(queueTitle(q))}</span>
    <span class="qrow-s"><span class="st ${d ? "done" : ""}">${d ? esc(DECISION_TEXT[d] || d) : "Not decided"}</span></span></button></li>`;
}

// The fits a decision can bind: the packet's registered fits, then this owner's finished refits.
function caseFitOptions(e) {
  const C = caseState(e.digest), V = view(e.digest);
  const reg = ((C.packet && C.packet.fits) || []).map((f) => ({ attempt: f.attempt, label: `${f.label || "packet"} fit`, short: String(f.label || "fit") }));
  const own = V.refits.filter((r) => r.status === "done" && r.child && !reg.some((x) => x.attempt === r.child.digest))
    .map((r) => ({ attempt: r.child.digest, label: `your refit ${String(r.child.digest).slice(0, 8)}`, short: `Refit ${String(r.child.digest).slice(0, 8)}` }));
  const all = [...reg, ...own];
  return e.origin && !all.some((o) => o.attempt === e.origin) ? [...all, { attempt: e.origin, label: `attempt ${short(e.origin)}`, short: short(e.origin) }] : all;
}
function caseFitLabel(e) {
  const o = S.ep && S.cases[S.ep.digest] && e && e.origin ? caseFitOptions(S.ep).find((x) => x.attempt === e.origin) : null;
  return o ? o.label : `attempt ${short(e && e.origin)}`;
}
async function openCase(digest) {
  const fresh = S.loaded !== digest;
  if (fresh) {
    const payload = await call("review", { digest }), packet = payload && payload.packet_review;
    if (!packet || !packet.bundle) throw httpError("the server returned no packet evidence for this case", 0);
    const C = caseState(digest);
    C.packet = packet; C.history = Array.isArray(packet.history) ? packet.history : [];
    if (payload.origin) C.fits[payload.origin] = payload;
    S.ep = { ...payload, digest }; S.loaded = digest;
    caseRestoreDraft(digest);
  }
  const V = view(digest);
  if (!V.caseLoaded) { await restoreRefits(S.ep, V); V.caseLoaded = true; }
  // An unconfirmed submission reopens on the fit it binds, so a retry shows the evidence it sends;
  // otherwise the registered fit this principal last inspected on this packet version.
  if (fresh) {
    const C = caseState(digest), kept = caseKeptFit(digest), wanted = C.pending ? C.pending.reviewed_attempt : kept;
    if (wanted && wanted !== S.ep.origin) await caseSwitchFit(wanted);
  }
  return fresh;
}
async function caseSwitchFit(attempt) {
  const e = S.ep;
  if (!e || !attempt) return;
  const digest = e.digest, C = caseState(digest);
  if (e.origin === attempt) { S.compare = false; render(); return; }
  if (C.fitLoading) return;
  C.fitLoading = attempt; C.fitError = ""; render();
  try {
    const payload = C.fits[attempt] || await call("caseFit", { digest, attempt });
    if (!payload || !payload.fit || !Array.isArray(payload.fit.two_theta)) throw httpError("the server returned this fit without its pattern curve", 0);
    if (payload.origin !== attempt) throw httpError(`the server returned attempt ${short(payload.origin)}, not ${short(attempt)}`, 0);
    C.fits[attempt] = payload;
    // The packet stays the review: same digest, same timing session, same drafts.
    if (S.ep && S.ep.digest === digest) {
      S.ep = { ...payload, digest }; Object.assign(S, { range: null, phaseSel: null, peakSel: null, childFit: null, compare: false }); if (S.caseB === S.ep.origin) S.caseB = null;
      if (((C.packet && C.packet.fits) || []).some((f) => f.attempt === attempt)) try { const key = caseKey("fit", digest); if (key) localStorage.setItem(key, attempt); } catch {}
    }
  } catch (err) { C.fitError = `Could not open that fit: ${err.message}`; }
  C.fitLoading = null; render();
}
// B choices for a case: the packet's other registered fits, then this owner's refits (the same
// chips and child-fit selection the blind page uses). A is always the inspected fit.
function caseAlternatives(e) {
  const C = caseState(e.digest), V = view(e.digest);
  const packetFits = ((C.packet && C.packet.fits) || []).filter((f) => f.attempt !== e.origin).map((f) => {
    const b = C.fits[f.attempt], on = !S.childFit && S.caseB === f.attempt;
    return `<button type="button" class="alt-chip" data-act="case-b" data-attempt="${esc(f.attempt)}" aria-pressed="${on}" aria-label="Show the ${esc(f.label)} fit as B">${esc(f.label)} fit${b && b.fit ? ` <span class="num">Rwp ${fmt(b.fit.rwp)}</span>` : ""}</button>`;
  }).join("");
  const mine = V.refits.map((r) => {
    if (r.status === "running") return `<span class="alt-chip running">Your refit · running <span data-elapsed="${r.started}">${clock((Date.now() - r.started) / 1000)}</span></span>`;
    if (r.status === "failed") return `<span class="alt-chip failed">Your refit failed</span>`;
    const c = r.child;
    if (!c || c.digest === e.origin) return "";
    return `<button type="button" class="alt-chip" data-act="child-fit" data-child="${esc(c.digest)}" aria-pressed="${S.childFit === c.digest}" aria-label="Show your refit ${esc(short(c.digest))} as B">Your refit <span class="mono">${esc(String(c.digest).slice(0, 8))}</span> <span class="num">Rwp ${fmt(c.rwp)}</span></button>`;
  }).join("");
  const failures = V.refits.filter((r) => r.status === "failed").map((r) => `<li>${esc(editText(e, r.edit))}: ${esc(r.error)}. The inspected fit is unchanged.</li>`).join("");
  return `<section class="card" id="alternatives"><header class="card-h"><h2>Choose a comparison fit (B)</h2><span class="card-meta">A is the ${esc(targetText(e))}, or the attempt a continued refit started from</span></header><div class="card-b">
    <div class="alt-row" role="group" aria-label="Other packet fits"><span class="alt-k">Packet fits</span>${packetFits || '<span class="muted">No other packet fit.</span>'}</div>
    <div class="alt-row" role="group" aria-label="Your refits" id="refits"><span class="alt-k">Your refits</span>${mine || '<span class="muted">None yet. Use the correction tools below.</span>'}</div>
    ${C.fitError ? `<p class="err" role="alert">${esc(C.fitError)}</p>` : ""}${failures ? `<ul class="err fail-list">${failures}</ul>` : ""}</div></section>`;
}
async function caseCompareFit(attempt) {
  const digest = S.ep.digest, C = caseState(digest);
  S.caseB = attempt; S.childFit = null; render();
  if (C.fits[attempt]) return;
  try {
    const payload = await call("caseFit", { digest, attempt });
    if (!payload || !payload.fit || !Array.isArray(payload.fit.two_theta)) throw httpError("the server returned this fit without its pattern curve", 0);
    C.fits[attempt] = payload; C.fitError = "";
  } catch (err) { C.fitError = `Could not open that fit: ${err.message}`; }
  if (S.ep && S.ep.digest === digest) render();
}

// Drafts and an unconfirmed submission, per principal and packet version.
function caseKey(kind, digest) { return S.me && digest ? `phaseeval.case-${kind}.${S.me}.${digest}` : null; }
function casePersist(digest) {
  const C = caseState(digest), key = caseKey("draft", digest);
  try { if (key && C.packet) localStorage.setItem(key, JSON.stringify({ evidence_bundle_sha256: C.packet.evidence_bundle_sha256, acks: C.acks, decision: C.decision, reason: C.reason, rows: C.rows })); } catch {}
}
function caseKeptFit(digest) {
  try { const C = caseState(digest), kept = localStorage.getItem(caseKey("fit", digest)); return kept && ((C.packet && C.packet.fits) || []).some((f) => f.attempt === kept) ? kept : null; } catch { return null; }
}
function caseDropPending(digest) { try { const key = caseKey("pending", digest); if (key) localStorage.removeItem(key); } catch {} }
function caseRestoreDraft(digest) {
  const C = caseState(digest), sha = C.packet.evidence_bundle_sha256;
  try {
    const d = JSON.parse(localStorage.getItem(caseKey("draft", digest)) || "null");
    if (d && d.evidence_bundle_sha256 === sha) {
      const acks = {};
      for (const id of CHECK_IDS) { const a = d.acks && d.acks[id]; if (a && typeof a === "object") acks[id] = { acknowledgment: ["checked", "not_applicable"].includes(a.acknowledgment) ? a.acknowledgment : "", reason: String(a.reason || ""), note: String(a.note || "") }; }
      Object.assign(C, { acks, decision: DECISION_TEXT[d.decision] ? d.decision : "", reason: String(d.reason || ""), rows: Array.isArray(d.rows) ? d.rows.map((r) => ({ formula: String(r.formula ?? ""), space_group: String(r.space_group ?? ""), fraction: String(r.fraction ?? "") })) : null });
    }
    const p = JSON.parse(localStorage.getItem(caseKey("pending", digest)) || "null");
    if (p && p.evidence_bundle_sha256 === sha && TIMING_ID.test(p.submission_id || "")) {
      if (C.history.some((h) => (h.record || {}).submission_id === p.submission_id)) caseDropPending(digest); // the server already holds it
      else { Object.assign(C, { pending: p, submissionId: p.submission_id, decision: p.decision, reason: p.reason || "" }); if (p.corrected_phases) C.rows = p.corrected_phases.map((r) => ({ formula: String(r.formula), space_group: String(r.space_group), fraction: String(r.fraction) })); C.error = "A decision sent earlier was not confirmed by the server. Retry sends exactly that submission, or discard it."; }
    }
  } catch {}
}

// The correction editor: fractions of 1, validated here and normalized by the server's preview.
function caseRowsFrom(label) {
  return ((label && label.phases) || []).map((p) => ({ formula: String(p.formula ?? ""), space_group: p.space_group == null ? "" : String(p.space_group), fraction: Number.isFinite(p.wt_pct) ? String(Number((p.wt_pct / 100).toFixed(6))) : "" }));
}
function caseRowsBody(rows) { return (rows || []).map((r) => ({ formula: String(r.formula).trim(), space_group: Number(String(r.space_group).trim()), fraction: Number(String(r.fraction).trim()) })); }
function caseRowsSum(rows) { return (rows || []).reduce((s, r) => s + Number(String(r.fraction).trim() || NaN), 0); }
function caseRowsError(rows) {
  if (!rows || !rows.length) return "Add at least one phase.";
  for (const [i, r] of rows.entries()) {
    const sg = String(r.space_group).trim(), f = String(r.fraction).trim();
    if (!String(r.formula).trim()) return `Row ${i + 1}: enter a formula.`;
    if (!/^\d+$/.test(sg) || Number(sg) < 1 || Number(sg) > 230) return `Row ${i + 1}: the space group is a number from 1 to 230.`;
    if (f === "" || !Number.isFinite(Number(f)) || Number(f) <= 0 || Number(f) > 1) return `Row ${i + 1}: the amount is a fraction above 0 and at most 1.`;
  }
  const keys = rows.map((r) => `${String(r.formula).trim()}|${Number(r.space_group)}`), dup = keys.findIndex((k, i) => keys.indexOf(k) !== i);
  if (dup >= 0) return `Row ${dup + 1} repeats an earlier phase. Combine their amounts.`;
  const sum = caseRowsSum(rows);
  return Math.abs(sum - 1) > 0.005 ? `The amounts sum to ${fmt(sum, 4)}. They must sum to 1.` : "";
}
const casePreviewFresh = (C) => Boolean(C.preview && C.rows && C.preview.key === canon(caseRowsBody(C.rows)));
async function casePreview() {
  const digest = S.ep.digest, C = caseState(digest), err = caseRowsError(C.rows);
  if (err) { C.previewError = err; render(); return; }
  const phases = caseRowsBody(C.rows), key = canon(phases);
  C.previewing = true; C.previewError = ""; render();
  try {
    const out = await call("postCasePreview", { digest }, { body: { corrected_phases: phases } });
    if (!out || !out.label || !/^[0-9a-f]{64}$/.test(out.label_sha256 || "")) throw httpError("the server returned no label and hash", 0);
    C.preview = { label: out.label, label_sha256: out.label_sha256, key };
  } catch (err2) { C.preview = null; C.previewError = `Preview refused: ${err2.message}`; }
  C.previewing = false; render();
}

// What blocks a save, as the sentence the panel shows; "" when the decision can be sent.
function caseBlocked(C, e) {
  if (!C.packet) return "The case did not load.";
  if (C.packet.current === false) return "A newer evidence packet is installed for this case. Open it to decide; this version stays read-only.";
  const probs = caseCheckProblems(C);
  if (probs.length) return `The evidence bundle is incomplete (${probs.join("; ")}), so no decision can be recorded.`;
  const n = caseAckCount(C);
  if (n < 9) return `Acknowledge every check first: ${n} of 9 done.`;
  if (!C.decision) return "Choose accept, correct or exclude.";
  if (!e || !e.origin) return "No fit is loaded to bind this decision to.";
  if (C.fitLoading) return "Wait for the selected fit to load.";
  if (C.decision === "accept" && caseLabelProblems(C).length) return `Accept is unavailable: ${caseLabelProblems(C).join("; ")}.`;
  if (C.decision === "correct") { const err = caseRowsError(C.rows); if (err) return err; if (!casePreviewFresh(C)) return "Preview the corrected label, then save it."; }
  if (C.decision === "exclude" && !C.reason.trim()) return "Give the reason for excluding this case.";
  return "";
}
function caseLatest(C) {
  const h = C.history || [], replaced = new Set(h.map((x) => (x.record || {}).supersedes).filter(Boolean));
  return h.filter((x) => !replaced.has(x.digest)).at(-1) || h.at(-1) || null;
}
// A submission is frozen whole, with its timing and the fit on screen, when its id is made. A retry
// repeats that body; only a new submission reads the draft again.
function caseRequest(digest) {
  const C = caseState(digest);
  if (C.pending && C.pending.submission_id === C.submissionId) return C.pending;
  C.submissionId = newSubmissionId();
  const P = C.packet, latest = caseLatest(C), checks = caseChecks(C);
  C.pending = {
    submission_id: C.submissionId, supersedes: latest ? latest.digest : null, decision: C.decision,
    corrected_phases: C.decision === "correct" ? caseRowsBody(C.rows) : null,
    reason: C.reason.trim() || null,
    evidence_bundle_sha256: P.evidence_bundle_sha256, proposed_label_sha256: P.proposed_label_sha256,
    label_sha256: C.decision === "accept" ? P.proposed_label_sha256 : C.decision === "correct" ? C.preview.label_sha256 : null,
    evidence_acknowledgments: checks.map((c) => { const a = C.acks[c.id]; return { id: c.id, status: c.status, acknowledgment: a.acknowledgment, reason: a.acknowledgment === "not_applicable" ? a.reason.trim() : null, note: String(a.note || "").trim() || null }; }),
    reviewed_attempt: S.ep.origin, ...timingField(digest),
  };
  try { const key = caseKey("pending", digest); if (key) localStorage.setItem(key, JSON.stringify(C.pending)); } catch {}
  casePersist(digest);
  return C.pending;
}
function caseSaved(out) {
  const rec = (out && out.record) || out || {}, id = (out && (out.digest || out.record_id)) || rec.digest || rec.record_id || null;
  const exp = out && out.export, exportError = (out && out.export_error) || (exp && (exp.error || (exp.ok === false ? "the export was not written" : ""))) || "";
  return { id, rec, exportError, exportPath: (out && out.export_path) || (exp && exp.path) || null };
}
async function caseSave() {
  const e = S.ep, digest = e && e.digest, C = digest && caseState(digest);
  if (!C || C.saving) return;
  if (C.pending && C.pending.reviewed_attempt !== e.origin) { C.error = "Show the fit this submission binds before retrying it."; render(); return; }
  if (!C.pending) { const why = caseBlocked(C, e); if (why) { C.error = why; render(); return; } }
  const body = caseRequest(digest);
  C.saving = true; C.error = ""; C.conflict = false; render();
  try {
    const out = await call("postCaseDecision", { digest }, { body });
    timingCheckpoint(digest);
    const s = caseSaved(out);
    if (s.id) C.history = [...C.history.filter((h) => h.digest !== s.id), { digest: s.id, record: s.rec }];
    const q = S.queue.find((x) => x.digest === digest); if (q) q.decision = body.decision;
    if (s.exportError) C.error = `Decision ${short(s.id)} is stored, but the export failed: ${s.exportError}. Retry sends the same submission and rewrites the export.`;
    else { C.pending = null; C.submissionId = null; caseDropPending(digest); C.lastExport = s.exportPath; if (s.exportPath) C.packet.export = { path: s.exportPath, current: true }; status(`Decision saved: ${DECISION_TEXT[body.decision]}.`); }
  } catch (err) {
    if (err.stale) return; // answered for an earlier sign-in: this page's state is no longer that session's
    if (err.detail && err.detail.saved === true) {
      // Stored but not exported: the same submission replays the stored record and rewrites the export.
      const q = S.queue.find((x) => x.digest === digest); if (q) q.decision = body.decision;
      C.error = `Decision ${short(err.detail.record_id)} is stored, but the export failed: ${err.message}. Fix the cause, then retry: it sends the same submission and rewrites the export.`;
      C.saving = false; render(); return;
    }
    // A refusal the server will repeat for this exact body ends the submission; anything else keeps it for retry.
    const known = [400, 409, 422].includes(err.status);
    C.error = err.status === 409 ? `Not saved: ${err.message}. Another decision may have been saved since this case loaded. Reload the case, then decide again.`
      : known ? `Not saved: ${err.message}. Change the decision and save again.` : `Not saved: ${err.message}. Retry sends exactly the same submission.`;
    if (known) { C.pending = null; C.submissionId = null; caseDropPending(digest); C.conflict = err.status === 409; }
  }
  C.saving = false; render();
}
// Rewrites the operator-configured export from the stored decisions (one latest line per case).
async function caseExport() {
  const C = caseState(S.ep.digest);
  C.exporting = true; C.exportError = ""; render();
  try { const out = await call("postCaseExport"); C.packet.export = { path: out.path, current: true }; C.lastExport = out.path; status(`Export rewritten: ${out.lines} case line${out.lines === 1 ? "" : "s"}.`); }
  catch (err) { C.exportError = `Export not written: ${err.message}`; }
  C.exporting = false; render();
}
async function caseDownload(sha, name) {
  try {
    const blob = await call("caseFile", { digest: S.ep.digest, sha }, { raw: true });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name || sha;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) { status(`Download failed: ${err.message}`, true); }
}
async function caseImage(sha) {
  const digest = S.ep.digest, C = caseState(digest);
  if (C.images[sha]) { if (C.images[sha].url) URL.revokeObjectURL(C.images[sha].url); delete C.images[sha]; render(); return; }
  C.images[sha] = { loading: true }; render();
  try { C.images[sha] = { url: URL.createObjectURL(await call("caseFile", { digest, sha }, { raw: true })) }; }
  catch (err) { C.images[sha] = { error: err.message }; }
  if (S.ep && S.ep.digest === digest) render();
}

// ---- rendering ----
const caseEv = (x, d = 3) => (x == null || x === "" || !Number.isFinite(Number(x)) ? miss() : `<span class="num">${fmt(x, d)}</span>`);
function numText(x) { const s = String(x); return s.length <= 10 ? s : String(Number(x.toPrecision(6))); }
function kvScalar(x) { return x == null ? miss() : typeof x === "number" ? `<span class="num">${esc(numText(x))}</span>` : typeof x === "boolean" ? (x ? "yes" : "no") : esc(x); }
function kvCompact(x) {
  if (x == null || typeof x !== "object") return kvScalar(x);
  if (Array.isArray(x)) return x.length ? x.map(kvCompact).join("; ") : '<span class="muted">none</span>';
  const entries = Object.entries(x);
  return entries.length ? entries.map(([k, y]) => `${esc(human(k))} ${kvCompact(y)}`).join(" · ") : '<span class="muted">none</span>';
}
// Any details object as definitions and tables, never raw JSON.
function kvView(v, depth = 0) {
  if (v == null || typeof v !== "object") return kvScalar(v);
  if (Array.isArray(v)) {
    if (!v.length) return '<span class="muted">none</span>';
    if (v.every((x) => x && typeof x === "object" && !Array.isArray(x))) {
      const keys = [...new Set(v.flatMap(Object.keys))];
      return `<div class="scroll"><table class="t kv-t"><thead><tr>${keys.map((k) => `<th>${esc(human(k))}</th>`).join("")}</tr></thead><tbody>${v.map((x) => `<tr>${keys.map((k) => `<td>${k in x ? kvCompact(x[k]) : '<span class="muted">not given</span>'}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    }
    return v.map(kvCompact).join(depth ? "; " : "<br>");
  }
  const entries = Object.entries(v);
  if (!entries.length) return '<span class="muted">none</span>';
  return `<dl class="kv">${entries.map(([k, x]) => `<dt>${esc(human(k))}</dt><dd>${depth >= 2 ? kvCompact(x) : kvView(x, depth + 1)}</dd>`).join("")}</dl>`;
}
const caseChip = (s) => { const [cls, text] = CHECK_CHIP[s] || ["none", String(s || "no status")]; return `<span class="chip ${cls}">${esc(text.toUpperCase())}</span>`; };
const angleButton = (t, d = 3) => (Number.isFinite(t) ? `<button type="button" class="peak-link num" data-act="inspect-angle" data-angle="${t}" title="Show this angle on the inspected fit">${fmt(t, d)}</button>` : miss());
function caseClaimedName(C, label) { const c = ((C.packet && C.packet.bundle && C.packet.bundle.claimed_phases) || []).find((x) => x.label === label); return c ? `${c.formula} · SG ${c.space_group ?? "missing"}` : label; }
function caseProvenance(c) {
  const from = (c.computed_from || []).map((s) => `<span class="mono" title="${esc(`${s.path || ""} · sha256 ${s.sha256 || "missing"}`)}">${esc(String(s.path || "input").split("/").pop())}</span>`).join(", ");
  return `<p class="ev-prov muted">Computed ${c.computed_at ? esc(c.computed_at) : miss("at an unrecorded time")} from ${from || miss("unrecorded inputs")}.</p>`;
}
function caseMpMatch(z) {
  const s = String((z && z.mp_match) || "");
  if (/matched formula and space group/i.test(s)) return ["exact", "Exact formula and space group"];
  if (/polymorph/i.test(s)) return ["alt", "Other polymorph only"];
  if (/not in MP/i.test(s)) return ["none", "No Materials Project entry"];
  return ["other", s || "not recorded"];
}
const products = (o) => (o && typeof o === "object" ? Object.entries(o).map(([k, v]) => `${esc(k)} <span class="num">${fmt(v, 3)}</span>`).join(" + ") || '<span class="muted">none</span>' : o == null ? miss() : esc(o));
function caseE2(d, C) {
  const T = Number.isFinite(d.temperature_c) ? `${fmt(d.temperature_c, 0)} °C` : "synthesis T";
  const rows = (d.phases || []).map((p) => {
    const z = p.zero_k || {}, t = p.at_synthesis_t || {}, [m, mtext] = caseMpMatch(z);
    const zero = m === "alt" && z.e_above_hull_ev_atom != null ? `${caseEv(z.e_above_hull_ev_atom)} <span class="req">of another polymorph</span>` : caseEv(z.e_above_hull_ev_atom);
    const atT = t.status === "computed" ? caseEv(t.e_above_hull_ev_atom) : `<span class="muted">${esc(t.status || "missing")}</span>`;
    const decomp = t.decomposes_to ? products(t.decomposes_to) : '<span class="muted">none recorded</span>';
    return `<tr><td><b>${esc(p.formula || p.phase)}</b> <span class="muted">SG ${esc(p.space_group ?? "missing")}</span></td><td>${m === "exact" ? esc(mtext) : `<span class="req">${esc(mtext)}</span>`}</td><td class="mono">${kvScalar(z.mp_material_id)}</td><td>${zero}</td><td>${atT}</td><td>${decomp}</td><td>${caseEv(p.dara_icsd_join_e_above_hull)}</td><td>${caseChip(p.status)}</td></tr>`;
  }).join("");
  const none = (d.phases || []).filter((p) => caseMpMatch(p.zero_k)[0] === "none").map((p) => p.formula), alt = (d.phases || []).filter((p) => caseMpMatch(p.zero_k)[0] === "alt").map((p) => p.formula);
  const a = d.claimed_assemblage, pr = d.precursor_reaction;
  const assemblage = a && typeof a === "object" ? `${caseEv(a.energy_above_hull_at_t_ev_atom)} eV/atom above the ${esc(T)} hull. Hull products at this composition: ${products(a.hull_products_at_this_composition)}. <span class="muted">${esc(a.basis || "")}</span>` : a == null ? miss() : esc(a);
  let reaction = pr == null ? miss() : typeof pr !== "object" ? esc(pr) : "";
  if (pr && typeof pr === "object") {
    const eq = pr.reaction_energy_to_equilibrium_ev_atom, cl = pr.reaction_energy_to_claimed_ev_atom;
    reaction = `<dl class="kv"><dt>Precursor composition</dt><dd>${kvScalar(pr.precursor_residue)}${(pr.gas_removed || []).length ? ` · gas removed ${esc(pr.gas_removed.join(", "))}` : ""}</dd>
      <dt>To equilibrium products at ${esc(T)}</dt><dd>${typeof eq === "number" ? `${caseEv(eq)} eV/atom, to ${products(pr.equilibrium_products_at_t_atom_fraction)} <span class="muted">(atom fractions)</span>` : eq == null ? miss() : esc(eq)}</dd>
      <dt>To the claimed phases</dt><dd>${typeof cl === "number" ? `<span class="chip hold">NOT A BALANCED REACTION</span> ${caseEv(cl)} eV/atom. The producer subtracts energies whenever the claimed phases are within 2 at% of the precursor composition, so this number is not a reaction energy.` : cl == null ? miss() : `<span class="muted">${esc(cl)}</span>`}</dd></dl>`;
  }
  const e1 = caseDetails(C, "E1"), ledger = e1.reaction_energy_ev_per_atom;
  const hullKey = ["hull", "hull_geometry", "hull_points", "convex_hull"].find((k) => d[k] != null);
  const th = d.thresholds_ev_atom || {};
  const addendum = caseThermo(C).t ? '<p class="muted">A recomputed thermodynamics addendum is shown below the checks. It does not change this check\'s status.</p>' : "";
  return `${addendum}${none.length ? `<p class="req">No Materials Project entry: ${esc(none.join(", "))}. Their stability is unknown, not zero.</p>` : ""}${alt.length ? `<p class="req">Only a different polymorph is in Materials Project for ${esc(alt.join(", "))}. Its hull distance is not this phase's.</p>` : ""}
    <div class="scroll"><table class="t"><thead><tr><th>Phase</th><th>Materials Project match</th><th>Entry</th><th>E above hull, 0 K (eV/atom)</th><th>E above hull, ${esc(T)} (eV/atom)</th><th>Decomposes to at ${esc(T)}</th><th>ICSD join, cross-check</th><th>Status</th></tr></thead><tbody>${rows || `<tr><td colspan="8">${miss("no phases")}</td></tr>`}</tbody></table></div>
    <dl class="kv"><dt>Chemical system</dt><dd>${kvScalar(d.chemical_system)}${d.n_mp_entries != null ? ` · ${esc(d.n_mp_entries)} Materials Project entries` : ""}</dd>
      <dt>Claimed phases together</dt><dd>${assemblage}</dd><dt>Reaction from the precursors</dt><dd>${reaction}</dd>
      <dt>Source ledger target reaction</dt><dd>${ledger == null ? miss() : `${caseEv(ledger, 4)} eV/atom to ${esc(e1.target_compound || "the target compound")}, as the source records it. Not recomputed and not this sample's phases.`}</dd>
      <dt>Hull plot</dt><dd>${hullKey ? `The bundle includes hull geometry (${esc(hullKey)}), which this page does not plot yet.` : '<span class="muted">Unavailable. The bundle lists each phase\'s distance to the hull, not the hull itself, so no hull is drawn.</span>'}</dd>
      <dt>Method</dt><dd>${kvScalar(d.descriptor)} · retrieved ${kvScalar(d.retrieved_at)}</dd>
      <dt>Thresholds</dt><dd>warns above ${caseEv(th.warns_above, 2)}, contradicts above ${caseEv(th.contradicts_above, 2)} eV/atom · ${kvScalar(th.status)}</dd>
      ${d.note ? `<dt>Note</dt><dd>${esc(d.note)}</dd>` : ""}</dl>`;
}
function caseE3(d, C) {
  const obs = (u) => (u.observed === true ? "yes" : u.observed === false ? '<b class="req">no</b>' : miss());
  return (d.phases || []).map((p) => {
    const uniq = p.unique_reflections || [];
    const rows = uniq.map((u) => `<tr><td class="mono">${kvScalar(u.hkl)}</td><td>${angleButton(u.two_theta)}</td><td>${caseEv(u.d_A, 4)}</td><td>${caseEv(u.calc_rel_i, 1)}</td><td>${caseEv(u.observed_net_counts, 0)}</td><td>${caseEv(u.noise_counts, 0)}</td><td>${obs(u)}</td><td>${caseEv(u.fit_phase_counts, 0)}</td></tr>`).join("");
    const strong = (p.strongest_reflections || []).map((s) => `<span class="mono">${esc(s.hkl)}</span> ${angleButton(s.two_theta)}° (I ${fmt(s.calc_rel_i, 1)}, nearest other phase ${s.distance_to_other_phase_deg == null ? miss() : `${fmt(s.distance_to_other_phase_deg, 3)}°`})`).join("; ");
    return `<div class="ev-sub"><h4>${esc(caseClaimedName(C, p.phase))} ${caseChip(p.status)} <span class="muted">${kvScalar(p.unique_observed)} of ${uniq.length} unique reflections observed</span></h4>
      ${rows ? `<div class="scroll"><table class="t"><thead><tr><th>hkl</th><th>2θ (°)</th><th>d (Å)</th><th>calc. rel. I</th><th>net counts</th><th>noise (counts)</th><th>observed ≥ 3σ</th><th>fitted phase counts</th></tr></thead><tbody>${rows}</tbody></table></div>` : '<p class="req">No reflection of this phase is free of the other modelled phases.</p>'}
      <p class="muted">Strongest: ${strong || miss()}</p></div>`;
  }).join("") + `<p class="muted">Rule: ${kvScalar(d.rule)} · engine ${kvScalar(d.engine)}</p>`;
}
function caseE4(d, C) {
  const params = ["a", "b", "c", "alpha", "beta", "gamma"];
  return (d.phases || []).map((p) => {
    const cell = p.cell || {}, cif = cell.cif || {}, ref = cell.gsasii_refined;
    const rows = params.map((k) => `<tr><td>${k.length > 1 ? `&${k};` : k}</td><td>${kvScalar(cif[k])}</td><td>${ref ? kvScalar(ref[k] && ref[k].value) : miss()}</td><td>${ref ? caseEv(ref[k] && ref[k].pct_vs_cif, 3) : miss()}</td></tr>`).join("");
    return `<div class="ev-sub"><h4>${esc(caseClaimedName(C, p.phase))} ${caseChip(p.status)} <span class="muted">largest deviation ${p.max_abs_pct_deviation == null ? miss() : `${fmt(p.max_abs_pct_deviation, 3)}%`}</span></h4>
      ${ref ? "" : '<p class="req">No GSAS-II refined cell for this phase.</p>'}<table class="t"><thead><tr><th>Cell</th><th>CIF</th><th>GSAS-II refined</th><th>% vs CIF</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }).join("") + `<p class="muted">Thresholds: ${kvCompact(d.thresholds_pct)}</p>`;
}
function caseE5(d) {
  const peaks = (d.unexplained_peaks || []).slice().sort((a, b) => (a.kind === "unexplained" ? 0 : 1) - (b.kind === "unexplained" ? 0 : 1) || (b.height_pct_of_strongest || 0) - (a.height_pct_of_strongest || 0));
  const kind = (k) => (k === "unexplained" ? '<span class="chip stop">UNEXPLAINED</span>' : k === "misfit_at_claimed_reflection" ? '<span class="chip none">MISFIT AT A CLAIMED REFLECTION</span>' : `<span class="chip none">${esc(String(k || "kind missing").toUpperCase())}</span>`);
  const cands = (list) => (list || []).map((c) => `${esc(c.formula)} SG ${esc(c.space_group)} <span class="mono">${esc(c.hkl)}</span> Δ${fmt(c.delta_two_theta, 3)}°${c.is_reference_phase ? " (claimed)" : ""}`).join("<br>") || '<span class="muted">none in the library</span>';
  const rows = peaks.map((p) => `<tr><td>${kind(p.kind)}</td><td>${angleButton(p.two_theta)}</td><td>${caseEv(p.d_A, 4)}</td><td>${caseEv(p.height_pct_of_strongest, 2)}</td><td>${caseEv(p.obs_minus_calc_counts, 0)}</td><td>${caseEv(p.nearest_claimed_reflection_deg, 3)}</td><td>${caseEv(p.nearest_strong_claimed_reflection_deg, 3)}</td><td>${cands(p.nearest_candidates)}</td></tr>`).join("");
  const share = d.positive_difference_share_of_net_intensity;
  return `${rows ? `<div class="scroll"><table class="t"><thead><tr><th>Kind</th><th>2θ (°)</th><th>d (Å)</th><th>height, % of strongest</th><th>obs − calc (counts)</th><th>nearest claimed reflection (°)</th><th>nearest strong claimed (°)</th><th>nearest library candidates</th></tr></thead><tbody>${rows}</tbody></table></div>` : '<p class="muted">No residual peak listed.</p>'}
    <h4 class="sub">Library candidates matching several residual peaks</h4>${kvView(d.candidates_explaining_several_peaks || [])}
    <dl class="kv"><dt>Left in the positive difference curve</dt><dd>${Number.isFinite(share) ? `<span class="num">${fmt(100 * share, 1)}%</span> of net intensity` : miss()}</dd><dt>Candidate library</dt><dd>${kvScalar(d.candidate_library)}</dd><dt>Engine</dt><dd>${kvScalar(d.engine)}</dd><dt>Thresholds (% of strongest)</dt><dd>${kvCompact(d.thresholds_pct_of_strongest)}</dd><dt>Kind rule</dt><dd>${kvScalar(d.kind_rule)}</dd></dl>`;
}
function caseCheckDetail(e, C, c) {
  const d = c.details || {}, view = { E2: caseE2, E3: caseE3, E4: caseE4, E5: caseE5 }[c.id];
  if (view) return view(d, C, e) + caseProvenance(c);
  const rest = c.id === "E8" ? Object.fromEntries(Object.entries(d).filter(([k]) => !["proposed_sealed_label", "proposed_label_sha256"].includes(k))) : d;
  return `${c.id === "E8" ? '<p class="muted">The proposed label itself is under "Proposed reference answer".</p>' : ""}${kvView(rest)}${caseProvenance(c)}`;
}
function caseCheckRow(e, C, id, c, locked) {
  const a = C.acks[id] || {}, ok = ackValid(a);
  const state = ok ? (a.acknowledgment === "checked" ? "Checked" : "Not applicable") : a.acknowledgment === "not_applicable" ? "Reason needed" : "To acknowledge";
  const ack = c ? `<div class="ev-ack">${seg(`data-act="case-ack" data-id="${id}"`, a.acknowledgment || null, ACKS, { disabled: locked, label: `Acknowledge ${id}` })}
    ${a.acknowledgment === "not_applicable" ? `<input type="text" class="ev-reason" data-case-ack-reason="${id}" data-fk="ack-reason-${id}" value="${esc(a.reason || "")}" placeholder="Why it does not apply (required)" aria-label="${id}: why it does not apply" ${locked ? "disabled" : ""}>` : ""}
    <input type="text" class="ev-note" data-case-ack-note="${id}" data-fk="ack-note-${id}" value="${esc(a.note || "")}" placeholder="Note (optional)" aria-label="${id}: note" ${locked ? "disabled" : ""}></div>` : "";
  return `<div class="ev-row ${ok ? "acked" : ""}" id="ev-${id}"><details data-dk="ev-${id}"><summary><span class="ev-id mono">${id}</span>${c ? caseChip(c.status) : '<span class="chip none">ABSENT</span>'}<b class="ev-name">${esc(CHECK_NAMES[id])}</b><span class="ev-state ${ok ? "saved" : "req"}">${state}</span><span class="ev-sum">${esc(c ? c.summary || "No summary given." : "This check is absent from the evidence bundle.")}</span></summary>
    <div class="ev-detail">${c ? caseCheckDetail(e, C, c) : ""}</div></details>${ack}</div>`;
}
function caseEvidencePanel(e) {
  const C = caseState(e.digest), checks = caseChecks(C), probs = caseCheckProblems(C), sha = (C.packet && C.packet.evidence_bundle_sha256) || "";
  return `<section class="card" id="evidence-panel"><header class="card-h"><h2>Evidence checks</h2><span class="card-meta">${caseAckCount(C)} of 9 acknowledged · bundle sha256 <span class="mono" title="${esc(sha)}">${esc(short(sha))}</span></span></header>
    ${probs.length ? `<p class="card-note err" role="alert">${esc(probs.join("; "))}.</p>` : ""}
    <div class="card-b ev-list">${CHECK_IDS.map((id, i) => caseCheckRow(e, C, id, checks[i], Boolean(C.pending || C.saving))).join("")}</div></section>`;
}
function caseLabelTable(label, caption) {
  const phases = (label && label.phases) || [], thr = label && label.required_threshold_wt_pct;
  const rows = phases.map((p) => `<tr><td><b>${esc(p.formula ?? "")}</b>${p.reduced_formula && p.reduced_formula !== p.formula ? ` <span class="muted">(${esc(p.reduced_formula)})</span>` : ""}</td><td class="num">${kvScalar(p.space_group)}</td><td class="num">${p.wt_pct == null ? miss() : esc(String(p.wt_pct))}</td><td>${p.required === true ? "Required" : p.required === false ? '<span class="muted">Not required</span>' : miss()}</td></tr>`).join("");
  const sum = phases.length && phases.every((p) => Number.isFinite(p.wt_pct)) ? ` · wt% sum ${fmt(phases.reduce((s, p) => s + p.wt_pct, 0), 2)}` : "";
  return `<table class="t case-label"><caption>${esc(caption)}</caption><thead><tr><th>Phase</th><th class="num">Space group</th><th class="num">wt%</th><th>Required in an answer (source wt% ≥ ${thr == null ? "missing" : esc(String(thr))})</th></tr></thead><tbody>${rows || `<tr><td colspan="4">${miss("no phases")}</td></tr>`}</tbody></table>
    <p class="muted case-basis">Basis: ${label ? kvScalar(label.amount_basis) : miss()}${sum}</p>`;
}
function caseFittedTable(e) {
  const ph = phasesOf(e);
  return `<table class="t"><caption>Fitted amounts in the inspected ${esc(caseFitLabel(e))}. Accept does not store these.</caption><thead><tr><th>Phase</th><th>Space group</th><th class="num">wt% ± formal esd</th></tr></thead><tbody>${ph.map((p) => `<tr><td>${swatch(p.id)}${esc(p.formula || p.id)}</td><td>${p.sg == null || p.sg === "" ? miss() : esc(/^\d+$/.test(String(p.sg)) ? p.sg : sgShort(p.sg))}</td><td class="num">${p.wt == null ? miss() : fmt(p.wt)}${p.esd == null ? "" : ` ± ${fmt(p.esd)}`}</td></tr>`).join("") || `<tr><td colspan="3">${miss("no fitted phases")}</td></tr>`}</tbody></table>`;
}
function caseLabelCard(e) {
  const C = caseState(e.digest), P = C.packet || {}, probs = caseLabelProblems(C);
  const sha = P.proposed_label_sha256;
  return `<section class="card" id="case-label"><header class="card-h"><h2>Proposed reference answer</h2><span class="card-meta">label sha256 <span class="mono" title="${esc(sha || "missing")}">${sha ? esc(short(sha)) : "missing"}</span></span></header>
    ${probs.length ? `<p class="card-note err" role="alert">${esc(probs.join("; "))}. Accept is disabled.</p>` : ""}
    <div class="card-b case-label-grid"><div>${caseLabelTable(P.bundle && P.bundle.proposed_sealed_label, "The source's label. Accept stores exactly this as the reference answer.")}</div><div>${caseFittedTable(e)}</div></div></section>`;
}
function caseFitChooser(e) {
  const C = caseState(e.digest);
  return `<span class="seg mini" role="group" aria-label="Fit to inspect">${caseFitOptions(e).map((o) => `<button type="button" data-act="case-fit" data-attempt="${esc(o.attempt)}" aria-pressed="${o.attempt === e.origin}" ${C.fitLoading ? "disabled" : ""}>${esc(o.short)}${C.fitLoading === o.attempt ? " · loading" : ""}</button>`).join("")}</span>`;
}
function caseLegend() {
  const layer = (k, l) => `<button type="button" data-act="case-layer" data-layer="${k}" aria-pressed="${S.caseLayers[k]}">${l}</button>`;
  return `<span title="E3: reflections of a claimed phase that no other modelled phase explains">● ○ E3 unique reflection, observed or not</span><span>│ E3 strongest reflection</span><span title="E5: residual peak no claimed reflection explains">▼ E5 unexplained peak</span><span title="E5: residual at a claimed phase's reflection, already explained by the model">▽ E5 misfit at a claimed reflection</span><span class="seg mini" role="group" aria-label="Evidence marks">${layer("e3", "E3")}${layer("e5", "E5")}</span>`;
}
function caseFitCard(e) {
  const C = caseState(e.digest), f = e.fit || {}, ph = phasesOf(e), fs = (C.packet && C.packet.bundle && C.packet.bundle.fit_status) || {};
  const engine = caseDetails(C, "E3").engine || caseDetails(C, "E5").engine;
  const chips = ph.map((p) => `<button type="button" class="qbtn phase" style="--pc:${phaseColor(p.id)}" data-act="phase-curve" data-phase="${esc(p.id)}" aria-label="Inspect ${esc(p.formula || p.id)} fitted peaks" aria-pressed="${S.phaseSel === p.id}" ${f.phase_curves && f.phase_curves[p.id] ? "" : "disabled"}>${swatch(p.id)}${esc(p.formula || p.id)}${p.wt != null ? ` <span class="num">${fmt(p.wt, 1)}</span>` : ""}</button>`).join("");
  return `<section class="card" id="fit"><header class="card-h target-h"><h2><span class="target">Inspected fit</span> ${caseFitChooser(e)}</h2><span class="card-meta">${fitStats(f, e)}${info("fit", FIT_PLAIN)}</span></header>
    ${C.fitError ? `<p class="card-note err" role="alert">${esc(C.fitError)}</p>` : ""}
    <p class="card-note">Your decision binds this fit, attempt <span class="mono">${esc(short(e.origin))}</span>. Producer fit status: BGMN ${kvScalar(fs.bgmn)} · GSAS-II ${kvScalar(fs.gsasii)}. E3 and E5 marks come from the evidence bundle${engine ? `, computed on the ${esc(engine)} fit` : ""}.</p>
    <div class="chips" role="group" aria-label="Show one phase's fitted peaks">${chips}${ph.some((p) => p.wt != null) ? '<span class="muted">wt%</span>' : ""}</div>
    <div class="card-b">${plot(e)}${plotLegend(e, caseLegend())}${zoomPlot(e)}</div></section>`;
}
function caseFileKind(f) {
  const n = String(f.name || "").toLowerCase();
  return n.endsWith(".gpx") ? "GSAS-II project, open in GSAS-II" : n === "evidence_bundle.json" ? "Evidence bundle" : n.endsWith(".xy") ? "Scan" : n.endsWith(".png") ? "Producer plot" : n.endsWith(".json") || n.endsWith(".md") ? "Context" : f.media_type || "file";
}
function caseFilesCard(e) {
  const C = caseState(e.digest), files = (C.packet && C.packet.files) || [];
  const rows = files.map((f) => {
    const img = C.images[f.sha256], png = /png/i.test(f.media_type || "") || /\.png$/i.test(f.name || "");
    return `<tr><td class="mono">${esc(f.name)}</td><td>${esc(caseFileKind(f))}</td><td class="mono" title="${esc(f.sha256)}">${esc(short(f.sha256))}</td><td><button type="button" class="qbtn small" data-act="case-file" data-sha="${esc(f.sha256)}" data-name="${esc(f.name)}">Download</button>${png ? ` <button type="button" class="qbtn small" data-act="case-view" data-sha="${esc(f.sha256)}" aria-pressed="${Boolean(img)}">${img ? "Hide" : "View"}</button>` : ""}</td></tr>
      ${img ? `<tr><td colspan="4">${img.url ? `<img class="case-img" src="${esc(img.url)}" alt="${esc(f.name)}">` : img.error ? `<span class="err">${esc(img.error)}</span>` : '<span class="muted">Loading…</span>'}</td></tr>` : ""}`;
  }).join("");
  return `<section class="card" id="case-files"><header class="card-h"><h2>Native files</h2><span class="card-meta">frozen with this packet</span></header><div class="card-b scroll">${rows ? `<table class="t"><thead><tr><th>File</th><th>What it is</th><th>sha256</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="muted">The packet lists no files.</p>'}</div></section>`;
}
// ---- thermodynamics addendum (thermodynamics-review.v1): recomputed apart from the producer's
// bundle, shown beside E2 without changing E2's status. Numbers render only when the artifact names
// this packet's bundle and label; a missing number keeps its stated reason; no hull is drawn that
// the artifact does not carry.
const THERMO_BASIS = { recorded_charge_to_claimed_proportions: "Recorded charge to the claimed proportions", phase_set_reaction: "Phase-set reaction (formulas only, not the measured amounts)" };
function caseThermo(C) {
  const P = C.packet || {}, t = P.thermodynamics;
  if (!t) return { t: null, stale: "" };
  const stale = t.schema !== "thermodynamics-review.v1" ? `it is ${t.schema || "an unknown schema"}, not thermodynamics-review.v1`
    : t.evidence_bundle_sha256 !== P.evidence_bundle_sha256 ? "it names another evidence bundle"
    : t.proposed_label_sha256 !== P.proposed_label_sha256 ? "it names another proposed label"
    : t.case_id !== P.case_id ? "it names another case" : "";
  return { t, stale };
}
const onHull = (v) => Number.isFinite(v) && Math.abs(v) <= 1e-6; // the artifact's own zero, within float noise
const thermoColor = (formula, e) => { const m = phasesOf(e).find((x) => normFormula(x.formula) === normFormula(formula)); return m ? phaseColor(m.id, e) : "var(--accent)"; };
const nullWhy = (v, why, d = 3) => (v == null ? miss(why ? `missing: ${why}` : "missing") : caseEv(v, d));
function thermoPhases(t) {
  const rows = (t.phases || []).map((p) => {
    const flagged = p.match_status === "missing", why = p.missing_reason, poly = p.alternative_polymorphs || [];
    const zeroBasis = p.zero_k_basis === "producer_E2_as_provided" ? ' <span class="req">from E2; MP thermo type not established</span>' : "";
    const icsd = p.source_icsd_in_mp_icsd_ids === true ? "source ICSD among MP's" : p.source_icsd_in_mp_icsd_ids === false ? '<span class="req">source ICSD not among MP\'s</span>' : "";
    const polys = poly.length ? `<details data-dk="thermo-poly-${esc(p.phase_identity)}"><summary>${poly.length} other polymorph${poly.length === 1 ? "" : "s"}</summary>${kvView(poly)}</details>` : '<span class="muted">none in MP</span>';
    return `<tr class="${flagged ? "thermo-flag" : ""}"><td><b>${esc(p.formula)}</b> <span class="muted">SG ${kvScalar(p.space_group)} · ${p.wt_pct == null ? miss() : esc(String(p.wt_pct))} wt%</span></td>
      <td>${flagged ? '<span class="chip stop">NO MP MATCH</span>' : p.match_status === "matched" ? "matched" : esc(p.match_status || "missing")}${p.material_id ? `<br><span class="mono">${esc(p.material_id)}</span>` : ""}${p.entry_id ? `<br><span class="mono muted">${esc(p.entry_id)}</span>` : ""}${icsd ? `<br>${icsd}` : ""}</td>
      <td>${nullWhy(p.g_form_ev_atom, p.g_form_ev_atom == null ? why : "")}</td><td>${nullWhy(p.e_above_hull_ev_atom, p.e_above_hull_ev_atom == null ? why : "")}</td>
      <td>${caseEv(p.zero_k_e_above_hull_ev_atom)}${zeroBasis}${p.mp_reported_zero_k_e_above_hull_ev_atom != null ? `<br><span class="muted">MP reports ${fmt(p.mp_reported_zero_k_e_above_hull_ev_atom, 3)}</span>` : ""}</td>
      <td>${p.decomposition_at_t ? products(p.decomposition_at_t) : '<span class="muted">none</span>'}</td><td>${polys}</td></tr>`;
  }).join("");
  const T = Number.isFinite(t.temperature_k) ? `${fmt(t.temperature_k, 0)} K` : "T";
  const notes = [...new Set((t.phases || []).map((p) => p.fitted_model_note).filter(Boolean))];
  return `<div class="scroll"><table class="t"><thead><tr><th>Phase</th><th>Materials Project match</th><th>Gibbs formation energy at ${esc(T)} (eV/atom)</th><th>E above the ${esc(T)} hull (eV/atom)</th><th>E above the 0 K hull (eV/atom)</th><th>Decomposes to at ${esc(T)}</th><th>Polymorphs</th></tr></thead><tbody>${rows || `<tr><td colspan="7">${miss("no phases")}</td></tr>`}</tbody></table></div>
    ${notes.map((n) => `<p class="req">${esc(n)}</p>`).join("")}`;
}
// The full ternary diagram as the artifact gives it: on-hull vertices joined by its facets, with the
// claimed compositions marked. Nothing is interpolated.
function thermoTernary(h, e) {
  const els = h.elements || [], verts = h.vertices || [], W = 460, pad = 46, side = W - 2 * pad, top = 28, base = top + side * Math.sqrt(3) / 2, H = base + 34;
  if (els.length !== 3 || !verts.length) return "";
  const P = (fr) => { const b = Number(fr[els[1]]) || 0, c = Number(fr[els[2]]) || 0; return [pad + side * (b + c / 2), base - side * c * Math.sqrt(3) / 2]; };
  const edges = new Set();
  (h.facets || []).forEach((f) => { for (let i = 0; i < f.length; i++) { const a = f[i], b = f[(i + 1) % f.length]; if (verts[a] && verts[b]) edges.add(a < b ? `${a},${b}` : `${b},${a}`); } });
  const lines = [...edges].map((k) => { const [a, b] = k.split(",").map(Number), [x1, y1] = P(verts[a].fractions), [x2, y2] = P(verts[b].fractions); return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="var(--line-strong)" stroke-width="1"/>`; }).join("");
  const dots = verts.filter((v) => v.on_hull).map((v) => { const [x, y] = P(v.fractions); return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="var(--ink-3)"><title>${esc(`${v.formula} ${v.material_id || ""} · G ${fmt(v.g_form_ev_atom, 3)} eV/atom`)}</title></circle><text class="hull-label" x="${(x + 4).toFixed(1)}" y="${(y - 4).toFixed(1)}">${esc(v.formula)}</text>`; }).join("");
  const claimed = (h.claimed_compositions || []).map((c) => { const [x, y] = P(c.fractions || {}), col = thermoColor(c.formula, e), on = onHull(c.e_above_hull_ev_atom);
    return `<g><title>${esc(`${c.formula} SG ${c.space_group}: ${c.e_above_hull_ev_atom == null ? "hull distance missing" : `${fmt(c.e_above_hull_ev_atom, 3)} eV/atom above the hull`}`)}</title><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6.5" fill="${on ? col : "var(--paper)"}" stroke="${col}" stroke-width="2"${c.e_above_hull_ev_atom == null ? ' stroke-dasharray="2 2"' : ""}/><text class="hull-claim" x="${(x + 9).toFixed(1)}" y="${(y + 14).toFixed(1)}" style="fill:${col}">${esc(c.formula)}${on ? "" : c.e_above_hull_ev_atom == null ? " (no Gibbs energy)" : ` +${fmt(c.e_above_hull_ev_atom, 3)}`}</text></g>`; }).join("");
  const corner = (el, x, y, anchor) => `<text class="axis" x="${x}" y="${y}" text-anchor="${anchor}">${esc(el)}</text>`;
  return `<figure class="thermo-fig"><svg class="plot thermo-plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Full ${els.join("-")} Gibbs hull at ${fmt(h.temperature_k, 0)} K, with the claimed phases marked`)}">
    <path d="M${pad},${base} L${pad + side},${base} L${pad + side / 2},${top} Z" fill="none" stroke="var(--line)"/>${lines}${dots}${claimed}
    ${corner(els[0], pad - 6, base + 18, "end")}${corner(els[1], pad + side + 6, base + 18, "start")}${corner(els[2], pad + side / 2, top - 10, "middle")}</svg>
    <figcaption class="muted">Full ${esc(els.join("-"))} diagram at ${esc(fmt(h.temperature_k, 0))} K: on-hull phases joined by the hull's facets. Claimed phases are filled when on the hull, hollow with their distance above it, and dashed when the artifact has no Gibbs energy for them. ${esc(h.energy || "")}.</figcaption></figure>`;
}
// The exact section between the two charged precursors: straight segments between the artifact's
// facet crossings, the charged ratio, and claimed phases only where they lie on the section.
function thermoSection(sec, e) {
  const pts = (sec.points || []).filter((p) => Number.isFinite(p.x) && Number.isFinite(p.g_form_ev_atom));
  if (pts.length < 2) return "";
  const on = (sec.claimed_points || []).filter((c) => c.on_section && Number.isFinite(c.x) && Number.isFinite(c.g_form_ev_atom)), off = (sec.claimed_points || []).filter((c) => !c.on_section);
  const cp = sec.charge_point && Number.isFinite(sec.charge_point.x) && Number.isFinite(sec.charge_point.g_form_ev_atom) ? sec.charge_point : null;
  const gs = [...pts.map((p) => p.g_form_ev_atom), ...on.map((c) => c.g_form_ev_atom), ...(cp ? [cp.g_form_ev_atom] : [])];
  let lo = Math.min(...gs), hi = Math.max(...gs); const padY = (hi - lo || 0.1) * 0.12; lo -= padY; hi += padY;
  const W = 640, H = 270, L = 70, R = 20, T = 16, B = 214, X = (x) => L + x * (W - L - R), Y = (g) => T + (hi - g) / (hi - lo) * (B - T);
  const end = (v) => (typeof v === "string" ? v : (v && v.formula) || "");
  const line = `<path d="M${pts.map((p) => `${X(p.x).toFixed(1)},${Y(p.g_form_ev_atom).toFixed(1)}`).join(" L")}" fill="none" stroke="var(--calc)" stroke-width="1.6"/>`;
  const dots = pts.map((p) => `<circle cx="${X(p.x).toFixed(1)}" cy="${Y(p.g_form_ev_atom).toFixed(1)}" r="2.4" fill="var(--calc)"><title>${esc(`x ${fmt(p.x, 4)} · ${fmt(p.g_form_ev_atom, 3)} eV/atom · ${(p.stable_phases || []).join(" + ")}`)}</title></circle>`).join("");
  const charge = cp ? `<line x1="${X(cp.x).toFixed(1)}" x2="${X(cp.x).toFixed(1)}" y1="${T}" y2="${B}" stroke="var(--ink-3)" stroke-dasharray="3 3"/><text class="axis" x="${(X(cp.x) + 4).toFixed(1)}" y="${T + 10}">charged ratio</text>` : "";
  const claimed = on.map((c) => { const col = thermoColor(c.formula, e); return `<g><title>${esc(`${c.formula} SG ${c.space_group}: ${fmt(c.g_form_ev_atom, 3)} eV/atom, ${c.e_above_hull_ev_atom == null ? "hull distance missing" : `${fmt(c.e_above_hull_ev_atom, 3)} above the hull`}`)}</title><circle cx="${X(c.x).toFixed(1)}" cy="${Y(c.g_form_ev_atom).toFixed(1)}" r="6" fill="${onHull(c.e_above_hull_ev_atom) ? col : "var(--paper)"}" stroke="${col}" stroke-width="2"/><text class="hull-claim" x="${(X(c.x) + 8).toFixed(1)}" y="${(Y(c.g_form_ev_atom) - 8).toFixed(1)}" style="fill:${col}">${esc(c.formula)}</text></g>`; }).join("");
  const yt = [lo + padY, (lo + hi) / 2, hi - padY].map((g) => `<text class="axis" x="${L - 6}" y="${(Y(g) + 4).toFixed(1)}" text-anchor="end">${fmt(g, 2)}</text>`).join("");
  const blank = (sec.claimed_points || []).filter((c) => c.on_section && !on.includes(c));
  const blankText = blank.length ? `<p class="req">On this section but with no Gibbs energy, so not plotted: ${blank.map((c) => `${esc(c.formula)} SG ${esc(c.space_group)}${Number.isFinite(c.x) ? ` at x ${fmt(c.x, 3)}` : ""}`).join("; ")}.</p>` : "";
  const offText = off.length ? `<p class="req">Off this section, so not plotted: ${off.map((c) => `${esc(c.formula)} SG ${esc(c.space_group)} (distance ${c.distance_from_section == null ? "missing" : fmt(c.distance_from_section, 3)} from the section line; ${c.e_above_hull_ev_atom == null ? "hull distance missing" : `${fmt(c.e_above_hull_ev_atom, 3)} eV/atom above the full hull`})`).join("; ")}.</p>` : "";
  return `<figure class="thermo-fig"><svg class="plot thermo-plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(sec.label || "Gibbs hull section")}">
    <line x1="${L}" x2="${W - R}" y1="${B}" y2="${B}" stroke="var(--line-strong)"/>${yt}${line}${dots}${charge}${claimed}
    <text class="axis" x="${L}" y="${B + 18}" text-anchor="middle">${esc(end((sec.endpoints || [])[0]))}</text><text class="axis" x="${W - R}" y="${B + 18}" text-anchor="end">${esc(end((sec.endpoints || [])[1]))}</text>
    <text class="axis" x="${(L + W - R) / 2}" y="${B + 36}" text-anchor="middle">Atomic mixture fraction, x</text><text class="axis" x="${L}" y="${T - 4}">${esc(sec.y_axis || "")}</text></svg>
    <figcaption class="muted">${esc(sec.x_axis || "")}. ${esc(sec.label || "")}. ${esc(sec.interpolation || "")}.</figcaption></figure>${blankText}${offText}`;
}
function thermoReaction(r) {
  const title = THERMO_BASIS[r.basis] || r.basis || "Reaction";
  const sp = r.species_and_coefficients || [], res = r.balance_residual;
  const species = sp.length ? `<div class="scroll"><table class="t kv-t"><thead><tr><th>Species</th><th>Role</th><th>Coefficient</th><th>MP entry</th><th>G formation (eV per formula unit)</th><th>Matching rule</th></tr></thead><tbody>${sp.map((x) => `<tr><td><b>${esc(x.formula)}</b>${x.space_group != null ? ` <span class="muted">SG ${esc(x.space_group)}</span>` : ""}</td><td>${esc(String(x.role || "").replace(/_/g, " "))}</td><td class="num">${caseEv(x.coefficient, 5)}</td><td class="mono">${x.entry_id ? esc(x.entry_id) : '<span class="muted">none</span>'}</td><td>${caseEv(x.g_form_ev_per_formula_unit, 3)}</td><td>${x.matching_rule ? esc(x.matching_rule) : '<span class="muted">none</span>'}</td></tr>`).join("")}</tbody></table></div>` : "";
  const residual = res ? `<p class="${res.balanced ? "muted" : "req"}">Element balance: largest residual ${caseEv(res.max_relative, 4)} of an element's input against a tolerance of ${caseEv(res.tolerance_relative, 4)}; ${res.balanced ? "balanced" : "not balanced"}.${res.per_element_relative ? ` Per element: ${Object.entries(res.per_element_relative).map(([k, v]) => `${esc(k)} ${fmt(v, 4)}`).join(", ")}.` : ""}</p>` : "";
  const energy = r.equation ? `<p class="mono thermo-eq">${esc(r.equation)}</p><p>ΔG°(T) ${r.delta_g_ev_per_reaction != null ? `${caseEv(r.delta_g_ev_per_reaction, 4)} eV per reaction as written` : ""}${r.delta_g_ev_per_reaction != null && r.delta_g_ev_per_precursor_atom != null ? " · " : ""}${r.delta_g_ev_per_precursor_atom != null ? `${caseEv(r.delta_g_ev_per_precursor_atom, 4)} eV per precursor atom` : ""}${r.delta_g_ev_per_reaction == null && r.delta_g_ev_per_precursor_atom == null ? miss(r.missing_reason ? `missing: ${r.missing_reason}` : "missing") : ""} at 1 bar standard state. Not the process driving force.</p>` : `<p>${miss(`missing: ${r.missing_reason || "no balanced reaction"}`)}</p>`;
  const coeffNote = sp.length && !r.equation ? `<details data-dk="thermo-coef-${esc(r.basis)}"><summary>${esc(r.coefficients_note || "Coefficients")}</summary>${species}</details>` : species;
  return `<div class="ev-sub"><h4>${esc(title)}</h4>${energy}${residual}${coeffNote}${r.normalization ? `<p class="muted">Normalization: ${esc(r.normalization)}</p>` : ""}</div>`;
}
function caseThermoCard(e) {
  const C = caseState(e.digest), { t, stale } = caseThermo(C), sha = (C.packet && C.packet.thermodynamics_sha256) || "";
  if (!t) return "";
  const head = `<header class="card-h"><h2>Thermodynamics addendum</h2><span class="card-meta">recomputed apart from the producer's bundle · review evidence, not approval · sha256 <span class="mono" title="${esc(sha)}">${esc(short(sha))}</span></span></header>`;
  if (stale) return `<section class="card" id="thermo">${head}<p class="card-note err" role="alert">Not shown: ${esc(stale)}. E2 above is unchanged.</p></section>`;
  const h = t.hull, m = t.method || {}, pv = t.provenance || {};
  const T = Number.isFinite(t.temperature_k) ? `${fmt(t.temperature_k, 2)} K (${fmt(t.temperature_k - 273.15, 0)} °C), the furnace setpoint` : miss(`temperature missing: ${t.temperature_missing_reason || "not recorded"}`);
  const hull = h ? `${h.geometry_kind === "full_diagram" ? thermoTernary(h, e) : ""}${h.section ? thermoSection(h.section, e) : `<p>${miss(`section missing: ${h.section_missing_reason || "not given"}`)}</p>`}` : `<p>${miss(`hull not computed: ${t.hull_missing_reason || "not given"}`)}</p>`;
  const assumptions = [...new Set((t.reactions || []).flatMap((r) => r.assumptions || []))];
  return `<section class="card" id="thermo">${head}<div class="card-b">
    <p class="muted">This addendum does not change E2's status or summary. Temperature: ${T}.</p>
    <h3 class="sub">Phases</h3>${thermoPhases(t)}
    <h3 class="sub">Hull</h3>${hull}
    <h3 class="sub">Reactions</h3>${(t.reactions || []).map(thermoReaction).join("") || `<p>${miss()}</p>`}
    <details data-dk="thermo-method"><summary>Method, assumptions and provenance</summary><dl class="kv">
      <dt>Gibbs model</dt><dd>${kvScalar(m.gibbs_model)}</dd><dt>Gas standard state</dt><dd>${kvScalar(m.gas_standard_state)}</dd><dt>Energy corrections</dt><dd>${kvScalar(m.corrections)}</dd>
      <dt>Phase matching</dt><dd>${kvScalar(m.phase_matching)}</dd><dt>Entries</dt><dd>${kvScalar(m.thermo_type)} · ${kvScalar(m.entry_selection)}</dd>
      <dt>Assumptions</dt><dd>${assumptions.map(esc).join("<br>") || '<span class="muted">none stated</span>'}</dd>
      <dt>Materials Project</dt><dd>database ${kvScalar(pv.mp_database_version)} · retrieved ${kvScalar(pv.retrieved_at)}</dd>
      <dt>Hashes</dt><dd>script <span class="mono" title="${esc(pv.script_sha256 || "")}">${esc(short(pv.script_sha256) || "missing")}</span> · cache manifest <span class="mono" title="${esc(pv.cache_manifest_sha256 || "")}">${esc(short(pv.cache_manifest_sha256) || "missing")}</span> · generated ${kvScalar(t.generated_at)}</dd></dl></details>
  </div></section>`;
}
function caseNativeCard(e) {
  const sessions = (caseState(e.digest).packet || {}).native_sessions || [];
  if (!sessions.length) return "";
  const rows = sessions.map((r) => {
    const s = r.session, seconds = Math.max(0, (Date.parse(s.ended_at_utc) - Date.parse(s.started_at_utc)) / 1000);
    const archive = r.files.find((f) => f.name.endsWith(".zip"));
    return `<div class="card-b"><p><strong>${esc(s.reviewer)}</strong> · ${s.purpose === "expert_review" ? "Expert session" : "Developer demonstration"} · ${Math.round(seconds)} s elapsed</p><p class="muted">Native session time is separate from browser time. Active time is unknown.</p><table class="t"><thead><tr><th>Checkpoint</th><th>Notebook comment</th><th>Capture</th><th></th></tr></thead><tbody>${r.checkpoints.map((c) => `<tr><td>${c.seq + 1}</td><td>${esc(c.comment || "No comment recorded")}</td><td>${esc(c.outcome.replaceAll("_", " "))}</td><td><button type="button" class="qbtn small" data-act="case-fit" data-attempt="${esc(c.attempt)}" ${c.outcome !== "refined" ? "disabled" : ""}>Inspect fit</button> <button type="button" class="qbtn small" data-act="case-file" data-sha="${esc(c.project_sha256)}" data-name="checkpoint-${c.seq + 1}.gpx">GSAS-II project</button></td></tr>`).join("")}</tbody></table><p>${archive ? `<button type="button" class="qbtn small" data-act="case-file" data-sha="${esc(archive.sha256)}" data-name="${esc(archive.name)}">Download recorded workflow</button> ` : ""}<button type="button" class="qbtn small" data-act="case-file" data-sha="${esc(r.sha256)}" data-name="native-import.json">Capture record</button></p><p class="muted">Saved project checkpoints preserve parameters and results. Actions between captures are not recorded.</p></div>`;
  }).join("");
  return `<section class="card"><header class="card-h"><h2>Native corrections</h2><span class="card-meta">GSAS-II</span></header>${rows}</section>`;
}
function caseMain(e) { return `${caseLabelCard(e)}${caseFitCard(e)}${caseNativeCard(e)}${caseEvidencePanel(e)}${caseThermoCard(e)}${caseFilesCard(e)}`; }
function caseSample(C) {
  const d = caseDetails(C, "E1"), pre = (d.precursors || []).map((p) => p && p.formula).filter(Boolean), h = d.heating || {};
  return { text: [pre.join(" + "), Number.isFinite(h.setpoint_c) ? `heated at ${fmt(h.setpoint_c, 0)} °C` : ""].filter(Boolean).join(" "), target: d.target_compound || null };
}
function caseReviewHead(e) {
  const C = caseState(e.digest), s = caseSample(C), source = /precursor genome/i.test(JSON.stringify(caseDetails(C, "E8"))) ? "Precursor Genome" : "";
  return `<h1 class="case-t">${esc(s.text || "Sample not described")}${source ? ` · ${esc(source)}` : ""} <span class="case-id mono" title="Packet ${esc(e.digest)}">${esc((C.packet && C.packet.case_id) || e.case_id || "")}</span></h1>
    <p class="case-m">${s.target ? `Target <b>${esc(s.target)}</b>. ` : ""}Owner review of the source's phase label, with the reference answer visible.</p>`;
}
function caseTabBar(e, V) {
  const C = caseState(e.digest), n = caseAckCount(C), latest = caseLatest(C), d = latest && (latest.record || {}).decision;
  const tabs = [["pattern", "Pattern & evidence"], ["compare", `Compare & correct${V.refits.some((r) => r.status === "running") ? " · running" : ""}`]];
  return `<span class="tabs-group" role="group" aria-label="Review view">${tabs.map(([k, l]) => `<button type="button" class="tab" data-act="tab" data-tab="${k}" aria-pressed="${(S.compare ? "compare" : "pattern") === k}">${esc(l)}</button>`).join("")}</span>
    <span class="stages-row" aria-label="Progress on this case"><span class="stage ${n === 9 ? "done" : "now"}"><span class="dot"></span>${n} of 9 checks</span><span class="stage ${d ? "done" : n === 9 ? "now" : ""}"><span class="dot"></span>${d ? `Decided: ${esc(DECISION_TEXT[d] || d)}` : "Decide"}</span></span>`;
}
function caseRecordLine(h) {
  const r = h.record || {}, t = r.timing || {}, when = r.created_at_utc || r.recorded_at_utc || r.decided_at_utc || t.ended_at_utc || r.ended_at || "";
  return `<b>${esc(DECISION_TEXT[r.decision] || r.decision || "Decision")}</b>${when ? ` · ${esc(String(when).replace("T", " ").slice(0, 16))} UTC` : ""} · label ${r.label_sha256 ? `<span class="mono" title="${esc(r.label_sha256)}">${esc(short(r.label_sha256))}</span>` : "none"} · fit <span class="mono" title="${esc(r.reviewed_attempt || "")}">${esc(short(r.reviewed_attempt) || "missing")}</span> · record <span class="mono" title="${esc(h.digest || "")}">${esc(short(h.digest))}</span>`;
}
function caseEditor(C, locked) {
  const rows = C.rows || [], err = caseRowsError(rows), sum = caseRowsSum(rows), fresh = casePreviewFresh(C), off = locked ? "disabled" : "";
  const input = (i, field, label, attrs = "") => `<input type="text" ${attrs} data-case-row="${i}" data-field="${field}" data-fk="row-${i}-${field}" value="${esc(rows[i][field])}" aria-label="Row ${i + 1} ${label}" ${off}>`;
  return `<table class="t case-edit"><thead><tr><th>Formula</th><th>SG</th><th>Fraction</th><th></th></tr></thead><tbody>${rows.map((r, i) => `<tr><td>${input(i, "formula", "formula")}</td><td>${input(i, "space_group", "space group", 'inputmode="numeric" class="sg"')}</td><td>${input(i, "fraction", "fraction", 'inputmode="decimal" class="frac"')}</td><td><button type="button" class="linkbtn" data-act="case-row-remove" data-i="${i}" aria-label="Remove row ${i + 1}" ${off}>Remove</button></td></tr>`).join("")}</tbody></table>
    <div class="row"><button type="button" class="qbtn small" data-act="case-row-add" ${off}>Add phase</button><button type="button" class="qbtn small" data-act="case-rows-reset" ${off}>Restart from the proposed label</button><span class="muted">Sum <span class="num">${Number.isFinite(sum) ? fmt(sum, 4) : "incomplete"}</span> of 1</span></div>
    ${err ? `<p class="req" role="status">${esc(err)}</p>` : ""}
    <div class="row"><button type="button" class="qbtn" data-act="case-preview" ${err || C.previewing || locked ? "disabled" : ""}>${C.previewing ? "Previewing…" : "Preview sealed label"}</button>${C.preview && !fresh ? '<span class="req">Edited since the preview. Preview again.</span>' : ""}</div>
    ${C.previewError ? `<p class="err" role="alert">${esc(C.previewError)}</p>` : ""}
    ${fresh ? `${caseLabelTable(C.preview.label, "Server-normalized label Save correction seals")}<p class="fb-note">sha256 <span class="mono hash">${esc(C.preview.label_sha256)}</span></p>` : ""}`;
}
function caseSide(e) {
  const C = caseState(e.digest), n = caseAckCount(C), locked = Boolean(C.pending || C.saving), ready = n === 9 && !caseCheckProblems(C).length;
  const latest = caseLatest(C), why = caseBlocked(C, e), todo = CHECK_IDS.filter((id) => !ackValid(C.acks[id]));
  const label = C.packet && C.packet.bundle && C.packet.bundle.proposed_sealed_label;
  const body = C.decision === "accept" ? `<p class="fb-note">Accept seals the proposed label exactly as shown, ${((label && label.phases) || []).length} phases, sha256 <span class="mono" title="${esc(C.packet.proposed_label_sha256)}">${esc(short(C.packet.proposed_label_sha256))}</span>. The fitted amounts are not sealed.</p>`
    : C.decision === "correct" ? caseEditor(C, locked) : C.decision === "exclude" ? '<p class="fb-note">Exclude removes this case from the sealed set. Give the reason below.</p>' : "";
  const saveText = { accept: "Save accept", correct: "Save correction", exclude: "Save exclusion" }[C.decision] || "Save decision";
  const history = C.history.length > 1 ? `<details data-dk="case-history"><summary>All ${C.history.length} decisions on this case</summary><ul class="case-history">${C.history.map((h) => `<li>${caseRecordLine(h)}</li>`).join("")}</ul></details>` : "";
  const exportPath = C.lastExport || (C.packet && C.packet.export_path), exp = C.packet && C.packet.export;
  const stale = C.packet && C.packet.current === false, currentAt = stale ? S.queue.findIndex((q) => q.digest === C.packet.current_packet) : -1;
  const exportStale = exp && exp.path && exp.current === false && S.queue.some(queueDone);
  return `<section class="fb" id="case-decision"><header class="fb-h"><h2>Case decision</h2><p class="fb-meta">Owner data label · packet <span class="mono">${esc(short(e.digest))}</span></p><p class="fb-meta fb-count">${n} of 9 checks acknowledged</p>
      ${todo.length ? `<p class="fb-note">To acknowledge: ${todo.map((id) => `<button type="button" class="linkbtn" data-act="case-goto" data-id="${id}">${id}</button>`).join(" ")}</p>` : ""}</header>
    ${latest ? `<p class="saved case-latest">Latest: ${caseRecordLine(latest)}</p>${history}` : ""}
    <p class="fb-note">Binds the inspected <b>${esc(caseFitLabel(e))}</b>, attempt <span class="mono">${esc(short(e.origin))}</span>.</p>
    <div class="fb-group">${seg('data-act="case-decision"', C.decision || null, DECISIONS, { disabled: !ready || locked, label: "Decision" })}${ready ? "" : '<p class="fb-note">Accept, correct and exclude open once all 9 checks are acknowledged.</p>'}</div>
    ${body}
    ${C.decision ? `<label class="field">Reason ${C.decision === "exclude" ? "(required)" : "(optional)"}<textarea data-case-text="1" data-fk="case-reason" maxlength="4000" ${locked ? "disabled" : ""}>${esc(C.reason)}</textarea></label>` : ""}
    ${C.pending && C.pending.reviewed_attempt !== e.origin ? `<p class="req" role="status">This unconfirmed submission binds attempt <span class="mono">${esc(short(C.pending.reviewed_attempt))}</span>, not the fit on screen.</p><div class="row"><button type="button" class="qbtn small" data-act="case-fit" data-attempt="${esc(C.pending.reviewed_attempt)}" ${C.fitLoading ? "disabled" : ""}>Show the fit it binds</button></div>` : ""}
    <div class="row">${C.pending ? `<button type="button" class="btn" data-act="case-save" ${C.saving || C.pending.reviewed_attempt !== e.origin ? "disabled" : ""}>${C.saving ? "Saving…" : "Retry save"}</button><button type="button" class="btn ghost" data-act="case-discard" ${C.saving ? "disabled" : ""}>Discard this submission</button>` : `<button type="button" class="btn" data-act="case-save" ${why || C.saving ? "disabled" : ""}>${saveText}</button>`}</div>
    ${C.pending ? `<p class="fb-note">Retry sends submission <span class="mono">${esc(short(C.pending.submission_id))}</span> unchanged: ${esc(DECISION_TEXT[C.pending.decision] || "")} on attempt <span class="mono">${esc(short(C.pending.reviewed_attempt))}</span>, as frozen when first sent.</p>` : why && !C.error ? `<p class="req" role="status">${esc(why)}</p>` : ""}
    ${C.error ? `<p class="err" role="alert">${esc(C.error)}</p>${C.conflict ? '<div class="row"><button type="button" class="qbtn small" data-act="case-reload">Reload this case</button></div>' : ""}` : ""}
    ${stale && currentAt >= 0 ? `<div class="row"><button type="button" class="qbtn small" data-act="queue-open" data-i="${currentAt}">Open the current packet</button></div>` : ""}
    ${exportStale || C.exportError ? `<p class="${C.exportError ? "err" : "req"}" role="status">${esc(C.exportError || "The export file does not match the stored decisions.")}</p><div class="row"><button type="button" class="qbtn small" data-act="case-export" ${C.exporting ? "disabled" : ""}>${C.exporting ? "Writing…" : "Rewrite export"}</button></div>` : ""}
    <p class="fb-note">Saved as an immutable owner decision with the bundle hash, every check's acknowledgment and your active review time. It grants no evaluation or training.</p>${exportPath ? `<details data-dk="case-export"><summary>Export file</summary><p class="mono">${esc(exportPath)}</p></details>` : ""}</section>`;
}

// ---- events ----
function caseClick(b, act) {
  if (!act.startsWith("case-")) return false;
  const digest = S.ep.digest, C = caseState(digest), locked = Boolean(C.pending || C.saving), proposed = C.packet && C.packet.bundle && C.packet.bundle.proposed_sealed_label;
  const edit = (change) => { if (locked) return; change(); casePersist(digest); render(); };
  if (act === "case-fit") caseSwitchFit(b.dataset.attempt);
  else if (act === "case-b") caseCompareFit(b.dataset.attempt);
  else if (act === "case-layer") { S.caseLayers[b.dataset.layer] = !S.caseLayers[b.dataset.layer]; render(); }
  else if (act === "case-goto") {
    S.pane = "evidence"; S.compare = false; render();
    const d = document.querySelector(`[data-dk="ev-${CSS.escape(b.dataset.id)}"]`); if (d) d.open = true;
    $(`ev-${b.dataset.id}`)?.scrollIntoView({ block: "start" });
  }
  else if (act === "case-ack") {
    const id = b.dataset.id;
    edit(() => { const a = C.acks[id] || {}; C.acks[id] = { ...a, acknowledgment: a.acknowledgment === b.dataset.val ? "" : b.dataset.val }; });
    if (!locked && C.acks[id].acknowledgment === "not_applicable") document.querySelector(`[data-case-ack-reason="${CSS.escape(id)}"]`)?.focus();
  }
  else if (act === "case-decision") edit(() => { C.decision = b.dataset.val; if (C.decision === "correct" && !C.rows) C.rows = caseRowsFrom(proposed); });
  else if (act === "case-row-add") edit(() => { (C.rows ||= []).push({ formula: "", space_group: "", fraction: "" }); });
  else if (act === "case-row-remove") edit(() => { C.rows.splice(Number(b.dataset.i), 1); });
  else if (act === "case-rows-reset") edit(() => { C.rows = caseRowsFrom(proposed); C.preview = null; C.previewError = ""; });
  else if (act === "case-preview") casePreview();
  else if (act === "case-save") caseSave();
  else if (act === "case-discard") { C.pending = null; C.submissionId = null; caseDropPending(digest); C.error = ""; status("The unconfirmed submission was discarded. A new save sends a new submission."); render(); }
  else if (act === "case-reload") { C.error = ""; C.conflict = false; S.loaded = null; openSnapshot(S.i); }
  else if (act === "case-export") caseExport();
  else if (act === "case-file") caseDownload(b.dataset.sha, b.dataset.name);
  else if (act === "case-view") caseImage(b.dataset.sha);
  else return false;
  return true;
}
function caseInput(t) {
  const d = t.dataset;
  if (!(d.caseAckReason || d.caseAckNote || d.caseText || d.caseRow != null)) return false;
  const digest = S.ep.digest, C = caseState(digest);
  if (C.pending || C.saving) return true;
  if (d.caseAckReason) (C.acks[d.caseAckReason] ||= {}).reason = t.value;
  else if (d.caseAckNote) (C.acks[d.caseAckNote] ||= {}).note = t.value;
  else if (d.caseText) C.reason = t.value;
  else if (C.rows && C.rows[Number(d.caseRow)] && ["formula", "space_group", "fraction"].includes(d.field)) C.rows[Number(d.caseRow)][d.field] = t.value;
  casePersist(digest); render();
  return true;
}
function caseZoom(angle) { inspectAngle(angle); }
// The evidence bundle's E3 rows and E5 residual peaks, for the plot of the inspected fit.
function caseOverlay(e) {
  const C = S.ep && S.cases[S.ep.digest];
  if (!C || !C.packet) return null;
  const claimed = (C.packet.bundle && C.packet.bundle.claimed_phases) || [], fitted = phasesOf(e), ok = (x) => Number.isFinite(x && x.two_theta);
  const rows = (caseDetails(C, "E3").phases || []).map((p) => {
    const c = claimed.find((x) => x.label === p.phase) || {}, match = c.formula && fitted.find((x) => normFormula(x.formula) === normFormula(c.formula));
    return { name: c.formula || p.phase, color: match ? phaseColor(match.id, S.ep || e) : "var(--ink-3)", strong: (p.strongest_reflections || []).filter(ok), unique: (p.unique_reflections || []).filter(ok) };
  });
  return { rows, peaks: (caseDetails(C, "E5").unexplained_peaks || []).filter(ok) };
}
function caseOverlayMarks(ev, g) {
  const { X, Y, x0, x1, tt, obs, calc, T, dTop, dB, L, top, e3H } = g, inside = (t) => t >= x0 && t <= x1;
  let out = "";
  if (S.caseLayers.e3) out += ev.rows.map((r, j) => {
    const y = top + j * e3H + 12;
    const strong = r.strong.filter((s) => inside(s.two_theta)).map((s) => `M${X(s.two_theta).toFixed(1)},${y + 3} V${y + 12}`).join(" ");
    const unique = r.unique.filter((u) => inside(u.two_theta)).map((u) => {
      const x = X(u.two_theta).toFixed(1), seen = u.observed === true ? "observed" : u.observed === false ? "not observed" : "observation missing";
      return `<g><title>${esc(`E3 ${r.name} ${u.hkl} at ${fmt(u.two_theta, 3)}°, unique to this phase, ${seen}`)}</title><line x1="${x}" x2="${x}" y1="${y}" y2="${y + 12}" stroke="${r.color}" stroke-width="2.4"/><circle cx="${x}" cy="${y - 3}" r="3" fill="${u.observed === true ? r.color : "var(--paper)"}" stroke="${r.color}" stroke-width="1.4"/><text class="hkl" x="${x}" y="${y - 8}" text-anchor="middle">${esc(u.hkl)}</text></g>`;
    }).join("");
    return `<text class="axis tickname" x="${L - 8}" y="${y + 10}" text-anchor="end">E3 ${esc(r.name)}</text>${strong ? `<path d="${strong}" stroke="${r.color}" stroke-width="1" stroke-opacity=".7"/>` : ""}${unique}`;
  }).join("");
  if (S.caseLayers.e5 && tt.length) out += ev.peaks.filter((p) => inside(p.two_theta)).map((p) => {
    const x = X(p.two_theta), k = tt.reduce((best, t, j) => (Math.abs(t - p.two_theta) < Math.abs(tt[best] - p.two_theta) ? j : best), 0);
    const y = Math.max(T + 12, Y(Math.max(obs[k], calc[k])) - 6), unexplained = p.kind === "unexplained", color = unexplained ? "var(--no)" : "var(--ink-3)";
    const what = unexplained ? "E5 unexplained peak" : "E5 misfit at a claimed reflection (already explained)";
    return `<g class="case-peak" data-zoom-to="${p.two_theta}" role="button" tabindex="0" aria-label="${esc(`${what} at ${fmt(p.two_theta, 2)} degrees`)}"><title>${esc(`${what} at ${fmt(p.two_theta, 3)}°, ${fmt(p.height_pct_of_strongest, 1)}% of the strongest peak. Click to zoom.`)}</title>
      <rect x="${(x - 8).toFixed(1)}" y="${T - 8}" width="16" height="${dB - T + 8}" fill="transparent"/><line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${dTop}" y2="${dB}" stroke="${color}" stroke-opacity=".5" stroke-dasharray="2 3"/>
      <path d="M${(x - 6).toFixed(1)},${(y - 9.6).toFixed(1)} L${(x + 6).toFixed(1)},${(y - 9.6).toFixed(1)} L${x.toFixed(1)},${y.toFixed(1)} Z" fill="${unexplained ? color : "none"}" stroke="${color}" stroke-width="1.4"/>${unexplained ? `<text class="axis" x="${(x + 9).toFixed(1)}" y="${(y - 4).toFixed(1)}" style="fill:var(--no)">${fmt(p.two_theta, 2)}°</text>` : ""}</g>`;
  }).join("");
  return out;
}

// ---- page wiring: listeners and boot. Tests load only the code above this line.
document.addEventListener("submit", (ev) => {
  if (ev.target.id === "grade-form") { ev.preventDefault(); return; }
  if (ev.target.id === "consent-form") { ev.preventDefault(); savePermission(ev.target); }
  else if (ev.target.id === "composition-form") { ev.preventDefault(); saveComposition(); }
});
document.addEventListener("input", (ev) => {
  const field=ev.target.dataset?.c5;
  if(!field || !S.ep) return;
  const M=c5State(S.ep.digest);
  if(M.c5Pending) return;
  M.c5Draft[field]=field==='trigger'?methodRefFor(M,ev.target.value):field==='evidence'?[...ev.target.selectedOptions].map(o=>methodRefFor(M,o.value)):ev.target.value;
  persistC5(S.ep.digest);
});
document.addEventListener("input", (ev) => {
  const t = ev.target, V = S.ep && view();
  if (t.dataset.gradeNote && V) { V.comment = t.value; return; }
  if (t.dataset.queueSearch) { S.queueQuery = t.value; renderQueue(); return; }
  if (!V) return;
  if (CASE && caseInput(t)) return;
  if (t.dataset.scratch) {
    V.scratch = t.value;
    try { const key = methodDraftKey(S.ep.digest); if (!key) throw new Error("No identity"); localStorage.setItem(key + ".scratch", t.value); $("scratch-status").textContent = "Working notes saved on this computer."; }
    catch { $("scratch-status").textContent = "Notes could not be saved. Keep this page open and copy them before leaving."; }
  }
  else if (t.dataset.methodTraceSearch) { const M=methodState(S.ep.digest);M.traceQuery=t.value;M.traceScrollReset=true;render(); }
  else if ((t.dataset.method === "note" || t.dataset.method === "proposed_repair") && S.ep) { editMethod(M => { M.draft[t.dataset.method] = t.value; }); }
  else if (t.dataset.reason) { V.drafts[t.dataset.reason] = t.value; const b = t.parentElement.querySelector('[data-act="save-reason"]'); if (b) b.disabled = !t.value.trim(); }
  else if (t.dataset.crit) { V.crit[t.dataset.crit] = t.value; const b = t.parentElement.querySelector('[data-act="save-critique"]'); if (b) b.disabled = critiqueRequired(V, t.dataset.crit) && !t.value.trim(); }
  else if (t.dataset.comment) {
    // "would not sign" needs its critique; the sign button follows the text without a re-render.
    const was = Boolean(V.comment.trim()); V.comment = t.value;
    if (V.verdict === "would_not_sign" && was !== Boolean(t.value.trim())) render();
  }
  else if (t.dataset.markNote) { S.markDraft = { ...(S.markDraft || { mark: null }), note: t.value }; const b = t.closest(".markbox").querySelector('[data-act="mark-save"]'); if (b) b.disabled = !(S.markDraft.mark && (S.markDraft.mark !== "note" || t.value.trim())); }
  else if (t.dataset.refitRationale && S.refitDraft) S.refitDraft.rationale = t.value;
  else if (t.dataset.refineSetting && S.refitDraft) (S.refitDraft.settings ||= {})[t.dataset.refineSetting] = t.value;
  else if (t.dataset.refitComparisonReason) { const r = V.refits.find(x=>x.id===t.dataset.refitComparisonReason); if (r) r.comparisonReason = t.value; }
  else if (t.dataset.giTask || t.dataset.giStage != null) {
    const d=giTaskDraft(V), key=t.dataset.giTask || "stages";
    if (key === "stages") d.stages[Number(t.dataset.giStage)]=t.value; else d[key]=t.value;
    persistGiwaxs(); giTaskFieldEdited(V, key, t.value, t); showGrazingTaskStatus(V);
  }
  else if (t.dataset.giField && V.giDraft) {V.giDraft[t.dataset.giField]=t.value;persistGiwaxs();}
  else if(t.dataset.giJudgment) {const r=V.giCorrections.find(x=>x.digest===t.dataset.giJudgment);const j=(V.giJudgments ||= {})[r.digest] ||= {...(r.judgments?.at(-1) || {verdict:'defer',preference:'unresolved',note:''})};j[t.dataset.field]=t.value;persistGiwaxs();}
  else if(t.dataset.giCal && V.giCal && !V.giCalPending) {V.giCal[t.dataset.giCal]=t.type==='checkbox' ? t.checked : t.value;persistGiwaxs();}
  else if ((t.dataset.compEl || t.dataset.compV || t.dataset.comp === "source") && V.composition) {
    const d = V.composition.draft;
    if (t.dataset.comp === "source") d.source = t.value; else d.rows[Number(t.dataset.compEl ?? t.dataset.compV)][t.dataset.compEl != null ? "el" : "v"] = t.value;
    const b = document.querySelector('#composition-form button[type="submit"]');
    if (b) b.disabled = !(d.method && d.basis && d.source.trim() && d.rows.every((r) => /^[A-Z][a-z]?$/.test(r.el.trim()) && r.v.trim() !== "" && Number.isFinite(Number(r.v))));
  }
  else if (t.dataset.refitCandidate && S.refitDraft) { S.refitDraft.candidates = t.value.trim() ? [t.value.trim()] : []; const b = document.querySelector('[data-act="run-refit"]'); if (b) b.disabled = !S.refitDraft.candidates.length; }
});
document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.dataset.methodEvidence && S.ep) {
    const M = methodState(S.ep.digest), ref = methodRefFor(M, t.dataset.methodEvidence);
    if (ref) editMethod(M => { M.draft.evidence = t.checked ? [...M.draft.evidence.filter(x=>!sameRef(x,ref)), ref] : M.draft.evidence.filter((x) => !sameRef(x, ref)); });
  } else if (t.dataset.method && !["note", "proposed_repair"].includes(t.dataset.method) && S.ep) {
    const M = methodState(S.ep.digest), field = t.dataset.method;
    editMethod(M => updateMethodSelect(M, field, t.value));
  } else if (t.dataset.recordedWindow) { view().recordedWindow = Number(t.value); render(); }
  else if (t.dataset.refitCandidate && S.refitDraft) { S.refitDraft.candidates = t.value ? [t.value] : []; render(); }
  else if (t.dataset.refineSetting && S.refitDraft) { (S.refitDraft.settings ||= {})[t.dataset.refineSetting] = t.value; if (t.tagName === "SELECT") render(); }
  else if (t.dataset.refitRecipe && S.refitDraft) S.refitDraft.recipe = t.value;
  else if (t.dataset.refitComparison) { const r = view().refits.find(x=>x.id===t.dataset.refitComparison); if (r) r.comparisonVerdict = t.value; }
  else if(t.dataset.giBranch) {const V=view();V.giBranch=t.value || null;V.giwaxsData=null;V.giwaxsFile=null;V.giDraft=null;persistGiwaxs();render();}
  else if(t.dataset.giField && view().giDraft) {const V=view();V.giDraft[t.dataset.giField]=t.value;persistGiwaxs();if(t.dataset.giField==='map_handle')loadGiwaxsFile('evidence:'+t.value);else if(t.tagName==='SELECT'||['lower','upper'].includes(t.dataset.giField))render();}
  else if (t.dataset.firstFail && S.ep && t.value !== "") {
    const ref = (S.ep.steps || []).map((x) => stepRef(S.ep, x)).filter(Boolean)[Number(t.value)];
    if (ref) saveMark(ref, "went_wrong_here", "first failing step");
  }
  else if (t.dataset.comp && t.tagName === "SELECT" && S.ep && view().composition) { view().composition.draft[t.dataset.comp] = t.value; render(); }
});
function saveCritique(k) {
  const V = view(), l = V.labels[k], text = String(V.crit[k] ?? "").trim();
  if (!(k in V.crit) || (!l && !V.pendingNo[k]) || (critiqueRequired(V, k) && !text)) return;
  const [, item, phase] = k.split("|");
  saveLabel(item, phase || null, V.pendingNo[k] ? "no" : l.answer, V.pendingNo[k] ? "" : l.reason || "", text);
}
document.addEventListener("keydown", reviewKey);

// 2θ zoom: drag across a plot; its tick rows, markers and difference strip follow the range.
let drag = null;
const svgPoint=(svg,event)=>new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());
document.addEventListener("mousedown", (ev) => {
  const detector=ev.button===0 && ev.target.closest?.('svg[data-gi-detector]');
  if(detector) {ev.preventDefault();const [rows,cols]=detector.dataset.giDetector.split(',').map(Number),native=e=>{const p=svgPoint(detector,e);return [Math.max(0,Math.min(cols-1,Math.floor(p.x))),Math.max(0,Math.min(rows-1,Math.floor(p.y)))];};drag={kind:'gi-mask',svg:detector,native,at:native(ev)};return;}
  const map=ev.button===0 && ev.target.closest?.('svg[data-gi-map]');
  if(map) {
    ev.preventDefault();const [x0,x1,y0,y1,left,w,h]=map.dataset.giMap.split(',').map(Number),box=map.getBoundingClientRect(),horizontal=view().giDraft.axis==='qr';
    const native=event=>{const p=svgPoint(map,event);return horizontal?y1-(Math.min(20+h,Math.max(20,p.y))-20)/h*(y1-y0):x0+(Math.min(left+w,Math.max(left,p.x))-left)/w*(x1-x0);};
    drag={kind:'gi',svg:map,native,at:native(ev),horizontal,x0,x1,y0,y1,left,w,h};return;
  }
  const svg = ev.button === 0 && ev.target.closest && ev.target.closest("svg.plot[data-zoom]");
  if (!svg) return;
  const [x0, x1, l, r, w] = svg.dataset.zoom.split(",").map(Number), box = svg.getBoundingClientRect();
  const vb = (cx) => Math.min(r, Math.max(l, (cx - box.left) / box.width * w));
  drag = { svg, vb, at: vb(ev.clientX), t: (v) => x0 + (v - l) / (r - l) * (x1 - x0) };
});
document.addEventListener("mousemove", (ev) => {
  if (!drag) return;
  if(drag.kind==='gi-mask') {const d=drag,v=d.native(ev),r=d.svg.querySelector('#gi-mask-selection');r.setAttribute('x',Math.min(v[0],d.at[0]));r.setAttribute('y',Math.min(v[1],d.at[1]));r.setAttribute('width',Math.abs(v[0]-d.at[0])+1);r.setAttribute('height',Math.abs(v[1]-d.at[1])+1);return;}
  if(drag.kind==='gi') {const d=drag,v=d.native(ev),lo=Math.min(v,d.at),hi=Math.max(v,d.at),r=d.svg.querySelector('#gi-roi-selection');if(r){r.setAttribute('x',d.horizontal?d.left:d.left+(lo-d.x0)/(d.x1-d.x0)*d.w);r.setAttribute('y',d.horizontal?20+d.h-(hi-d.y0)/(d.y1-d.y0)*d.h:20);r.setAttribute('width',d.horizontal?d.w:(hi-lo)/(d.x1-d.x0)*d.w);r.setAttribute('height',d.horizontal?(hi-lo)/(d.y1-d.y0)*d.h:d.h);}return;}
  const v = drag.vb(ev.clientX), sel = drag.svg.querySelector(".zoom-sel");
  if (sel) { sel.setAttribute("x", Math.min(v, drag.at).toFixed(1)); sel.setAttribute("width", Math.abs(v - drag.at).toFixed(1)); }
});
document.addEventListener("mouseup", (ev) => {
  if (!drag) return;
  if(drag.kind==='gi-mask') {const d=drag,v=d.native(ev);drag=null;(view().giDraft.mask_rectangles ||= []).push({kind:'detector',row_min:Math.min(v[1],d.at[1]),row_max:Math.max(v[1],d.at[1]),column_min:Math.min(v[0],d.at[0]),column_max:Math.max(v[0],d.at[0])});persistGiwaxs();render();return;}
  if(drag.kind==='gi') {const d=drag,v=d.native(ev);drag=null;if(v!==d.at){view().giDraft.lower=String(Math.min(v,d.at));view().giDraft.upper=String(Math.max(v,d.at));persistGiwaxs();render();}return;}
  const d = drag, v = d.vb(ev.clientX);
  drag = null;
  if (Math.abs(v - d.at) < 8) { const sel = d.svg.querySelector(".zoom-sel"); if (sel) sel.setAttribute("width", 0); return; }
  S.range = [d.t(Math.min(v, d.at)), d.t(Math.max(v, d.at))]; S.zoomedAt = Date.now();
  render();
});
document.addEventListener("click", (ev) => {
  const box = ev.target.closest(".peak-box"), zoomTo = CASE && ev.target.closest("[data-zoom-to]");
  if ((box || zoomTo) && S.zoomedAt && Date.now() - S.zoomedAt < 400) return;
  if (zoomTo) { caseZoom(Number(zoomTo.dataset.zoomTo)); return; }
  if (box) { S.peakSel = box.dataset.peak; render(); const row = document.querySelector(`[data-peakrow="${CSS.escape(S.peakSel)}"]`); if (row) row.scrollIntoView({ block: "nearest" }); return; }
  const b = ev.target.closest("button[data-act]");
  if (!b || b.disabled) return;
  const e = S.ep, V = e && view(), act = b.dataset.act;
  if (act === "grade-save") { saveGrade(b.dataset.val); return; }
  if (act === "grade-confirm") {
    const ai = view().agentReview;
    if (ai?.agent_label) saveGrade({pass:"would_sign",fail:"would_not_sign",cannot_assess:"unresolved"}[ai.agent_label.verdict], ai.agent_label_id);
    return;
  }
  if (act === "grade-next") { nextGrade(); return; }
  if (act === "grade-revise") { view().signoff = null; view().gradeEditing = true; render(); return; }
  if (act === "inspect-angle") { inspectAngle(Number(b.dataset.angle)); return; }
  if (act === "prev") return go(-1);
  if (act === "method-reload") { methodState(e.digest).loadError = ""; openSnapshot(S.i); return; }
  if (act === "tab" || act === "mode") { showTab(b.dataset.tab || (b.dataset.mode === "method" ? "method" : "pattern")); return; }
  if (act === "queue-open") { const i = Number(b.dataset.i); if (i !== S.i) { if (methodBlocked()) { status("Save or discard method edits before leaving this snapshot.", true); return; } S.queueOpen = false; openSnapshot(i); } return; }
  if (act === "queue-filter") { S.queueFilter = b.dataset.val; renderQueue(); return; }
  if (act === "theme") { const next = S.theme === "dark" ? "light" : "dark"; try { localStorage.setItem(THEME_KEY, next); } catch {} applyTheme(next); render(); return; }
  if (act === "pane") {
    S.pane = b.dataset.pane === "feedback" ? "feedback" : "evidence"; render();
    $("pane-switch").scrollIntoView({ block: "start" }); $(S.pane === "feedback" ? "side" : "main").focus({ preventScroll: true }); return;
  }
  if (act === "queue-toggle") { S.queueOpen = !S.queueOpen; render(); document.querySelector(S.queueOpen ? "[data-queue-search]" : '.topbar [data-act="queue-toggle"]')?.focus(); return; }
  if (act === "gi-task-save") { saveGrazingTask().then((fk) => { if (fk) document.querySelector(`[data-fk="${fk}"]`)?.focus(); }); return; }
  if (act === "gi-task-reload") { reloadGrazingTaskCorrections(); return; }
  if (act === "gi-task-stage-add" || act === "gi-task-stage-remove") {
    const d = giTaskDraft(view()), i = act === "gi-task-stage-add" ? d.stages.length : Number(b.dataset.i);
    if (act === "gi-task-stage-add") { if (d.stages.length < GI_TASK_MAX_STAGES) d.stages.push(""); } else { d.stages.splice(i, 1); if (!d.stages.length) d.stages.push(""); }
    persistGiwaxs(); render();
    document.querySelector(`[data-fk="gi-task-stage-${Math.min(i, d.stages.length - 1)}"]`)?.focus(); return;
  }
  if (act === "giwaxs-file") { loadGiwaxsFile(b.dataset.file); return; }
  if (act === "giwaxs-scale") { const clip=b.dataset.clip!=="false"; if((view().giwaxsClip!==false)!==clip) { view().giwaxsClip=clip; loadGiwaxsFile(view().giwaxsFile); } return; }
  if (act === "giwaxs-palette") { S.giwaxsPalette=b.dataset.palette==="gray" ? "gray" : "color"; render(); return; }
  if (act === "giwaxs-profile-range") { view().giwaxsFullRange=!view().giwaxsFullRange; render(); return; }
  if (act === "giwaxs-download") { downloadGiwaxs(); return; }
  if (act === "gi-begin") {beginGiwaxs(b.dataset.tool);return;}
  if (act === "gi-cancel") {view().giDraft=null;persistGiwaxs();render();return;}
  if (act === "gi-run" || act === "gi-retry") {runGiwaxs();return;}
  if (act === "gi-export" || act === "pxrd-correction-export") {downloadCorrectionReview();return;}
  if (act === "gi-undo-mask") {view().giDraft.mask_rectangles.pop();persistGiwaxs();render();return;}
  if (act === "gi-add-mask") {const V=view(),d=V.giDraft,r={kind:'detector'};for(const key of ['row_min','row_max','column_min','column_max']) {const value=d['mask_'+key];if(value===''||value==null||!Number.isInteger(Number(value))||Number(value)<0){V.giError='Mask bounds must be nonnegative native pixel indexes.';render();return;}r[key]=Number(value);}if(r.row_min>r.row_max||r.column_min>r.column_max){V.giError='Mask bounds must increase.';render();return;}(d.mask_rectangles ||= []).push(r);V.giError='';persistGiwaxs();render();return;}
  if (act === "gi-replay") {runGiwaxs(view().giCorrections.find(r=>r.digest===b.dataset.id));return;}
  if (act === "gi-judge") {saveGiwaxsJudgment(b.dataset.id);return;}
  if (act === "gi-src-save") {saveCalibrationReview();return;}
  if (act === "gi-src-reload") {reloadCalibrationReview().then(problem=>{if(problem) view().giCalError='Report not reloaded: '+problem;render();});return;}
  if (act === "gi-src-export") {downloadCalibrationReview();return;}
  if (act === "gi-src-download") {downloadCalibrationSource(b.dataset.source);return;}
  if (act === "gi-open-result") {const V=view(),r=V.giCorrections.find(r=>r.digest===b.dataset.id);V.giBranch=r.digest;V.giDraft=null;persistGiwaxs();loadGiwaxsFile('evidence:'+r.result.handle);return;}
  if (act === "consent-open" || act === "consent-close") { S.consentOpen = act === "consent-open"; render(); if (S.consentOpen) $("consent").scrollIntoView({ block: "nearest" }); return; }
  if (act === "next") return go(1);
  if (!e) return;
  if (CASE && caseClick(b, act)) return;
  if (act === "method-layout") {const M=methodState(e.digest);M.traceLayout=b.dataset.layout;M.traceScrollReset=true;render();return;}
  if (act === "method-errors") {const M=methodState(e.digest);M.traceErrors=!M.traceErrors;M.traceScrollReset=true;render();return;}
  if (act === "method-event") { const M = methodState(e.digest), ref = methodRefFor(M, b.dataset.ref); if (ref) M.selected = ref; render(); if (b.dataset.jump) $("method-selected-event").scrollIntoView({block:"nearest"}); }
  else if (act === "method-verdict") editMethod(M => { M.draft.verdict = b.dataset.val; });
  else if (act === "method-undo") undoMethod();
  else if (act === "method-cite") editMethod(M => { if (M.selected && !M.draft.evidence.some(x => sameRef(x,M.selected))) M.draft.evidence.push(M.selected); });
  else if (act === "method-error") editMethod(M => updateMethodSelect(M,"earliest_error",b.dataset.ref || refKey(M.selected)));
  else if (act === "method-review-form") { S.pane="feedback"; render(); $("method-form").scrollIntoView({block:"start"}); $("method-form").querySelector('[data-method="note"]').focus(); }
  else if (act === "c5-save") saveC5();
  else if (act === "method-save") saveMethodReview();
  else if (act === "method-discard") { restoreMethod(methodState(e.digest), methodState(e.digest).saved); persistMethodDraft(e.digest); status("Method edits discarded."); render(); }
  else if (act === "answer") {
    const item = b.dataset.item, phase = b.dataset.phase || null, k = labelKey(item, phase), val = b.dataset.val;
    S.cur = k;
    if (val === "cannot_assess") { delete V.pendingNo[k]; delete V.crit[k]; if (!(k in V.drafts)) V.drafts[k] = (V.labels[k] && V.labels[k].reason) || ""; render(); const inp = document.querySelector(`[data-reason="${CSS.escape(k)}"]`); if (inp) inp.focus(); return; }
    delete V.drafts[k];
    if (val === "no") {
      // Fail needs a critique: the answer is stored with it, from the critique box.
      if (!(k in V.crit)) V.crit[k] = (V.labels[k] && V.labels[k].note) || "";
      if ((V.labels[k] || {}).answer !== "no") V.pendingNo[k] = true;
      render();
      const inp = document.querySelector(`[data-crit="${CSS.escape(k)}"]`); if (inp) inp.focus();
      return;
    }
    delete V.pendingNo[k]; delete V.crit[k];
    if ((V.labels[k] || {}).answer !== val) saveLabel(item, phase, val); else { S.cur = nextKey(e, k); render(); }
  } else if (act === "peak") {
    const id = b.dataset.peak, k = peakKey(id), val = b.dataset.val;
    S.peakSel = id; S.cur = k;
    if (val === "cannot_assess") { if (!(k in V.drafts)) V.drafts[k] = (V.peaks[id] && V.peaks[id].note) || ""; render(); const inp = document.querySelector(`[data-reason="${CSS.escape(k)}"]`); if (inp) inp.focus(); return; }
    delete V.drafts[k];
    if ((V.peaks[id] || {}).cause !== val) savePeak(id, val); else render();
  } else if (act === "save-reason") {
    const k = b.dataset.key, why = String(V.drafts[k] || "").trim();
    if (!why) return;
    if (k.startsWith("P|")) savePeak(k.slice(2), "cannot_assess", why);
    else { const [, item, phase] = k.split("|"); saveLabel(item, phase || null, "cannot_assess", why); }
  } else if (act === "critique") { S.cur = b.dataset.key; openCritique(b.dataset.key); }
  else if (act === "save-critique") saveCritique(b.dataset.key);
  else if (act === "verdict") { V.verdict = b.dataset.val; render(); }
  else if (act === "sign") saveSignoff();
  else if (act === "report") openReport();
  else if (act === "files") downloadFiles();
  else if (act === "phase-curve") { S.phaseSel = S.phaseSel === b.dataset.phase ? null : b.dataset.phase; S.phaseWin = 0; if (S.phaseSel && phaseWindows(e, S.phaseSel).length) S.peakSel = null; render(); }
  else if (act === "phase-win") { const n = phaseWindows(e, S.phaseSel).length; S.phaseWin = ((S.phaseWin || 0) + Number(b.dataset.d) + n) % n; render(); }
  else if (act === "remove") { S.refitDraft = { snapshot: e.digest, verb: "remove_phases", candidates: [b.dataset.phase], rationale: "" }; if (S.mode !== "method") S.compare = true; render(); const c = $("refit-composer"); if (c) c.scrollIntoView({ block: "nearest" }); }
  else if (act === "add") { S.refitDraft = { snapshot: e.digest, verb: "add_phases", candidates: [], rationale: "" }; if (S.mode !== "method") S.compare = true; render(); const c = $("refit-composer"); if (c) c.scrollIntoView({ block: "nearest" }); }
  else if (act === "cancel-refit") { S.refitDraft = null; render(); }
  else if (act === "refinement-controls" || act === "refine-child") {
    const r = act === "refine-child" ? V.refits.find(x=>x.id===b.dataset.refit) : null;
    S.refitDraft = {snapshot:e.digest, verb:"refine", candidates:[], parent:r ? r.child.digest : e.origin, phases:r ? r.child.phases : phasesOf(e).map(p=>p.id), rationale:"", recipe:r?.recipe || "staged_rietveld", settings:refinementSettings(r?.controls)};
    if (S.mode !== "method") S.compare = true;
    render(); $("refit-composer")?.scrollIntoView({block:"nearest"});
  }
  else if (act === "retry-parent") loadParent(e, V.refits.find((x) => x.id === b.dataset.refit));
  else if (act === "save-refit-comparison") { const r = V.refits.find(x=>x.id===b.dataset.refit); if (r) saveRefitComparison(r); }
  else if (act === "run-refit" && S.refitDraft) startRefit(S.refitDraft);
  else if (act === "label-correction") { const r = V.refits.find((x) => x.id === b.dataset.refit); if (r) labelCorrection(r); }
  else if (act === "open-snapshot") { const i = S.queue.findIndex((q) => q.digest === b.dataset.digest); if (i >= 0) openSnapshot(i); }
  else if (act === "steps") { S.showSteps = !S.showSteps; render(); }
  else if (act === "trace-order") { S.traceTime = b.dataset.order === "time"; render(); }
  else if (act === "trace-full") loadTraceCall(e.digest, b.dataset.call);
  else if (act === "recorded-fit") { const was = S.childFit; S.childFit = null; if (was && V.recordedLabel === b.dataset.label) render(); else loadRecordedFit(e.digest, b.dataset.label); }
  else if (act === "intensity-unit") {
    S.intensityUnit = b.dataset.val === "counts" ? "counts" : "percent";
    try { sessionStorage.setItem("phaseeval.intensity-unit", S.intensityUnit); } catch {}
    render();
  }
  else if (act === "yscale") { S.yscale = b.dataset.val; render(); }
  else if (act === "phase-view") {
    S.phaseView = PHASE_VIEWS.some(([v]) => v === b.dataset.val) ? b.dataset.val : "overlay";
    try { sessionStorage.setItem(PHASE_VIEW_KEY, S.phaseView); } catch {}
    render();
  }
  else if (act === "subtract-bg") {
    S.subtractBg = !S.subtractBg;
    try { sessionStorage.setItem(SUBTRACT_BG_KEY, S.subtractBg ? "1" : "0"); } catch {}
    render();
  }
  else if (act === "claim-more") { const i = Number(b.dataset.i); S.openClaims.has(i) ? S.openClaims.delete(i) : S.openClaims.add(i); render(); }
  else if (act === "claims-all") { S.fullClaims = !S.fullClaims; S.openClaims.clear(); render(); }
  else if (act === "zoom-reset") { S.range = null; render(); }
  else if (act === "child-fit") { S.childFit = S.childFit === b.dataset.child ? null : b.dataset.child; S.caseB = null; S.phaseSel = null; render(); if (S.childFit) loadParent(e, V.refits.find((r) => r.child && r.child.digest === S.childFit)); }
  else if (act === "comp-row" && V.composition) { V.composition.draft.rows.push({ el: "", v: "" }); render(); }
  else if (act === "mark-open") { const k = b.dataset.step; S.markOpen = S.markOpen === k ? null : k; S.markDraft = { mark: null, note: "" }; render(); }
  else if (act === "mark-pick") { S.markDraft = { ...(S.markDraft || { note: "" }), mark: b.dataset.val }; render(); }
  else if (act === "mark-cancel") { S.markOpen = null; S.markDraft = null; render(); }
  else if (act === "mark-save") { const ref = S.steps[b.dataset.step]; if (ref && S.markDraft && S.markDraft.mark) saveMark(ref, S.markDraft.mark, S.markDraft.note.trim()); }
});
applyTheme(storedTheme() || (darkQuery && darkQuery.matches ? "dark" : "light"));
darkQuery?.addEventListener?.("change", (ev) => { if (!storedTheme()) { applyTheme(ev.matches ? "dark" : "light"); render(); } });
window.addEventListener("beforeunload", (ev) => { if (methodBlocked()) { ev.preventDefault(); ev.returnValue = ""; } });
for (const name of ["pointerdown", "pointermove", "keydown", "wheel", "focusin"]) document.addEventListener(name, timingEvent, { passive: true, capture: true });
document.addEventListener("scroll", timingEvent, { passive: true, capture: true });
window.addEventListener("focus", timingEvent);
window.addEventListener("blur", () => { if (S.ep) timingPause(S.ep.digest); });
document.addEventListener("visibilitychange", () => { if (!S.ep) return; if (document.visibilityState === "visible") timingEvent(); else timingPause(S.ep.digest, true); });
window.addEventListener("pagehide", () => { if (S.ep) timingPause(S.ep.digest, true); });
setInterval(() => {
  if (!S.ep) return;
  timingTick();
  document.querySelectorAll("[data-elapsed]").forEach((el) => { el.textContent = clock((Date.now() - Number(el.dataset.elapsed)) / 1000); });
}, 1000);
boot();
