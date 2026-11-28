"""Robust statistics for repeated measurements.

Benchmarks have few repetitions (typically 5) and occasional disturbed passes, so everything here is
median-based: median, interquartile range, MAD outlier flags and a percentile bootstrap interval of the median.
"""

import functools
import math
import random
import statistics

MAD_SCALE = 1.4826  # makes MAD comparable to a standard deviation for normal data
OUTLIER_Z = 3.5
MIN_CI_VALUES = 5


def quantile(values, q):
    v = sorted(values)
    if not v:
        raise ValueError("no values")
    pos = (len(v) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def outliers(values):
    """Indices of values whose robust z-score exceeds 3.5 (Iglewicz and Hoaglin)."""
    if len(values) < 3:
        return []
    med = statistics.median(values)
    mad = statistics.median(abs(x - med) for x in values) * MAD_SCALE
    if mad == 0:
        return []
    return [i for i, x in enumerate(values) if abs(x - med) / mad > OUTLIER_Z]


def bootstrap_ci(values, level=0.95, rounds=2000, seed=7):
    """Percentile bootstrap interval of the median; deterministic for reproducible summaries.

    None below five values. With so few values the bootstrap interval is simply [min, max], and that range
    covers the true median with probability 1 - 2 * 0.5 ** n: 75 % for three values and 87.5 % for four,
    which must not be called a 95 % interval. With five values it is 93.75 %, the smallest sample for which
    the label is fair; that is also the default number of passes.

    The resamples are those that `rounds` successive calls of `random.Random(seed).choices(values, k=len(values))`
    draw, the way every stored interval was computed. The picks do not depend on the values, so they are drawn once
    per sample size (`_picks`), and the medians follow from the order of the values alone (`_middle_ranks`): the
    same medians, at a small fraction of the cost.
    """
    n = len(values)
    if n < MIN_CI_VALUES:
        return None
    order = sorted(range(n), key=values.__getitem__)
    ranks = [0] * n
    for r, i in enumerate(order):
        ranks[i] = r
    ordered = [values[i] for i in order]
    lows, highs = _middle_ranks(tuple(ranks), rounds, seed)
    if n % 2:  # the median of a resample is its pick of middle rank; `lows` is already in ascending order
        meds = [ordered[k] for k in lows]
    else:  # statistics.median: (data[n // 2 - 1] + data[n // 2]) / 2 of the sorted resample
        meds = sorted((ordered[lo] + ordered[hi]) / 2 for lo, hi in zip(lows, highs))
    a = (1 - level) / 2
    return [quantile(meds, a), quantile(meds, 1 - a)]


@functools.lru_cache(maxsize=8)
def _picks(n, rounds, seed):
    """The indices that `random.Random(seed).choices(values, k=n)` picks in each of `rounds` resamples.

    Without weights, `choices` takes `population[floor(random() * len(population))]` for every pick, so which
    indices it picks depends on the seed and the number of values only, never on the values. They are drawn once
    per sample size, in the same order as before, and shared by every series of that size.
    """
    rng = random.Random(seed)
    population = range(n)
    return tuple(tuple(rng.choices(population, k=n)) for _ in range(rounds))


@functools.lru_cache(maxsize=1024)
def _middle_ranks(ranks, rounds, seed):
    """For values whose ranks (0 = smallest, ties broken by position) are `ranks`: the ranks of the two middle
    picks of every resample, as two tuples (the same pick twice for an odd count, then in ascending order).

    A median depends only on the order of the values, never on their size, so this is shared by every series whose
    values come in the same order: there are 120 orders of five values and 720 of six. The cache holds at most
    1,024 orders, up to about 32 MB with the default 2,000 rounds.
    """
    n = len(ranks)
    lo, hi = (n - 1) // 2, n // 2
    middles = []
    for picks in _picks(n, rounds, seed):
        r = sorted(ranks[i] for i in picks)
        middles.append((r[lo], r[hi]))
    if n % 2:
        lows = tuple(sorted(m[0] for m in middles))
        return lows, lows
    return tuple(m[0] for m in middles), tuple(m[1] for m in middles)


def summarize(values):
    """Summary of one metric over passes. None values (metric unavailable in a pass) are ignored."""
    v = [float(x) for x in values if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not v:
        return None
    med = statistics.median(v)
    out = {
        "median": med,
        "min": min(v),
        "max": max(v),
        "n": len(v),
        "iqr": [quantile(v, 0.25), quantile(v, 0.75)],
        "ci95": bootstrap_ci(v),
        "cv": (statistics.pstdev(v) / statistics.fmean(v)) if len(v) > 1 and statistics.fmean(v) else 0.0,
        "outliers": outliers(v),
    }
    return out


def geomean(values):
    v = [x for x in values if x and x > 0]
    if not v:
        return None
    return math.exp(sum(math.log(x) for x in v) / len(v))
