"""Keep committed review controls separate from agent-expert calibration.

The store has membership and a commitment hash only. Expected labels stay outside it.
No route returns this record to a reviewer.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from detrix_platform.review.control_reviews import (  # noqa: F401  re-export existing PhaseEval names
    INDEX,
    ControlCohort,
    commit_cohort,
    read_cohort,
)


def cohort(labels) -> ControlCohort | None:
    return read_cohort(labels._root)


def snapshots(labels) -> frozenset[str]:
    found = cohort(labels)
    return frozenset(found.snapshots) if found else frozenset()


def commit(labels, record: ControlCohort) -> None:
    """Record the fixed hash before publishing any control in a queue."""
    for digest in record.snapshots:
        if labels._snapshot(digest).kind != "agent_answer":
            raise ValueError("A control needs an agent-answer snapshot")
    commit_cohort(labels._root, record)


def complete(labels) -> bool:
    found = cohort(labels)
    if found is None:
        return False
    return all(any(s.rater.principal_id == found.reviewer for s in labels.review_records(d)[0])
               for d in found.snapshots)


def wilson(correct: int, total: int) -> tuple[float, float] | None:
    if not total:
        return None
    z = 1.959963984540054
    proportion = correct / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    return center - radius, center + radius


def report(labels, expected_path: Path) -> dict:
    """Local report only. Never mount expected_path in a reviewer service."""
    found = cohort(labels)
    if found is None:
        raise ValueError("No committed review controls exist")
    if expected_path.resolve().is_relative_to(labels._root.resolve()):
        raise ValueError("Keep expected labels outside the review store")
    raw = expected_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != found.expected_labels_sha256:
        raise ValueError("Expected labels do not match the commitment")
    expected = json.loads(raw)
    rows = expected["cases"]
    if {r["snapshot"] for r in rows} != set(found.snapshots) or len(rows) != len(found.snapshots):
        raise ValueError("Expected labels do not match the review cohort")
    observed = []
    for row in rows:
        signs = [s for s in labels.review_records(row["snapshot"])[0] if s.rater.principal_id == found.reviewer]
        if signs and labels.allows(found.reviewer, "internal_evaluation"):
            sign = max(signs, key=lambda s: s.created_at_utc)
            # v1 rows name a "variant"; v2 rows (control_import) name an "expected_class" and a case.
            variant = row.get("variant", row.get("expected_class"))
            observed.append({"snapshot": row["snapshot"], "case_id": row.get("case_id"), "expected": row["verdict"],
                             "observed": sign.verdict, "correct": sign.verdict == row["verdict"],
                             "variant": "missing" if variant == "missing_phase" else variant,
                             "trace_wt_percent": row.get("trace_wt_percent"), "reason": sign.comment})
    all_saved = len(observed) == len(rows)
    correct = sum(r["correct"] for r in observed)
    detected = [r["trace_wt_percent"] for r in observed
                if r["correct"] and r["variant"] == "missing" and r["trace_wt_percent"] is not None]
    # ponytail: A failed phase-list label establishes rejection, not which trace phase the reviewer detected.
    return {"schema_version": "known-truth-report.v1", "total": len(rows), "saved": len(observed),
            "complete": all_saved, "correct": correct if all_saved else None,
            "accuracy": correct / len(rows) if all_saved else None,
            "wilson_95": wilson(correct, len(rows)) if all_saved else None,
            "weakest_correctly_rejected_trace_wt_percent": min(detected) if detected and all_saved else None,
            "weakest_detected_trace_wt_percent": None,
            # Two attempts on one control sample are not independent: report the samples beside the attempts.
            "samples": len({r.get("case_id") for r in rows}) if all(r.get("case_id") for r in rows) else None,
            "interpretation": "Generated scans are cleaner than measured scans. Accuracy is an upper bound. "
                              "Attempts on the same sample are not independent; the interval treats them as independent. "
                              "Check the saved reasons before attributing rejection to trace detection. "
                              "One response per trace level does not establish a detection limit.",
            "cases": observed if all_saved else []}
