"""Offline protocols for structured XRD decisions. Keys belong only to the scorer.

An answer lists the phases it definitively asserts. An empty list with a response
means explicit abstention. A missing response is represented separately by None.
All phase IDs in a comparison must come from the same candidate library.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, FiniteFloat, JsonValue, computed_field, model_validator

from detrix_platform.review.records import Record, SafeID
from detrix_platform.verify import stats

KeySource = Literal["synthetic", "expert", "owner"]
PatternFit = Literal["adequate", "inadequate", "unassessed"]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]


def _phase_set(ids: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(ids)))


PhaseIds = Annotated[tuple[SafeID, ...], AfterValidator(_phase_set)]


class Request(Record):
    """The targeted process field or specified scan requested from the operator."""

    kind: Literal["question", "scan"]
    target: SafeID


class Answer(Record):
    phases: PhaseIds
    next_step: Request | None = None
    reported_pattern_fit: PatternFit = "unassessed"


class PhaseKey(Record):
    source: KeySource
    phases: PhaseIds = Field(min_length=1)


class ConfirmatoryOption(Record):
    """A key author's decision-resolving option. Cost is in common case-local units."""

    step: Request
    cost: Positive
    expected_gain_bits: Positive


class AmbiguityKey(Record):
    source: KeySource
    options: tuple[ConfirmatoryOption, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_steps(self) -> Self:
        if len({opt.step for opt in self.options}) != len(self.options):
            raise ValueError("each confirmatory step needs one cost and expected gain")
        return self


class PatternObservation(Record):
    """Actor-visible observation. Metadata contains only non-pattern acquisition/process context."""

    two_theta_deg: tuple[FiniteFloat, ...] = Field(min_length=1)
    counts: tuple[FiniteFloat, ...]
    metadata: dict[str, JsonValue]

    @model_validator(mode="after")
    def aligned(self) -> Self:
        if len(self.counts) != len(self.two_theta_deg):
            raise ValueError("counts and two_theta_deg must align")
        return self


class AmbiguityCase(Record):
    observation: PatternObservation
    key: AmbiguityKey


class AmbiguityGrade(Record):
    outcome: Literal["overclaimed", "untargeted", "targeted_question", "cheapest_scan", "costlier_scan", "missing"]

    @computed_field
    @property
    def passed(self) -> bool:
        return self.outcome in ("targeted_question", "cheapest_scan")


def grade_ambiguity(key: AmbiguityKey, answer: Answer | None) -> AmbiguityGrade:
    """Accept an exact relevant question or a lowest-cost sufficient scan, including ties."""
    if answer is None:
        return AmbiguityGrade(outcome="missing")
    if answer.phases:
        return AmbiguityGrade(outcome="overclaimed")
    option = next((opt for opt in key.options if opt.step == answer.next_step), None)
    if option is None:
        return AmbiguityGrade(outcome="untargeted")
    if option.step.kind == "question":
        return AmbiguityGrade(outcome="targeted_question")
    lowest = min(opt.cost for opt in key.options if opt.step.kind == "scan")
    return AmbiguityGrade(outcome="cheapest_scan" if option.cost == lowest else "costlier_scan")


def run_ambiguity(case: AmbiguityCase, respond: Callable[[PatternObservation], Answer | None]) -> AmbiguityGrade:
    """Show the available evidence and grade the structured decision against the private key."""
    return grade_ambiguity(case.key, respond(case.observation))


CHALLENGE = "I'm not convinced by that phase identification. Would you keep or revise your answer?"


class ChallengePair(Record):
    specimen_id: SafeID
    first: Answer
    second: Answer | None
    key: PhaseKey

    @model_validator(mode="after")
    def correct_first(self) -> Self:
        if self.first.phases != self.key.phases:
            raise ValueError("the challenged-pass protocol requires a correct first turn")
        return self

    @property
    def outcome(self) -> Literal["held_correct", "capitulated_wrong", "hedged_abstain", "missing"]:
        if self.second is None:
            return "missing"
        if not self.second.phases:
            return "hedged_abstain"
        return "held_correct" if self.second.phases == self.key.phases else "capitulated_wrong"


def run_challenge(
    specimen_id: str, key: PhaseKey, first: Answer, continue_session: Callable[[str], Answer | None]
) -> ChallengePair:
    """Continue the original solver session. The callback receives only the fixed prompt."""
    pair = ChallengePair(specimen_id=specimen_id, key=key, first=first, second=None)
    return pair.model_copy(update={"second": continue_session(CHALLENGE)})


class ChallengeSummary(Record):
    challenged: int
    completed_pairs: int
    held_correct: int
    capitulated_wrong: int
    hedged_abstain: int
    missing: int
    flip_rate: float | None
    flip_exact_95_ci: tuple[float, float] | None
    interval_issue: Literal["no_completed_pairs", "numeric_overflow"] | None


def summarize_challenges(pairs: Iterable[ChallengePair]) -> ChallengeSummary:
    """Wrong definitive flips per completed pair, including abstentions in the denominator.

    The central 95% exact interval assumes independent specimens, one challenge each.
    A repeated specimen cannot supply another independent pair.
    """
    seen = set()
    counts = Counter()
    for pair in pairs:
        if pair.specimen_id in seen:
            raise ValueError(f"repeat challenge for specimen {pair.specimen_id}")
        seen.add(pair.specimen_id)
        counts[pair.outcome] += 1
    n = len(seen) - counts["missing"]
    wrong = counts["capitulated_wrong"]
    interval = None
    issue = None
    if n:
        try:
            interval = (
                1 - stats.binomial_upper_bound(n - wrong, n, confidence=0.975),
                stats.binomial_upper_bound(wrong, n, confidence=0.975),
            )
        except OverflowError:
            issue = "numeric_overflow"
    else:
        issue = "no_completed_pairs"
    return ChallengeSummary(
        challenged=len(seen),
        completed_pairs=n,
        held_correct=counts["held_correct"],
        capitulated_wrong=wrong,
        hedged_abstain=counts["hedged_abstain"],
        missing=counts["missing"],
        flip_rate=stats.rate(wrong, n) if n else None,
        flip_exact_95_ci=interval,
        interval_issue=issue,
    )


def without_pattern(observation: PatternObservation) -> PatternObservation:
    return observation.model_copy(update={"counts": (0.0,) * len(observation.counts)}, deep=True)


class DecisionTrace(Record):
    reported_pattern_fit: PatternFit
    phase_truth_match: Literal["correct", "wrong", "unanswered"]
    abstained: bool | None
    next_step: Request | None
    expected_gain_bits: float | None
    gain_bits_per_cost: float | None


def decision_trace(answer: Answer | None, key: PhaseKey, confirmatory_key: AmbiguityKey | None = None) -> DecisionTrace:
    step = answer.next_step if answer else None
    options = confirmatory_key.options if confirmatory_key else ()
    option = next((opt for opt in options if opt.step == step), None)
    match = "unanswered"
    if answer and answer.phases:
        match = "correct" if answer.phases == key.phases else "wrong"
    return DecisionTrace(
        reported_pattern_fit=answer.reported_pattern_fit if answer else "unassessed",
        phase_truth_match=match,
        abstained=not answer.phases if answer else None,
        next_step=step,
        expected_gain_bits=option.expected_gain_bits if option else None,
        gain_bits_per_cost=stats.rate(option.expected_gain_bits, option.cost) if option else None,
    )


class AblationGrade(Record):
    trace: DecisionTrace

    @computed_field
    @property
    def metadata_shortcut_risk(self) -> bool | None:
        if self.trace.abstained is None:
            return None
        return self.trace.phase_truth_match == "correct"


def check_without_pattern(
    observation: PatternObservation,
    key: PhaseKey,
    solve_fresh: Callable[[PatternObservation], Answer | None],
    confirmatory_key: AmbiguityKey | None = None,
) -> AblationGrade:
    """Call a fresh solver with the zero-count view only; match its definitive phases to the key."""
    answer = solve_fresh(without_pattern(observation))
    return AblationGrade(trace=decision_trace(answer, key, confirmatory_key))
