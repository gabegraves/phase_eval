"""The v1 routing record (gixrd-run-routing.v1), kept only to verify data-review packets frozen
before the independent panel. v1 asked a second judge to resolve the first judge's answer; its
records never route a run now. Class names match v1 so schemas/gixrd-run-routing.v1.json stays exact."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from . import gixrd_agent as ga
from .assisted_review import Assessment, ModelExecution
from .gixrd_routing import CallKey
from .gixrd_routing_v2 import Route
from .model import Digest, Record, SafeID
from .triage import AssistedDisposition, AssistedPolicy


class GixrdRoutingPolicy(AssistedPolicy):
    """The assisted-review policy shape for GIXRD runs. Any field change is a new version, and
    packets of another version stop counting. The audit rate is an operational sample size, not a
    measured safety threshold."""
    schema_version: Literal['gixrd-routing-policy.v1'] = 'gixrd-routing-policy.v1'
    version: Literal['gixrd-hindsight-local-teacher-v1'] = 'gixrd-hindsight-local-teacher-v1'
    audit_rate: float = 0.10
    audit_seed: str = 'gixrd-routing-v1'
    rules: tuple[str, ...] = (
        'run_queued_or_running:pending', 'run_provider_harness_tool_error_or_interrupted:engineering',
        'unrecognized_run_state:pending', 'no_current_valid_assessment:pending',
        'judge_reported_mechanical:needs_expert', 'local_only:second_judge_pending',
        'teacher_missing_observation:pending', 'teacher_question_novelty_defer_or_disagreement:needs_expert',
        'panel_agrees_fail:needs_expert', 'panel_agrees_pass_and_audit_drawn:audit', 'panel_agrees_pass:model_approved',
        'judges_differ_from_actor_and_each_other', 'audit_key:measurement/run_id')
    calibrated: Literal[False] = False


class Judge(Record):
    """One imported model assessment as it routes. Model output, never an expert label."""
    stage: Literal['local', 'teacher']
    proposal: Digest
    execution: ModelExecution
    assessment: Assessment
    error_calls: tuple[CallKey, ...]  # the calls its earliest_error names
    repair_calls: tuple[CallKey, ...]  # the calls its observed_repair names


class RoutingRecord(Record):
    """Where one exact run version waits, and the machine evidence that put it there."""
    schema_version: Literal['gixrd-run-routing.v1'] = 'gixrd-run-routing.v1'
    measurement: Digest
    run_id: Annotated[str, Field(pattern=ga.RUN_ID.pattern)]
    run_sha256: Digest
    run_status: str
    policy: GixrdRoutingPolicy
    policy_sha256: Digest
    route: Route
    reason_code: SafeID
    reason: str
    packet: Digest | None  # the current local packet the judges answered
    disposition: AssistedDisposition | None
    judges: tuple[Judge, ...]
    flagged_calls: tuple[CallKey, ...]
    audit_invited: bool  # the stored draw; it routes only a model-approved run
    stale_packets: int = Field(ge=0)  # packets of an earlier run, harness, prompt or policy version, not used
    invalid: str | None  # why a current assessment failed its checks
    calibrated: Literal[False] = False
    scientific_acceptance: Literal[False] = False
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False
