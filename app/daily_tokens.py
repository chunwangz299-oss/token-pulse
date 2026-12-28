"""Causal local-token equivalents for one percentage point of account quota.

Input rows are the daily_activity schema from usage_reader. Their three token
columns already separate fresh input from cached input and include reasoning in
output. An unidentified call still belongs to the local total. A quota point
has no fixed token price, and unobserved activity cannot be recovered here.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite, log
from statistics import median


_DAY = 86400
_MAX_GAP = 15 * 60
_MIN_DELTA = 3
_MIN_RECORDS = 5


@dataclass
class _Block:
    end: int
    current: bool
    delta: float
    rate: float
    fractions: tuple
    model: float
    effort: float


def _periods(window, history, at):
    """Read only the past prefix of each period, preferring the newest clock.

    Late replies with the preceding reset timestamp must not be counted again
    after the new clock starts. The first VISIBLE sample sets that boundary.
    """
    plan, duration, reset = window.get("plan"), window["minutes"], window["reset"]
    cutoff = at + 1
    seen = set()
    others = (w for w in history if plan and w.get("plan") == plan and
              w.get("minutes") == duration and w.get("reset", 0) < reset - 15)
    for w in [window] + sorted(others, key=lambda x: x["reset"], reverse=True):
        end = w["reset"]
        start = max(end - duration * 60 - 15, at - 31 * _DAY)
        points = {t: v for t, v in w.get("points", ())
                  if start <= t <= min(at, end) and t < cutoff and 0 <= v <= 100}
        if not points or any(abs(end - r) <= 15 for r in seen):
            continue
        seen.add(end)
        cutoff = min(points)
        yield sorted(points.items()), w is window


def _mix(rows, model="", effort=""):
    actual = [0, 0, 0]
    same = tier = 0
    for r in rows:
        actual[0] += r[5]
        actual[1] += r[6]
        actual[2] += r[7]
        if model and r[1] == model:
            tokens = r[5] + r[6] + r[7]
            same += tokens
            if effort and r[2] == effort:
                tier += tokens
    total = sum(actual)
    return total, tuple(x / total for x in actual), same / total, tier / total


def _target(rows, at, latest):
    # Never infer a historical selection from the present desktop's settings.
    recent = [r for r in rows if r[0] >= at - 3 * _DAY]
    model, effort = "", ""
    if (latest and latest.get("model") and latest.get("at") is not None and
            at - 3 * _DAY <= latest["at"] <= at):
        model, effort = latest["model"], latest.get("effort", "")
    else:
        main = next((r for r in reversed(recent) if r[1] and not r[4]), None)
        if main:
            model, effort = main[1:3]
    matching = [r for r in recent if not model or r[1] == model]
    tier = [r for r in matching if effort and r[2] == effort]
    sample = (tier if len(tier) >= _MIN_RECORDS else matching)[-64:]
    return model, effort, _mix(sample)[1] if len(sample) >= _MIN_RECORDS else None


def _blocks(points, current, times, rows, model, effort):
    """Disjoint (start, end] intervals. Wait for several quota ticks to
    reduce rounding noise. Discard incomplete tails, idle gaps and reversals.
    """
    last, base = points[0]
    peak = base
    left = bisect_right(times, last)
    for t, used in points[1:]:
        gap = t - last > _MAX_GAP
        last = t
        if gap or used < peak - 1.01:
            # A late lower reading followed by recovery is not new spending.
            base = peak = max(used, peak)
            left = bisect_right(times, t)
            continue
        peak = max(peak, used)
        if peak - base < _MIN_DELTA:
            continue
        right = bisect_right(times, t)
        if right - left < _MIN_RECORDS:
            # No matching local activity, or already at the service ceiling.
            if right == left or peak >= 100:
                left, base = right, peak
            continue
        total, mix, matched, same_level = _mix(rows[left:right], model, effort)
        delta = peak - base
        yield _Block(t, current, delta, total / delta, mix, matched, same_level)
        left, base = right, peak


def _weight(b, at, target):
    # The tier affects similarity only. No prescribed ordering of effort costs.
    age = 2 ** (-(at - b.end) / (3 * _DAY))
    proximity = 1.0
    if target:
        # Compare compositions in log space so high-cache workloads with small
        # but different fresh-input and output shares can be distinguished.
        distance = sum(abs(log((x + .001) / (y + .001)))
                       for x, y in zip(b.fractions, target))
        proximity /= 1 + distance
    return min(b.delta, 2 * _MIN_DELTA) * age * proximity * (1 + 2 * b.model + b.effort)


def estimate(window, history, activity, at, latest=None):
    """Estimate local tokens per account point using data available at 'at'.

    'n' counts accepted disjoint intervals. 'delta' is their raw quota sum.
    A qualitative support flag is not a statistical confidence percentage.
    Returns None when no conversion is supportable.
    """
    if not window or not window.get("minutes") or not window.get("reset"):
        return None
    rows = sorted((r for r in activity if at - 31 * _DAY <= r[0] <= at and
                   len(r) >= 8 and all(0 <= x <= 2**53 - 1 for x in r[5:8]) and
                   any(r[5:8])), key=lambda x: x[0])
    if not rows:
        return None
    times = [r[0] for r in rows]
    model, effort, target = _target(rows, at, latest)
    blocks = [b for points, current in _periods(window, history or (), at)
              for b in _blocks(points, current, times, rows, model, effort)]
    peers = [b for b in blocks if b.model >= .5]
    comparable = len(peers) >= 2
    if comparable:
        blocks = peers
    if len(blocks) < 2:
        return None
    center = median(log(b.rate) for b in blocks)
    spread = median(abs(log(b.rate) - center) for b in blocks)
    limit = max(log(3), 3 * 1.4826 * spread)
    blocks = [b for b in blocks if abs(log(b.rate) - center) <= limit]
    if len(blocks) < 2:
        return None
    if len(blocks) == 2 and max(b.rate for b in blocks) > 4 * min(b.rate for b in blocks):
        return None
    weights = [_weight(b, at, target) for b in blocks]
    rate = sum(w * b.rate for w, b in zip(weights, blocks)) / sum(weights)
    if not isfinite(rate) or rate <= 0:
        return None
    effective = sum(weights) ** 2 / sum(w * w for w in weights)
    supported = (comparable and effective >= 3 and spread <= log(1.5)
                 and max(b.end for b in blocks) >= at - 3 * _DAY)
    if not comparable:
        source = "同套餐混合" if window.get("plan") else "本期混合"
    elif all(b.current for b in blocks):
        source = "本期同模型"
    elif any(b.current for b in blocks):
        source = "本期与历史同模型"
    else:
        source = "历史同模型"
    return dict(rate=rate, source=source, confidence="一般" if supported else "偏低",
                n=len(blocks), delta=sum(b.delta for b in blocks))
