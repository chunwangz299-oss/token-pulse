"""Estimate single-session scenarios from local activity and account percentage readings.

No official token price, API cost or hard-coded effort multiplier is used.
An alternative model with no calibration is always flagged as a simulation.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta
from math import isfinite
from statistics import fmean

ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "ultra", "max", "extended")
MIN_BLOCKS = 5
GAP = 5 * 60


def _intervals(points, activity):
    """Disjoint, single-model windows. Avoid integer jitter, gaps and overlapping attribution."""
    by_model = defaultdict(list)
    if not points:
        return by_model
    start, base = points[0]
    last, peak = start, base
    moments = [a[0] for a in activity]
    for t, used in points[1:]:
        if t - last > GAP or used < peak - 1.01 or t < last:
            # A late response can carry an older percentage. Never charge its
            # recovery as fresh consumption inside the same reset window.
            start, last = t, t
            peak = base = max(peak, used)
            continue
        last, peak = t, max(peak, used)
        if t - start < 12 * 60:
            continue
        rows = activity[bisect_right(moments, start):bisect_right(moments, t)]
        models = {r[1] for r in rows}
        if len(models) == 1 and len(rows) >= 3:
            values = tuple(sum(row[i] for row in rows) for i in (5, 6, 7))
            if sum(values) > 0:
                by_model[rows[0][1]].append((values, peak - base, t - start))
        start, base = t, peak
    return by_model


def habit(activity, now):
    """Average nonoverlapping local main-session minutes on 7 complete local dates."""
    today=datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0)
    start=(today-timedelta(days=7)).timestamp()
    end=today.timestamp()
    if not any(r[0]<=start and not r[4] for r in activity):
        return None
    minutes={r[0]//60 for r in activity if not r[4] and start<=r[0]<end}
    return round(len(minutes)/7,1) if minutes else None


def _fit(blocks):
    # Fit a nonnegative share of the total measured burn to each of three token types.
    # On the simplex these shares cannot create negative billing or extrapolate
    # beyond the observed total. Mild shrinkage regularizes correlated inputs.
    y = sum(v for _, v, _ in blocks)
    if len(blocks) < 4 or y < 4:
        return None
    totals = [sum(row[0][i] for row in blocks) for i in range(3)]
    if not all(totals):
        return None
    obs = [(tuple(x[k]*y/totals[k] for k in range(3)), spent) for x, spent, _ in blocks]
    best, weights = float("inf"), None
    for i in range(21):
        for j in range(21-i):
            a, b, c = i/20, j/20, (20-i-j)/20
            loss = fmean((a*x+b*z+c*w-v)**2 for (x,z,w),v in obs)
            loss += .15 * ((a-1/3)**2 + (b-1/3)**2 + (c-1/3)**2)
            if loss < best:
                best, weights = loss, (a, b, c)
    return tuple(y*w/t for w,t in zip(weights,totals))


def _cost(x, weights):
    return sum(v*w for v,w in zip(x,weights))


def _calibrate(blocks):
    elapsed = sum(b[2] for b in blocks)
    delta = sum(b[1] for b in blocks)
    if len(blocks) < MIN_BLOCKS or elapsed < 3600 or delta < 5:
        return None
    weights = _fit(blocks)
    if weights is None:
        return None
    # Temporal holdout of last quarter, for diagnostics. Refit on all data above.
    split = len(blocks)-max(2,len(blocks)//4)
    earlier = _fit(blocks[:split])
    error = None
    if earlier and split >= 4:
        error = round(fmean(abs(_cost(row,earlier)-spent) for row,spent,_ in blocks[split:]),2)
    return dict(weights=weights, calibration=len(blocks), delta=round(delta,2),
                check=error, span=elapsed//60)


def _profile_blocks(rows):
    """Group active minutes into short observations per primary session.

    A child never masquerades as an independent user workload. Simultaneous parent
    sessions yield separate observations. A partly filled minute still counts as
    one minute. No idle gaps are turned into a zero-burn workload.
    """
    minutes = defaultdict(lambda: defaultdict(lambda: [0,0,0]))
    for t,model,effort,session,child,a,c,o in rows:
        if child or not effort or not model:
            continue
        sums = minutes[model,effort,session][t//60]
        sums[0] += a
        sums[1] += c
        sums[2] += o
    samples = defaultdict(list)
    counts = defaultdict(int)
    for (model, effort, _), bins in minutes.items():
        key = (model,effort)
        counts[key] += len(bins)
        group, last = [], None
        for minute, triple in sorted(bins.items()):
            if last is not None and minute-last > 3:
                group.clear()
            group.append(triple)
            if len(group)==3:
                samples[key].append(tuple(sum(col)*20 for col in zip(*group)))
                group.clear()
            last=minute
    return counts,samples


def _percentile(values,q):
    index=(len(values)-1)*q
    i=int(index)
    return values[i]+(values[min(i+1,len(values)-1)]-values[i])*(index-i)


def _rank(key):
    model, effort = key
    return (model, ORDER.index(effort) if effort in ORDER else 50, effort)


def _fit_window(window, activity):
    pts = window.get("points", ())
    if len(pts) < 2:
        return {}
    first, last = pts[0][0], pts[-1][0]
    rows = [r for r in activity if first <= r[0] <= last]
    raw = _intervals(pts, rows)
    return {m: fit for m, blocks in raw.items() if (fit := _calibrate(blocks))}


def _fits(window, activity, history):
    # Never pool percentage points across plans, bucket lengths or resets.
    # If the latest bucket just opened, borrow ONE older calibration per model.
    current = _fit_window(window, activity)
    fits = dict(current)
    first = window["points"][0][0]
    if window.get("plan") and window.get("minutes"):
        older = [w for w in history if w.get("points") and
                 w["points"][-1][0] < first and w.get("plan") == window["plan"] and
                 w.get("minutes") == window["minutes"] and
                 w.get("reset",0) < window.get("reset",0)-15]
        for prior in sorted(older, key=lambda w:w["points"][-1][0], reverse=True):
            for model, fit in _fit_window(prior, activity).items():
                fits.setdefault(model, fit)
    return fits, set(current)


def compare(window, activity, latest, history=()):
    """Summaries only. Old plan token profiles are usable, old plan quota deltas aren't."""
    points = window["points"]
    if not points or not activity:
        return []
    start,end=points[0][0],points[-1][0]
    usable=[r for r in activity if r[0]<=end]
    current=[r for r in usable if r[0]>=start]
    fitted, present = _fits(window, usable, history)
    counts, profiles = _profile_blocks(current)
    older, previous = _profile_blocks(usable)
    preferred = (latest or {}).get("model","")
    anchor = preferred if preferred in fitted else max(fitted,key=lambda k:fitted[k]["span"],default="")
    keys=set(older)
    if preferred and latest.get("effort"):
        keys.add((preferred, latest["effort"]))
    result=[]
    for model, effort in sorted(keys,key=lambda k:(k[0]!=preferred,_rank(k))):
        key=(model,effort)
        historical=len(profiles[key])<4 and len(previous[key])>len(profiles[key])
        rows=previous[key] if historical else profiles[key]
        n=older[key] if historical else counts[key]
        ref=model if model in fitted else anchor
        fit=fitted.get(ref)
        rates=[]
        if fit and len(rows)>=4:
            speeds=sorted(_cost(triple,fit["weights"]) for triple in rows)
            if all(isfinite(x) and x>0 for x in speeds):
                rates=[round(_percentile(speeds,q),5) for q in (.25,.5,.75)]
        result.append(dict(model=model, effort=effort, source=ref, historical=historical,
                           priorFit=bool(fit and ref not in present),
                           samples=len(rows), minutes=n, rates=rates,
                           calibration=fit["calibration"] if fit else 0,
                           delta=fit["delta"] if fit else 0, check=fit["check"] if fit else None))
    return result

