"""Token Pulse 桌面小窗的本地数据桥。仅通过父进程的标准输入、输出通信。"""
from bisect import bisect_left
import json
from operator import itemgetter
import sys

sys.dont_write_bytecode = True


def window_stats(window, official=None):
    """与看板使用同一取样规则，速率的单位为每小时消耗的百分点。"""
    points = window["points"]
    at, used = points[-1]
    result = dict(minutes=window["minutes"], at=at, reset=window["reset"],
                  remaining=100.0 - used)
    # The service can confirm the same balance while no model is active.
    # Keep that time separate from the last event used for speed estimates.
    if official and official.get("valid") and official.get("checked",0)>=at:
        if any(item["minutes"]==window["minutes"] and abs(item["reset"]-window["reset"])<=15
               and item["used"]==used for item in official.get("windows",())):
            result["balanceAt"]=official["checked"]
    for hours in (1, 6, 0):
        index = bisect_left(points, at - hours * 3600, key=itemgetter(0)) if hours else 0
        start, initial = points[index]
        span = at - start
        spent = used - initial
        eligible = len(points) - index >= 3 and span >= 600 and spent >= 2
        result[f"r{hours}"] = spent * 3600 / span if eligible else None
        result[f"span{hours}"] = span
    return result


def snapshot(monitor=None,book=None):
    # 导入失败或读数异常也只返回固定的状态，不向界面发送日志、路径或异常内容。
    try:
        import usage_reader

        data = usage_reader.collect(include_models=True)
        notice=monitor.update(data) if monitor is not None else None
        official=getattr(monitor,"last",None)
        if official and official.get("checked",0)>data["asof"]:
            data["asof"]=official["checked"]
        result = dict(asof=data["asof"], errors=data["errors"],
                      windows=[window_stats(w,official) for w in data["windows"] if w.get("points")])
        if "latest" in data:
            if notice is not None:
                result["resetInfo"]=notice
            result.update(latest=data["latest"], active=data["active"], agents=data["agents"])
            try:
                import pace_model
                result["daily"] = pace_model.habit(data["activity"],data["asof"])
                for w, stats in zip((w for w in data["windows"] if w.get("points")), result["windows"]):
                    stats["profiles"] = pace_model.compare(w, data["activity"], data["latest"], data.get("history",[]))
            except Exception:
                # Keep the basic widget usable even if scenario data are unavailable.
                result["comparison_error"] = True
            for w, stats in zip((w for w in data["windows"] if w.get("points")),result["windows"]):
                try:
                    import daily_budget
                    stats["budget"]=daily_budget.build(w,data,book,official)
                except Exception:
                    stats["budget"]=None
                try:
                    import matched
                    comparison=matched.compare(w,data["activity"],data["latest"],history=data.get("history",[]))
                    stats.update(matched=comparison["rows"],basis=comparison["description"])
                except Exception:
                    result["matched_error"]=True
                if not data["errors"] and data["asof"]-w["points"][-1][0]<1800:
                    try:
                        import forecast_v3
                        stats["next60"]=forecast_v3.live(w,data["activity"],data.get("history",[]))
                    except Exception:
                        stats["next60"]=None
        return json.dumps(result, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    except Exception:
        return '{"failed":true}'


def main():
    try:
        monitor=None
        book=None
        if "--account" in sys.argv:
            import reset_reader,reset_watch,daily_budget,os
            from pathlib import Path
            monitor=reset_watch.Monitor(reset_reader.read)
            base=os.environ.get("LOCALAPPDATA")
            book=daily_budget.MidnightBook(Path(base)/"TokenPulse"/"midnights-v4.json" if base and "--watch" in sys.argv else None)
        print(snapshot(monitor,book), flush=True)
        if "--watch" in sys.argv[1:]:
            for line in sys.stdin:
                command = line.strip()
                if command == "quit":
                    break
                if command == "refresh":
                    print(snapshot(monitor,book), flush=True)
    except (OSError, UnicodeError, KeyboardInterrupt):
        # 父进程退出时，管道可能在等待输入或写入结果的过程中关闭。
        return


if __name__ == "__main__":
    main()
