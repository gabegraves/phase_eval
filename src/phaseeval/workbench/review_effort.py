"""Active review minutes for each assigned PXRD case of one reviewer, read from a store copy.

Run: PYTHONPATH=src python -m phaseeval.workbench.review_effort --store S --reviewer R --blind-set B OUT.json

- An assigned case is one entry of the reviewer's queue (queues/<reviewer>.json). Each assigned
  case counts, labeled or not, so unfinished cases, failures and manual completions stay in the
  totals and the mean is over all assigned cases.
- Active time is the browser estimate of review_sessions (foreground-idle-v1: the page visible
  and focused, 120 s idle limit). For each case it is the sum over the reviewer's sessions of the
  case, one latest cumulative value per review_id, never a sum of the copies on records.
- Segments (review_sessions.ReviewSegments) give the pauses and resumes. Time counted before a page sent
  segments is reported as unsegmented.
- The timing copy on the latest sign-off is the value at the time of the save. It never changes.
- Corrections: sign-offs that correct the AI grade (ai_review.action) and revisions of a sign-off.
  Expert actions: attempts under the case's root that the reviewer executed (refits, edits).
- Known-truth control membership (review-cohorts/known-truth.v1.json) is reported only after the
  reviewer has labeled each control. Before that, the entries after the blind set are one group.
- The script only reads. It refuses an output path inside the store and never replaces a file.

The counting moved to detrix_platform.review.review_effort (detrix_xrd Slice 2B). This module binds PhaseEval's
sign-off record and the pxrd session kind and keeps the command.
"""

from __future__ import annotations

from pathlib import Path

from detrix_platform.review import review_effort as _core

from . import review_sessions  # noqa: F401  registers PhaseEval's session kinds
from .labels import SignOff

SCHEMA = _core.SCHEMA
LIMITS = _core.LIMITS


def report(store: Path, reviewer: str, blind_set: Path) -> dict:
    return _core.report(store, reviewer, blind_set, read_signoff=SignOff.model_validate_json, kind="pxrd")


def main() -> None:
    _core.main(read_signoff=SignOff.model_validate_json, kind="pxrd")


if __name__ == "__main__":
    main()
