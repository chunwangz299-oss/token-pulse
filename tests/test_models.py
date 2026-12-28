"""Exercise real reader path with synthetic Codex metadata and generated usage rows."""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import usage_reader as reader
from test_usage_reader import record


def event(stamp, kind, **payload):
    obj = dict(type=kind, timestamp=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
               payload=payload)
    return (json.dumps(obj) + '\n').encode()


def primary(stamp):
    return event(stamp, 'session_meta', source='vscode', id='PRIVATE-SESSION')


def turn(stamp, model='gpt-6.3-astra', effort='ultra'):
    return event(stamp, 'turn_context', model=model, effort=effort, cwd='PRIVATE-PATH',
                 instructions='PRIVATE-CONTENT')


class Models(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.logs = self.root / 'sessions'
        self.logs.mkdir()
        self.first = self.logs / 'rollout-a.jsonl'
        self.second = self.logs / 'rollout-b.jsonl'
        env = patch.dict(os.environ, CODEX_HOME=d.name)
        env.start()
        self.addCleanup(env.stop)
        self.t = int(time.time()) - 80
        reader._cache.clear()
        self.addCleanup(reader._cache.clear)

    def read(self):
        return reader.collect(include_models=True)

    def test_legacy_shape_and_lazy_refresh(self):
        t = self.t
        self.first.write_bytes(primary(t) + turn(t+1))
        legacy = reader.collect()
        self.assertEqual(set(legacy), {'asof', 'tokens', 'errors', 'windows'})
        with patch.object(reader, '_parse', wraps=reader._parse) as parser:
            info = self.read()
            self.assertEqual(parser.call_count, 0)
            self.assertEqual(info['active'], 1)
            self.assertEqual(info['activity'], [])
            self.assertEqual(info['latest'], dict(model='gpt-6.3-astra', effort='ultra', at=t+1))
            src = record(t+2, [205,50,2], [100,50,1])
            with self.first.open('ab') as f:
                f.write(src)
            info = self.read()
            self.assertEqual(parser.call_count, 1)
        self.assertEqual(info['latest']['at'], t+2)
        self.assertEqual(info['activity'][0][4:], [False,50,50,1])
        self.assertNotIn('PRIVATE', json.dumps(info))
        self.assertNotIn('PRIVATE', repr(list(reader._cache.values())))

    def test_rollout_fork_replayed_primary_and_archive(self):
        t = self.t
        m = primary(t) + turn(t+1)
        base = record(t+2, [100,40,1], [100,40,1])
        self.first.write_bytes(m+base)
        sub = event(t+3, 'session_meta', source={'subagent': {'thread_spawn': {}}})
        self.second.write_bytes(sub+primary(t+3)+turn(t+4,'gpt-6.2-sol','medium')
                                +record(t+5,[100,40,1],[100,40,1])
                                +record(t+6,[150,70,2],[50,30,1]))
        archive = self.root / 'archived_sessions'
        archive.mkdir()
        (archive/'rollout-old.jsonl').write_bytes(m+base+turn(t+7,'gpt-6.2-sol','low'))
        data = self.read()
        self.assertEqual(data['latest'], dict(model='gpt-6.3-astra',effort='ultra',at=t+2))
        self.assertEqual((data['active'], data['agents']), (1, 1))
        self.assertEqual(len(data['activity']), 2)
        main, child = data['activity']
        self.assertNotEqual(main[3], child[3])
        self.assertEqual(child[1:3], ['gpt-6.2-sol','medium'])
        self.assertEqual(child[4:], [True,20,30,1])

    def test_no_replay_takeover_or_agent_pending_only(self):
        t = self.t
        self.first.write_bytes(primary(t)+turn(t+5)+turn(t+2,'gpt-6.2-sol','medium'))
        sub = event(t+3, 'session_meta', source={'subagent': {'thread_spawn': {}}})
        self.second.write_bytes(sub+primary(t+3)+turn(t+7,'gpt-6.2-sol','high'))
        data = self.read()
        self.assertEqual((data['active'],data['agents']), (1,0))
        self.assertEqual(data['latest']['at'], t+5)
        self.assertEqual(data['latest']['effort'], 'ultra')

    def test_parallel_older_activity_does_not_override_new_turn(self):
        t = self.t
        self.first.write_bytes(primary(t)+turn(t+1)+record(t+10,[20,10,2],[20,10,2]))
        self.second.write_bytes(primary(t+3)+turn(t+7,'gpt-6.2-sol','low'))
        data = self.read()
        self.assertEqual((data['active'],data['agents']), (2,0))
        self.assertEqual(data['latest'], dict(model='gpt-6.2-sol',effort='low',at=t+7))

    def test_auto_review_not_counted_as_user_or_as_agent(self):
        t = self.t
        sub = event(t, 'session_meta', source={'subagent': {'other': {}}})
        self.first.write_bytes(sub+turn(t+1,'codex-auto-review','low')+
                               record(t+5,[90,20,1],[90,20,1]))
        self.second.write_bytes(primary(t)+turn(t+3,'codex-auto-review','low')+
                                record(t+5,[190,20,2],[190,20,2]))
        data = self.read()
        self.assertIsNone(data['latest'])
        self.assertEqual((data['active'],data['agents'],data['activity']), (0,0,[]))
        self.assertTrue(data['tokens'])

    def test_partial_turn_and_per_event_model(self):
        t = self.t
        change = turn(t+3,'gpt-6.2-sol','high')
        self.first.write_bytes(primary(t)+turn(t+1)+record(t+2,[100,80,1],[100,80,1])
                               +change[:54])
        initial = self.read()
        self.assertEqual(initial['latest']['effort'], 'ultra')
        with self.first.open('ab') as f:
            f.write(change[54:]+record(t+5,[110,80,5],[10,0,4])+
                    record(t+6,[110,80,5],[10,0,4]))
        later = self.read()
        self.assertEqual(later['latest']['at'], t+5)
        self.assertEqual(len(later['activity']),2)
        self.assertEqual(later['activity'][0], initial['activity'][0])
        self.assertEqual(later['activity'][1][1:3], ['gpt-6.2-sol','high'])
        self.assertEqual(later['activity'][1][5:], [10,0,4])
        self.assertEqual(later['activity'][1][3], later['activity'][0][3])

    def test_expired_activity_and_no_effort_guessing(self):
        t = self.t-180
        self.first.write_bytes(primary(t)+turn(t+1,effort='PRIVATE-UNKNOWN')+
                               record(t+2,[100,80,1],[100,80,1]))
        self.second.write_bytes(primary(t)+turn(t+4,'PRIVATE-MODEL','low'))
        data = self.read()
        self.assertEqual(data['latest']['effort'],'')
        self.assertEqual(data['activity'][0][2],'')
        self.assertEqual(data['active'],0)
        self.assertNotIn('PRIVATE',json.dumps(data))


if __name__ == '__main__':
    unittest.main()
