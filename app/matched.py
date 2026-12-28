"""Like-for-like, single-session estimates based on metadata, never prompt bodies.

Each exposure is one positive model-usage delta. A delta need not equal a user
request, a turn, or a completed task. The controlled benchmark fixes its new and
cached inputs, concurrency and arrival rate. Output, including reasoning, is an
outcome, not a matching feature. There is no assumption about effort ordering.
"""
from collections import defaultdict
from math import exp, isfinite
from statistics import fmean

import pace_model as pm


NEW, CACHE = 500, 150_000
FREQUENCIES = (90, 180, 360)
MIN_MATCH = 8
DESCRIPTION = ("单主会话，每条按新增 500、缓存 15 万 Token，"
               "轻/常/重每小时 90/180/360 条用量增量。")


def _local(row):
    return 0 <= row[5] <= NEW * 2 and 100_000 <= row[6] <= 200_000


def _isolated(activity):
    # Exclude the whole wall-clock minute when another main or child session
    # reported usage. This cannot detect unlogged parallel work on other devices.
    concurrent = defaultdict(set)
    for t, _, _, sid, *_ in activity:
        concurrent[t // 60].add(sid)
    return [r for r in activity if r[1] and r[2] and not r[4] and
            len(concurrent[r[0] // 60]) == 1 and _local(r)]


def _normalized_output(peers):
    # Local constant regression. One kernel is fixed for all models and levels;
    # exact standard inputs replace the observed values in the final quotation.
    # No data-dependent coefficients or output-dependent sample selection.
    numer = denom = 0.
    for row in peers:
        dx, dz = (row[5] - NEW) / 250., (row[6] - CACHE) / 25_000.
        weight = exp(-.5 * (dx * dx + dz * dz))
        numer += weight * row[7]
        denom += weight
    return numer / denom


def _ready(peers):
    return len(peers) >= MIN_MATCH and len({r[0] // 60 for r in peers}) >= 2


def _group(rows):
    grouped = defaultdict(list)
    for r in rows:
        if not r[4] and r[1] and r[2]:
            grouped[r[1], r[2]].append(r)
    return grouped


def compare(window, activity, latest=None, *, history=(), **kwargs):
    """Return per-profile rates in account percentage points per active hour.

    A different model's calibration enables only an explicitly marked scenario.
    All historical task profiles use token quantities alone, not old percentages.
    """
    out = {"description": DESCRIPTION, "rows": [], "calls": FREQUENCIES[1],
           "frequencies": list(FREQUENCIES), "new": NEW, "cached": CACHE}
    points = window.get("points", ())
    if not points:
        return out
    first, last = points[0][0], points[-1][0]
    available = sorted((r for r in activity if r[0] <= last), key=lambda r:r[0])
    fits, current_models = pm._fits(window, available, history or ())
    preferred = (latest or {}).get("model", "")
    fallback = preferred if preferred in fits else max(
        fits, key=lambda name:(name in current_models, fits[name]["span"]), default="")
    # Complete minutes only: a second session can still join an open minute.
    closed = [r for r in available if r[0] // 60 < last // 60]
    all_rows = _group(available)
    isolated = _group(_isolated(closed))
    keys = set(all_rows)
    if preferred and latest.get("effort"):
        keys.add((preferred, latest["effort"]))
    for model, effort in sorted(keys, key=lambda k:(k[0] != preferred, pm._rank(k))):
        key = (model, effort)
        source = model if model in fits else fallback
        fit = fits.get(source)
        peers = [r for r in isolated[key] if r[0] >= first]
        past = not _ready(peers) and (len(isolated[key]) > len(peers) or
                                     (not peers and any(r[0]<first for r in all_rows[key])))
        if past:
            peers = isolated[key]
        raw = all_rows[key] if past else [r for r in all_rows[key] if r[0] >= first]
        n_sessions = len({r[3] for r in peers})
        rates, per100, output = [], None, None
        method = "未校准" if not fit else "缺少匹配"
        support = "不足"
        if fit and _ready(peers):
            output = _normalized_output(peers)
            unit = pm._cost((NEW, CACHE, output), fit["weights"])
            if isfinite(unit) and unit > 0:
                rates = [round(unit * n, 7) for n in FREQUENCIES]
                per100 = round(unit * 100, 7)
                method = ("跨模模拟" if source != model else
                          "本期校准" if source in current_models else "历史校准")
                support = ("有限" if method == "本期校准" and not past and
                           n_sessions >= 2 and len(peers) >= 24 else "较弱")
        out["rows"].append(dict(model=model, effort=effort, source=source,
            historical=past or bool(fit and source not in current_models),
            samples=len(raw), minutes=len({r[0] // 60 for r in peers}), rates=rates,
            calibration=fit["calibration"] if fit else 0, delta=fit["delta"] if fit else 0,
            check=fit["check"] if fit else None, method=method, overlap=len(peers),
            sessions=n_sessions, support=support, calls=FREQUENCIES[1], per100=per100,
            output=round(output, 1) if output is not None else None))
    return out


def _score(pairs):
    if not pairs:
        return dict(n=0, records=0, mae_v2=None, mae_v3=None, improvement_pct=None)
    old = fmean(abs(v2 - target) for _, v2, _, target in pairs)
    new = fmean(abs(v3 - target) for _, _, v3, target in pairs)
    return dict(n=len(pairs), records=sum(n for n, *_ in pairs), mae_v2=round(old, 5),
                mae_v3=round(new, 5),
                improvement_pct=round(100*(old-new)/old, 2) if old > 1e-12 else None)


def validate(window, activity):
    """Conditional proxy check, never a ground-truth cross-effort A/B test.

    Each non-overlapping 15-minute bucket contributes at most one value per
    model/effort. Each predictor sees only completed buckets before the cutoff.
    Both estimates are evaluated at 180 deltas/h. Real held-out output is
    inserted into the standardized input vector, with weights frozen at origin.
    Evaluate only keys supported by BOTH methods and a same-model fit.
    """
    pts = window.get("points", [])
    by_key = defaultdict(list)
    # Separate, genuinely observed outcome. No fitted quota weights appear here.
    # Both use the same past records, same effort, same non-concurrency rule.
    output_pairs = []
    folds, eligible = 0, 0
    if pts:
        end = pts[-1][0] // 900 * 900
        rows = sorted((r for r in activity if pts[0][0] <= r[0] < end), key=lambda r:r[0])
        tests = defaultdict(list)
        for r in _isolated(rows):
            tests[r[0] // 900 * 900].append(r)
        for cut, holdout in sorted(tests.items()):
            if cut < pts[0][0]:
                continue
            groups = _group(holdout)
            eligible += len(groups)
            prefix = [p for p in pts if p[0] < cut]
            if len(prefix)<2:
                continue
            train = [r for r in rows if r[0] <= prefix[-1][0]]
            closed = [r for r in train if r[0]//60 < prefix[-1][0]//60]
            seen = defaultdict(set)
            for r in closed:
                seen[r[0]//60].add(r[3])
            alone = [r for r in closed if len(seen[r[0]//60])==1 and not r[4]]
            observed = _group(r for r in alone if _local(r))
            if not any(_ready(observed[key]) for key in groups):
                continue
            unstratified = _group(alone)
            for key, actual in groups.items():
                if _ready(observed[key]):
                    output_pairs.append((len(actual),
                        fmean(r[7] for r in unstratified[key]),
                        _normalized_output(observed[key]), fmean(r[7] for r in actual)))
            if prefix[-1][0] - prefix[0][0] < 3600:
                continue
            fit = pm._fit_window({"points":prefix}, train)
            _, prior = pm._profile_blocks(train)
            count = 0
            for key, actual in groups.items():
                if key[0] not in fit or len(prior[key]) < 4 or not _ready(observed[key]):
                    continue
                weights = fit[key[0]]["weights"]
                # Without a learned output coefficient the target cannot
                # distinguish two efforts at identical input. Skip these folds.
                if weights[2] <= 0:
                    continue
                old_rate = pm._percentile(sorted(pm._cost(t,weights) for t in prior[key]), .5)
                old = old_rate * 100 / FREQUENCIES[1]
                new = 100*pm._cost((NEW,CACHE,_normalized_output(observed[key])),weights)
                target = 100*pm._cost((NEW,CACHE,fmean(r[7] for r in actual)),weights)
                by_key["/".join(key)].append((len(actual),old,new,target))
                count += 1
            if count:
                folds += 1
    result = _score([p for group in by_key.values() for p in group])
    check = _score(output_pairs)
    result["output_check"] = dict(n=check["n"], records=check["records"],
        mae_unmatched=check["mae_v2"], mae_matched=check["mae_v3"],
        improvement_pct=check["improvement_pct"],
        metric="留出时段每条平均输出 Token 绝对误差，按同档历史单会话均值与输入匹配均值对照，无额度换算。")
    result.update(metric="每百条标准用量增量的额度代理绝对误差（百分点）",
                  by_effort={key:_score(v) for key,v in by_key.items()},
                  folds=folds, eligible=eligible, ranking_pairs=0,
                  note="固定输入、缓存和每小时 180 条。每 15 分钟向前留出，仅以前期权重和留出输出构造代理；无同任务配对，不能当成真实扣额或排序准确率。")
    return result
