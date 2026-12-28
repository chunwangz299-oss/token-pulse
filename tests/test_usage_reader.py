import json
import os
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import usage_reader as reader


def record(ts, total=None, last=None, plan='prolite', used=1, end=None, short=False, bucket='codex'):
    def counts(v):
        if v is None:
            return None
        return {'input_tokens': v[0], 'cached_input_tokens': v[1],
                'output_tokens': v[2], 'reasoning_output_tokens': v[2] // 2}

    w = dict(window_minutes=10080, resets_at=end or ts + 36000, used_percent=used)
    limits = dict(limit_id=bucket, plan_type=plan, primary=w)
    if short:
        limits.update(primary=dict(window_minutes=300, resets_at=ts + 1000, used_percent=9), secondary=w)
    info = dict(total_token_usage=counts(total), last_token_usage=counts(last))
    msg = dict(type='event_msg', timestamp=datetime.fromtimestamp(ts, timezone.utc)
               .isoformat().replace('+00:00', 'Z'),
               payload=dict(type='token_count', info=info, rate_limits=limits))
    return (json.dumps(msg) + '\n').encode()


class Reader(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        env = patch.dict(os.environ, {'CODEX_HOME': str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.file = self.root / 'sessions' / '2026' / 'rollout-1.jsonl'
        self.file.parent.mkdir(parents=True)
        self.ts = int(time.time() // 60 * 60 - 600)
        self.end = self.ts + 36000

    def test_inheritance_copies_repeated_counts_and_missed_call(self):
        ts = self.ts
        src = record(ts, [200, 50, 20], [100, 50, 10])
        src += record(ts + 5, [200, 50, 20], [100, 50, 10])
        src += record(ts + 61, [400, 100, 40], [100, 10, 10])
        self.file.write_bytes(src)
        other = self.root / 'archived_sessions'
        other.mkdir()
        (other / 'rollout-old.jsonl').write_bytes(src)
        (other / 'rollout-new.jsonl').write_bytes(
            record(ts+100, [400, 100, 40], [100, 10, 10])
            + record(ts+121, [410, 110, 50], [10, 10, 10]))
        self.assertEqual(reader.collect()['tokens'], [
            [ts, 50, 50, 10], [ts+60, 150, 50, 20], [ts+120, 0, 10, 10]])

    def test_incremental_truncation_and_partial_write(self):
        ts = self.ts
        line = record(ts, [100, 10, 10], [100, 10, 10])
        line2 = record(ts + 61, [200, 20, 20], [100, 10, 10])
        self.file.write_bytes(line + line2[:110])
        self.assertEqual(reader.collect()['tokens'], [[ts, 90, 10, 10]])
        with self.file.open('ab') as stream:
            stream.write(line2[110:])
        with patch.object(reader, '_parse', wraps=reader._parse) as parse:
            self.assertEqual(reader.collect()['tokens'], [[ts,90,10,10],[ts+60,90,10,10]])
            self.assertEqual(parse.call_count, 1)
            reader.collect()
            self.assertEqual(parse.call_count, 1)
        replacement = record(ts + 121, [5, 1, 2], [5, 1, 2])
        self.file.write_bytes(replacement + (b'x' * 10000) + b'\n')
        self.assertEqual(reader.collect()['tokens'], [[ts+120,4,1,2]])
        self.file.write_bytes(line)
        self.assertEqual(reader.collect()['tokens'], [[ts,90,10,10]])

    def test_limits(self):
        self.file.write_bytes(
            record(self.ts, plan='plus', used=14, end=self.end, short=True)
            + record(self.ts + 1, used=5, end=self.end-100)
            + record(self.ts + 2, used=6, end=self.end+9)
            + record(self.ts + 5, used=7, end=self.end)
            + record(self.ts + 20, used=11, end=self.end, bucket='premium'))
        self.assertEqual(reader.collect()['windows'], [
            dict(minutes=10080, plan='prolite', reset=self.end,
                 points=[[self.ts+2,6],[self.ts+5,7]])])
        self.file.write_bytes(record(self.ts, used=51, plan='plus', short=True, end=self.end))
        self.assertEqual([w['minutes'] for w in reader.collect()['windows']], [300, 10080])

    def test_bad_and_unrelated_data(self):
        self.file.write_bytes(b'{not json}\n'
                              + b'{"type":"event_msg","payload":{"type":"token_count"}}\n'
                              + record(self.ts-32*86400,[1,0,1],[1,0,1])
                              + record(self.ts, None, [2,1,2], used=None))
        (self.file.parent / 'private.jsonl').write_bytes(record(self.ts, [5,0,1], [5,0,1]))
        result = reader.collect()
        self.assertEqual(result['tokens'], [[self.ts,1,1,2]])
        self.assertEqual(result['windows'], [])
        json.dumps(result, allow_nan=False)

    def test_threads(self):
        self.file.write_bytes(record(self.ts, [200,20,10], [200,20,10]))
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: reader.collect()['tokens'], range(30)))
        self.assertTrue(all(r == [[self.ts,180,20,10]] for r in results))

    def test_temporarily_missing_total_does_not_double_count(self):
        self.file.write_bytes(
            record(self.ts, [10,2,1], [10,2,1])
            + record(self.ts + 1, None, [7,1,1])
            + record(self.ts + 2, [22,3,3], [5,0,1]))
        self.assertEqual(reader.collect()['tokens'], [[self.ts,19,3,3]])

    def test_unreadable_file(self):
        self.file.write_bytes(record(self.ts, [200,20,10], [200,20,10]))
        with patch.object(Path, 'open', side_effect=PermissionError):
            result = reader.collect()
            self.assertEqual(result['errors'], 1)
            self.assertEqual(result['tokens'], [])


if __name__ == '__main__':
    unittest.main()

