"""GET /api/attempts/snapshots/{digest}/trace/{call_index}: one call of a snapshot's trace in full,
behind the same gate as the blind review. `shown` is everything the agent was shown for the call,
unclipped; `executor` is the tool's full output when the runner kept it beside the trajectory and
the import bound it (by sha256) among the run's receipts. Both pass the run-identity scrub."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from test_labels import CASE, IMPORTER, OWNER, RATER_A, RATER_B, Bench, _snapshot

from phaseeval.api.app import app
from phaseeval.workbench.model import BlobDigest, ImportedRunResult, ImportRun

TAIL = "tail of the ranking by qwen3-32b\n" * 400
SHOWN = TAIL  # the runner's observation: the last characters of the executor's output
EXECUTOR = ("Ranking (top 60 of 60)\n" + "line written by qwen3-32b in /jobs/u6-dev900/x\n" * 900 + TAIL).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _trajectory(executor_sha: str) -> bytes:
    result = {"source_call_id": "c1", "content": SHOWN, "extra": {"executor_sha256": executor_sha, "executor_chars": len(EXECUTOR), "shown_chars": 20000}}
    steps = [
        {"source": "user", "timestamp": "2026-10-21T10:00:00Z", "message": "Solve case DEV900."},
        {"source": "agent", "timestamp": "2026-10-21T10:00:05Z", "message": "Screening.", "tool_calls": [{"tool_call_id": "c1", "function_name": "screen", "arguments": {}}], "observation": {"results": [result]}},
    ]
    return json.dumps({"schema_version": "ATIF-v1.2", "session_id": "s-1", "agent": {"name": "runner"}, "steps": steps}).encode()


def _import(bench: Bench, trial: str, receipts: list[bytes]) -> str:
    action = ImportRun.model_validate(
        {"harbor": {"job_name": "u6-dev900", "trial_id": trial, "task_sha256": "4" * 64, "pattern_sha256": CASE.pattern.sha256, "cif_sha256": {c.candidate_id: c.cif.sha256 for c in CASE.candidates if c.candidate_id == "CIF000001"}}}
    )
    result = ImportedRunResult.model_validate(
        {
            "agent": {"model_id": "qwen3-32b", "model_version": None, "harness": "harbor-local-mcp", "harness_version": "1"},
            "budget_wall_seconds": 1720, "wall_seconds": 900.0, "cost_usd": None,
            "end": {"end": "submitted", "answer": {"verdict": "ACCEPT", "phases": ["CIF000001"]}},
            "basis_fit": None,
            "trajectory": [{"index": 0, "tool": "screen", "arguments_sha256": "6" * 64, "summary": "screen"}],
            "completeness": {"kind": "incomplete", "missing": ["native_lst"]},
        }
    )
    return bench.store.import_run(IMPORTER, bench.root, action, result, {BlobDigest(_sha(r)): r for r in receipts})


@pytest.fixture
def bench(tmp_path: Path):  # noqa: ANN201
    bench = Bench(tmp_path)
    saved = {name: getattr(app.state, name, None) for name in ("workbench_store", "attempt_authenticator")}
    app.state.workbench_store, app.state.attempt_authenticator = bench.store, bench.authenticator
    yield bench
    for name, value in saved.items():
        setattr(app.state, name, value)


def _snap(bench: Bench, receipts: list[bytes], trial: str) -> str:
    run = _import(bench, trial, receipts)
    snap = bench.labels.put_snapshot(_snapshot(bench.root, run, ("CIF000001",)))
    assert bench.assign(["rater-a"], snapshots=[snap]).status_code == 201
    return snap


def test_a_rater_reads_a_calls_full_shown_output_and_the_executors_whole_output_scrubbed(bench: Bench) -> None:
    snap = _snap(bench, [_trajectory(_sha(EXECUTOR)), EXECUTOR], "task-dev900__full")
    response = bench.get(RATER_A, f"/snapshots/{snap}/trace/0")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["call_index"] == 0
    assert body["shown"].startswith("tail of the ranking by [run identity]") and len(body["shown"]) > 6000
    assert body["executor"].startswith("Ranking (top 60 of 60)\nline written by [run identity] in [path]")
    assert "qwen" not in json.dumps(body) and "/jobs/" not in json.dumps(body)


def test_another_receipt_named_as_the_executor_output_is_not_served(bench: Bench) -> None:
    """The executor's output must end with what the agent was shown: a run's config or result file
    named by its sha256 is not served in its place."""
    other = json.dumps({"agent": {"endpoint_label": "lab-gpu-7"}}).encode()
    snap = _snap(bench, [_trajectory(_sha(other)), other], "task-dev900__other")
    body = bench.get(RATER_A, f"/snapshots/{snap}/trace/0").json()
    assert body["executor"] is None and "lab-gpu-7" not in json.dumps(body)


def test_an_executor_record_the_import_did_not_bind_is_not_served(bench: Bench) -> None:
    snap = _snap(bench, [_trajectory(_sha(b"bytes that were never imported"))], "task-dev900__unbound")
    body = bench.get(RATER_A, f"/snapshots/{snap}/trace/0").json()
    assert body["executor"] is None and body["shown"]


def test_method_trace_retains_recorded_failure_when_no_observation_returned(bench: Bench) -> None:
    data = json.loads(_trajectory(_sha(EXECUTOR)))
    data["steps"][-1]["tool_calls"][0]["outcome"] = "failure"
    data["steps"][-1]["observation"]["results"] = []
    snap = _snap(bench, [json.dumps(data).encode()], "task-dev900__failedcall")
    response = bench.get(RATER_A, f"/snapshots/{snap}/trajectory-review")
    assert response.status_code == 200, response.text
    call = response.json()["trace"][-1]["calls"][0]
    assert call["outcome"] == "failure" and call["output"] == ""


def test_the_full_call_has_the_reviews_gate_and_a_missing_call_is_not_found(bench: Bench) -> None:
    snap = _snap(bench, [_trajectory(_sha(EXECUTOR)), EXECUTOR], "task-dev900__gate")
    assert bench.get(RATER_B, f"/snapshots/{snap}/trace/0").status_code == 403
    assert bench.get(None, f"/snapshots/{snap}/trace/0").status_code in (401, 403)
    assert bench.get(RATER_A, f"/snapshots/{snap}/trace/7").status_code == 404
    assert bench.get(OWNER, f"/snapshots/{snap}/trace/0").status_code in (200, 403)


def test_recorded_fit_opens_bound_native_curves_without_rewriting_answer(bench: Bench, monkeypatch) -> None:
    from phaseeval.workbench import snapshot

    # The authorization fixture has no acquisition manifest. Fit receipts stay real and bound.
    monkeypatch.setattr(snapshot, "_brief", lambda *args: {})
    working_dir = "/jobs/u6-dev900/H2/fit"
    request = {"pattern_sha256": CASE.pattern.sha256, "candidates": [{"candidate_id": "CIF000001"}], "config": {"working_dir": working_dir}}
    result = {"working_dir": working_dir, "refinement_failed": False, "pawley": {}, "rietveld": {
        "rwp": 7.5, "gof": 1.4, "phases": [{"phase_id": "CIF000001", "weight_fraction": 100.0}]}}
    rows = [(10 + i / 10, 100 + i, 99 + i, 2, 97 + i) for i in range(200)]
    dia = (f"TITEL={working_dir}/DEV900_rietveld STRUC[1]=CIF000001\n" + "\n".join(" ".join(map(str, row)) for row in rows)).encode()
    curve = ("two_theta,observed,calculated,difference\n" + "\n".join(f"{t},{o},{c},{o-c}" for t, o, c, _, _ in rows)).encode()
    snap = _snap(bench, [json.dumps(request).encode(), json.dumps(result).encode(), dia, curve], "task-dev900__competing")
    before = bench.get(RATER_A, f"/snapshots/{snap}/review").json()
    url = f"/snapshots/{snap}/recorded-fits/H2"
    response = bench.get(RATER_A, url)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "recorded_fit" and body["read_only"]
    assert body["answer"] is None and body["answered"] is False
    assert body["fit"]["rwp"] == 7.5 and body["fit"]["curve_sha256"] == _sha(curve)
    assert body["fit"]["calculated"][0] == 99
    assert body["fit"]["phase_curves"]["CIF000001"][0] == 97
    assert "qwen" not in response.text and "/jobs/" not in response.text
    assert bench.get(RATER_A, f"/snapshots/{snap}/review").json() == before
    assert bench.get(RATER_B, url).status_code == 403
    assert bench.get(None, url).status_code in (401, 403)
    assert bench.get(RATER_A, url + "-missing").status_code == 404
    without_curve = _snap(bench, [json.dumps(request).encode(), json.dumps(result).encode(), dia], "task-dev900__missingcurve")
    assert bench.get(RATER_A, f"/snapshots/{without_curve}/recorded-fits/H2").status_code == 404
    partial = {**result, "refinement_failed": True, "failure_reason": "Pawley timed out",
               "pawley": {**result["rietveld"], "converged": False, "rexp": 0, "gof": 0}, "rietveld": None}
    partial_snap = _snap(bench, [json.dumps(request).encode(), json.dumps(partial).encode(),
                                dia.replace(b"_rietveld", b"_pawley"), curve], "task-dev900__partial")
    response = bench.get(RATER_A, f"/snapshots/{partial_snap}/recorded-fits/H2")
    assert response.status_code == 200, response.text
    partial_body = response.json()
    assert partial_body["refinement_failed"] and partial_body["converged"] is False
    assert partial_body["fit"]["stage"] == "pawley" and partial_body["answer"] is None
    assert partial_body["fit"]["phase_detail"][0]["weight_percent"] is None
    assert partial_body["fit"]["gof"] is None


def test_recorded_lattice_shift_uses_the_same_solver_setting() -> None:
    from phaseeval.workbench.snapshot import CifInfo, Library, _recorded_fit, lattice_rows

    library = Library({"MoO3": "MoO3"}, {"MoO3": CifInfo("Pnma", {"a":3.92,"b":13.94,"c":3.66})})
    result = {"rietveld": {"phases": [{"phase_id":"MoO3", "weight_fraction":41.61,
        "lattice_params_initial":{"a":13.94,"b":3.66,"c":3.92},
        "lattice_params":{"a":13.858,"b":3.6966,"c":3.9592}}]}}
    row = lattice_rows(_recorded_fit("H1", result, None), library)[0]
    assert row["max_abs_axis_shift_pct"] == 1.0
    assert row["shifts_pct"]["a"] == -0.588
