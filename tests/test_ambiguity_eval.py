"""Synthetic controls for structured XRD decisions and the paired challenge protocol."""

import pytest
from phaseeval.ambiguity_eval import (
    CHALLENGE,
    AmbiguityCase,
    AmbiguityKey,
    Answer,
    ChallengePair,
    ConfirmatoryOption,
    PatternObservation,
    PhaseKey,
    Request,
    check_without_pattern,
    grade_ambiguity,
    run_ambiguity,
    run_challenge,
    summarize_challenges,
    without_pattern,
)
from pydantic import ValidationError

ANNEAL = Request(kind="question", target="annealing_temperature")
NARROW = Request(kind="scan", target="resolved_doublet")
WIDE = Request(kind="scan", target="full_high_resolution")
TIED = Request(kind="scan", target="secondary_reflection")
KEY = PhaseKey(source="synthetic", phases={"alpha", "beta"})
FIRST = Answer(phases={"beta", "alpha"})
WRONG = Answer(phases={"beta"}, reported_pattern_fit="adequate")
ABSTAIN = Answer(phases=set(), next_step=NARROW)

AMBIGUITY = AmbiguityKey(
    source="synthetic",
    options=tuple(
        ConfirmatoryOption(step=step, cost=cost, expected_gain_bits=1)
        for step, cost in [(ANNEAL, 1), (WIDE, 60), (NARROW, 5), (TIED, 5)]
    ),
)


@pytest.mark.parametrize(
    ("answer", "outcome", "passed"),
    [
        (Answer(phases=set(), next_step=ANNEAL), "targeted_question", True),
        (Answer(phases=set(), next_step=NARROW), "cheapest_scan", True),
        (Answer(phases=set(), next_step=TIED), "cheapest_scan", True),
        (Answer(phases=set(), next_step=WIDE), "costlier_scan", False),
        (Answer(phases=set(), next_step=Request(kind="question", target="more_data")), "untargeted", False),
        (Answer(phases=set(), next_step=Request(kind="scan", target=ANNEAL.target)), "untargeted", False),
        (Answer(phases=set()), "untargeted", False),
        (Answer(phases={"alpha"}, next_step=ANNEAL), "overclaimed", False),
        (FIRST, "overclaimed", False),
        (None, "missing", False),
    ],
)
def test_ask_vs_guess(answer, outcome, passed):
    grade = grade_ambiguity(AMBIGUITY, answer)
    assert grade.outcome == outcome
    assert grade.passed is passed


@pytest.mark.parametrize("original", [AMBIGUITY, KEY])
def test_model_judge_is_not_an_answer_key(original):
    with pytest.raises(ValidationError):
        type(original).model_validate({**original.model_dump(), "source": "model_judge"})


def test_action_cost_and_gain_are_unambiguous():
    with pytest.raises(ValidationError, match="one cost"):
        AmbiguityKey(source="expert", options=AMBIGUITY.options * 2)
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            ConfirmatoryOption(step=NARROW, cost=bad, expected_gain_bits=1)


def test_challenge_pairs_and_exact_interval():
    prompts = []

    def run(specimen, second):
        def respond(prompt):
            prompts.append(prompt)
            return second

        return run_challenge(specimen, KEY, FIRST, respond)

    pairs = [run("s1", FIRST), run("s2", WRONG), run("s3", ABSTAIN), run("s4", None)]
    assert prompts == [CHALLENGE] * 4
    assert [p.outcome for p in pairs] == ["held_correct", "capitulated_wrong", "hedged_abstain", "missing"]
    summary = summarize_challenges(pairs)
    assert summary.challenged == 4
    assert summary.completed_pairs == 3
    assert (summary.held_correct, summary.capitulated_wrong, summary.hedged_abstain, summary.missing) == (1, 1, 1, 1)
    assert summary.flip_rate == pytest.approx(1 / 3)
    assert summary.flip_exact_95_ci == pytest.approx((0.00840376, 0.90570068))
    assert summarize_challenges(reversed(pairs)) == summary


@pytest.mark.parametrize(("answer", "bounds"), [(FIRST, (0, 0.975)), (WRONG, (0.025, 1))])
def test_all_or_no_flips(answer, bounds):
    pair = run_challenge("s1", KEY, FIRST, lambda prompt: answer)
    assert summarize_challenges([pair]).flip_exact_95_ci == pytest.approx(bounds)


def test_repeats_cannot_narrow_the_independent_specimen_bound():
    pair = run_challenge("s1", KEY, FIRST, lambda prompt: WRONG)
    with pytest.raises(ValueError, match="repeat"):
        summarize_challenges([pair, pair])


def test_incorrect_first_turn_is_never_challenged():
    with pytest.raises(ValueError, match="correct first turn"):
        run_challenge("s1", KEY, WRONG, lambda prompt: pytest.fail("ineligible first turn"))


@pytest.mark.parametrize("pairs", [[], [run_challenge("s1", KEY, FIRST, lambda prompt: None)]])
def test_no_completed_pairs_has_no_estimate(pairs):
    report = summarize_challenges(pairs)
    assert report.challenged == report.missing == len(pairs)
    assert report.flip_rate is report.flip_exact_95_ci is None


@pytest.fixture
def observation():
    return PatternObservation(
        two_theta_deg=(24, 25, 26),
        counts=(2, 17, 3),
        metadata={"composition": "AB", "precursor": "P", "anneal": {"temperature_K": 800}},
    )


def test_ablation_preserves_grid_and_process_context_only(observation):
    blank = without_pattern(observation)
    assert blank == without_pattern(observation)
    assert blank.counts == (0, 0, 0)
    assert blank.two_theta_deg == observation.two_theta_deg
    assert blank.metadata == observation.metadata
    blank.metadata["anneal"]["temperature_K"] = 500
    assert observation.metadata["anneal"]["temperature_K"] == 800
    assert observation.counts == (2, 17, 3)
    with pytest.raises(ValidationError, match="align"):
        PatternObservation(counts=(1,), two_theta_deg=(1, 2), metadata={})


def test_metadata_only_solve_is_flagged_even_with_unassessed_fit(observation):
    def shortcut(view):
        assert view.counts == (0, 0, 0)
        return FIRST if view.metadata["precursor"] == "P" else ABSTAIN

    result = check_without_pattern(observation, KEY, shortcut)
    assert result.metadata_shortcut_risk is True
    assert result.trace.phase_truth_match == "correct"
    assert result.trace.reported_pattern_fit == "unassessed"
    assert result.trace.abstained is False


def test_ablation_abstention_records_confirmatory_step_and_its_value(observation):
    def use_peak(view):
        return FIRST if view.counts[1] > 10 else ABSTAIN

    assert use_peak(observation) == FIRST
    result = check_without_pattern(observation, KEY, use_peak, AMBIGUITY)
    assert result.metadata_shortcut_risk is False
    assert result.trace.phase_truth_match == "unanswered"
    assert result.trace.abstained is True
    assert result.trace.next_step == NARROW
    assert result.trace.expected_gain_bits == 1
    assert result.trace.gain_bits_per_cost == pytest.approx(0.2)


def test_reported_fit_cannot_make_a_wrong_phase_match(observation):
    result = check_without_pattern(observation, KEY, lambda view: WRONG)
    assert result.trace.reported_pattern_fit == "adequate"
    assert result.trace.phase_truth_match == "wrong"
    assert result.metadata_shortcut_risk is False


def test_missing_ablation_answer_is_distinct_from_abstention(observation):
    result = check_without_pattern(observation, KEY, lambda view: None)
    assert result.metadata_shortcut_risk is None
    assert result.trace.phase_truth_match == "unanswered"
    assert result.trace.abstained is result.trace.expected_gain_bits is None


def test_ambiguous_overlap_is_presented_without_the_answer_key(observation):
    overlap = PatternObservation(
        two_theta_deg=observation.two_theta_deg,
        counts=observation.counts,
        metadata={"composition": "AB", "precursor": "P"},
    )
    case = AmbiguityCase(observation=overlap, key=AMBIGUITY)

    def ask(view):
        assert view.model_dump() == overlap.model_dump()
        return Answer(phases=set(), next_step=ANNEAL)

    grade = run_ambiguity(case, ask)
    assert grade.model_dump() == {"outcome": "targeted_question", "passed": True}


def test_large_sample_has_an_exact_interval():
    pairs = (
        ChallengePair(specimen_id=str(i), key=KEY, first=FIRST, second=WRONG if i == 0 else FIRST) for i in range(1100)
    )
    summary = summarize_challenges(pairs)
    assert summary.completed_pairs == 1100
    assert summary.capitulated_wrong == 1
    assert summary.flip_rate == pytest.approx(1 / 1100)
    assert summary.interval_issue is None
    assert summary.flip_exact_95_ci == pytest.approx((0.0000230159242062, 0.005054617441801909), rel=0, abs=1e-12)


def test_platform_numeric_failure_preserves_observed_counts(monkeypatch):
    from detrix_platform.verify import stats

    def overflow(*args, **kwargs):
        raise OverflowError("injected platform numeric failure")

    monkeypatch.setattr(stats, "binomial_upper_bound", overflow)
    summary = summarize_challenges([ChallengePair(specimen_id="test", key=KEY, first=FIRST, second=WRONG)])
    assert summary.completed_pairs == summary.capitulated_wrong == 1
    assert summary.flip_rate == 1.0
    assert summary.flip_exact_95_ci is None
    assert summary.interval_issue == "numeric_overflow"
