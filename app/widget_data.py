"""Token Pulse 桌面小窗的本地数据桥。仅通过父进程的标准输入、输出通信。"""
from bisect import bisect_left
import json
from operator import itemgetter
import sys

sys.dont_write_bytecode = True


def window_stats(window):
    """与看板使用同一取样规则，速率的单位为每小时消耗的百分点。"""
    points = window["points"]
    at, used = points[-1]
    result = dict(minutes=window["minutes"], at=at, reset=window["reset"],
                  remaining=100.0 - used)
    for hours in (1, 6, 0):
        index = bisect_left(points, at - hours * 3600, key=itemgetter(0)) if hours else 0
        start, initial = points[index]
        span = at - start
        spent = used - initial
        eligible = len(points) - index >= 3 and span >= 600 and spent >= 2
        result[f"r{hours}"] = spent * 3600 / span if eligible else None
        result[f"span{hours}"] = span
    return result


def snapshot():
    # 导入失败或读数异常也只返回固定的状态，不向界面发送日志、路径或异常内容。
    try:
        import usage_reader

        data = usage_reader.collect(include_models=True)
        result = dict(asof=data["asof"], errors=data["errors"],
                      windows=[window_stats(w) for w in data["windows"] if w.get("points")])
        if "latest" in data:
            result.update(latest=data["latest"], active=data["active"], agents=data["agents"])
            try:
                import pace_model
                result["daily"] = pace_model.habit(data["activity"],data["asof"])
                for w, stats in zip((w for w in data["windows"] if w.get("points")), result["windows"]):
                    stats["profiles"] = pace_model.compare(w, data["activity"], data["latest"])
            except Exception:
                # Keep the basic widget usable even if scenario data are unavailable.
                result["comparison_error"] = True
        return json.dumps(result, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    except Exception:
        return '{"failed":true}'


def main():
    try:
        print(snapshot(), flush=True)
        if "--watch" in sys.argv[1:]:
            for line in sys.stdin:
                command = line.strip()
                if command == "quit":
                    break
                if command == "refresh":
                    print(snapshot(), flush=True)
    except (OSError, UnicodeError, KeyboardInterrupt):
        # 父进程退出时，管道可能在等待输入或写入结果的过程中关闭。
        return


if __name__ == "__main__":
    main()

