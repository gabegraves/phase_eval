"""Active review minutes for each assigned case of one reviewer, read from a store copy.

Moved from phaseeval.workbench.review_effort (base 8e4534e6). The domain passes the parser of its
sign-off records (read_signoff) and the session kind; the counting rules are unchanged. PhaseEval
keeps the command: python -m phaseeval.workbench.review_effort --store S --reviewer R --blind-set B OUT.json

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
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import review_sessions

# Parses one sign-off file's bytes. The result needs snapshot, rater.principal_id, verdict,
# ai_review (action, owner_saw_ai_grade) and timing (active_seconds), as PhaseEval's SignOff has.
ReadSignoff = Callable[[bytes], Any]

SCHEMA = "pxrd-review-effort.v1"
LIMITS = (
    ("Browser-reported activity while the page is visible and focused, with a 120 s idle limit. Work outside "
     "the browser is not counted. It is not verified labor."),
    ("A difference between the blind group and the checked group does not isolate the effect of AI advice: "
     "the groups hold different specimens and classes."),
    "Known-truth controls are generated scans. Their review time is not a time for measured scans.",
)


def _json(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _signoffs(directory: Path, read_signoff: ReadSignoff) -> list[Any]:
    """The sign-offs of one root, oldest first. Each file name ends in the sha256 of its bytes."""
    found = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        data = (directory / name).read_bytes()
        if name.startswith(".") or not name.endswith(f"-{hashlib.sha256(data).hexdigest()}.json"):
            raise ValueError(f"unexpected sign-off file {name}")
        found.append(read_signoff(data))
    return found


def _descendants(store: Path, root: str) -> list[str]:
    found, todo = [], [root]
    while todo:
        directory = store / "children" / todo.pop()
        if os.path.isdir(directory):
            kids = sorted(n for n in os.listdir(directory) if not n.startswith("."))
            found.extend(kids)
            todo.extend(kids)
    return found


def _expert_actions(store: Path, root: str, reviewer: str) -> int:
    count = 0
    for digest in _descendants(store, root):
        path = store / "attempts" / digest / "attempt.json"
        if path.is_file():
            actor = _json(path).get("actor") or {}
            count += actor.get("kind") == "human" and actor.get("principal_id") == reviewer
    return count


def _case(store: Path, reviewer: str, snapshot: str, sessions: list[review_sessions.ReviewSession],
          read_signoff: ReadSignoff, kind: str) -> dict:
    root = _json(store / "snapshots" / f"{snapshot}.json")["root"]
    mine = [s for s in _signoffs(store / "signoffs" / root, read_signoff)
            if s.snapshot == snapshot and s.rater.principal_id == reviewer]
    latest = mine[-1] if mine else None
    own = [s for s in sessions if s.timing.snapshot == snapshot]
    active = sum(s.timing.active_seconds for s in own)
    parts = [review_sessions.segments(store, kind, reviewer, s.timing.review_id) for s in own]
    segmented = sum(seg.seconds for found in parts for seg in found)
    review = latest.ai_review if latest else None
    return {
        "snapshot": snapshot,
        "labeled": latest is not None,
        "verdict": latest.verdict if latest else None,
        "revisions": max(len(mine) - 1, 0),
        "ai_action": review.action if review else None,
        "owner_saw_ai_grade": review.owner_saw_ai_grade if review else None,
        "label_copy_active_seconds": latest.timing.active_seconds if latest and latest.timing else None,
        "active_seconds": round(active, 3),
        "sessions": len(own),
        "segments": sum(len(found) for found in parts),
        "pauses": sum(max(len(found) - 1, 0) for found in parts),
        "unsegmented_seconds": round(max(active - segmented, 0.0), 3),
        "expert_actions": _expert_actions(store, root, reviewer),
    }


def _totals(rows: list[dict]) -> dict:
    assigned = len(rows)
    active = sum(r["active_seconds"] for r in rows)
    return {
        "assigned": assigned,
        "labeled": sum(r["labeled"] for r in rows),
        "not_labeled": sum(not r["labeled"] for r in rows),
        "active_minutes": round(active / 60, 3),
        "mean_active_minutes_per_assigned_case": round(active / 60 / assigned, 3) if assigned else None,
        "corrections_of_ai_grade": sum(r["ai_action"] == "correct" for r in rows),
        "confirmations_of_ai_grade": sum(r["ai_action"] == "confirm" for r in rows),
        "revisions": sum(r["revisions"] for r in rows),
        "expert_actions": sum(r["expert_actions"] for r in rows),
        "unsegmented_minutes": round(sum(r["unsegmented_seconds"] for r in rows) / 60, 3),
        "pauses": sum(r["pauses"] for r in rows),
    }


def report(store: Path, reviewer: str, blind_set: Path, *, read_signoff: ReadSignoff, kind: str = "pxrd") -> dict:
    queue = _json(store / "queues" / f"{reviewer}.json")["snapshots"]
    blind = set(_json(blind_set)["blind_snapshots"])
    cohort_path = store / "review-cohorts" / "known-truth.v1.json"
    controls = set(_json(cohort_path)["snapshots"]) if cohort_path.is_file() else set()
    sessions = list(review_sessions.sessions(store, kind, reviewer))
    rows = [_case(store, reviewer, s, sessions, read_signoff, kind) for s in queue]
    controls_done = all(r["labeled"] for r in rows if r["snapshot"] in controls)
    for r in rows:
        if r["snapshot"] in blind:
            r["group"] = "blind"
        elif not controls_done:
            r["group"] = "after_blind"
        else:
            r["group"] = "control" if r["snapshot"] in controls else "checked"
    groups = sorted({r["group"] for r in rows})
    return {
        "schema_version": SCHEMA,
        "reviewer": reviewer,
        "blind_set_sha256": hashlib.sha256(blind_set.read_bytes()).hexdigest(),
        "timing_method": "foreground-idle-v1",
        "idle_limit_seconds": 120,
        "controls_revealed": bool(controls) and controls_done,
        "complete": all(r["labeled"] for r in rows),
        "per_case": rows,
        "totals": {"all": _totals(rows), **{g: _totals([r for r in rows if r["group"] == g]) for g in groups}},
        "limits": list(LIMITS),
    }


def main(argv: Sequence[str] | None = None, *, read_signoff: ReadSignoff, kind: str = "pxrd") -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--blind-set", type=Path, required=True)
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    store = args.store.resolve(strict=True)
    if args.out.resolve().is_relative_to(store):
        parser.error("Write the report outside the store")
    data = json.dumps(report(store, args.reviewer, args.blind_set.resolve(strict=True), read_signoff=read_signoff,
                             kind=kind), indent=1, sort_keys=True)
    with args.out.open("x") as stream:  # never replace a report
        stream.write(data + "\n")
