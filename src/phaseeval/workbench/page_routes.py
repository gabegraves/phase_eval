"""The workbench page and the review data it reads (U4, R12, R32, plan KTD4 and KTD12).

Target path: src/phaseeval/workbench/page_routes.py (public). W3 view.

- GET /workbench and /workbench/assets/{name} serve the page's static files. They carry no
  data, so they need no token; every /api route here requires bearer authentication (R29).
- GET /api/attempts/queue lists this rater's snapshot digests in review order. The queue file
  is written by scripts/workbench/build_queue.py and names no run.
- GET /api/attempts/snapshots/{digest}/review is snapshot.blind_payload.
- GET /api/attempts/{digest}/review is snapshot.attempt_payload: the same blind shape for an
  attempt that is not a snapshot, such as a rater's own refit child beside its parent (D10).
  Both review routes read through the rater projection (labels.ExposureLedger.admits, CR-07).
- GET /api/attempts/snapshots/{digest}/trace/{call_index} is snapshot.trace_call: one call of the
  blind trace in full, with the executor's own output when the run kept it; the review's gate.
- GET /api/attempts/snapshots/{digest}/revealed is snapshot.revealed_payload: 403 until the
  label store holds this rater's sign-off on the snapshot's root.
- GET /api/attempts/snapshots/{digest}/files.zip is snapshot.analysis_files: the same gate; the
  pattern, CIFs and the cited fit's BGMN files for the rater's records (AXA-43zwk.18).

Queue layout under the WorkbenchStore root: queues/<principal>.json, one review-queue.v1 file
per rater, replaced whole by the queue builder.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, RedirectResponse
from pydantic import Field

from phaseeval.api.auth import AuthorizationError
from phaseeval.api.routes.attempts import Authenticated, Store

from . import agent_labels, reviewer_context, snapshot
from .label_routes import Labels
from .model import Digest, Record, SafeID
from .store import CustodyError, WorkbenchStore

ASSETS = Path(__file__).resolve().parents[1] / "api" / "assets"
PAGE_ASSETS = {"workbench.js": "text/javascript", "gixrd.js": "text/javascript", "gixrd-calibration.js": "text/javascript", "user-session.js": "text/javascript", "reviewer-context.js": "text/javascript", "workbench.css": "text/css", "phaseeval-mark.svg": "image/svg+xml"}

router = APIRouter(tags=["workbench"])


class ReviewQueue(Record):
    schema_version: Literal["review-queue.v1"] = "review-queue.v1"
    principal_id: SafeID
    snapshots: tuple[Digest, ...] = Field(default=())


def queue_path(store: WorkbenchStore, principal_id: str) -> Path:
    return store.root / "queues" / f"{principal_id}.json"


def call_workbench[R](function: Callable[..., R], /, *args: Any) -> R:
    try:
        return function(*args)
    except (AuthorizationError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc) or "refused") from exc
    except (FileNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail="snapshot not found") from exc
    except (CustodyError, snapshot.SnapshotError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/workbench", include_in_schema=False)
def get_page(request: Request) -> Response:
    frontend = os.environ.get('PHASEEVAL_GIWAXS_FRONTEND')
    if frontend:
        from urllib.parse import urlencode, urlsplit
        target = urlsplit(frontend)
        if (target.scheme != 'http' or target.hostname not in {'127.0.0.1', 'localhost'}
                or target.username or target.password or target.path not in {'', '/'}
                or target.query or target.fragment):
            raise HTTPException(503, 'GIWAXS review address is not configured correctly')
        query = dict(request.query_params)
        query['kind'] = 'giwaxs'
        return RedirectResponse(frontend.rstrip('/') + '/workbench?' + urlencode(query),
                                headers={'Cache-Control': 'no-store'})
    return FileResponse(ASSETS / "workbench.html", media_type="text/html", headers={"Cache-Control": "no-cache"})


@router.get("/", include_in_schema=False)
def open_review() -> RedirectResponse:
    return RedirectResponse("/workbench")


@router.get("/workbench/assets/{name}", include_in_schema=False)
def get_page_asset(name: str) -> FileResponse:
    if name not in PAGE_ASSETS:
        raise HTTPException(status_code=404, detail="no such asset")
    return FileResponse(ASSETS / name, media_type=PAGE_ASSETS[name], headers={"Cache-Control": "no-cache"})


QUEUE_TEXT_CHARS = 64  # a formula or precursor name in a queue row
QUEUE_LIST_ITEMS = 12


def _queue_names(values: Any) -> list[str]:
    """Short display strings for a queue row; anything that is not a short string is dropped."""
    return [v.strip()[:QUEUE_TEXT_CHARS] for v in values if isinstance(v, str) and v.strip()][:QUEUE_LIST_ITEMS]


def _queue_metadata(snap: snapshot.AnalysisSnapshot) -> dict[str, Any]:
    """What the rater's own blind payload already shows about a snapshot, read from the frozen
    snapshot record alone: no curve, manifest, run identity, reference or other rater's record.
    A reference snapshot's phases are its reference answer, so no phase list leaves for one."""
    heights = [p.height_percent for p in snap.residual_peaks if math.isfinite(p.height_percent)]
    phases = (_queue_names(p.formula or p.phase_id for p in snap.phases)
              if snap.kind in ("agent_answer", "expert_correction") else [])
    return {
        "precursors": _queue_names(snap.chemistry.precursors) if snap.chemistry else [],
        "phases": phases,
        "answered": bool(snap.answered),
        "residual_peaks": len(heights),
        "residual_max_pct": round(max(heights), 2) if heights else None,
    }


@router.get("/api/attempts/queue")
def get_queue(
    store: Store, labels: Labels, principal: Authenticated, blind_only: bool = False
) -> dict[str, Any]:
    """This rater's snapshots in review order: digest, case and kind, what the blind payload
    shows of the sample and answer, and this rater's own review status. Nothing about the run.
    outcome_signed is this rater's sign-off on this snapshot (labels.own_signoff), not on the
    pattern; method_verdict is this rater's latest trajectory review of it.
    Pass blind_only=1 to restrict the returned list to the configured blind control set
    without modifying the stored queue file."""
    path = queue_path(store, principal.principal_id)
    if path.is_symlink() or not path.is_file():
        return {"items": []}
    queue = ReviewQueue.model_validate(json.loads(path.read_bytes()))
    blind = call_workbench(agent_labels.blind_snapshots)
    # ponytail: Order the queue only. Direct-link blocking requires shared access checks across review routes.
    ordered = (
        [digest for digest in queue.snapshots if digest in blind]
        if blind_only
        else sorted(queue.snapshots, key=lambda digest: digest not in blind)
    )
    items = []
    for digest in ordered:
        snap = call_workbench(labels.snapshot, principal, digest)
        reviews = call_workbench(labels.own_trajectory_reviews, principal, digest)
        signed = call_workbench(labels.own_signoff, principal, digest)
        items.append({"digest": digest, "case_id": snap.case_id, "kind": snap.kind,
                      "method_verdict": reviews[-1].verdict if reviews else None,
                      "outcome_signed": signed is not None, **_queue_metadata(snap)})
    return {"items": items}


@router.get("/api/attempts/snapshots/{digest:hex64}/review")
def get_review(
    digest: str, store: Store, labels: Labels, principal: Authenticated
) -> dict[str, Any]:
    return call_workbench(snapshot.blind_payload, store, labels, principal, digest)


@router.get("/api/attempts/snapshots/{digest:hex64}/context")
def get_reviewer_context(digest: str, labels: Labels, principal: Authenticated) -> dict[str, Any]:
    """Sample history, literature background, reference lines and the attempt's own report
    (reviewer_context). No grade and no reference answer; readable before sign-off."""
    found = call_workbench(labels.snapshot, principal, digest)
    return call_workbench(reviewer_context.load, reviewer_context.directory(), found.case_id, digest)


@router.get("/api/attempts/snapshots/{digest:hex64}/refits")
def get_own_refits(digest: str, store: Store, labels: Labels, principal: Authenticated):
    found = call_workbench(labels.snapshot, principal, digest)
    rows = []
    for child, attempt in store.walk(found.root):
        if (attempt.kind != 'child' or attempt.actor.principal_id != principal.principal_id
                or attempt.action.verb != 'refine'):
            continue
        path = call_workbench(store.lineage, principal, child)
        origins = [i for i, (key, _) in enumerate(path) if key == found.origin]
        if not origins:
            continue
        changes = [a for _, a in path[origins[0]+1:] if a.action.verb in ('add_phases', 'remove_phases')]
        parent = path[-2][1].parent if getattr(path[-2][1], 'action', None) and path[-2][1].action.verb in ('add_phases', 'remove_phases') else attempt.parent
        comparisons = [a.model_dump(mode='json') for target in (child, parent) for a in store.annotations(target)
                       if a.kind in ('note', 'preference') and a.author.principal_id == principal.principal_id
                       and (a.kind == 'note' and target == child or a.kind == 'preference' and child in (a.chosen, a.rejected))]
        result = getattr(attempt.outcome, 'result', None)
        completed = attempt.outcome.status == 'completed' and not attempt.outcome.contamination and result is not None and result.final is not None
        rows.append({'digest': child, 'status': 'done' if completed else 'failed',
                     'error': '' if completed else ('withheld by custody scan' if getattr(attempt.outcome, 'contamination', None)
                         else getattr(result, 'failure_reason', None) or getattr(attempt.outcome, 'detail', None) or attempt.outcome.status),
                     'edit': changes[-1].action.model_dump() if changes else {'verb':'refine','candidates':[]},
                     'rationale': changes[-1].rationale if changes else attempt.rationale,
                     'elapsed': getattr(attempt.outcome, 'elapsed_seconds', None),
                     'parent': parent, 'recipe': attempt.action.recipe,
                     'controls': attempt.action.controls.model_dump(mode='json') if attempt.action.controls else None,
                     'comparisons': comparisons})
    return {'items': rows}


@router.get("/api/attempts/snapshots/{digest:hex64}/recorded-fits/{label}")
def get_recorded_fit(
    digest: str, label: str, store: Store, labels: Labels, principal: Authenticated
) -> dict[str, Any]:
    return call_workbench(snapshot.recorded_fit_payload, store, labels, principal, digest, label)


@router.get('/api/attempts/snapshots/{digest:hex64}/corrections.json')
def get_correction_record(digest: str, store: Store, labels: Labels, principal: Authenticated):
    """Own correction provenance and blind evidence, without opening reference-bearing views."""
    rows = get_own_refits(digest, store, labels, principal)['items']
    for row in rows:
        attempt = call_workbench(store.lineage, principal, row['digest'])[-1][1]
        row['action'] = attempt.action.model_dump(mode='json')
        row['outcome'] = ({'status': 'withheld'} if getattr(attempt.outcome, 'contamination', None)
                          else attempt.outcome.model_dump(mode='json'))
    payload = {'schema_version': 'pxrd-correction-review.v1', 'snapshot': digest,
               'original_review': call_workbench(snapshot.blind_payload, store, labels, principal, digest),
               'corrections': rows, 'training_approved': False,
               'qualification': 'Review material. Calculation completion and preference do not establish scientific correctness.'}
    return Response(json.dumps(payload, indent=2, allow_nan=False), media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="pxrd-corrections-{digest[:12]}.json"'})


@router.get("/api/attempts/snapshots/{digest:hex64}/trace/{call_index}")
def get_trace_call(
    digest: str, call_index: int, store: Store, labels: Labels, principal: Authenticated
) -> dict[str, Any]:
    return call_workbench(snapshot.trace_call, store, labels, principal, digest, call_index)


@router.get("/api/attempts/{digest:hex64}/review")
def get_attempt_review(digest: str, store: Store, principal: Authenticated) -> dict[str, Any]:
    """D10: the blind payload of an attempt that is not a snapshot, e.g. a refit child."""
    return call_workbench(snapshot.attempt_payload, store, principal, digest)


@router.get("/api/attempts/snapshots/{digest:hex64}/files.zip")
def get_analysis_files(digest: str, store: Store, labels: Labels, principal: Authenticated) -> Response:
    """snapshot.analysis_files: 403 until this rater signed off, as /revealed."""
    data = call_workbench(snapshot.analysis_files, store, labels, principal, digest)
    name = f"phaseeval-{digest[:12]}.zip"
    return Response(content=data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/api/attempts/snapshots/{digest:hex64}/revealed")
def get_revealed(
    digest: str, store: Store, labels: Labels, principal: Authenticated
) -> dict[str, Any]:
    return call_workbench(snapshot.revealed_payload, store, labels, principal, digest)
