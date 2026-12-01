"""Reviewer context: what a scientist needs beside the scan to grade a phase identification.

The store holds what the lab measured and what an attempt submitted. A reviewer also needs the
sample history (weighed masses, the measured furnace record, the optics of the scan), the
chemistry of the system from literature, reference reflection positions, and the attempt's own
report and refinement model. That material is prepared outside the store, one JSON file for each
case and for each snapshot, in the directory that $PHASEEVAL_REVIEWER_CONTEXT names:

    common.json                  the dataset and its procedure
    cases/<case id>.json         reviewer-context-case.v1
    attempts/<snapshot>.json     reviewer-context-attempt.v1

This module reads those files for one snapshot. It adds no grade and no reference answer: the
files must not hold one, and `load` refuses a file that carries a key of `FORBIDDEN_KEYS`. Each
part is optional. A missing part is returned as None, so the page can say what is not available.

An attempt file with "presentation": "reduced" asks the page for the reduced form (see
REDUCED_CASE_SCHEMA). `load` then refuses a reduced context with any key outside the schemas.
"""

from __future__ import annotations

import hashlib
import json
import os
import unicodedata
from pathlib import Path
from typing import Any

CONTEXT_VAR = "PHASEEVAL_REVIEWER_CONTEXT"
# Keys that only a grade, a reward or a reference answer uses. A context file is shown before the
# reviewer signs, so none of these may be in it.
FORBIDDEN_KEYS = frozenset(
    {"grade", "grade_v3", "reward", "reward_detail", "reference_answer", "reference_match", "model", "model_id", "outcome"}
)


class ContextError(ValueError):
    """A context file is not what its name says, or holds a key the blind view must not show."""


# The reduced form (presentation "reduced"). A known-truth control is a generated scan: it has no
# dataset sample id, laboratory, measurement date, reagent vendor, weighed mass or furnace record.
# While controls are in a queue, each other entry of that cohort shows the same reduced form, so no
# field separates the two groups.
#
# One decision for each snapshot (`presentation`): reduced when the snapshot's attempt file says
# "presentation": "reduced" and the snapshot is not in the blind set ($PHASEEVAL_BLIND_SET). A blind
# snapshot always keeps the full form. A reduced snapshot reads cases/<case>.reduced.json and
# common/<case>.reduced.json when they exist, so it never shares a file with a full-form snapshot.
# The files it serves must match the explicit schemas below at each depth.
REDUCED = "reduced"
BLIND_VAR = "PHASEEVAL_BLIND_SET"
SCALAR = "scalar"            # a number, string, bool, null, or a list of them (no object)
FREE = "free"                # any JSON (agent tool arguments); still checked for forbidden keys and values
NUM_MAP = "num_map"          # an object of short ids (elements, candidate ids) to numbers
SERIES_MAP = "series_map"    # an object of short ids (candidate ids) to lists of numbers (per-phase spectra)
_PARAM = {"value": SCALAR, "refined": SCALAR, "initial": SCALAR}
OPTICS_KEYS = ("anode", "antiscatter_slit", "beta_filter", "beta_filter_mm", "detector", "detector_active_length_deg",
               "detector_mode", "divergence_slit", "geometry", "goniometer_radius_mm", "incident_filter", "incident_mask",
               "incident_soller_rad", "kalpha1_angstrom", "kalpha2_angstrom", "kalpha2_ratio", "monochromator", "phd_lower_kev",
               "phd_upper_kev", "receiving_soller_rad", "sample_movement", "spinner_revolution_s", "tube_kv", "tube_ma")
REDUCED_CASE_SCHEMA = {
    "schema_version": SCALAR, "case_id": SCALAR, "presentation": SCALAR,
    "batch": {"precursors": [{"formula": SCALAR,
                              "scan": {"two_theta_start": SCALAR, "two_theta_end": SCALAR, "counting_time_s": SCALAR, "counts": SCALAR}}],
              "mole_ratio": SCALAR, "metal_atom_percent": NUM_MAP, "ratio_basis": SCALAR},
    "firing": {"setpoint_c": SCALAR, "dwell_min": SCALAR},
    "measurement": {"optics": {k: SCALAR for k in OPTICS_KEYS},
                    "scan": {"mode": SCALAR, "counting_time_s": SCALAR, "two_theta_start": SCALAR, "two_theta_end": SCALAR, "points": SCALAR}},
    "agent_was_given": SCALAR, "agent_was_not_given": SCALAR,
    "candidates": [{"candidate_id": SCALAR, "formula": SCALAR, "space_group": SCALAR, "cell": SCALAR, "lines": SCALAR, "error": SCALAR}],
}
REDUCED_COMMON_SCHEMA = {"schema_version": SCALAR, "dataset": {"name": SCALAR, "citation": SCALAR}, "research": SCALAR}
_TERM = {"kind": SCALAR, "refined": SCALAR, "values": SCALAR, "values_um": SCALAR, "value": SCALAR, "axis": SCALAR}
REDUCED_ATTEMPT_SCHEMA = {
    "schema_version": SCALAR, "snapshot": SCALAR, "case_id": SCALAR, "presentation": SCALAR, "report_md": SCALAR,
    "trace": [{"role": SCALAR, "text": SCALAR, "chars": SCALAR, "seconds": SCALAR, "reasoning": SCALAR, "reasoning_chars": SCALAR,
               "calls": [{"tool": SCALAR, "arguments": FREE}]}],
    "id_legend": [{"harness_id": SCALAR, "candidate_id": SCALAR, "formula": SCALAR, "space_group": SCALAR}],
    "stop_condition": SCALAR, "verdict": SCALAR, "claimed_weight_fractions": NUM_MAP,
    "fit": {"rwp_percent": SCALAR, "gof": SCALAR, "converged": SCALAR, "software": SCALAR},
    "phases": [{"harness_id": SCALAR, "candidate_id": SCALAR, "formula": SCALAR, "space_group": SCALAR, "refined_cell": SCALAR,
                "refined_cell_esd": SCALAR, "cell_refined": SCALAR, "cif_cell": SCALAR, "weight_percent": SCALAR,
                "weight_percent_su": SCALAR, "lines": SCALAR, "line_basis": SCALAR, "line_alignment_deg": SCALAR,
                "atoms": [{"label": SCALAR, "type": SCALAR, "site": SCALAR, "mult": SCALAR, "xyz": SCALAR, "occupancy": SCALAR,
                           "uiso": SCALAR, "refine": SCALAR}],
                "atom_count": SCALAR,
                "histogram_terms": {"extinction": _TERM, "histogram": SCALAR, "hstrain_refined": SCALAR, "le_bail": SCALAR,
                                    "microstrain": _TERM, "preferred_orientation": _TERM, "scale": _TERM, "size": _TERM}}],
    "refinement": {"refined_parameters": SCALAR, "varied": SCALAR, "name": SCALAR, "geometry": SCALAR, "gonio_radius_mm": SCALAR,
                   "instrument": {k: _PARAM for k in ("I(L2)/I(L1)", "Lam", "Lam1", "Lam2", "Polariz.", "SH/L", "U", "V", "W", "X", "Y", "Z", "Zero")},
                   "sample": {k: _PARAM for k in ("Absorption", "DisplaceX", "DisplaceY", "Scale", "Shift", "SurfRoughA", "SurfRoughB", "Transparency")},
                   "background": {"function": SCALAR, "terms": SCALAR, "refined": SCALAR, "peak_terms": SCALAR, "debye_terms": SCALAR},
                   "limits": SCALAR, "full_range": SCALAR, "excluded_regions": SCALAR},
    "metal_atom_percent": NUM_MAP,
    "native": {"two_theta": SCALAR, "observed": SCALAR, "calculated": SCALAR, "background": SCALAR, "phase_curves": SERIES_MAP},
}
# Keys and values that name an expected label, a known truth or control membership. None may occur in
# a reduced entry at any depth (the attempt's own top-level "verdict" is the agent's answer verdict).
REDUCED_FORBIDDEN_KEYS = frozenset({"expected_class", "expected", "expected_label", "expected_labels", "verdict", "variant",
                                    "is_control", "control", "controls", "known_truth", "cohort", "truth", "truth_weights",
                                    "trace_wt_percent", "attempt_key", "placeholder", "dummy", "sample_id", "file", "source_label"})
# Label tokens that may not occur anywhere in a reduced entry's text, also inside a longer string, a
# serialized object or a tool argument (Sol round 2, N3). 0 of the 28 checked attempts hold one.
REDUCED_FORBIDDEN_TOKENS = ("would_sign", "would_not_sign", "right_answer", "missing_phase", "wrong_phase", "false_trace",
                            "expected_class", "expected_label")
AGENT_VERDICTS = frozenset({"definitive", "cannot_determine", None})


def _scalar(value: Any) -> bool:
    if isinstance(value, list):
        return all(_scalar(v) and not isinstance(v, dict) for v in value)
    return value is None or isinstance(value, (str, int, float, bool))


def schema_faults(value: Any, schema: Any, at: str = "") -> list[str]:
    """Paths in `value` that `schema` does not permit. Every object level has an explicit key list."""
    if schema == FREE:
        return []
    if schema == SCALAR:
        return [] if _scalar(value) else [at or "."]
    if schema == SERIES_MAP:
        ok = isinstance(value, dict) and all(isinstance(k, str) and len(k) <= 32 and isinstance(v, list)
                                             and all(x is None or (isinstance(x, (int, float)) and not isinstance(x, bool)) for x in v)
                                             for k, v in value.items())
        return [] if ok else [at or "."]
    if schema == NUM_MAP:
        ok = isinstance(value, dict) and all(isinstance(k, str) and len(k) <= 16 and (v is None or isinstance(v, (int, float)))
                                             for k, v in value.items())
        return [] if ok else [at or "."]
    if isinstance(schema, list):
        if value is None:
            return []
        if not isinstance(value, list):
            return [at or "."]
        return [f for i, v in enumerate(value) for f in schema_faults(v, schema[0], f"{at}[{i}]")]
    if value is None:
        return []
    if not isinstance(value, dict):
        return [at or "."]
    out = []
    for key, sub in value.items():
        path = f"{at}.{key}" if at else key
        out += [path] if key not in schema else schema_faults(sub, schema[key], path)
    return out


def detection_form(text: str) -> str:
    """The form in which label tokens are looked for (Sol round 3, M1): Unicode NFKC, casefold, no
    format characters (zero-width and similar), no Markdown emphasis or code marks (`*`, `_`, backtick).
    For the comparison only; the stored record is never changed."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf" and ch not in "*_`")


_TOKENS_DETECT = tuple(detection_form(t) for t in REDUCED_FORBIDDEN_TOKENS)


def has_label_token(text: str) -> bool:
    form = detection_form(text)
    return any(token in form for token in _TOKENS_DETECT)


def _forbidden(value: Any, at: str, top: bool) -> list[str]:
    found = []
    if isinstance(value, dict):
        for key, sub in value.items():
            path = f"{at}.{key}" if at else key
            if (key in REDUCED_FORBIDDEN_KEYS and not (top and key == "verdict")) or has_label_token(key):
                found.append(path)
            found += _forbidden(sub, path, False)
    elif isinstance(value, list):
        for i, sub in enumerate(value):
            found += _forbidden(sub, f"{at}[{i}]", False)
    elif isinstance(value, str) and has_label_token(value):
        found.append(at)
    return found


def reduced_faults(case: dict | None, common: dict | None, attempt: dict | None) -> list[str]:
    """Every fault of a reduced entry: schema paths, forbidden keys and values, the flags."""
    faults = []
    for name, value, schema in (("case", case, REDUCED_CASE_SCHEMA), ("common", common, REDUCED_COMMON_SCHEMA),
                                ("attempt", attempt, REDUCED_ATTEMPT_SCHEMA)):
        if value is None:
            continue
        faults += [f"{name}.{f}" for f in schema_faults(value, schema)]
        faults += [f"{name}.{f}" for f in _forbidden(value, "", name == "attempt")]
    if case is not None and case.get("presentation") != REDUCED:
        faults.append("case.presentation")
    if common is not None and common.get("research") is not None:
        faults.append("common.research")
    if attempt is not None:
        verdict = attempt.get("verdict")
        if not (verdict is None or isinstance(verdict, str)) or verdict not in AGENT_VERDICTS:
            faults.append("attempt.verdict")
    return faults


def reduced_case_faults(case: dict[str, Any]) -> list[str]:
    """Faults of a case file alone against the reduced form (used by the builders)."""
    return reduced_faults(case, None, None)


def blind_snapshots(environ: dict[str, str] | None = None) -> frozenset[str]:
    value = (os.environ if environ is None else environ).get(BLIND_VAR)
    if not value:
        return frozenset()
    return frozenset(json.loads(Path(value).read_bytes())["blind_snapshots"])


def presentation(root: Path | None, snapshot: str) -> str:
    """The one presentation decision for a snapshot: "reduced" or "full"."""
    if root is None or snapshot in blind_snapshots():
        return "full"
    try:
        attempt = json.loads((root / "attempts" / f"{snapshot}.json").read_bytes())
    except FileNotFoundError:
        return "full"
    return REDUCED if isinstance(attempt, dict) and attempt.get("presentation") == REDUCED else "full"


# The fields of the store brief (snapshot._blind) that a reduced entry keeps. The citation, the
# specimen text, the furnace, the atmosphere, other processing fields and the declared target go.
REDUCED_BRIEF_KEYS = ("case_id", "elements", "precursors", "processing", "instrument_profile",
                      "instrument_profile_confidence", "quantitative_claims", "profile_caveat", "acquisition")
REDUCED_ACQUISITION_KEYS = ("two_theta_unit", "intensity_unit", "wavelength_angstrom", "kalpha2_wavelength_angstrom",
                            "kalpha2_kalpha1_ratio", "intended_wavelength", "instrument", "detector",
                            "common_counting_time_seconds", "scan_mode", "point_count", "two_theta_start", "two_theta_end",
                            "step_deg_derived", "step_note")


def reduce_brief(brief: dict[str, Any]) -> dict[str, Any]:
    out = {k: brief.get(k) for k in REDUCED_BRIEF_KEYS}
    out["precursors"] = [{"formula": p.get("formula"), "mass_g": None} for p in brief.get("precursors") or []]
    out["processing"] = [{"action": "Heating", "temperature_c": p.get("temperature_c"), "duration_min": p.get("duration_min")}
                         for p in brief.get("processing") or [] if p.get("action") == "Heating"]
    out["acquisition"] = {k: (brief.get("acquisition") or {}).get(k) for k in REDUCED_ACQUISITION_KEYS
                          if k in (brief.get("acquisition") or {})}
    out["presentation"] = REDUCED
    return out


def directory(environ: dict[str, str] | None = None) -> Path | None:
    value = (os.environ if environ is None else environ).get(CONTEXT_VAR)
    return Path(value) if value else None


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value).union(*(_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys(v) for v in value))
    return set()


def _read(path: Path) -> tuple[dict[str, Any], str] | None:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ContextError(f"{path.name}: not a JSON object")
    found = _keys(value) & FORBIDDEN_KEYS
    if found:
        raise ContextError(f"{path.name}: holds {sorted(found)}, which the blind view must not show")
    return value, hashlib.sha256(data).hexdigest()


def load(root: Path | None, case_id: str, snapshot: str) -> dict[str, Any]:
    """The context of `snapshot` of case `case_id`. `sha256` names the exact files that were read.
    A reduced snapshot (`presentation`) also returns "presentation": "reduced"; a full one returns
    the same keys as before the reduced form existed."""
    parts: dict[str, Any] = {"common": None, "case": None, "attempt": None}
    digests: dict[str, str] = {}
    shown = presentation(root, snapshot)
    if root is not None:
        def pick(*paths: Path) -> Path:
            return next((p for p in paths[:-1] if p.exists()), paths[-1])
        reduced = shown == REDUCED
        for name, path in (
            ("common", pick(*([root / "common" / f"{case_id}.reduced.json"] if reduced else []),
                            root / "common" / f"{case_id}.json", root / "common.json")),
            ("case", pick(*([root / "cases" / f"{case_id}.reduced.json"] if reduced else []), root / "cases" / f"{case_id}.json")),
            ("attempt", root / "attempts" / f"{snapshot}.json"),
        ):
            read = _read(path)
            if read is not None:
                parts[name], digests[name] = read
    if parts["case"] is not None and parts["case"].get("case_id") != case_id:
        raise ContextError(f"cases/{case_id}.json is for case {parts['case'].get('case_id')!r}")
    if parts["attempt"] is not None and (
        parts["attempt"].get("snapshot") != snapshot or parts["attempt"].get("case_id") != case_id
    ):
        raise ContextError(f"attempts/{snapshot}.json is for another snapshot or case")
    if shown == REDUCED:
        # A reduced entry must not serve the dataset identity that its page hides, nor a label.
        faults = reduced_faults(parts["case"], parts["common"], parts["attempt"])
        if faults:
            raise ContextError(f"the context of {case_id} is not in the reduced form: {faults[:8]}")
        return {"schema_version": "reviewer-context.v1", "case_id": case_id, "snapshot": snapshot, "sha256": digests,
                "presentation": REDUCED, **parts}
    return {"schema_version": "reviewer-context.v1", "case_id": case_id, "snapshot": snapshot, "sha256": digests, **parts}
