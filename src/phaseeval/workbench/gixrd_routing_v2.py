"""The v2 routing record (gixrd-run-routing.v2), kept only to verify data-review packets frozen
before the recorded-step checks (route policy v3). Its routes had no step checks, and an owner-stopped
run could reach the judge panel. Its records never route a run now. The class name matches v2 so
schemas/gixrd-run-routing.v2.json stays exact; the panel policy, judge and execution types are the
current ones, which v3 keeps unchanged."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from . import gixrd_agent as ga
from .gixrd_routing import CallKey, GixrdRoutingPolicy, Judge
from .model import Digest, Record, SafeID

Route = Literal['needs_expert', 'audit', 'pending', 'engineering', 'model_approved']  # the v1 and v2 routes


class RoutingRecord(Record):
    """Where one exact run version waits, and the machine evidence that put it there."""
    schema_version: Literal['gixrd-run-routing.v2'] = 'gixrd-run-routing.v2'
    measurement: Digest
    run_id: Annotated[str, Field(pattern=ga.RUN_ID.pattern)]
    run_sha256: Digest
    run_status: str
    policy: GixrdRoutingPolicy
    policy_sha256: Digest
    route: Route
    reason_code: SafeID
    reason: str
    packet: Digest | None  # the current packet the judges answered
    judges: tuple[Judge, ...]  # every stored answer, also while the panel is incomplete
    missing_judges: tuple[SafeID, ...]  # panel slots without a stored answer
    flagged_calls: tuple[CallKey, ...]
    audit_invited: bool  # the stored draw; it routes only a model-approved run
    stale_packets: int = Field(ge=0)  # packets of an earlier run, harness, prompt or policy version, not used
    invalid: str | None  # why a current assessment failed its checks
    calibrated: Literal[False] = False
    scientific_acceptance: Literal[False] = False
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False
