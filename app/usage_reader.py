"""本地 Codex 用量。保留用量和必要的模型元数据，不保存会话内容。"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
from pathlib import Path
from zlib import crc32


_session_numbers = count(1)
_model = re.compile(r"(?:gpt-|codex-|o[1-9])[a-z0-9._-]{0,55}")
_efforts = frozenset(("none", "minimal", "low", "medium", "high", "xhigh", "ultra", "max", "extended"))


@dataclass
class _Log:
    version: tuple = ()
    offset: int = 0
    check: tuple = ()
    previous: tuple | None = None
    tokens: list = field(default_factory=list)
    limits: list = field(default_factory=list)
    number: int = field(default_factory=lambda: next(_session_numbers))
    role: str = ""
    started: float = 0
    context: tuple | None = None


_cache: dict[Path, _Log] = {}
_lock = threading.Lock()


def _number(value, maximum=2**53 - 1):
    return type(value) in (int, float) and 0 <= value <= maximum


def _counts(entry):
    if not isinstance(entry, dict):
        return None
    values = (entry.get("input_tokens"), entry.get("cached_input_tokens", 0),
              entry.get("output_tokens"))
    if not all(_number(v) for v in values):
        return None
    raw_input, cached, output = map(int, values)
    # 缓存读取已在输入内，推理也已在输出内。
    return raw_input - min(raw_input, cached), min(raw_input, cached), output


def _usage(log, ts, info):
    if not isinstance(info, dict):
        return
    total = _counts(info.get("total_token_usage"))
    last = _counts(info.get("last_token_usage"))
    prev = log.previous
    if total is not None:
        log.previous = total
        if total == prev:
            return
    elif last is not None and prev is not None:
        # 只有单次用量时同步推进基线，下一次恢复累计值时不会重复计入。
        log.previous = tuple(a + b for a, b in zip(prev, last))
    # 会话首次报告或计数回退时，累计值可能包含从父会话继承的上下文。
    # 有连续累计时使用差值，补上两次快照之间遗漏的请求。
    delta = last
    first = prev is None
    if total is not None and prev is not None:
        diff = tuple(a - b for a, b in zip(total, prev))
        if min(diff) >= 0:
            delta = diff
    if delta and any(delta):
        ctx = log.context if log.context and ts >= log.context[0] else None
        log.tokens.append((ts, total, last, delta, first, ctx, log.number, log.role))


def _metadata(log, kind, ts, payload):
    # 分支日志会重放父窗口的 session_meta 和 turn_context。首次来源才是该文件的身份。
    if kind == "session_meta":
        if not log.role:
            source = payload.get("source")
            log.started = ts
            if isinstance(source, dict) and isinstance(source.get("subagent"), dict):
                log.role = "child" if "thread_spawn" in source["subagent"] else "ignore"
            elif isinstance(source, str) and source in ("vscode", "cli", "exec", "appServer", "app_server"):
                log.role = "main"
            else:
                log.role = "ignore"
        return
    if log.role not in ("main", "child") or ts < log.started:
        return
    if log.context and ts < log.context[0]:
        return
    model, effort = payload.get("model"), payload.get("effort")
    if not isinstance(model, str) or not _model.fullmatch(model) or model.startswith("codex-auto-review"):
        log.context = None
        return
    if not isinstance(effort, str) or effort not in _efforts:
        effort = ""
    log.context = (ts, model, effort)


def _limits(log, ts, limits):
    if not isinstance(limits, dict) or limits.get("limit_id", "codex") != "codex":
        return
    plan = limits.get("plan_type")
    if not isinstance(plan, str) or not re.fullmatch(r"[\w-]{1,64}", plan):
        plan = ""
    windows = []
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        mins, reset, pct = (window.get(k) for k in ("window_minutes", "resets_at", "used_percent"))
        if (_number(mins, 525600) and mins >= 1 and _number(reset, 253402300799)
                and reset > 0 and _number(pct, 100)):
            windows.append((int(mins), int(reset), pct))
    if windows:
        log.limits.append((ts, plan, windows))


def _parse(log, raw, cutoff, now):
    # 跳过正文，只有用量、回合配置及会话来源会参与解析。
    prefix = raw[:256]
    if not ((b'"token_count"' in prefix and b'"event_msg"' in prefix)
            or b'"turn_context"' in prefix or b'"session_meta"' in prefix):
        return False
    try:
        event = json.loads(raw)
        payload = event["payload"]
        kind = event["type"]
        if not isinstance(payload, dict):
            return False
        if kind not in ("session_meta", "turn_context") and (
                kind != "event_msg" or payload.get("type") != "token_count"):
            return False
        stamp = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        ts = stamp.timestamp()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RecursionError):
        return False
    if ts <= now + 60:
        if kind != "event_msg":
            _metadata(log, kind, ts, payload)
        elif ts >= cutoff:
            _usage(log, ts, payload.get("info"))
            _limits(log, ts, payload.get("rate_limits"))
        else:
            info = payload.get("info")
            if isinstance(info, dict):
                log.previous = _counts(info.get("total_token_usage")) or log.previous
    return True


def _read(path, version, cutoff, now):
    log = _cache.get(path)
    size = version[0]
    if log and log.version == version:
        return log
    with path.open("rb") as stream:
        # 校验上一条用量记录，同时识别同路径文件被截断后重新写入的情况。
        if log and log.check and size > log.version[0] and version[2:] == log.version[2:]:
            offset, length, checksum = log.check
            stream.seek(offset)
            if crc32(stream.read(length)) != checksum:
                log = None
        else:
            log = None
        if log is None:
            log = _Log()
        stream.seek(log.offset)
        # 固定本轮读取的末尾，避免跟随正在持续写入的日志。
        while log.offset < size:
            raw = stream.readline(size - log.offset)
            if not raw:
                break
            if _parse(log, raw, cutoff, now):
                log.check = log.offset, len(raw), crc32(raw)
            elif not raw.endswith(b"\n"):
                break  # 半行留待下一次刷新
            log.offset += len(raw)
        log.version = version
    return log


def _windows(observations):
    if not observations:
        return []
    observations.sort(key=lambda event: event[0])
    _, plan, latest = observations[-1]
    if not plan:
        for _, p, windows in reversed(observations):
            if p and any(a == b and abs(ra - rb) <= 15 for a, ra, _ in latest
                         for b, rb, _ in windows):
                plan = p
                break
    result = []
    for minutes, reset, _ in latest:
        start = reset - minutes * 60
        points = []
        for ts, kind, windows in observations:
            if ts < start - 15 or (kind and kind != plan):
                continue
            for duration, end, used in windows:
                # 同一周期的服务端重置戳偶有数秒抖动。
                if duration != minutes or abs(end - reset) > 15:
                    continue
                point = [int(ts), used]
                if points and points[-1][0] == int(ts):
                    points[-1] = point
                elif (len(points) > 1 and points[-2][1] == points[-1][1] == used
                      and points[-1][0] // 60 == int(ts) // 60):
                    points[-1] = point
                else:
                    points.append(point)
        if points:
            result.append(dict(minutes=minutes, reset=reset, plan=plan, points=points))
    return result


def _history(observations, active):
    """Collect separate series for past periods. Never concatenate different reset clocks."""
    buckets = defaultdict(list)
    for stamp, plan, limits in observations:
        if not plan:
            continue
        for mins, reset, used in limits:
            if stamp < reset-60*mins-15 or stamp>reset+15:
                continue
            if any(w['plan']==plan and w['minutes']==mins and abs(reset-w['reset'])<=15 for w in active):
                continue
            groups=buckets[plan,mins]
            group=next((g for g in reversed(groups) if abs(reset-g[0])<=15),None)
            if group is None:
                group=(reset,[])
                groups.append(group)
            group[1].append((stamp,plan,[(mins,reset,used)]))
    out=[]
    for groups in buckets.values():
        for _, rows in groups:
            out.extend(_windows(rows))
    return sorted(out,key=lambda w:w['points'][-1][0])


def _minutes(events, activity=None, daily_activity=None):
    bins = defaultdict(lambda: [0, 0, 0])
    exact, snapshots = set(), set()
    for ts, total, last, delta, first, ctx, number, role in sorted(events, key=lambda e: e[0]):
        # 已归档副本或分叉重放旧记录时，时间戳及两组计数一致。
        key = (ts, total, last)
        if key in exact:
            continue
        exact.add(key)
        if total is not None:
            # 子会话开头还可能用新的时间戳重复报告父会话最后一次计数。
            signature = (total, last)
            if first and signature in snapshots:
                continue
            snapshots.add(signature)
        bucket = bins[int(ts) // 60 * 60]
        for i, count in enumerate(delta):
            bucket[i] += count
        if activity is not None and ctx:
            activity.append([int(ts), ctx[1], ctx[2], number, role == "child", *delta])
        # Retain all deduplicated deltas at second resolution. A missing model
        # label is not missing usage. Keep legacy scenario attribution unchanged.
        if daily_activity is not None:
            daily_activity.append([int(ts), ctx[1] if ctx else "", ctx[2] if ctx else "",
                                   number, role == "child", *delta])
    return [[ts, *counts] for ts, counts in sorted(bins.items())]


def _model_summary(live, activity, now, cutoff):
    # 最新回合决定当前模型。旧对话的并行请求即使稍后完成，也不会抢占该回合。
    primary = {log.number: log.context for log in live if log.role == "main"
               and log.context and log.context[0] >= cutoff}
    latest = None
    last_seen = {sid: int(ctx[0]) for sid,ctx in primary.items()}
    recent = now - 120
    active = {sid for sid, ctx in primary.items() if ctx[0] >= recent}
    children = {log.number for log in live if log.role == "child"}
    agents = set()
    for ts, model, effort, sid, child, *_ in activity:
        if child:
            if sid in children and ts >= recent:
                agents.add(sid)
        elif sid in primary:
            if (model, effort) == primary[sid][1:]:
                last_seen[sid] = max(ts,last_seen[sid])
                if ts >= recent:
                    active.add(sid)
    if primary:
        # 已闲置的较新对话不能盖住仍在工作的长任务。都在工作时优先最新发起的回合。
        selected = (max(active, key=lambda sid: primary[sid][0]) if active
                    else max(last_seen, key=last_seen.get))
        _, model, effort = primary[selected]
        latest = dict(model=model, effort=effort, at=last_seen[selected])
    return dict(activity=activity, latest=latest, active=len(active), agents=len(agents))


def collect(include_models=False):
    """返回可 JSON 序列化的 31 天本机 Token 分钟汇总和最近一组额度窗口。"""
    with _lock:
        now = int(time.time())
        cutoff = now - 31 * 86400
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        active, errors, live = {}, 0, []
        for folder in ("sessions", "archived_sessions"):
            tree = root / folder
            if not tree.is_dir() or tree.is_symlink():
                continue
            for path in tree.rglob("rollout*.jsonl"):
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    stat = path.stat()
                    if stat.st_mtime < cutoff:
                        continue
                    version = (stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino)
                    active[path] = _read(path, version, cutoff, now)
                except OSError:
                    errors += 1
                    if path in _cache:
                        active[path] = _cache[path]
                if include_models and folder == "sessions" and path in active:
                    live.append(active[path])
        _cache.clear()
        _cache.update(active)
        tokens, observations = [], []
        for log in active.values():
            tokens.extend(row for row in log.tokens if row[0] >= cutoff)
            observations.extend(row for row in log.limits if row[0] >= cutoff)
        activity = [] if include_models else None
        daily = [] if include_models else None
        result = dict(asof=int(time.time()), windows=_windows(observations),
                      tokens=_minutes(tokens, activity,daily), errors=errors)
        if include_models:
            result.update(_model_summary(live, activity, result["asof"], cutoff))
            result["history"] = _history(observations, result["windows"])
            result["daily_activity"] = daily
        return result
