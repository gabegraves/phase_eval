"""The GSAS-II recorder: everything AgentXRD knows about GSAS-II lives in this file.

Target path: src/axa/expert_trace/lab/gsasii.py (public, lab side). `install` copies it into
`~/.GSASII/exports/` as axa_trace_gsasii.py, beside the journal (axa_trace_journal.py) and the
exporter shim G2export_axatrace.py, which GSAS-II loads into its Export menu and its scripting
registry (ground-gsasii Q4). Stdlib only, and nothing from GSAS-II at import: it runs inside GSAS-II's own interpreter. The GUI exporter saves the project and reads that
saved state with GSAS-II. The .gpx bytes go into the trace as an opaque project_snapshot.

Two triggers, one draft builder. GSAS-II runs no user code after a refinement or save
(ground-gsasii Q5), so a step is taken when the expert asks for one:
- GUI: Export > "(user) AXA trace step" (`export_from_gui`), after each consequential edit/refinement.
- Script: `G2sc.exportersByExtension["project"][".axatrace"].Writer(gpx)` (`capture_project`).

What a step holds (all read from the in-memory project, deep-copied into plain values first,
because G2sc mutates gpx.data in place on reload [M]):
- log: Notebook entries after the head step's cursor, except [CM]; plus the .lst summary lines
  when a refinement rewrote the .lst since the head step.
- comment: the text of new [CM] entries (the Notebook's own comment button), else None.
- fit (only when a refinement ran since the head step): Covariance Rvals (Rwp, GOF, converged),
  varyList, cycles from the .lst, the method from doPawley and HAP LeBail, the fit curve.
- phases: cell, mass fraction with s.u. when GSAS-II computes one (G2sc ComputeMassFracs, which
  re-reads the project's constraints from its saved .gpx inside GSAS-II's own process), space
  group as symbol only.
- data_files: GSAS-II keeps the scan's file name, not its bytes; the file is hashed when a file
  of that name sits in the project directory, else Absent with that reason.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

RECORDER_VERSION = "axa-trace-gsasii/2"
_TAG = re.compile(r"^\[([A-Z]{1,10})\] ?(.*)$", re.S)
_LST_SUMMARY = re.compile(r"(wR = |GOF = |Refinement time|cycles|Nobs = )")
_CYCLES = re.compile(r"for (\d+) cycles")
_HERE = Path(__file__).resolve().parent


def _journal() -> Any:
    """The journal: the axa package's copy in a development venv, else the installed sibling."""
    try:
        from phaseeval.expert_trace.lab import journal
    except ImportError:
        name = "axa_trace_journal"
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(name, _HERE / f"{name}.py")
            module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
            sys.modules[name] = module
            spec.loader.exec_module(module)  # type: ignore[union-attr]
        return sys.modules[name]
    return journal


J = _journal()


def install(gsas_home: Path) -> Path:
    """Copies the shim, this recorder and the journal into <gsas_home>/.GSASII/exports/. The
    expert runs it once; it touches no GSAS-II setting. Returns the exports directory."""
    exports = Path(gsas_home) / ".GSASII" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_HERE / "G2export_axatrace.py.template", exports / "G2export_axatrace.py")
    shutil.copyfile(Path(__file__).resolve(), exports / "axa_trace_gsasii.py")
    shutil.copyfile(Path(J.__file__).resolve(), exports / "axa_trace_journal.py")
    return exports


# ----- the two triggers ---------------------------------------------------------------------


def capture_project(gpx: Any, *, trigger: str = "script") -> Any:
    """Scripted path; `gpx` is a GSASIIscriptable.G2Project whose file is saved. Returns the
    journal outcome (Appended, Unchanged, Failed), or None when the project has no active trace."""
    project = Path(gpx.filename)
    return J.record(project.parent, lambda t: draft(t, snapshot_of_project(gpx), project, trigger))


def _capture_note(frame: Any) -> bool:
    """Use the native Notebook's comment format so rationale travels with the GPX."""
    import wx
    from GSASII import GSASIIdataGUI as G2data
    dialog = wx.TextEntryDialog(frame, "What changed and why? (optional)", "Capture GSAS-II checkpoint",
                                style=wx.OK | wx.CANCEL | wx.TE_MULTILINE)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            return False
        note = dialog.GetValue().strip()
    finally:
        dialog.Destroy()
    if len(note) > 20_000:
        wx.MessageBox("Keep the capture note under 20,000 characters.", "Checkpoint not saved", wx.OK | wx.ICON_ERROR, frame)
        return False
    if note:
        frame.CheckNotebook()
        item = G2data.GetGPXtreeItemId(frame, frame.root, 'Notebook')
        data = frame.GPXtree.GetItemPyData(item)
        data.extend([f'[TS] PhaseEval capture @ {J.utc_now()}', f'[CM] {note}'])
    return True


def export_from_gui(exporter: Any, event: Any) -> Any:
    """Explicit save-and-capture, bound to the native Export menu."""
    # Capture is an explicit save boundary, not a claim to record every GUI click. Reading
    # the saved project here stays inside GSAS-II, never in the PhaseEval web server.
    project_name = exporter.G2frame.GSASprojectfile
    if not project_name or J.active_trace(Path(project_name).parent) is None:
        print("no PhaseEval trace is active for this project")
        return None
    if (J.active_trace(Path(project_name).parent).trace_dir / "session.json").exists():
        print("This native session has ended; no new checkpoint recorded")
        return None
    if not _capture_note(exporter.G2frame):
        return None
    if not exporter.G2frame.OnFileSave(event):
        print("project save cancelled; no trace step recorded")
        return None
    project = Path(exporter.G2frame.GSASprojectfile)
    def saved_draft(trace):
        from GSASII import GSASIIscriptable as G2sc
        return draft(trace, snapshot_of_project(G2sc.G2Project(str(project))), project, "export")
    outcome = J.record(project.parent, saved_draft)
    trace = J.active_trace(project.parent)
    if isinstance(outcome, J.Appended):
        message = f"Checkpoint {outcome.seq + 1} saved.\n\n{trace.trace_dir / 'steps' / f'{outcome.seq:06d}.json'}"
    elif isinstance(outcome, J.Unchanged):
        message = f"No changes since checkpoint {outcome.head_seq + 1}."
    else:
        message = f"Checkpoint was not saved.\n\n{getattr(outcome, 'detail', 'No active trace.')}"
    print(message)
    import wx
    wx.MessageBox(message, "GSAS-II checkpoint", wx.OK | (wx.ICON_ERROR if isinstance(outcome, J.Failed) else wx.ICON_INFORMATION), exporter.G2frame)
    return outcome


# ----- reading the project into plain values ----------------------------------------------------


def _plain(value: Any) -> Any:
    """numpy scalars and arrays into JSON values; deep, so later G2sc reloads cannot reach them."""
    return json.loads(json.dumps(value, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)))


def snapshot_of_project(gpx: Any) -> dict[str, Any]:
    covariance = gpx.data.get("Covariance", {}).get("data", {}) or {}
    histograms = gpx.histograms()
    hist = histograms[0] if histograms else None
    fractions: dict[str, Any] = {}
    if hist is not None and covariance.get("covMatrix") is not None:
        try:
            fractions = {name: list(v) for name, v in hist.ComputeMassFracs().items()}
        except Exception as exc:  # noqa: BLE001 - recorded as the reason, never fatal
            fractions = {"__error__": f"{type(exc).__name__}: {exc}"}
    curve = None
    if hist is not None:
        curve = {k: hist.getdata(k) for k in ("x", "yobs", "ycalc", "background")}
    return _plain(
        {
            "notebook": gpx.data.get("Notebook", {}).get("data", []),
            "rvals": covariance.get("Rvals"),
            "vary": covariance.get("varyList", []),
            "version": gpx.data.get("Controls", {}).get("data", {}).get("LastSavedUsing"),
            "histogram": hist.name if hist is not None else None,
            "phases": [_phase(p.name, p.data, hist.name if hist is not None else None) for p in gpx.phases()],
            "fractions": fractions,
            "curve": curve,
        }
    )


def snapshot_of_tree(exporter: Any) -> dict[str, Any]:
    parms = exporter.OverallParms
    covariance = parms.get("Covariance", {}) or {}
    names = list(exporter.Histograms)
    hist = names[0] if names else None
    curve = None
    if hist is not None:
        x, yobs, _w, ycalc, ybkg, *_ = exporter.Histograms[hist]["Data"]
        curve = {"x": x, "yobs": yobs, "ycalc": ycalc, "background": ybkg}
    return _plain(
        {
            "notebook": parms.get("Notebook", []),
            "rvals": covariance.get("Rvals"),
            "vary": covariance.get("varyList", []),
            "version": (parms.get("Controls") or {}).get("LastSavedUsing"),
            "histogram": hist,
            "phases": [_phase(name, data, hist) for name, data in exporter.Phases.items()],
            "fractions": {"__error__": "the GUI export path computes no mass fractions in this recorder version"},
            "curve": curve,
        }
    )


def _phase(name: str, data: dict[str, Any], hist: str | None) -> dict[str, Any]:
    general = data["General"]
    hap = data.get("Histograms", {}).get(hist, {}) if hist else {}
    return {
        "name": name,
        "cell": list(general["Cell"][1:7]),
        "spgrp": general.get("SGData", {}).get("SpGrp"),
        "pawley": bool(general.get("doPawley")),
        "lebail": bool(hap.get("LeBail")),
    }


# ----- the step draft --------------------------------------------------------------------------


def _num(value: Any, reason: str) -> Any:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return J.absent(reason)
    return number if number == number and abs(number) != float("inf") else J.absent(reason)


def _method(phases: list[dict[str, Any]]) -> Any:
    if not phases:
        return J.absent("the project has no phase")
    if all(p["pawley"] for p in phases):
        return "pawley"
    if all(p["lebail"] for p in phases):
        return "le_bail"
    if not any(p["pawley"] or p["lebail"] for p in phases):
        return "rietveld"
    return J.absent("the phases mix Rietveld with Pawley or Le Bail")


def _curve_csv(curve: dict[str, list[float]]) -> bytes | None:
    rows = list(zip(curve["x"], curve["yobs"], curve["ycalc"], curve["background"], strict=False))
    if not rows:
        return None
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("two_theta", "observed", "calculated", "difference", "background"))
    for x, obs, calc, bkg in rows:
        writer.writerow((repr(float(x)), repr(float(obs)), repr(float(calc)), repr(float(obs) - float(calc)), repr(float(bkg))))
    return out.getvalue().encode("ascii")


def _data_file(project_dir: Path, histogram: str | None) -> dict[str, Any]:
    name = re.sub(r" Bank \d+$", "", (histogram or "").removeprefix("PWDR ")).strip() or "unknown"
    candidate = project_dir / Path(name).name
    try:
        return {"name": candidate.name, "sha256": hashlib.sha256(J.read_file(candidate)).hexdigest()}
    except (OSError, ValueError):
        return {"name": candidate.name, "sha256": J.absent("GSAS-II keeps the data file's name, not its bytes, and no file of that name is in the project directory")}


def draft(trace: Any, snap: dict[str, Any], project: Path, trigger: str) -> dict[str, Any]:
    """The journal step draft for one snapshot of the project, relative to the head step."""
    if (trace.trace_dir / "session.json").exists():
        raise ValueError("This native session has ended. Prepare a new session to record more checkpoints.")
    head = J.head(trace)
    cursor = json.loads(head["cursor"]) if head and head.get("cursor") else {"notebook": 0, "lst": None}
    notebook = [entry for entry in snap["notebook"] if isinstance(entry, str)]
    new = notebook[cursor["notebook"]:] if len(notebook) >= cursor["notebook"] else notebook
    tagged = [(m[1], m[2]) if (m := _TAG.match(entry)) else (None, entry) for entry in new if entry.strip()]
    comment = "\n\n".join(text.strip() for tag, text in tagged if tag == "CM" and text.strip()) or None
    log = [{"channel": "notebook", "tag": tag, "text": text[:4000]} for tag, text in tagged if tag != "CM"]

    lst_path = project.with_suffix(".lst")
    lst = J.read_file(lst_path) if lst_path.exists() else None
    lst_sha = hashlib.sha256(lst).hexdigest() if lst is not None else None
    refined = bool(snap["rvals"]) and lst_sha is not None and lst_sha != cursor["lst"]
    files: list[dict[str, Any]] = []

    def keep(name: str, data: bytes, kind: str) -> str:
        sha = J.put_blob(trace, data)
        files.append({"name": name, "sha256": sha, "size_bytes": len(data), "kind": kind})
        return sha

    fit = None
    if refined:
        lst_text = lst.decode("utf-8", "replace")
        log += [{"channel": "lst", "tag": None, "text": line.strip()[:4000]}
                for line in lst_text.splitlines() if _LST_SUMMARY.search(line)][:40]
        keep(lst_path.name, lst, "log")
        cycles = _CYCLES.findall(lst_text)
        curve_bytes = _curve_csv(snap["curve"]) if snap["curve"] else None
        rvals = snap["rvals"]
        fit = {
            "method": _method(snap["phases"]),
            "rwp_percent": _num(rvals.get("Rwp"), "GSAS-II recorded no Rwp"),
            "rexp_percent": J.absent("GSAS-II stores no Rexp in Rvals"),
            "gof": _num(rvals.get("GOF"), "GSAS-II recorded no GOF"),
            "converged": rvals["converged"] if isinstance(rvals.get("converged"), bool) else J.absent("GSAS-II recorded no convergence flag"),
            "iterations": int(cycles[-1]) if cycles else J.absent("the .lst names no cycle count"),
            "refined": [str(v)[:200] for v in snap["vary"]][:5000],
            "curve": keep("fit_curve.csv", curve_bytes, "curve") if curve_bytes else None,
        }
    fractions = snap["fractions"] or {}
    reason = fractions.get("__error__") or "GSAS-II computed no mass fraction for this phase"
    phases = []
    for p in snap["phases"]:
        value = fractions.get(p["name"]) if refined else None
        cell = dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), (_num(v, "not in the project") for v in p["cell"]), strict=True))
        phases.append({
            "name": p["name"][:128],
            "weight_percent": _num(value[0] * 100, reason) if value else J.absent(reason if refined else "no refinement in this step"),
            "weight_percent_error": _num(value[1] * 100, reason) if value else J.absent(reason if refined else "no refinement in this step"),
            "cell": cell,
            "spacegroup_no": J.absent(f"GSAS-II stores the space group symbol ({p['spgrp']}), not its number"),
        })
    body = {
        "tool_version": f"GSAS-II {snap['version'] or 'unknown'}"[:100],
        "recorder_version": RECORDER_VERSION,
        "trigger": trigger,
        "outcome": "refined" if refined else "no_refinement",
        "data_files": [_data_file(project.parent, snap["histogram"])],
        "phases": phases,
        "fit": fit,
        "log": log,
        "comment": comment,
        "files": files,
        "cursor": json.dumps({"notebook": len(notebook), "lst": lst_sha if refined else cursor["lst"]}, sort_keys=True),
    }
    # Bind all parameters, including background, atoms and constraints, through the saved
    # native bytes. A reduced summary would silently deduplicate consequential edits.
    project_sha = keep(project.name, J.read_file(project), "project_snapshot")
    state = J.digest({"project_sha256": project_sha, "lst": lst_sha, "data_files": body["data_files"]})
    return body | {"state_sha256": state}
