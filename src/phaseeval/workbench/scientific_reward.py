"""Expert-reviewed SFT scoring over a validated private PhaseEval export.

Unlike phaseeval.reward_profile (diagnostic only), this emits a versioned reward table.
It does not authorize training. Model-judge rewards and GRPO are deliberately unavailable
until accepted calibration, actor-family coverage and per-step drift review exist.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field

from .exports import DatasetManifest, EpisodeRecord, dataset_json_schemas, validate_dataset
from .labels import GUIDANCE_VERSION, RUBRIC_VERSION, Label
from .model import Digest, ImportedRunResult, ImportedSubmitted, ImportRun, Record, SafeID
from .qualification import item_consensus, record_sha256
from .snapshot import AnalysisSnapshot

ITEMS = ("phase_supported", "phase_plausible", "amounts_defensible", "fit_supports_conclusion")


class ScientificRewardPolicy(Record):
    schema_version: Literal["scientific-sft-policy.v1"] = "scientific-sft-policy.v1"
    version: SafeID
    intended_claim: Literal["phase_identification", "full_analysis"]
    justification: str = Field(min_length=1)
    expert_min_raters: int = Field(gt=0, strict=True)
    count_owner_as_expert: bool = Field(default=False, strict=True)
    rubric_version: Literal["agentxrd-rubric-v1"] = RUBRIC_VERSION
    guidance_version: Literal["agentxrd-guidance-v1"] = GUIDANCE_VERSION
    label_source: Literal["counted_expert_only"] = "counted_expert_only"
    intended_use: Literal["sft_target"] = "sft_target"



ReasonCode = Literal["original_attempt_not_exported", "data_use_unreviewed", "data_use_ineligible",
                     "original_answer_missing", "snapshot_missing", "completeness_unmeasured",
                     "unexplained_residual", "non_rietveld_quantities", "answer_fit_quantity_conflict",
                     "no_phase_bearing_answer", "expert_review_incomplete", "candidate_identity_unresolved", "import_content_unbound"]


class ImportBinding(Record):
    job_name: SafeID
    task_sha256: Digest
    analysis_sha256: Digest


class ScientificRewardRow(Record):
    episode_id: SafeID
    source_row_sha256: Digest
    attempt_digest: Digest | None
    snapshot_sha256: Digest | None
    import_binding: ImportBinding | None
    status: Literal["scored", "review_needed", "excluded"]
    scientific_reward: float | None = Field(allow_inf_nan=False)
    components: dict[str, Literal["accepted", "contradicted", "review_needed"]]
    reason_codes: tuple[ReasonCode, ...]


class ScientificRewardTable(Record):
    schema_version: Literal["scientific-sft-table.v1"] = "scientific-sft-table.v1"
    intended_use: Literal["sft_target"] = "sft_target"
    phaseeval_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    policy: ScientificRewardPolicy
    policy_sha256: Digest
    dataset_manifest_sha256: Digest
    label_ledger_sha256: Digest
    training_authorized: Literal[False] = False
    rows: tuple[ScientificRewardRow, ...]

def row_sha(row: dict) -> str:
    return hashlib.sha256((json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()).hexdigest()


def assess(snapshot: AnalysisSnapshot, digest: str, labels: tuple[Label, ...],
           policy: ScientificRewardPolicy, *, reports_amounts: bool = False) -> dict:
    """Conjunction of counted blind judgments. No fit statistic or reference agreement buys credit."""
    required = set(ITEMS) - ({"amounts_defensible"} if policy.intended_claim == "phase_identification" else set())
    humans = [l for l in labels if l.snapshot == digest and l.exposure == "blind"
              and l.rubric_version == policy.rubric_version and l.guidance_version == policy.guidance_version
              and (l.rater.kind == "expert" or (policy.count_owner_as_expert and l.rater.kind == "owner"))]
    consensus = item_consensus(humans, policy.expert_min_raters)
    components = {}
    for item in sorted(required):
        targets = [p.phase_id for p in snapshot.phases] if item in ("phase_supported", "phase_plausible") else [None]
        answers = [consensus.get((digest, item, phase)) for phase in targets]
        values = [a.consensus if a is not None else "unknown" for a in answers]
        components[item] = "contradicted" if "no" in values else (
            "accepted" if values and set(values) == {"yes"} else "review_needed")
    incomplete_judgments = "review_needed" in components.values()
    reasons = []
    if any(p.formula is None for p in snapshot.phases):
        components["phase_supported"] = "review_needed"
        reasons.append("candidate_identity_unresolved")
    checks = {c.code: c for c in snapshot.checks}
    k2 = checks.get("K2")
    if k2 is None or k2.status == "not_computable":
        components["fit_supports_conclusion"] = "review_needed"
        reasons.append("completeness_unmeasured")
    elif k2.status == "flag":
        # A qualified expert may explicitly support an unresolved alternative. A bare flag
        # or an uncalibrated model cannot supply that judgment.
        if components["fit_supports_conclusion"] != "accepted":
            components["fit_supports_conclusion"] = "contradicted"
            reasons.append("unexplained_residual")
    # SFT imitates reported quantities even when the profile claims identification only.
    if "amounts_defensible" in required or reports_amounts or (checks.get("K5") and checks["K5"].status == "flag"):
        if snapshot.stage != "rietveld":
            components["quantity_consistency"] = "contradicted"
            reasons.append("non_rietveld_quantities")
        if checks.get("K5") and checks["K5"].status == "flag":
            components["quantity_consistency"] = "contradicted"
            reasons.append("answer_fit_quantity_conflict")
    # No phase-bearing answer cannot become success by vacuous truth. Abstention belongs to
    # the independent deterministic verdict until a separately reviewed SFT example exists.
    if not snapshot.answered or not snapshot.phases:
        reasons.append("no_phase_bearing_answer")
    unknown = incomplete_judgments or "review_needed" in components.values() or not snapshot.answered or not snapshot.phases
    value = None if unknown else (-1.0 if "contradicted" in components.values() else 1.0)
    if unknown:
        reasons.append("expert_review_incomplete")
    return {"status": "review_needed" if unknown else "scored", "scientific_reward": value,
            "components": components, "reason_codes": reasons}


def score_export(directory: Path, policy: ScientificRewardPolicy, source_rows: list[dict],
                 phaseeval_commit: str) -> dict:
    """Every source row is retained; only the original imported answer may label its trajectory."""
    problems = validate_dataset(directory, dataset_json_schemas())
    if problems:
        raise ValueError("invalid PhaseEval export: " + "; ".join(problems[:5]))
    manifest_bytes = (directory / "manifest.json").read_bytes()
    manifest = DatasetManifest.model_validate_json(manifest_bytes)
    if manifest.scope != "private" or manifest.export_use != "training":
        raise ValueError("requires a private training-permitted Dataset export")

    def rows(name, model):
        return tuple(model.model_validate_json(line) for line in (directory / name).read_bytes().splitlines())

    episodes = rows("episodes.jsonl", EpisodeRecord)
    snapshots = {}
    for line in (directory / "snapshots.jsonl").read_bytes().splitlines():
        raw = json.loads(line)
        s = AnalysisSnapshot.model_validate(raw)
        if s.kind != "agent_answer":
            continue
        if s.origin in snapshots:
            raise ValueError("duplicate snapshot origin")
        snapshots[s.origin] = (s, row_sha(raw))
    labels = rows("labels.expert.jsonl", Label)
    # Descendant corrections cannot label the original actor trajectory. Multiple exported
    # paths through an import do not create independent observations.
    imports = {}
    for ep in episodes:
        for step in ep.steps:
            action = step.attempt.action
            if isinstance(action, ImportRun) and action.external_source is None:
                imports.setdefault(action.harbor.trial_id, []).append((ep, step))
    seen, results = set(), []
    for source in source_rows:
        eid = source.get("episode_id")
        if not isinstance(eid, str) or not eid or eid in seen:
            raise ValueError("missing or duplicate source episode_id")
        seen.add(eid)
        candidates = imports.get(eid, [])
        origins = {step.digest for _, step in candidates}
        if len(origins) > 1:
            raise ValueError(f"ambiguous episode to AttemptRef join: {eid}")
        direct = [(ep, step) for ep, step in candidates if ep.leaf == step.digest]
        if len(direct) > 1:
            raise ValueError(f"duplicate episode join: {eid}")
        result = {"episode_id": eid, "source_row_sha256": row_sha(source),
                  "attempt_digest": next(iter(origins), None), "snapshot_sha256": None, "import_binding": None,
                  "status": "review_needed", "scientific_reward": None, "components": {},
                  "reason_codes": ["original_attempt_not_exported"]}
        if direct:
            ep, step = direct[0]
            imported = getattr(step.attempt.outcome, "result", None)
            binding = None
            if isinstance(imported, ImportedRunResult) and isinstance(imported.end, ImportedSubmitted) and imported.end.answer_sha256:
                harbor = step.attempt.action.harbor
                binding = {"job_name": harbor.job_name, "task_sha256": harbor.task_sha256,
                           "analysis_sha256": imported.end.answer_sha256}
                result["import_binding"] = binding
            decisions = [d for d in ep.eligibility if d.use == "sft_target" and d.dataset_version == manifest.dataset_version]
            if len(decisions) != 1 or decisions[0].status == "unreviewed":
                result["reason_codes"] = ["data_use_unreviewed"]
            elif decisions[0].status == "ineligible":
                result.update(status="excluded", reason_codes=["data_use_ineligible"])
            elif getattr(ep.status, "answer_at", None) != step.digest:
                result["reason_codes"] = ["original_answer_missing"]
            elif binding is None:
                result["reason_codes"] = ["import_content_unbound"]
            elif step.digest not in snapshots:
                result["reason_codes"] = ["snapshot_missing"]
            else:
                snapshot, digest = snapshots[step.digest]
                result.update(assess(snapshot, digest, labels, policy,
                                     reports_amounts=bool(imported.end.answer.reported_weight_percent)), snapshot_sha256=digest)
        results.append(result)
    return ScientificRewardTable.model_validate({"schema_version": "scientific-sft-table.v1", "intended_use": "sft_target",
            "phaseeval_commit": phaseeval_commit, "policy": policy.model_dump(mode="json"),
            "policy_sha256": record_sha256(policy), "dataset_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "label_ledger_sha256": hashlib.sha256((directory / "labels.expert.jsonl").read_bytes()).hexdigest(),
            "training_authorized": False, "rows": results}).model_dump(mode="json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--episodes", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--", "src/phaseeval"], text=True)
    if dirty:
        parser.error("commit the PhaseEval scorer before producing a pinned table")
    policy = ScientificRewardPolicy.model_validate_json(args.policy.read_bytes())
    source = [json.loads(line) for path in args.episodes for line in path.read_bytes().splitlines() if line.strip()]
    result = score_export(args.dataset, policy, source, commit)
    with args.out.open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
