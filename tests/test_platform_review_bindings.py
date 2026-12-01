"""PhaseEval keeps one identity for each extracted platform type and function."""

import importlib

import pytest


@pytest.mark.parametrize(
    ("domain", "core", "names"),
    [
        ("workbench.model", "records", "AttemptDigest BlobDigest AttemptRef BlobRef OptionalTiming digest_of"),
        ("workbench.store", "custody", "InboxPathError resolve_inbox_path _publish_once:publish_once"),
        (
            "workbench.labels",
            "labels",
            "JudgeIdentity Rater AIReview Assignment RevealState RevealOpened ExposureDeclaration",
        ),
        ("workbench.exports", "exports", "RaterPseudonyms _swap_ids:swap_ids"),
        (
            "workbench.data_review",
            "data_review",
            "DataPacket DataDecisionRequest DataDecision TrainingPacket TrainingSelection "
            "TrainingDecisionRequest TrainingDecision",
        ),
        ("workbench.control_reviews", "control_reviews", "ControlCohort"),
        (
            "expert_trace.record",
            "trace",
            "TraceHeader CapturedFile LogEntry ReadLimits TraceFormatError _read:read_file",
        ),
    ],
)
def test_phaseeval_reexports_the_core_identity(domain, core, names):
    adapter = importlib.import_module(f"phaseeval.{domain}")
    platform = importlib.import_module(f"detrix_platform.review.{core}")
    for entry in names.split():
        old, _, new = entry.partition(":")
        assert getattr(adapter, old) is getattr(platform, new or old)
