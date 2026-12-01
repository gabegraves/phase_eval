"""Check agent imports, human provenance, blind reveal, and calibration exports."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_labels import AGENT, JUDGE, OWNER_RATER, RATER_A, Bench, bench  # noqa: F401

from phaseeval.workbench import agent_labels as flow
from phaseeval.workbench.labels import LabelStore, SignOff, SignOffRequest, _records
from phaseeval.workbench.model import canonical_bytes, digest_of
from phaseeval.workbench.store import CustodyError


def packet(digest, **changes):
    return flow.AgentImport.model_validate({"grades": [{
        "snapshot": digest, "rater_id": "crystallographer", "model": "test-model",
        "rubric_version": "synthetic-rubric-v1", "run_id": "synthetic-run",
        "created_at_utc": "2026-11-17T06:00:00Z", "verdict": "pass",
        "reason": "SENTINEL: Synthetic peaks agree.", **changes}]})


def configure(bench, monkeypatch, tmp_path):
    blind = tmp_path / "blind.json"
    blind.write_text(json.dumps({"blind_snapshots": [bench.snaps[1]]}))
    monkeypatch.setenv("PHASEEVAL_BLIND_SET", str(blind))
    assert bench.assign([OWNER_RATER.principal_id]).status_code == 201
    bench.allow(OWNER_RATER)
    return blind


def get(bench, digest, principal=OWNER_RATER):
    return bench.get(principal, f"/snapshots/{digest}/agent-review")


def save(bench, digest, **body):
    return bench.post(OWNER_RATER, f"/snapshots/{digest}/signoff", {
        "verdict": "would_not_sign", "comment": "Synthetic correction.", **body})


def test_import_kind_idempotence_unknown_and_phase_validation(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    request = packet(bench.snaps[0])
    first = flow.import_grades(bench.labels, request)
    before = sorted((bench.store.root / "agent-grades").rglob("*.json"))
    second = flow.import_grades(bench.labels, request)
    assert first["imported"] == 1 and second["imported"] == 0 and second["unchanged"] == 1
    assert sorted((bench.store.root / "agent-grades").rglob("*.json")) == before
    record = flow.grades(bench.labels, bench.snaps[0])[0]
    assert record.rater.kind == "agent" and record.rater.model == "test-model"
    assert not bench.labels.export_records("internal_evaluation")[2]
    with pytest.raises(PermissionError):
        flow.import_grades(bench.labels, flow.AgentImport(grades=(request.grades[0], packet("f" * 64).grades[0])))
    with pytest.raises(ValueError, match="unknown phase"):
        flow.import_grades(bench.labels, packet(bench.snaps[0], judgments=[{
            "criterion": "J1", "target": "phase", "phase_id": "unknown", "verdict": "pass", "reason": "Synthetic."}]))
    for field in ("rater", "rater_kind", "kind"):
        with pytest.raises(ValidationError):
            packet(bench.snaps[0], **{field: "expert"})
        response = save(bench, bench.snaps[0], **{field: "expert"})
        assert response.status_code == 422
    for principal in (AGENT, JUDGE):
        assert get(bench, bench.snaps[0], principal).status_code == 403
        assert bench.post(principal, f"/snapshots/{bench.snaps[0]}/signoff", {
            "verdict": "would_sign", "comment": "Synthetic."}).status_code == 403
    assert get(bench, bench.snaps[0], None).status_code == 401


def test_checked_confirm_and_correct_use_server_exposure(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    digest = bench.snaps[0]
    imported = flow.import_grades(bench.labels, packet(digest))
    grade_id = imported["agent_label_ids"][0]
    assert save(bench, digest, confirm_agent_label=grade_id).status_code == 422
    shown = get(bench, digest).json()
    assert shown["agent_label"]["reason"].startswith("SENTINEL")
    result = save(bench, digest, confirm_agent_label=grade_id, comment="", verdict="unresolved").json()
    assert result["verdict"] == "would_sign" and result["comment"] == shown["agent_label"]["reason"]
    assert result["rater"]["kind"] == "owner"
    assert result["ai_review"] == {"owner_saw_ai_grade": True, "agent_label_id": grade_id,
        "agent_label_existed": True, "group": "checked", "after_ai_reveal": False,
        "blind_peer_ai_seen": False, "action": "confirm"}
    correction = save(bench, digest).json()
    assert correction["verdict"] == "would_not_sign" and correction["ai_review"]["action"] == "correct"
    history = _records(bench.store.root / "signoffs" / bench.root, SignOff)
    assert len(history) == 2 and history[0].comment == result["comment"]
    assert get(bench, digest).json()["expert_label"] == correction


def test_blind_label_records_checked_grade_exposure_for_same_specimen(bench, monkeypatch, tmp_path):
    blind = configure(bench, monkeypatch, tmp_path)
    blind.write_text(json.dumps({"blind_snapshots": [bench.snaps[0]]}))
    flow.import_grades(bench.labels, packet(bench.snaps[1]))
    assert get(bench, bench.snaps[1]).json()["agent_label"]
    response = save(bench, bench.snaps[0])
    assert response.status_code == 201
    assert response.json()["ai_review"]["blind_peer_ai_seen"] is True


def test_blind_grade_hidden_identically_until_save_then_revision_keeps_history(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    digest = bench.snaps[1]
    absent = get(bench, digest)
    imported = flow.import_grades(bench.labels, packet(digest))
    hidden = get(bench, digest)
    assert hidden.content == absent.content == b"{}"
    assert save(bench, digest, confirm_agent_label=imported["agent_label_ids"][0]).status_code == 422
    assert not (bench.store.root / "agent-grade-exposures").exists()
    first = save(bench, digest).json()
    assert first["ai_review"]["owner_saw_ai_grade"] is False
    assert first["ai_review"]["agent_label_existed"] is None
    assert first["ai_review"]["agent_label_id"] is None
    assert get(bench, digest).json()["agent_label"]["reason"].startswith("SENTINEL")
    second = save(bench, digest, comment="Synthetic revision after reveal.").json()
    assert second["ai_review"]["after_ai_reveal"] is True
    assert second["ai_review"]["owner_saw_ai_grade"] is True
    history = _records(bench.store.root / "signoffs" / bench.root, SignOff)
    assert len(history) == 2 and history[0].comment == first["comment"]
    restarted = LabelStore(bench.store)
    assert flow.view(restarted, OWNER_RATER, digest)["expert_label"] == second


def test_missing_grade_and_required_reason_and_consent(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    digest = bench.snaps[0]
    assert save(bench, digest, comment=" ").status_code == 422
    record = save(bench, digest).json()
    assert record["ai_review"]["owner_saw_ai_grade"] is False
    assert record["ai_review"]["agent_label_existed"] is False
    assert record["ai_review"]["agent_label_id"] is None
    bench.allow(OWNER_RATER, participation_and_storage=False)
    assert save(bench, bench.snaps[1]).status_code == 403


def test_calibration_export_preserves_kinds_times_groups_and_consent(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    for digest in bench.snaps:
        flow.import_grades(bench.labels, packet(digest))
        get(bench, digest)
        assert save(bench, digest).status_code == 201
    rows = flow.export_rows(bench.labels)
    assert {r.group for r in rows} == {"blind", "checked"}
    for row in rows:
        assert row.agent_labels[0].rater.kind == "agent"
        assert row.expert_labels[0].rater.kind == "owner"
        assert row.agent_labels[0].created_at_utc and row.expert_labels[0].created_at_utc
        assert row.expert_labels[0].ai_review.owner_saw_ai_grade == (row.group == "checked")
    bench.allow(OWNER_RATER, internal_evaluation_and_calibration=False)
    assert all(not row.expert_labels for row in flow.export_rows(bench.labels))


def test_reclassify_backs_up_before_removing_human_record(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    digest = bench.snaps[0]
    assert save(bench, digest).status_code == 201
    source = next((bench.store.root / "signoffs" / bench.root).glob("*.json"))
    original = source.read_bytes()
    answer = flow.reclassify(bench.labels, source, rater_id="prior-review-agent", model="unrecorded",
                            rubric_version="prior-review", run_id="prior-review", backup=tmp_path / "backup")
    assert not source.exists()
    assert (tmp_path / "backup/store" / source.relative_to(bench.store.root)).read_bytes() == original
    assert not bench.labels.own_signoff(OWNER_RATER, digest)
    assert not bench.labels.export_records("internal_evaluation")[2]
    grade = flow.grades(bench.labels, digest)[0]
    assert grade.rater.kind == "agent" and grade.rater.principal_id == "prior-review-agent"
    assert digest_of(grade) == answer["agent_label_id"]
    assert Path(answer["archived"]).read_bytes() == original


def test_bad_blind_configuration_refuses_grade_and_save(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    monkeypatch.setenv("PHASEEVAL_BLIND_SET", str(tmp_path / "missing.json"))
    with pytest.raises(CustodyError):
        get(bench, bench.snaps[0])
    with pytest.raises(CustodyError):
        bench.labels.sign_off(OWNER_RATER, SignOffRequest(snapshot=bench.snaps[0], verdict="would_sign", comment="Synthetic."))


def test_configured_reviewer_and_other_humans_keep_separate_access(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    assert bench.assign([OWNER_RATER.principal_id, RATER_A.principal_id]).status_code == 201
    bench.allow(RATER_A)
    flow.import_grades(bench.labels, packet(bench.snaps[0]))
    assert get(bench, bench.snaps[0], RATER_A).json() == {}
    monkeypatch.setenv("PHASEEVAL_AI_REVIEWERS", RATER_A.principal_id)
    assert get(bench, bench.snaps[0], RATER_A).json()["agent_label"]["rater"]["kind"] == "agent"
    result = bench.post(RATER_A, f"/snapshots/{bench.snaps[0]}/signoff", {
        "verdict": "would_sign", "comment": "Synthetic reviewer confirmation."})
    assert result.json()["rater"]["kind"] == "expert"
    assert result.json()["ai_review"]["owner_saw_ai_grade"] is True
    monkeypatch.delenv("PHASEEVAL_BLIND_SET")
    assert get(bench, bench.snaps[0]).status_code == 422


def test_flow_schemas_match_types_and_validate_records(bench, monkeypatch, tmp_path):
    from jsonschema import Draft202012Validator

    configure(bench, monkeypatch, tmp_path)
    flow.import_grades(bench.labels, packet(bench.snaps[0]))
    root = Path(__file__).resolve().parents[2]
    for name, model, value in (
        ("agent-grade-import.v1", flow.AgentImport, packet(bench.snaps[0])),
        ("agent-grade.v1", flow.AgentGrade, flow.grades(bench.labels, bench.snaps[0])[0]),
        ("agent-expert-calibration.v1", flow.CalibrationRow, flow.export_rows(bench.labels)[0]),
    ):
        schema = model.model_json_schema()
        schema["$id"] = f"schemas/{name}.json"
        assert json.loads((root / f"schemas/{name}.json").read_text()) == schema
        assert not list(Draft202012Validator(schema).iter_errors(value.model_dump(mode="json")))


@pytest.mark.parametrize("rule", ["all_blind_saved", "per_attempt"])
def test_two_blind_attempts_reveal_and_exposure(bench, monkeypatch, tmp_path, rule):
    blind = configure(bench, monkeypatch, tmp_path)
    blind.write_text(json.dumps({"blind_snapshots": list(bench.snaps)}))
    if rule == "per_attempt":
        monkeypatch.setenv("PHASEEVAL_BLIND_REVEAL", rule)
    a, b = bench.snaps
    for digest in (a, b):
        flow.import_grades(bench.labels, packet(digest))
    assert get(bench, a).json() == get(bench, b).json() == {}
    first = save(bench, a).json()
    assert first["ai_review"]["agent_label_existed"] is None
    assert first["ai_review"]["owner_saw_ai_grade"] is False
    page_a = get(bench, a).json()
    assert get(bench, b).json() == {}
    if rule == "all_blind_saved":
        assert page_a == {"expert_label": first}
        assert not flow.exposures(bench.labels, OWNER_RATER, a)
    else:
        assert page_a["agent_label"]["reason"].startswith("SENTINEL")
    second = save(bench, b).json()
    assert second["ai_review"]["owner_saw_ai_grade"] is False
    assert second["ai_review"]["blind_peer_ai_seen"] == (rule == "per_attempt")
    assert get(bench, a).json()["agent_label"]
    assert get(bench, b).json()["agent_label"]
    revision = save(bench, a, comment="Synthetic revision after reveal.").json()
    assert revision["ai_review"]["after_ai_reveal"] is True
    assert revision["ai_review"]["owner_saw_ai_grade"] is True
    history = _records(bench.store.root / "signoffs" / bench.root, SignOff)
    assert len(history) == 3 and history[0] == SignOff.model_validate(first)


def test_hidden_saved_body_is_identical_with_or_without_agent_grade(bench, monkeypatch, tmp_path):
    blind = configure(bench, monkeypatch, tmp_path)
    blind.write_text(json.dumps({"blind_snapshots": list(bench.snaps)}))
    a, b = bench.snaps
    first = save(bench, a).json()
    absent = get(bench, a).content
    imported = flow.import_grades(bench.labels, packet(a))
    assert get(bench, a).content == absent
    assert get(bench, b).json() == {}
    for marker in ("SENTINEL", imported["agent_label_ids"][0]):
        assert marker not in absent.decode()
    assert first["ai_review"]["agent_label_existed"] is None


def test_saved_label_keeps_checked_grade_when_new_grade_arrives(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    digest = bench.snaps[0]
    original_id = flow.import_grades(bench.labels, packet(digest))["agent_label_ids"][0]
    get(bench, digest)
    first = save(bench, digest, confirm_agent_label=original_id).json()
    newer_id = flow.import_grades(bench.labels, packet(digest, verdict="fail", reason="NEWER SENTINEL",
        created_at_utc="2026-11-17T07:00:00Z"))["agent_label_ids"][0]
    body = get(bench, digest).json()
    assert body["agent_label_id"] == original_id
    assert body["agent_label"]["verdict"] == "pass"
    assert body["expert_label"] == first
    assert body["newer_agent_grade_available"] is True
    assert newer_id not in json.dumps(body) and "NEWER SENTINEL" not in json.dumps(body)
    assert save(bench, digest, confirm_agent_label=newer_id).status_code == 422
    assert save(bench, digest, confirm_agent_label=original_id).status_code == 201


def test_import_refuses_human_rater_ids(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    monkeypatch.setenv("PHASEEVAL_AI_REVIEWERS", "configured-human")
    monkeypatch.setenv("AXA_API_PRINCIPALS_FILE", str(tmp_path / "principals.json"))
    for rater_id in (OWNER_RATER.principal_id, RATER_A.principal_id, "configured-human"):
        with pytest.raises(ValueError, match="human"):
            flow.import_grades(bench.labels, packet(bench.snaps[0], rater_id=rater_id))
    assert not (bench.store.root / "agent-grades").exists()


def test_invalid_reveal_rule_refuses_view_and_save(bench, monkeypatch, tmp_path):
    configure(bench, monkeypatch, tmp_path)
    monkeypatch.setenv("PHASEEVAL_BLIND_REVEAL", "invalid")
    assert get(bench, bench.snaps[1]).status_code == 422
    assert save(bench, bench.snaps[1]).status_code == 422


@pytest.mark.parametrize("rule", ["all_blind_saved", "per_attempt"])
def test_blind_api_revision_after_reveal_without_grade_load(bench, monkeypatch, tmp_path, rule):
    blind = configure(bench, monkeypatch, tmp_path)
    blind.write_text(json.dumps({"blind_snapshots": list(bench.snaps)}))
    monkeypatch.setenv("PHASEEVAL_BLIND_REVEAL", rule)
    for digest in bench.snaps:
        flow.import_grades(bench.labels, packet(digest))
        first = save(bench, digest).json()
        assert first["ai_review"]["after_ai_reveal"] is False
    for digest in bench.snaps:
        assert not flow.exposures(bench.labels, OWNER_RATER, digest)
        revision = save(bench, digest, comment="Synthetic API revision without grade delivery.").json()
        assert revision["ai_review"]["after_ai_reveal"] is True
        assert revision["ai_review"]["owner_saw_ai_grade"] is False
        assert revision["ai_review"]["agent_label_id"] is None
        assert revision["ai_review"]["action"] == "independent"


def test_queue_places_blind_first_and_keeps_each_group_order(bench, monkeypatch, tmp_path):
    from test_labels import _import, _snapshot
    from phaseeval.workbench.page_routes import ReviewQueue, queue_path

    blind = configure(bench, monkeypatch, tmp_path)
    digests = list(bench.snaps)
    for number in range(2):
        run = _import(bench.store, bench.root, f"queue-extra-{number}", ("CIF000001",))
        digests.append(bench.labels.put_snapshot(_snapshot(bench.root, run, ("CIF000001",))))
    assert bench.assign([OWNER_RATER.principal_id], snapshots=digests).status_code == 201
    path = queue_path(bench.store, OWNER_RATER.principal_id)
    path.parent.mkdir(exist_ok=True)
    path.write_text(ReviewQueue(principal_id=OWNER_RATER.principal_id, snapshots=tuple(digests)).model_dump_json())
    original = path.read_bytes()
    blind.write_text(json.dumps({"blind_snapshots": [digests[3], digests[1]]}))
    assert [row["digest"] for row in bench.get(OWNER_RATER, "/queue").json()["items"]] == [
        digests[1], digests[3], digests[0], digests[2]]
    assert [row["digest"] for row in bench.get(OWNER_RATER, "/queue?blind_only=1").json()["items"]] == [
        digests[1], digests[3]]
    assert path.read_bytes() == original
    monkeypatch.delenv("PHASEEVAL_BLIND_SET")
    assert [row["digest"] for row in bench.get(OWNER_RATER, "/queue").json()["items"]] == digests
    assert bench.get(OWNER_RATER, "/queue?blind_only=1").json()["items"] == []
