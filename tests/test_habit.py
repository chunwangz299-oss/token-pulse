import unittest
import sys
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/ 'app' ))
from pace_model import habit

def event(day_offset,minute=0,child=False,sid=1):
    start=datetime(2026,12,28)-timedelta(days=day_offset)
    return [int(start.timestamp()+60*minute),"a","low",sid,child,1,2,3]
now=event(0,600)[0]

class Habits(unittest.TestCase):
    def test_week_boundary(self):
        r=[event(7),event(7,1),event(1,1439),event(8),event(0,0),event(0,800)]
        self.assertEqual(habit(r,now),round(3/7,1))
    def test_skip_concurrent_and_children(self):
        r=[event(8)]
        for d in range(1,8):
            r += [event(d,1),event(d,1,sid=2),event(d,2,child=True)]
        self.assertEqual(habit(r,now),1)
    def test_short_history(self):
        self.assertIsNone(habit([event(1),event(0)],now))
        self.assertIsNone(habit([event(8)],now))
        self.assertIsNone(habit([], now))
if __name__=='__main__':
    unittest.main()
