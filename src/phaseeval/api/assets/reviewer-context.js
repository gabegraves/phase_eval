// Reviewer context for the grading page (GET /api/attempts/snapshots/{digest}/context): the sample
// history, the chemistry of the system from literature, reference lines, the measurement and the
// attempt's own report and refinement model. workbench.js loads the context and calls rcSections,
// rcFit and rcOverlay. This file holds no grade and reads no reference route.
"use strict";

const RC = { byDigest: {}, sel: {} };
// K-alpha (or L-alpha) emission energy in keV of the elements that Cu K-alpha (8.048 keV) excites.
const RC_FLUORESCENCE = { Ti: ["K", 4.51], V: ["K", 4.95], Cr: ["K", 5.41], Mn: ["K", 5.9], Fe: ["K", 6.4], Co: ["K", 6.93], Ba: ["L", 4.47], La: ["L", 4.65] };
// Hues for compared candidates and precursor scans: none is a plot role or a reported-phase color.
const RC_OVERLAY_COLORS = ["#A6CEE3", "#FDBF6F", "#B15928", "#999999", "#FFFF99", "#6A3D9A"];

function rcSel(digest) {
  if (!RC.sel[digest]) RC.sel[digest] = { precursors: [], candidates: [] };
  return RC.sel[digest];
}
function rcLoad(digest) {
  if (RC.byDigest[digest]) return;
  RC.byDigest[digest] = { loading: true };
  call("reviewerContext", { digest }).then((value) => { RC.byDigest[digest] = value; }, (err) => { RC.byDigest[digest] = { error: err.message }; }).then(() => { if (S.ep && S.ep.digest === digest) render(); });
}
const rcOf = (e) => (e && RC.byDigest[e.digest]) || {};
// The reduced form: while known-truth controls share a queue with agent attempts, each such entry
// hides the sample identity, the laboratory, the measurement date, the reagent sources, the weighed
// masses and the furnace record, because a generated control has none of them. The server makes the
// one decision for each snapshot (reviewer_context.presentation) and returns "presentation": "reduced";
// the page follows only that field, so a blind snapshot keeps its full page.
const rcReduced = (e) => rcOf(e).presentation === "reduced";
const RC_WITHHELD = "During this review the page withholds the sample identity, the laboratory, the measurement date, the reagent sources, the weighed masses and the furnace record of every sample in this queue.";
const rcAgentHad = (c) => `<p class="muted">The agent had: ${(c.agent_was_given || []).map(esc).join(", ")}. It did not have ${c.agent_was_not_given ? (c.agent_was_not_given || []).map(esc).join(", ") : "the masses, the furnace record or the literature notes"}.</p>`;

// Mn3O4 -> Mn<sub>3</sub>O<sub>4</sub>. A count follows a letter or a closing bracket.
const rcFormula = (f) => esc(f == null ? "" : String(f) === "LaO3" ? "La(OH)3" : String(f) === "AlH3O3" || String(f) === "Al(HO)3" ? "Al(OH)3" : f).replace(/([A-Za-z)\]])(\d+(?:\.\d+)?)/g, "$1<sub>$2</sub>");
// The same for SVG text, which takes no markup: subscript digits.
const rcFormulaText = (f) => String(f == null ? "" : f === "LaO3" ? "La(OH)3" : f === "AlH3O3" || f === "Al(HO)3" ? "Al(OH)3" : f).replace(/([A-Za-z)\]])(\d+(?:\.\d+)?)/g, (m, a, n) => a + n.replace(/\d/g, (d) => String.fromCharCode(8320 + Number(d))));
const rcNum = (v, d = 2) => (v == null || Number.isNaN(Number(v)) ? "not recorded" : Number(v).toFixed(d));
const rcSigned = (v, d = 3) => (v == null ? "not recorded" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(d)}`);
const rcLink = (url) => (/^https?:\/\//.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60))}</a>` : "");

// Markdown of an agent report: headings, tables, lists, bold and code. Nothing else is interpreted.
function rcMarkdown(text) {
  const inline = (s) => esc(s).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  const out = [], lines = String(text || "").split("\n");
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (/^```/.test(line)) { const code = []; for (i++; i < lines.length && !/^```/.test(lines[i]); i++) code.push(lines[i]); i++; out.push(`<pre>${esc(code.join("\n"))}</pre>`); continue; }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      const rows = []; for (; i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i]); i++) rows.push(lines[i].trim().slice(1, -1).split("|").map((c) => c.trim()));
      const body = rows.filter((r) => !r.every((c) => /^:?-+:?$/.test(c)));
      out.push(`<table class="t"><thead><tr>${body[0].map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.slice(1).map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (/^#{1,6} /.test(line)) { out.push(`<h4>${inline(line.replace(/^#+ /, ""))}</h4>`); i++; continue; }
    if (/^\s*[-*] /.test(line)) { const items = []; for (; i < lines.length && /^\s*[-*] /.test(lines[i]); i++) items.push(lines[i].replace(/^\s*[-*] /, "")); out.push(`<ul>${items.map((x) => `<li>${inline(x)}</li>`).join("")}</ul>`); continue; }
    if (!line.trim() || /^-{3,}$/.test(line.trim())) { i++; continue; }
    const para = []; for (; i < lines.length && lines[i].trim() && !/^(#{1,6} |\s*[-*] |\s*\||```)/.test(lines[i]); i++) para.push(lines[i]);
    out.push(`<p>${inline(para.join(" "))}</p>`);
  }
  return out.join("");
}

// ---------------------------------------------------------------------------------------------
// the plot: every measured point of the attempt's own fit, reference lines, precursor scans
// ---------------------------------------------------------------------------------------------
// The fit curve of the attempt at native resolution in the shown range. A range of more than
// RC_MAX_POINTS points is sampled, and the caption says so.
const RC_MAX_POINTS = 3000;
function rcFit(e, range) {
  const n = (rcOf(e).attempt || {}).native;
  if (!n || !n.two_theta || !n.two_theta.length || !e.fit) return null;
  const [x0, x1] = range && range[1] - range[0] > 0.2 ? range : [n.two_theta[0], n.two_theta[n.two_theta.length - 1]];
  const shown = n.two_theta.reduce((k, t) => k + (t >= x0 && t <= x1 ? 1 : 0), 0), stride = Math.max(1, Math.ceil(shown / RC_MAX_POINTS));
  const idx = n.two_theta.map((t, i) => i).filter((i) => i % stride === 0);
  const pick = (a) => idx.map((i) => a[i]);
  const observed = pick(n.observed), calculated = pick(n.calculated);
  // Per-phase spectra (candidate id -> one value per native point) take the same sampled points.
  // A curve of another length is not drawn; a store without per-phase spectra gives {}.
  const phase_curves = n.phase_curves && typeof n.phase_curves === "object"
    ? Object.fromEntries(Object.entries(n.phase_curves).filter(([, ys]) => Array.isArray(ys) && ys.length === n.two_theta.length).map(([cid, ys]) => [cid, pick(ys)])) : {};
  return { ...e.fit, two_theta: pick(n.two_theta), observed, calculated, background: pick(n.background), difference: observed.map((v, k) => v - calculated[k]), phase_curves, stride, native: true };
}
// The peak shift of the attempt's fit in degrees two-theta at `tt` (GSAS-II Bragg-Brentano):
// zero less the displacement and transparency terms. Reference lines of other candidates take the
// same shift, because the specimen position is the same for each phase.
function rcShift(e) {
  const r = (rcOf(e).attempt || {}).refinement;
  if (!r) return () => 0;
  const zero = ((r.instrument || {}).Zero || {}).value || 0, shift = ((r.sample || {}).Shift || {}).value || 0, transparency = ((r.sample || {}).Transparency || {}).value || 0;
  const c = 9e-2 / (Math.PI * (r.gonio_radius_mm || 200)), rad = Math.PI / 180;
  return (tt) => zero - c * (4 * shift * Math.cos(tt / 2 * rad) + 100 * transparency * Math.sin(tt * rad));
}
// Tick rows and scan overlays for plot(): the reported phases at their refined cells, the chosen
// candidates at their CIF cells, and the chosen precursor scans.
function rcOverlay(e, x0, x1) {
  const c = rcOf(e), sel = rcSel(e.digest), rows = [], curves = [], shift = rcShift(e);
  for (const p of (c.attempt || {}).phases || []) rows.push({ name: rcFormulaText(p.formula), color: phaseColor(p.candidate_id, e), lines: p.lines || [], note: "refined cell" });
  const cands = (c.case || {}).candidates || [];
  sel.candidates.forEach((id, k) => {
    const cand = cands.find((x) => x.candidate_id === id);
    if (cand) rows.push({ name: `${rcFormulaText(cand.formula)} ${sgShort(cand.space_group)}`, color: RC_OVERLAY_COLORS[k % RC_OVERLAY_COLORS.length], lines: (cand.lines || []).map(([tt, rel, hkl]) => [tt + shift(tt), rel, hkl]), note: "CIF cell", dashed: true });
  });
  const precursors = ((c.case || {}).batch || {}).precursors || [];
  sel.precursors.forEach((formula) => {
    const p = precursors.find((x) => x.formula === formula), s = p && p.scan;
    if (!s) return;
    const step = (s.two_theta_end - s.two_theta_start) / (s.counts.length - 1), k = precursors.indexOf(p);
    const tt = [], y = [];
    s.counts.forEach((v, i) => { const t = s.two_theta_start + i * step; if (t >= x0 && t <= x1) { tt.push(t); y.push(v); } });
    curves.push({ name: formula, color: RC_OVERLAY_COLORS[(k + 3) % RC_OVERLAY_COLORS.length], tt, y, min: Math.min(...s.counts), max: Math.max(...s.counts) });
  });
  return { rows: rows.map((r) => ({ ...r, lines: r.lines.filter(([tt]) => tt >= x0 && tt <= x1) })), curves };
}
// The controls under the plot that choose the overlays.
function rcOverlayControls(e) {
  const c = rcOf(e), sel = rcSel(e.digest);
  if (!c.case) return "";
  const precursors = (c.case.batch.precursors || []).filter((p) => p.scan);
  const reported = new Set(((c.attempt || {}).phases || []).map((p) => p.candidate_id));
  const groups = {};
  for (const cand of c.case.candidates || []) if (!reported.has(cand.candidate_id) && (cand.lines || []).length) (groups[cand.formula] = groups[cand.formula] || []).push(cand);
  const options = Object.keys(groups).sort().map((f) => `<optgroup label="${esc(f)}">${groups[f].map((x) => `<option value="${esc(x.candidate_id)}" ${sel.candidates.includes(x.candidate_id) ? "disabled" : ""}>${esc(f)} · ${esc(sgShort(x.space_group))} · a ${rcNum(x.cell[0], 3)} Å · ${esc(x.candidate_id)}</option>`).join("")}</optgroup>`).join("");
  const chosen = sel.candidates.map((id, k) => { const x = (c.case.candidates || []).find((y) => y.candidate_id === id); return x ? `<button type="button" class="qbtn small rc-chip" data-rc="cand-remove" data-id="${esc(id)}" title="Remove these reference lines"><i style="background:${RC_OVERLAY_COLORS[k % RC_OVERLAY_COLORS.length]}"></i>${esc(rcFormulaText(x.formula))} ${esc(sgShort(x.space_group))} ×</button>` : ""; }).join("");
  return `<div class="rc-overlay"><span class="rc-k">Compare with</span>
    ${precursors.map((p) => `<button type="button" class="qbtn small" data-rc="precursor" data-id="${esc(p.formula)}" aria-pressed="${sel.precursors.includes(p.formula)}" title="${rcReduced(e) ? "A reference scan of this precursor powder from the shared scan library" : `The dataset's scan of this precursor powder (${esc(p.scan.file)}`}, ${rcNum(p.scan.counting_time_s, 1)} s a point${rcReduced(e) ? "" : ")"}. Its own angle scale, with no correction. Its height is scaled to this plot, so compare positions and not intensities.">${esc(rcFormulaText(p.formula))} precursor scan</button>`).join("")}
    <select data-rc="cand-add" aria-label="Add reference lines of a candidate structure"><option value="">Reference lines of a candidate…</option>${options}</select>${chosen}
    <button type="button" class="qbtn small" data-rc="norm" aria-pressed="${RC.norm ? "true" : "false"}" title="Difference divided by the counting uncertainty, the square root of the observed counts">Δ/σ</button>
    <span class="rc-cursor mono" id="rc-cursor" aria-live="off"></span></div>
    <p class="plot-scale">Reference lines: Cu Kα₁, height by relative intensity, moved by the angular correction of this fit. The reflection table is under Refinement model. Precursor scans keep their own angle scale. Each precursor intensity range spans 80% of this scan’s intensity range, above its visible minimum.</p>`;
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest && ev.target.closest("[data-rc]");
  if (!b || !S.ep || b.tagName === "SELECT") return;
  const sel = rcSel(S.ep.digest), id = b.dataset.id;
  if (b.dataset.rc === "source") {
    const li = document.getElementById(b.getAttribute("href").slice(1));
    for (let d = li && li.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
    if (li && typeof li.scrollIntoView === "function") li.scrollIntoView({ block: "start" });
    return;
  }
  if (b.dataset.rc === "norm") RC.norm = !RC.norm;
  else if (b.dataset.rc === "precursor") sel.precursors = sel.precursors.includes(id) ? sel.precursors.filter((x) => x !== id) : [...sel.precursors, id];
  else if (b.dataset.rc === "cand-remove") sel.candidates = sel.candidates.filter((x) => x !== id);
  else return;
  render();
});
document.addEventListener("change", (ev) => {
  const s = ev.target.closest && ev.target.closest('select[data-rc="cand-add"]');
  if (!s || !S.ep || !s.value) return;
  const sel = rcSel(S.ep.digest);
  if (!sel.candidates.includes(s.value)) sel.candidates.push(s.value);
  render();
});

// ---------------------------------------------------------------------------------------------
// the sections under the plot
// ---------------------------------------------------------------------------------------------
// One collapsed compartment. Its summary line carries the facts that decide whether to open it.
const rcOpen = (id, title, key) => `<details class="rc" id="${id}" data-dk="${id}"><summary><span class="rc-t">${title}</span><span class="rc-key">${key || ""}</span></summary><div class="rc-body">`;
const RC_CLOSE = "</div></details>";
// A group inside a compartment, closed until it is needed.
const rcGroup = (dk, title, body) => (body ? `<details class="rc-group" id="${esc(dk)}" data-dk="${dk}"><summary>${title}</summary>${body}</details>` : "");

function rcTitle(e) {
  const c = rcOf(e).case;
  if (!c) return null;
  const b = c.batch, f = c.firing, ratio = b.mole_ratio || [];
  const mix = b.precursors.map((p, i) => `${Math.abs(ratio[i] - Math.round(ratio[i])) < 0.06 && Math.round(ratio[i]) !== 1 ? Math.round(ratio[i]) + " " : ""}${rcFormula(p.formula)}`).join(" + ");
  if (rcReduced(e)) return { h1: f.setpoint_c == null ? `${mix}, powder` : `${mix}, fired at ${rcNum(f.setpoint_c, 0)} °C${f.dwell_min == null ? "" : ` for ${rcNum(f.dwell_min, 0)} min`}`, sub: "Powder sample · identity withheld during this review" };
  return { h1: f.setpoint_c == null ? `${mix}, powder` : `${mix}, fired at ${rcNum(f.setpoint_c, 0)} °C${f.dwell_min == null ? "" : ` for ${rcNum(f.dwell_min, 0)} min`}`, sub: c.source_label ? `${esc(c.source_label)} · sample ${esc(c.sample_id)}` : `Precursor Genome sample ${esc(c.sample_id)} · A-Lab, Lawrence Berkeley National Laboratory · measured ${esc(String(c.measurement.scan.start || "").slice(0, 10) || "date not recorded")}` };
}

function rcFurnace(firing) {
  const t = firing.profile.minutes, T = firing.profile.celsius, q = firing.summary;
  if (!t.length) return "<p class=\"muted\">No furnace record.</p>";
  const W = 520, H = 130, L = 44, R = 10, Tp = 12, B = 24, tmax = t[t.length - 1], Tmax = Math.max(...T, firing.setpoint_c);
  const X = (v) => L + v / (tmax || 1) * (W - L - R), Y = (v) => Tp + (1 - v / Tmax) * (H - Tp - B);
  const cooling = q.cooling.map((c) => (c.min_after_dwell == null ? `${c.celsius} °C not in the record` : `${c.celsius} °C after ${rcNum(c.min_after_dwell, 0)} min`)).join(", ");
  return `<svg class="rc-furnace" viewBox="0 0 ${W} ${H}" role="img" aria-label="Measured furnace temperature against time">
      <line x1="${L}" x2="${W - R}" y1="${Y(firing.setpoint_c)}" y2="${Y(firing.setpoint_c)}" stroke="var(--line-strong)" stroke-dasharray="3 3"/>
      <path d="M${t.map((v, i) => `${X(v).toFixed(1)},${Y(T[i]).toFixed(1)}`).join(" L")}" fill="none" stroke="var(--obs)" stroke-width="1.4"/>
      <text class="axis" x="${L - 6}" y="${Y(firing.setpoint_c) + 4}" text-anchor="end">${rcNum(firing.setpoint_c, 0)}</text><text class="axis" x="${L - 6}" y="${Y(0) + 4}" text-anchor="end">0 °C</text>
      ${[0, 0.25, 0.5, 0.75, 1].map((f) => `<text class="axis" x="${X(f * tmax).toFixed(1)}" y="${H - 6}" text-anchor="middle">${(f * tmax / 60).toFixed(1)}${f === 1 ? " h" : ""}</text>`).join("")}
    </svg>
    <p>Furnace thermocouple, ${q.points} readings, one each ${rcNum(q.sampling_min, 1)} min. Measured maximum ${rcNum(q.measured_max_c, 0)} °C. ${q.reached_setpoint ? `Within ${q.tolerance_c} °C of the setpoint after ${rcNum(q.min_to_setpoint, 0)} min, and for ${rcNum(q.min_near_setpoint, 0)} min.` : `The record does not come within ${q.tolerance_c} °C of the setpoint.`} ${cooling ? `Furnace cooling: ${cooling}.` : ""} The record ends at ${rcNum(q.end_c, 0)} °C.</p>`;
}

function rcHistoryReduced(e) {
  const c = rcOf(e).case, b = c.batch, f = c.firing, ratio = b.mole_ratio || [];
  const rows = b.precursors.map((p, i) => `<tr><td>${rcFormula(p.formula)}</td><td class="num">${rcNum(ratio[i], 2)}</td></tr>`).join("");
  const metals = Object.entries(b.metal_atom_percent || {}).map(([el, v]) => `${esc(el)} ${rcNum(v, 1)}`).join(" : ");
  const key = `${b.precursors.map((p) => esc(rcFormulaText(p.formula))).join(" : ")} = ${ratio.map((v) => rcNum(v, 2)).join(" : ")} · set to ${rcNum(f.setpoint_c, 0)} °C for ${rcNum(f.dwell_min, 0)} min`;
  return `${rcOpen("rc-history", "Sample history", key)}
    <table class="t rc-narrow"><thead><tr><th>Precursor</th><th class="num">Nominal mole ratio</th></tr></thead><tbody>${rows}</tbody></table>
    <p>Metals in the nominal recipe (at%): ${metals || "not recorded"}.</p>
    <h3>Firing</h3>
    <p>One firing, set to ${rcNum(f.setpoint_c, 0)} °C for ${rcNum(f.dwell_min, 0)} min.</p>
    <p class="muted">${RC_WITHHELD}</p>
    ${rcAgentHad(c)}${RC_CLOSE}`;
}

function rcHistory(e) {
  if (rcReduced(e)) return rcHistoryReduced(e);
  const c = rcOf(e).case, b = c.batch, f = c.firing, r = c.recovery, m = c.measurement, q = f.summary;
  const rows = b.precursors.map((p) => `<tr><td>${rcFormula(p.formula)}</td><td>${esc(p.name)}<br><small>${esc(p.vendor)}, stated purity ${rcNum(100 * p.vendor_purity, 0)}%${p.preparation_notes ? `. Pre-treatment of the reagent: ${esc(p.preparation_notes)}` : ""}</small></td><td class="num">${rcNum(p.actual_mass_g, 4)}</td><td class="num">${rcNum(p.mmol, 2)}</td><td class="num">${rcNum(p.mass_percent_of_batch, 1)}</td></tr>`).join("");
  const metals = Object.entries(b.metal_atom_percent).map(([el, v]) => `${esc(el)} ${rcNum(v, 1)}`).join(" : ");
  const prep = m.preparation_check;
  const key = `${b.precursors.map((p) => esc(rcFormulaText(p.formula))).join(" : ")} = ${b.mole_ratio.map((v) => rcNum(v, 2)).join(" : ")} · ${q.reached_setpoint == null ? "furnace record not available" : q.reached_setpoint ? `${rcNum(q.min_near_setpoint, 0)} min at ${rcNum(f.setpoint_c, 0)} °C` : `setpoint ${rcNum(f.setpoint_c, 0)} °C not reached`}${q.reached_setpoint == null ? "" : ", furnace cooled"} · atmosphere ${f.atmosphere ? esc(f.atmosphere) : "not recorded"}`;
  return `${rcOpen("rc-history", "Sample history", key)}
    <table class="t"><thead><tr><th>Precursor</th><th>Reagent</th><th class="num">Weighed (g)</th><th class="num">mmol</th><th class="num">wt% of mix</th></tr></thead><tbody>${rows}</tbody></table>
    <p>Metals in the mix (at%): ${metals}. The dataset name ${rcFormula(b.nominal_sum_formula)} is the sum of the two precursors, not a compound.</p>
    <h3>Firing</h3>
    <p>Box furnace ${esc(f.furnace || "not recorded")}, one firing, set to ${rcNum(f.setpoint_c, 0)} °C for ${rcNum(f.dwell_min, 0)} min. Atmosphere ${f.atmosphere ? esc(f.atmosphere) : "not recorded"}.</p>
    ${rcFurnace(f)}
    <h3>After firing</h3>
    <p>${r.mass_recovered_mg == null ? "Recovered mass not recorded." : `The robot recovered ${rcNum(r.mass_recovered_mg, 0)} mg of powder from ${rcNum(1000 * b.total_mass_g, 0)} mg weighed. The dataset does not say where the rest is, so this is not a mass-loss measurement.`} ${r.mass_for_xrd_mg == null ? "" : `${rcNum(r.mass_for_xrd_mg, 0)} mg went on the XRD holder.`} ${prep ? `Dataset preparation check: ${prep.good ? "good" : "not good"} (${esc(prep.method || "method not recorded")}).` : "No preparation check recorded."} ${m.scans_of_this_sample > 1 ? `The dataset has ${m.scans_of_this_sample} scans of this sample. This is <span class="mono">${esc(m.file)}</span>.` : ""}${r.physical_failure ? ` Recorded physical failure: ${esc(JSON.stringify(r.physical_failure))}.` : ""}</p>
    ${rcAgentHad(c)}${RC_CLOSE}`;
}

// The metals of the weighed mix against the metals of the fitted phases, each phase at the formula
// of its structure file. The difference has more than one possible cause, so the page gives none.
function rcBalance(e) {
  const c = rcOf(e), a = c.attempt;
  if (!a || !Object.keys(a.metal_atom_percent || {}).length) return "";
  const reduced = rcReduced(e), batch = c.case.batch.metal_atom_percent, els = [...new Set([...Object.keys(batch), ...Object.keys(a.metal_atom_percent)])].sort();
  const worst = els.map((el) => [el, (a.metal_atom_percent[el] || 0) - (batch[el] || 0)]).sort((x, y) => Math.abs(y[1]) - Math.abs(x[1]))[0];
  const assumed = a.phases.filter((p) => p.weight_percent != null).map((p) => `${rcFormula(p.formula)} at ${rcNum(p.weight_percent, 1)} wt%`).join(", ");
  return `${rcOpen("rc-balance", "Composition check", `${esc(worst[0])}: ${rcNum(batch[worst[0]] || 0, 1)}% from recipe; ${rcNum(a.metal_atom_percent[worst[0]] || 0, 1)}% from fitted formulas`)}
    <table class="t rc-narrow"><thead><tr><th>Metal</th><th class="num">${reduced ? "Nominal recipe" : "Weighed mix"} (at%)</th><th class="num">Fitted phases (at%)</th><th class="num">Difference</th></tr></thead><tbody>
    ${els.map((el) => `<tr><td>${esc(el)}</td><td class="num">${batch[el] == null ? "0.0" : rcNum(batch[el], 1)}</td><td class="num">${a.metal_atom_percent[el] == null ? "0.0" : rcNum(a.metal_atom_percent[el], 1)}</td><td class="num">${rcSigned((a.metal_atom_percent[el] || 0) - (batch[el] || 0), 1)}</td></tr>`).join("")}</tbody></table>
    <p>Assumed: ${assumed}, with each phase at the exact formula of its structure file. The fractions come from the fitted project${Object.keys(a.claimed_weight_fractions || {}).length ? "" : ". The agent claimed no weight fractions"}.</p>
    <p class="muted">Metal atom percentages. Differences are percentage points. This check cannot identify the cause or decide phase identity.</p>
    ${rcGroup("rc-balance-limits", "Possible causes", "<p>Solid solution, an unmodeled phase, amorphous material, volatile loss, or quantification error.</p>")}${RC_CLOSE}`;
}

// ponytail: use structured evidence only. Add phase-removal comparisons when imports record them per phase.
function rcPhaseEvidence(e) {
  const a = rcOf(e).attempt;
  if (!a || !a.phases.length) return "";
  const xs = a.native?.two_theta || e.fit?.two_theta || [];
  return `<section class="rc-phase-evidence" aria-label="Phase evidence"><h2>Check each phase</h2>
    <p class="muted">Calculated reflections guide inspection. They do not confirm an observed peak.</p>
    <div class="rc-phase-grid">${a.phases.map((p, k) => {
      const lines = (p.lines || []).filter(([tt]) => xs.length && tt >= xs[0] && tt <= xs.at(-1)).sort((x, y) => y[1] - x[1]).slice(0, 3);
      return `<div class="rc-phase-card"><h3>${rcFormula(p.formula)} <small>${esc(sgShort(p.space_group))}</small></h3>
        <p>Strongest calculated reflections: ${lines.length ? lines.map(([tt]) => `<button type="button" class="qbtn small" data-act="inspect-angle" data-angle="${rcNum(tt, 3)}" aria-label="Inspect ${esc(p.formula)} near ${rcNum(tt, 2)} degrees">${rcNum(tt, 2)}°</button>`).join(" ") : "not recorded"}.</p>
        <p><a href="#rc-lines-${k}" data-rc="source">All reflections</a></p></div>`;
    }).join("")}</div></section>`;
}

function rcRefs(sources, ids, prefix) {
  const known = (ids || []).filter((id) => (sources || []).some((s) => s.id === id));
  return known.length ? ` <span class="rc-ref">${known.map((id) => `<a href="#${prefix}-${id}" data-rc="source" title="${esc(((sources.find((s) => s.id === id) || {}).citation) || "")}">[${id}]</a>`).join("")}</span>` : ` <span class="rc-ref rc-nosrc" title="No source was located for this statement.">[no source]</span>`;
}
function rcStatements(list, sources, prefix) {
  return (list || []).map((s) => `<li>${s.title ? `<b>${esc(s.title)}.</b> ` : ""}${esc(s.text)}${rcRefs(sources, s.sources, prefix)}${s.basis ? ` <span class="muted">(${esc(s.basis)})</span>` : ""}</li>`).join("");
}
function rcSources(sources, prefix) {
  return `<details class="rc-sources rc-group" id="${prefix}-list" data-dk="${prefix}-list"><summary>Sources (${(sources || []).length})</summary><ol>${(sources || []).map((s) => `<li id="${prefix}-${esc(s.id)}" value="${esc(s.id)}">${esc(s.citation)} ${rcLink(s.url)}${s.opened && s.opened !== "full" ? ` <span class="muted">(${esc(s.opened)} only)</span>` : ""}${s.support ? `<br><small>${esc(s.support)}</small>` : ""}</li>`).join("")}</ol></details>`;
}
function rcChemistry(e) {
  if (rcReduced(e)) return `${rcOpen("rc-chemistry", "Literature notes", "not shown during this review")}<p class="muted">Literature notes are not shown during this review.</p>${RC_CLOSE}`;
  const story = rcOf(e).case.story, P = "rc-src";
  if (!story) return `${rcOpen("rc-chemistry", "Literature notes", "none")}<p class="muted">No literature notes for this specimen.</p>${RC_CLOSE}`;
  const src = story.sources || [];
  const phases = (story.phases || []).map((p) => `<tr><td>${rcFormula(p.formula)}${p.name ? `<br><small>${esc(p.name)}</small>` : ""}</td><td>${esc(p.structure || "")}</td><td>${esc(p.likelihood || "")}<br><small>${esc(p.role || "")}</small></td><td><ul>${rcStatements(p.statements, src, P)}</ul></td></tr>`).join("");
  const list = (items) => ((items || []).length ? `<ul>${rcStatements(items, src, P)}</ul>` : "");
  return `${rcOpen("rc-chemistry", "Literature notes", `${esc(story.system || "")} · ${(story.phases || []).length} phases to consider · model-compiled, not expert-reviewed`)}
    <p class="rc-prov">A model compiled these notes from literature. No expert has reviewed them. They describe the chemical system, not this scan. Each statement names its source.</p>
    <p>${esc(story.summary || "")}</p>
    ${rcGroup("rc-chem-phases", `Phases to consider (${(story.phases || []).length})`, `<table class="t rc-phases"><thead><tr><th>Phase</th><th>Structure</th><th>In literature</th><th>Notes</th></tr></thead><tbody>${phases}</tbody></table>`)}
    ${rcGroup("rc-chem-prec", "The precursors at this temperature", (story.precursors || []).map((p) => `<p class="rc-sub">${rcFormula(p.formula)}</p><ul>${rcStatements(p.statements, src, P)}</ul>`).join(""))}
    ${rcGroup("rc-chem-react", `Reaction at these conditions (${(story.reaction || []).length})`, list(story.reaction))}
    ${rcGroup("rc-chem-cool", `Furnace cooling (${(story.cooling || []).length})`, list(story.cooling))}
    ${rcGroup("rc-chem-xrd", `Diffraction of this phase set (${(story.diffraction || []).length})`, list(story.diffraction))}
    ${rcGroup("rc-chem-open", `Not answered by literature (${(story.open_questions || []).length})`, (story.open_questions || []).length ? `<ul>${story.open_questions.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "")}
    ${rcSources(src, P)}${RC_CLOSE}`;
}

function rcCell(cell) {
  if (!cell) return "not recorded";
  const [a, b, c, al, be, ga] = cell, same = (x, y) => Math.abs(x - y) < 1e-4;
  const lengths = same(a, b) && same(b, c) ? `a ${rcNum(a, 4)}` : same(a, b) ? `a ${rcNum(a, 4)}, c ${rcNum(c, 4)}` : `a ${rcNum(a, 4)}, b ${rcNum(b, 4)}, c ${rcNum(c, 4)}`;
  const angles = [["α", al], ["β", be], ["γ", ga]].filter(([, v]) => !same(v, 90) && !same(v, 120)).map(([k, v]) => `${k} ${rcNum(v, 2)}°`).join(", ");
  return `${lengths} Å${angles ? `, ${angles}` : ""}`;
}
// One size or strain term: its kind and each of its values, with the refined flag of each.
function rcTerm(term, digits, unit) {
  if (!term || !term.kind) return "not recorded";
  const names = term.kind === "uniaxial" ? ["equatorial", "axial"] : term.kind === "isotropic" ? [""] : ["", "", ""];
  const values = (term.values_um || term.values || []).slice(0, names.length).map((v, i) => `${names[i] ? names[i] + " " : ""}${rcNum(v, digits)}${unit} (${(term.refined || [])[i] ? "refined" : "fixed"})`);
  return `${esc(term.kind)}: ${values.join(", ") || "values not read"}`;
}
function rcRefinement(e) {
  const c = rcOf(e), a = c.attempt, m = (c.case || {}).measurement || {};
  if (!a) return "";
  const r = a.refinement || {}, inst = r.instrument || {}, samp = r.sample || {}, flag = (x) => (x && x.refined ? "refined" : "fixed");
  const profile = ["U", "V", "W", "X", "Y", "Z", "SH/L"].filter((k) => inst[k]).map((k) => `${k} ${rcNum(inst[k].value, k === "SH/L" ? 4 : 2)} (${flag(inst[k])})`).join(", ");
  const radius = (m.optics || {}).goniometer_radius_mm ?? r.gonio_radius_mm, shift = rcShift(e), lam = (m.optics || {}).kalpha1_angstrom || 1.540598;
  const limits = Array.isArray(r.limits) && r.limits.length >= 2 ? r.limits : [a.native?.two_theta?.[0], a.native?.two_theta?.at(-1)];
  const bg = r.background || {}, varied = Array.isArray(r.varied) ? r.varied : [];
  const dOf = (tt) => lam / (2 * Math.sin((tt - shift(tt)) / 2 * Math.PI / 180));
  const anyRefined = (k) => a.phases.some((p) => (((p.histogram_terms || {})[k] || {}).refined || []).some(Boolean));
  const phases = a.phases.map((p, k) => {
    const h = p.histogram_terms || {}, po = h.preferred_orientation || {};
    const orientation = po.kind === "MD" ? `March-Dollase ${rcNum(po.value, 3)}${po.axis ? ` on [${po.axis.map((v) => Math.round(v)).join(" ")}]` : ""} (${po.refined ? "refined" : "fixed"})` : po.kind === "SH" ? "spherical harmonics, coefficients not read from the project" : esc(po.kind || "none");
    const atoms = `<table class="t"><thead><tr><th>Atom</th><th>Site, mult.</th><th>x, y, z</th><th class="num">Occ.</th><th class="num">U<sub>iso</sub> (Å²)</th><th>Refined</th></tr></thead><tbody>${(p.atoms || []).map((x) => `<tr><td>${esc(x.label)} <small>${esc(x.type)}</small></td><td>${esc(x.site)}, ${rcNum(x.mult, 0)}</td><td class="mono">${(x.xyz || []).map((v) => rcNum(v, 4)).join(", ")}</td><td class="num">${rcNum(x.occupancy, 3)}</td><td class="num">${x.uiso == null ? "anisotropic, not read" : rcNum(x.uiso, 4)}</td><td>${x.refine ? esc(x.refine.split("").map((f) => ({ X: "position", U: "displacement", F: "occupancy" })[f] || f).join(", ")) : "fixed"}</td></tr>`).join("")}</tbody></table>${p.atom_count > (p.atoms || []).length ? `<p class="muted">${p.atoms.length} of the atoms are shown.</p>` : ""}`;
    const lines = `<table class="t rc-narrow"><thead><tr><th class="num">2θ (°)</th><th class="num">d (Å)</th><th>hkl</th><th class="num">Rel. intensity</th></tr></thead><tbody>${(p.lines || []).map(([tt, rel, hkl]) => `<tr><td class="num">${rcNum(tt, 3)}</td><td class="num">${rcNum(dOf(tt), 4)}</td><td class="mono">${esc(hkl)}</td><td class="num">${rcNum(rel, 1)}</td></tr>`).join("")}</tbody></table><p class="muted">Calculated by pymatgen from the structure file at the refined cell, Cu Kα₁ only, lines of 0.5% or more, one hkl of each coincident set. 2θ includes the angular correction of this fit. These are not the GSAS-II reflection list.</p>`;
    return `<h3>${rcFormula(p.formula)} <small>${esc(sgShort(p.space_group))} · ${esc(p.candidate_id)}</small></h3>
      <p>Cell ${rcCell(p.refined_cell)}${p.cell_refined ? " (refined)" : " (fixed)"}. Structure file: ${rcCell(p.cif_cell)}${p.refined_cell && p.cif_cell && Math.abs(p.refined_cell[0] - p.cif_cell[0]) < 0.5 ? `, a ${rcSigned(100 * (p.refined_cell[0] / p.cif_cell[0] - 1), 2)}%` : ", another cell setting"}. Fitted fraction ${p.weight_percent == null ? "n/a" : `${rcNum(p.weight_percent, 1)} ± ${rcNum(p.weight_percent_su, 1)} wt%`}.</p>
      <p>Crystallite size, ${rcTerm(h.size, 3, " µm")}. Microstrain, ${rcTerm(h.microstrain, 0, "")}. Preferred orientation: ${orientation}.</p>
      ${(p.atoms || []).length ? rcGroup(`rc-atoms-${k}`, `Atoms (${p.atom_count ?? (p.atoms || []).length})`, atoms) : ""}${rcGroup(`rc-lines-${k}`, `Calculated reflections (${(p.lines || []).length})`, lines)}`;
  }).join("");
  const key = `${(inst.Zero || {}).refined ? `zero ${rcSigned((inst.Zero || {}).value)}°` : (samp.Shift || {}).refined ? `displacement ${rcSigned((samp.Shift || {}).value, 0)} µm` : "angular correction recorded"}${r.refined_parameters != null ? ` · ${r.refined_parameters} parameters` : ""} · size ${anyRefined("size") ? "refined" : "fixed"}, strain ${anyRefined("microstrain") ? "refined" : "fixed"}`;
  return `${rcOpen("rc-refinement", "Refinement model", key)}
    <p>${esc((a.fit || {}).software || "GSAS-II")}, Rietveld. R<sub>wp</sub> ${rcNum((a.fit || {}).rwp_percent, 2)}%, GOF ${rcNum((a.fit || {}).gof, 2)} (GSAS-II value: the square root of reduced χ²)${r.refined_parameters != null ? `, ${r.refined_parameters} refined parameters` : ""}, ${(a.fit || {}).converged === false ? "GSAS-II flag: not converged" : (a.fit || {}).converged ? "GSAS-II flag: converged" : "convergence not recorded"}. Range ${rcNum(limits[0], 2)} to ${rcNum(limits[1], 2)}°${r.excluded_regions ? `, ${r.excluded_regions} excluded regions` : ", no excluded region"}. Not read from the project: R<sub>exp</sub>, the largest shift/s.u., parameter correlations.</p>
    <p>Angular correction: zero ${rcSigned((inst.Zero || {}).value)}° (${flag(inst.Zero)}), sample displacement ${rcSigned((samp.Shift || {}).value, 0)} µm (${flag(samp.Shift)}), transparency ${rcNum((samp.Transparency || {}).value, 3)} (${flag(samp.Transparency)}). Goniometer radius: ${rcNum(r.gonio_radius_mm, 0)} mm in the project${radius != null ? `, ${rcNum(radius, 0)} mm in the scan file` : ""}. No calibration scan and no measured specimen height exist, so the correction is an effective fitted value.</p>
    ${profile || bg.function ? `<p>${profile ? `Profile: ${profile}. ` : ""}${bg.function ? `Background: ${esc(bg.function)}, ${bg.terms} terms (${bg.refined ? "refined" : "fixed"})${bg.peak_terms ? `, ${bg.peak_terms} background peaks` : ""}${bg.debye_terms ? `, ${bg.debye_terms} Debye terms` : ""}.` : ""}</p>` : ""}
    ${phases}
    ${varied.length ? rcGroup("rc-vary", `The ${r.refined_parameters ?? varied.length} refined parameters, GSAS-II names`, `<p class="mono">${varied.map(esc).join(", ")}</p>`) : ""}${RC_CLOSE}`;
}

function rcMeasurement(e) {
  const c = rcOf(e), m = c.case.measurement, o = m.optics, s = m.scan, common = c.common || {}, P = "rc-msrc", reduced = rcReduced(e);
  const step = (s.two_theta_end - s.two_theta_start) / (s.points - 1);
  const elapsed = !reduced && s.start && s.end ? (Date.parse(s.end) - Date.parse(s.start)) / 60000 : null;
  const metals = Object.keys(c.case.batch.metal_atom_percent);
  const inWindow = metals.filter((el) => RC_FLUORESCENCE[el] && o.phd_lower_kev != null && RC_FLUORESCENCE[el][1] >= o.phd_lower_kev && RC_FLUORESCENCE[el][1] <= o.phd_upper_kev);
  const fluor = metals.filter((el) => RC_FLUORESCENCE[el]).map((el) => { const [shell, kev] = RC_FLUORESCENCE[el]; return `${el} ${shell} emission (${kev.toFixed(2)} keV) is ${inWindow.includes(el) ? "inside" : "outside"} the detector window`; });
  const research = reduced ? null : common.research, src = (research || {}).sources || [];
  const items = (list, key) => (list || []).map((x) => `<li><b>${esc(x[key])}.</b> ${esc(x.text)}${x.applies_to ? ` <span class="muted">(${esc(x.applies_to)})</span>` : ""}${rcRefs(src, x.sources, P)}</li>`).join("");
  return `${rcOpen("rc-measurement", "Measurement", `${esc(o.anode)} Kα₁ + Kα₂, ${o.monochromator ? "monochromator" : "no monochromator"} · ${esc(o.divergence_slit || "slit not recorded")} · ${reduced ? `${rcNum(s.counting_time_s, 1)} s a point` : `${rcNum(elapsed, 0)} min scan`}${inWindow.length ? ` · ${inWindow.map(esc).join(", ")} can fluoresce into the detector window` : ""}`)}
    <p>From the scan file. ${esc(o.anode)} tube, ${rcNum(o.tube_kv, 0)} kV, ${rcNum(o.tube_ma, 0)} mA. ${esc(String(o.geometry || "").toLowerCase())} geometry, radius ${rcNum(o.goniometer_radius_mm, 0)} mm. ${esc(o.divergence_slit || "Divergence slit not recorded")}, ${esc(o.incident_mask || "mask not recorded")}, Soller slits ${rcNum(o.incident_soller_rad, 2)} rad incident and ${rcNum(o.receiving_soller_rad, 2)} rad diffracted. Kβ filter: incident beam ${o.incident_filter ? esc(o.incident_filter) : "none"}, diffracted beam ${o.beta_filter ? `${esc(o.beta_filter)} ${rcNum(o.beta_filter_mm, 3)} mm` : "none"}. ${o.monochromator ? esc(o.monochromator) : "No monochromator"}. Kα₁ ${rcNum(o.kalpha1_angstrom, 6)} Å and Kα₂ ${rcNum(o.kalpha2_angstrom, 6)} Å, ratio ${rcNum(o.kalpha2_ratio, 2)}.</p>
    <p>${esc(o.detector)}, ${esc(String(o.detector_mode || "").toLowerCase())} mode, active length ${rcNum(o.detector_active_length_deg, 2)}°, energy window ${rcNum(o.phd_lower_kev, 2)} to ${rcNum(o.phd_upper_kev, 2)} keV. Specimen ${o.sample_movement === "spinning" ? `spinning, ${rcNum(o.spinner_revolution_s, 1)} s a revolution` : esc(o.sample_movement || "movement not recorded")}. ${esc(s.mode)} scan, ${rcNum(s.two_theta_start, 3)} to ${rcNum(s.two_theta_end, 3)}° 2θ, ${s.points} points, step ${rcNum(step, 4)}°, ${rcNum(s.counting_time_s, 1)} s counting time a point${reduced ? "" : `, ${rcNum(elapsed, 1)} min from start to end, ${esc(String(s.start || "").replace("T", " ").slice(0, 16))}`}.</p>
    ${fluor.length ? `<p>${fluor.map(esc).join(". ")}. Cu Kα excites it, so it can add to the background. The page has no measurement of that part.</p>` : ""}
    <p>Not recorded: holder type, layer thickness, specimen height control, particle size, a calibration scan. No internal standard: fitted fractions are relative to the crystalline phases in the model.</p>
    ${research ? `${rcGroup("rc-alab", "How A-Lab makes and measures a sample (literature)", `<p class="rc-prov">A model compiled this from the A-Lab publications. No expert has reviewed it.</p><ul>${items(research.procedure, "topic")}${items(research.instrument, "topic")}</ul>${(research.not_found || []).length ? `<p class="muted">Not found in the sources: ${research.not_found.map(esc).join("; ")}.</p>` : ""}${rcSources(src, P)}`)}` : ""}
    ${RC_CLOSE}`;
}

function rcReport(e) {
  const a = rcOf(e).attempt;
  if (!a) return "";
  const legend = (a.id_legend || []).map((x) => `<span class="mono">${esc(x.harness_id)}</span> = ${rcFormula(x.formula)} ${esc(sgShort(x.space_group))} (${esc(x.candidate_id)})`).join(" · ");
  return `${rcOpen("rc-report", "The agent's report", `${a.verdict ? esc(String(a.verdict).replaceAll("_", " ")) + " · " : ""}${a.phases.length} phases · ${a.report_md ? a.report_md.trim().split(/\s+/).length + " words" : "no report"}`)}
    <p class="muted">Exact text of the submitted report.${legend ? ` Structure IDs in the text: ${legend}.` : ""}</p>
    <div class="rc-report">${a.report_md ? rcMarkdown(a.report_md) : '<p class="muted">The attempt submitted no report.</p>'}</div>${RC_CLOSE}`;
}

// Extract valid Rwp percentage values from structured tool outputs only (never prose expectations).
const RC_RWP_PROSE_PREFIX = /(?:expected|target|below|above|under|over|want|goal|threshold|limit|max|min|approx|approximately|around|about)\s+$/i;

function rcExtractRwp(outText) {
  const out = String(outText || "");
  const parse = (matches) => matches
    .map((m) => Number(m[1]))
    .filter((v) => Number.isFinite(v) && v >= 0.01 && v <= 100);
  const summary = parse([...out.matchAll(/\|\s*Rwp\s+([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)(?![0-9eE.])/gi)]);
  const fallback = () => parse(
    [...out.matchAll(/(?:['"]Rwp['"]\s*:\s*(?:np\.float\d*\()?|\b(?:Rwp|RWP)(?:\s*[:=]\s*|\s+))([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)(?![0-9eE.])/g)]
      .filter((m) => {
        const lineStart = out.lastIndexOf("\n", m.index - 1) + 1;
        return !RC_RWP_PROSE_PREFIX.test(out.slice(lineStart, m.index));
      })
  );
  const vals = summary.length ? summary : fallback();
  if (!vals.length) return "";
  const fmt = vals.map((v) => `${v.toFixed(2)}%`);
  const distinct = [...new Set(fmt)];
  if (distinct.length === 1) return fmt[fmt.length - 1];
  return `${fmt[0]} → ${fmt[fmt.length - 1]} (${vals.length})`;
}

// Deterministic summary of one tool step for the workflow timeline inside "How the agent worked".
// Only records stages and figures directly present in the command text or tool output.
function rcClassifyStep(command, outText) {
  const cmd = String(command || ""), out = String(outText || "");
  const stages = [], notes = [];
  const add = (label) => { if (!stages.includes(label)) stages.push(label); };
  if (/\b(SKILL\.md|GSASII_NOTES\.md|context\.json|example_fit\.py)\b/.test(cmd)) add("Setup");
  if (/\bxrd\s+peaks\b/.test(cmd)) add("Peaks");
  if (/\bxrd\s+search\b/.test(cmd)) {
    add("Search");
    const els = [...cmd.matchAll(/--elements\s+([^;&|\n]+?)(?=\s+--|\s*[;&|\n]|$)/g)].map((m) => m[1].trim()).filter(Boolean);
    if (els.length) notes.push(`elements: ${els.slice(0, 3).join("; ")}`);
    const mc = out.match(/\bmatches\s+(\d+)/i);
    if (mc) notes.push(`${mc[1]} matches`);
  }
  if (/\bxrd\s+(candidates|cif-normalize)\b/.test(cmd)) add("Candidates");
  if (/\bxrd\s+simulate\b/.test(cmd)) add("Simulate");
  if (/\binstrument\.instprm\b/.test(cmd) && (/\b(sed|python|cp)\b/.test(cmd) || /\bcat\s*>/.test(cmd))) add("Instrument");
  if (/\bxrd\s+refine\b/.test(cmd) || /\b(do_refinements|G2Project)\b/.test(cmd)) {
    add("Refine");
    const outPhases = [...out.matchAll(/phases\s+([^|\n]+?)\s*\|/gi)];
    if (outPhases.length) {
      notes.push(`phases: ${outPhases[outPhases.length - 1][1].trim().slice(0, 60)}`);
    } else {
      const rm = cmd.match(/\bxrd\s+refine\s+([^;&|\n]+)/);
      if (rm) {
        const toks = rm[1].trim().split(/\s+/);
        let pos = null;
        for (let i = 0; i < toks.length; i++) {
          if (toks[i].startsWith("-")) { if (!toks[i].includes("=") && i + 1 < toks.length && !toks[i + 1].startsWith("-")) i++; continue; }
          pos = toks[i]; break;
        }
        if (pos) notes.push(`phases: ${pos.slice(0, 60)}`);
      }
    }
  }
  if (/\bxrd\s+residual\b/.test(cmd)) {
    add("Residual");
    const lm = out.match(/leftover peaks\s+(\d+)(?:,\s*with no model peak\s+(\d+))?/i);
    if (lm) notes.push(`leftover peaks ${lm[1]}${lm[2] != null ? ` (${lm[2]} unmodeled)` : ""}`);
  }
  if (/\bxrd\s+compare\b/.test(cmd)) add("Compare");
  if (/\bxrd\s+validity\b/.test(cmd) || /\bcheck_output(?:\.py)?\b/.test(cmd)) {
    add("Validity");
    const fm = out.match(/"n_faults"\s*:\s*(\d+)/) || out.match(/\bfaults\s+(\d+)/i);
    if (fm) notes.push(`${fm[1]} faults`);
  }
  if (/\/app\/output\/(answer\.json|report\.md|final\.gpx)\b/.test(cmd)) add("Output");
  const rwp = rcExtractRwp(out);
  if (/exceeded the \d+\s*s action limit/i.test(out)) notes.push("timed out");
  return { stages, rwp, note: notes.join(" · ") || cmd.split("\n")[0].trim().slice(0, 90) };
}

// The recorded run of the attempt: each tool call in order with what the tool returned.
function rcTrace(e) {
  const a = rcOf(e).attempt, steps = (a && a.trace) || [];
  if (!steps.length) return `${rcOpen("rc-trace", "How the agent worked", "no run record")}<p class="muted">No run record is available for this attempt.</p>${RC_CLOSE}`;
  const task = steps.filter((s) => s.role === "system" || s.role === "user").map((s) => s.text).join("\n\n");
  const rows = [], timeline = [];
  let n = 0, hasReasoning = false;
  steps.forEach((s, i) => {
    if (s.role !== "assistant") return;
    const result = steps.slice(i + 1, i + 1 + Math.max(1, s.calls.length)).filter((x) => x.role === "tool");
    if (s.reasoning && String(s.reasoning).trim()) {
      hasReasoning = true;
      const rText = String(s.reasoning), rChars = Number(s.reasoning_chars) || rText.length;
      rows.push(`<div class="rc-step rc-reason-step"><details data-dk="rc-reason-${i}"><summary>Reasoning${s.seconds != null ? ` · ${clock(s.seconds)}` : ""} · ${rChars} characters${rChars > rText.length ? " (middle cut)" : ""}</summary><div class="rc-report">${rcMarkdown(rText)}</div></details></div>`);
    }
    if (s.text.trim()) rows.push(`<div class="rc-step"><p class="rc-step-h">Agent statement${s.seconds != null ? ` · ${clock(s.seconds)}` : ""}</p><div class="rc-report">${rcMarkdown(s.text)}</div></div>`);
    s.calls.forEach((c, k) => {
      n += 1;
      const args = c.arguments || {}, command = typeof args.command === "string" ? args.command : JSON.stringify(args, null, 2), out = result[k];
      const lines = command.split("\n").length;
      const info = rcClassifyStep(command, out ? out.text : "");
      if (info.stages.length) {
        timeline.push({ step: n, seconds: s.seconds, stages: info.stages, rwp: info.rwp, note: info.note });
      }
      rows.push(`<div class="rc-step" id="rc-step-${n}"><p class="rc-step-h">Step ${n} · ${esc(c.tool || "tool")}${s.seconds != null ? ` · ${clock(s.seconds)} from the start` : ""}</p>
        ${lines > 14 ? `<details data-dk="rc-cmd-${n}"><summary>Command, ${lines} lines: <span class="mono">${esc(command.split("\n")[0].slice(0, 110))}</span></summary><pre>${esc(command)}</pre></details>` : `<pre>${esc(command)}</pre>`}
        ${out ? `<details data-dk="rc-out-${n}"><summary>Tool output, ${out.chars} characters${out.chars > out.text.length ? " (middle cut)" : ""}</summary><pre>${esc(out.text)}</pre></details>` : '<p class="muted">No tool output recorded.</p>'}</div>`);
    });
  });
  const timelineHtml = timeline.length
    ? `<details class="rc-group" id="rc-timeline" data-dk="rc-timeline" open><summary>Workflow timeline (${timeline.length} scientific steps of ${n} tool calls)</summary>
        <p class="muted">Parsed directly from recorded tool commands and outputs. Click a step to jump to the full command.</p>
        <table class="t rc-timeline"><thead><tr><th>Step</th><th>Time</th><th>Stage</th><th class="num">R<sub>wp</sub></th><th>Action and output</th></tr></thead><tbody>${timeline.map((row) =>
          `<tr><td><a href="#rc-step-${row.step}" data-rc="source">Step ${row.step}</a></td><td class="mono">${row.seconds != null ? clock(row.seconds) : "—"}</td><td>${row.stages.map((st) => `<span class="rc-stage">${esc(st)}</span>`).join(" ")}</td><td class="num mono">${row.rwp ? esc(row.rwp) : "—"}</td><td>${esc(row.note)}</td></tr>`).join("")}</tbody></table></details>`
    : "";
  const last = steps[steps.length - 1].seconds;
  return `${rcOpen("rc-trace", "How the agent worked", `${n} tool calls${last != null ? ` in ${clock(last)}` : ""} · ${hasReasoning ? "reasoning recorded" : "reasoning between calls not recorded"}`)}
    ${timelineHtml}
    <details data-dk="rc-task"><summary>The task text that the agent received</summary><pre>${esc(task)}</pre></details>${rows.join("")}${RC_CLOSE}`;
}

// Everything under the plot of the grading page. The order follows the decision: what the sample
// is, what chemistry allows, what the attempt claims, how it was fitted and measured.
function rcSections(e) {
  const c = rcOf(e);
  if (c.loading) return '<p class="muted">Loading the sample context.</p>';
  if (c.error) return `<p role="alert">The sample context did not load: ${esc(c.error)}</p>`;
  if (!c.case && !c.attempt) return '<p class="muted">No sample context is available for this specimen.</p>';
  if (!c.case) return `<div class="rc-list">${rcReport(e)}${rcRefinement(e)}${rcTrace(e)}</div>`;
  return `<div class="rc-list">${rcHistory(e)}${rcMeasurement(e)}${rcReport(e)}${rcRefinement(e)}${rcBalance(e)}${rcTrace(e)}${rcChemistry(e)}</div>`;
}

// Cursor readout on the grading plot: 2θ, d-spacing (with the fit's angular correction removed),
// and the nearest observed and calculated counts.
document.addEventListener("mousemove", (ev) => {
  const out = document.getElementById("rc-cursor");
  if (!out) return;
  const svg = ev.target.closest && ev.target.closest("svg.plot[data-zoom]"), e = S.ep, n = e && (rcOf(e).attempt || {}).native;
  if (!svg || !n) { out.textContent = ""; return; }
  const [x0, x1, L, right, W] = svg.dataset.zoom.split(",").map(Number), box = svg.getBoundingClientRect();
  const tt = x0 + ((ev.clientX - box.left) / box.width * W - L) / (right - L) * (x1 - x0);
  if (!(tt >= x0 && tt <= x1)) { out.textContent = ""; return; }
  const step = (n.two_theta[n.two_theta.length - 1] - n.two_theta[0]) / (n.two_theta.length - 1), i = Math.max(0, Math.min(n.two_theta.length - 1, Math.round((tt - n.two_theta[0]) / step)));
  const lam = (((rcOf(e).case || {}).measurement || {}).optics || {}).kalpha1_angstrom || 1.540598, d = lam / (2 * Math.sin((tt - rcShift(e)(tt)) / 2 * Math.PI / 180));
  out.textContent = `2θ ${tt.toFixed(3)}° · d ${d.toFixed(4)} Å · obs ${n.observed[i]} · calc ${Math.round(n.calculated[i])} · Δ ${Math.round(n.observed[i] - n.calculated[i])}`;
});
