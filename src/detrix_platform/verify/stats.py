"""The only place detrix_xrd computes a rate, a bound or an interval (spec sections 2 and 6). Stdlib only.

`binomial_upper_bound` is moved from the escalation package (escalation.py:103-117 at 337ae9af).
`paired_bootstrap_ci` follows the cluster resampling in gixrd_effort.py:571-596 at 8e4534e6.
`p3_upper_bound` is the one cluster-aware rule for the P3 wrong-definitive bound: it never validates
"<=2%" from a zero-error bootstrap or from repeated rows of fewer than 149 independent clusters.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Hashable, Sequence
from typing import Any

TOO_FEW = "too few to conclude"
MIN_CLUSTERS = 30


def rate(numerator: int | float, denominator: int | float) -> float:
    """A plain ratio that refuses a zero or negative denominator instead of reporting 0."""
    if denominator <= 0:
        raise ZeroDivisionError(f"rate with denominator {denominator}: an empty set has no rate")
    return numerator / denominator


def _binom_cdf(k: int, n: int, p: float) -> float:
    if p == 0:
        return 1.0
    if p == 1:
        return float(k == n)
    # Combine the coefficient and powers before exponentiating: the coefficient alone can
    # overflow, and the powers alone can underflow, even when their product is substantial.
    log_factorial = math.lgamma(n + 1)
    log_p, log_q = math.log(p), math.log1p(-p)
    return math.fsum(
        math.exp(log_factorial - math.lgamma(j + 1) - math.lgamma(n - j + 1)
                 + j * log_p + (n - j) * log_q)
        for j in range(k + 1)
    )


def binomial_upper_bound(wrong: int, n: int, confidence: float = 0.95) -> float:
    """One-sided exact (Clopper-Pearson) upper bound on a binomial rate. Independent cases only."""
    if n <= 0:
        raise ZeroDivisionError("binomial_upper_bound with n == 0: no cases, no bound")
    if not 0 <= wrong <= n:
        raise ValueError(f"wrong={wrong} outside 0..n={n}")
    if not 0 < confidence < 1:
        raise ValueError(f"confidence {confidence} outside (0, 1)")
    alpha = 1 - confidence
    if wrong == n:
        return 1.0
    if wrong == 0:
        return 1 - alpha ** (1 / n)
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if _binom_cdf(wrong, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _percentile_interval(draws: list[float], confidence: float) -> tuple[float, float]:
    draws = sorted(draws)
    tail = (1 - confidence) / 2
    # Round away float error first: (1 - 0.95) / 2 * 2000 is 50.00000000000004, whose ceiling would shift the
    # lower index from 49 (gixrd_effort's draws[49]) to 50.
    lo = max(math.ceil(round(len(draws) * tail, 9)) - 1, 0)
    hi = min(math.floor(round(len(draws) * (1 - tail), 9)), len(draws) - 1)
    return draws[lo], draws[hi]


def _groups(values: Sequence[Any], clusters: Sequence[Hashable]) -> list[list[Any]]:
    if len(values) != len(clusters):
        raise ValueError(f"{len(values)} values but {len(clusters)} cluster keys")
    grouped: dict[Hashable, list[Any]] = defaultdict(list)
    for value, key in zip(values, clusters, strict=True):
        grouped[key].append(value)
    return list(grouped.values())


def paired_bootstrap_ci(
    pairs: Sequence[tuple[float, float]],
    cluster_key: Sequence[Hashable],
    n_boot: int = 2000,
    seed: int = 1103,
    confidence: float = 0.95,
    statistic: str = "mean_difference",
) -> tuple[float, float] | None:
    """Interval for a paired statistic over cases, resampling whole clusters (one key per pair).

    Both arms must cover the same cases: the caller passes one (a, b) pair per case.
    statistic "mean_difference" is mean(a - b). "relative_reduction" is (sum a - sum b) / sum a per
    resample (effort saved relative to arm a); it returns None when a resample has sum a == 0.
    The same seed and pairs give the same resamples for both statistics.
    """
    if statistic not in ("mean_difference", "relative_reduction"):
        raise ValueError(f"unknown paired statistic {statistic!r}")
    groups = _groups(list(pairs), cluster_key)
    if len(groups) < 2:
        raise ValueError(f"paired_bootstrap_ci needs at least 2 clusters, got {len(groups)}")
    rng = random.Random(seed)
    draws = []
    for _ in range(n_boot):
        sample = [pair for group in rng.choices(groups, k=len(groups)) for pair in group]
        total_a, total_b = sum(a for a, _ in sample), sum(b for _, b in sample)  # gixrd_effort's float order
        if statistic == "mean_difference":
            draws.append((total_a - total_b) / len(sample))
        elif not total_a:
            return None
        else:
            draws.append((total_a - total_b) / total_a)
    return _percentile_interval(draws, confidence)


def p3_upper_bound(
    cases: Sequence[tuple[Hashable, bool]],
    confidence: float = 0.95,
    target: float = 0.02,
    min_clusters: int = MIN_CLUSTERS,
    n_boot: int = 2000,
    seed: int = 1103,
) -> dict[str, Any]:
    """Accepted-case wrong-definitive rate with a conservative independent-cluster bound.

    `cases` holds one (cluster_id, wrong_definitive) row per accepted case. A cluster is one
    independent specimen or study. The headline estimand stays the accepted-case rate
    (wrong_cases / case_count). The bound is always the exact Clopper-Pearson bound over
    clusters, counting a cluster as wrong when any of its cases is wrong. When every case is
    its own cluster this equals the exact case-level bound. A cluster bootstrap interval is
    added only when wrong_cases > 0 and cases repeat clusters; it is never used to validate.
    """
    if not cases:
        raise ZeroDivisionError("p3_upper_bound with no accepted cases: no rate, no bound")
    by_cluster: dict[Hashable, list[bool]] = defaultdict(list)
    for cluster, wrong in cases:
        by_cluster[cluster].append(bool(wrong))
    case_count = len(cases)
    cluster_count = len(by_cluster)
    wrong_cases = sum(bool(w) for _, w in cases)
    wrong_clusters = sum(any(v) for v in by_cluster.values())
    clustered = case_count > cluster_count
    upper = binomial_upper_bound(wrong_clusters, cluster_count, confidence)

    bootstrap = None
    if clustered and wrong_cases > 0 and cluster_count >= 2:
        rng = random.Random(seed)
        groups = list(by_cluster.values())
        draws = []
        for _ in range(n_boot):
            sample = [w for g in rng.choices(groups, k=len(groups)) for w in g]
            draws.append(sum(sample) / len(sample))
        bootstrap = _percentile_interval(draws, confidence)

    validated = cluster_count >= min_clusters and upper <= target
    if cluster_count < min_clusters:
        label = TOO_FEW
    elif validated:
        label = f"validated at <={target:.0%}"
    else:
        label = f"not validated at <={target:.0%}"
    return {
        "estimand": "accepted-case wrong-definitive rate",
        "wrong_cases": wrong_cases,
        "case_count": case_count,
        "rate": wrong_cases / case_count,
        "wrong_clusters": wrong_clusters,
        "cluster_count": cluster_count,
        "clustered": clustered,
        "upper_bound": upper,
        "bound_method": "exact Clopper-Pearson over independent clusters"
        + (" (conservative: a cluster is wrong if any case is)" if clustered else ""),
        "confidence": confidence,
        "cluster_bootstrap_ci": bootstrap,
        "validated": validated,
        "label": label,
    }
