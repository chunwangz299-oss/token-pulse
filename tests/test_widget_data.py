"""Exercise the overlay protocol against synthetic usage records."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
APP = Path(__file__).resolve().parents[1] /  'app' 
sys.path.insert(0, str(APP))
import usage_reader
import widget_data
from test_usage_reader import record


def window(points, minutes=10080):
    return dict(points=points, minutes=minutes, plan="not-for-display", reset=90000)


class Rates(unittest.TestCase):
    def test_confirmation_does_not_move_activity_stamp(self):
        w=window([[100,3],[900,4],[1400,5]])
        latest=dict(valid=True,checked=4300,windows=[dict(minutes=10080,reset=90000,used=5)])
        q=widget_data.window_stats(w,latest)
        self.assertEqual((q['remaining'],q['at'],q['balanceAt']),(95,1400,4300))
        self.assertEqual(q['r6'],widget_data.window_stats(w)['r6'])
        for k,v in [('minutes',300),('reset',90100),('used',0)]:
            mismatch=dict(latest,windows=[dict(latest['windows'][0],**{k:v})])
            self.assertNotIn('balanceAt',widget_data.window_stats(w,mismatch))
    def test_lookback_boundaries(self):
        data = window([(0, 0), (8400, 9), (24000, 13), (26400, 14),
                       (29700, 20), (30000, 21)])
        stats = widget_data.window_stats(data)
        self.assertEqual(stats["remaining"], 79.0)
        self.assertEqual(stats["at"], 30000)
        self.assertEqual(stats["reset"], 90000)
        self.assertEqual(stats["minutes"], 10080)
        self.assertEqual(stats["span1"], 3600)
        self.assertEqual(stats["span6"], 21600)
        self.assertEqual(stats["span0"], 30000)
        self.assertEqual(stats["r1"], 7)
        self.assertEqual(stats["r6"], 2)
        self.assertEqual(stats["r0"], 2.52)

    def test_minimum_sample(self):
        stats = widget_data.window_stats(window([(0, 98), (1, 99), (600, 100)]))
        self.assertEqual(stats["r1"], 12)
        self.assertEqual(stats["remaining"], 0)

    def test_low_signal_suppressed(self):
        for points in [[(0, 0)], [(0, 0), (610, 10)],
                       [(0, 0), (149, 1), (599, 2)],
                       [(0, 0), (300, 0), (600, 1.99)],
                       [(0, 9), (300, 12), (600, 7)]]:
            stats = widget_data.window_stats(window(points))
            for n in ('1', '6', '0'):
                self.assertIsNone(stats['r'+n])

    def test_mixed_windows_and_missing_samples(self):
        data = dict(asof=45000, errors=2, tokens=[[0, 111, 222, 333]],
                    windows=[window([(0, 0), (300, 2), (600, 4)], 300),
                             window([(0, 0), (3600, 2), (7201, 6)]),
                             window([])])
        with patch.object(usage_reader, 'collect', return_value=data):
            line = widget_data.snapshot()
        self.assertTrue(line.isascii())
        self.assertNotIn(' ', line)
        self.assertNotIn("not-for-display", line)
        summary = json.loads(line)
        self.assertEqual(set(summary), {"asof", "errors", "windows"})
        self.assertEqual(summary["asof"], 45000)
        self.assertEqual(summary["errors"], 2)
        self.assertEqual([w["minutes"] for w in summary["windows"]], [300, 10080])
        self.assertIsNone(summary["windows"][1]["r1"])
        self.assertGreater(summary["windows"][1]["r6"], 0)

    def test_recovery_after_exception(self):
        clean = dict(asof=10, errors=0, windows=[])
        with patch.object(usage_reader, 'collect', side_effect=[OSError('private'), clean]):
            self.assertEqual(widget_data.snapshot(), '{"failed":true}')
            self.assertEqual(json.loads(widget_data.snapshot()), clean)

    def test_reject_nonfinite(self):
        data = dict(asof=10, errors=0, windows=[window([(0, float("nan"))])])
        with patch.object(usage_reader, 'collect', return_value=data):
            self.assertEqual(widget_data.snapshot(), '{"failed":true}')


class Protocol(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(d.cleanup)
        self.log = Path(d.name) / 'sessions' / 'rollout-widget.jsonl'
        self.log.parent.mkdir()
        self.cmd = [sys.executable, '-B', str(APP / 'widget_data.py')]
        self.kw = dict(text=True, env=dict(os.environ, CODEX_HOME=d.name),
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_once(self):
        result = subprocess.run(self.cmd, **self.kw, capture_output=True, check=True, timeout=10)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.count('\n'), 1)
        self.assertEqual(json.loads(result.stdout)["windows"], [])

    def test_watch_and_quit(self):
        result = subprocess.run(self.cmd + ['--watch'], input='refresh\nnothing\nrefresh\nquit\nrefresh\n',
                                **self.kw, capture_output=True, check=True, timeout=10)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(result.stdout.splitlines()), 3)

    def test_watch_append_eof(self):
        now = int(time.time())
        end = now + 36000
        self.log.write_bytes(record(now-900, used=0, end=end) +
                             record(now-300, used=1, end=end))
        with subprocess.Popen(self.cmd + ['--watch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **self.kw) as proc:
            try:
                first = json.loads(proc.stdout.readline())["windows"][0]
                self.assertIsNone(first["r0"])
                with self.log.open("ab") as f:
                    f.write(record(now, used=3, end=end))
                out, err = proc.communicate("refresh\n", timeout=10)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(err, "")
                self.assertEqual(json.loads(out)["windows"][0]["r0"], 12)
            finally:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    unittest.main()
