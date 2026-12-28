import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import matched


A = "gpt-example"
B = "gpt-another"
T = 1_800_000_000  # minute and quarter-hour boundary


def rec(i, model=A, level="high", sid=1, child=False, input_=500, cache=150000, output=100):
    return [T+i*60,model,level,sid,child,input_,cache,output]


def fixture(n=121, start=0):
    points=[[T+i*60,(i-start)//12] for i in range(start, start+n)]
    w=dict(points=points,minutes=10080,reset=points[0][0]+7*86400,plan="prolite")
    return w,[rec(i) for i in range(start, start+n)]


def compare(w, rows, **kwargs):
    return {(r["model"],r["effort"]): r for r in matched.compare(w, rows, None, **kwargs)["rows"]}


class Matching(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(matched.compare(dict(points=[]),[],None)["rows"],[])
        self.assertIsNone(matched.validate(dict(points=[]),[])["mae_v3"])

    def test_equal_work_different_frequencies(self):
        w,rows=fixture()
        # Equal responses, same context. Deliberately triple activity frequency
        # for one group. A fixed benchmark still predicts identical per-unit cost.
        rows=rows[:60]+[r for i in range(60,121) for r in [rec(i,level="xhigh")]*3]
        p=compare(w,rows)
        self.assertEqual(p[A,"high"]["rates"],p[A,"xhigh"]["rates"])
        light,normal,heavy=p[A,"high"]["rates"]
        self.assertAlmostEqual(2*light,normal,places=6)
        self.assertAlmostEqual(2*normal,heavy,places=6)
        self.assertAlmostEqual(normal/180*100,p[A,"high"]["per100"],places=6)

    def test_uniform_inputs_output_is_outcome(self):
        w,rows=fixture()
        rows=rows[:60]+[rec(i,level="xhigh",input_=750,cache=170000,output=400)
                        for i in range(60,121)]
        p=compare(w,rows)
        self.assertEqual(p[A,"high"]["output"],100)
        self.assertEqual(p[A,"xhigh"]["output"],400)
        self.assertGreater(p[A,"xhigh"]["per100"],p[A,"high"]["per100"])
        # A higher reasoning label with less output can still consume less.
        p=compare(w,[r[:2]+["xhigh" if r[2]=="high" else "high"]+r[3:] for r in rows])
        self.assertLess(p[A,"xhigh"]["per100"],p[A,"high"]["per100"])

    def test_no_common_support(self):
        w,rows=fixture()
        rows=rows[:60]+[rec(i,level="medium",input_=6000,cache=9000) for i in range(60,121)]
        p=compare(w,rows)[A,"medium"]
        self.assertEqual(p["rates"],[])
        self.assertIsNone(p["per100"])
        self.assertEqual(p["overlap"],0)

    def test_parallel_minutes_and_child_removed(self):
        w,rows=fixture()
        other=[rec(i,level="ultra",sid=2,child=True) for i in range(13)]
        p=compare(w,rows+other)
        self.assertNotIn((A,"ultra"),p)
        self.assertEqual(p[A,"high"]["overlap"],107)
        p=compare(w,rows+[rec(i,level="medium",sid=2) for i in range(12)])
        self.assertEqual(p[A,"high"]["overlap"],108)
        self.assertEqual(p[A,"medium"]["overlap"],0)

    def test_minimum_minutes_and_records(self):
        w,rows=fixture()
        p=compare(w,rows+[rec(-1,model=B)]*40)
        self.assertFalse(p[B,"high"]["rates"])
        p=compare(w,rows+[rec(i,model=B) for i in range(-7,0)])
        self.assertFalse(p[B,"high"]["rates"])

    def test_cross_model_identified(self):
        w,rows=fixture()
        p=compare(w,rows+[rec(i,model=B) for i in range(-18,0)])
        self.assertEqual(p[B,"high"]["source"],A)
        self.assertTrue(p[B,"high"]["historical"])
        self.assertEqual(p[B,"high"]["method"],"跨模模拟")

    def test_history_must_match_plan_duration_and_precede(self):
        prior,old=fixture()
        w,rows=fixture(15,200)
        p=compare(w,old+rows,history=[prior])[A,"high"]
        self.assertEqual(p["method"],"历史校准")
        for changed in (dict(plan="plus"),dict(minutes=300),dict(reset=w["reset"]-1),
                        dict(points=prior["points"]+[[w["points"][0][0]+1,5]])):
            no=compare(w,old+rows,history=[dict(prior,**changed)])[A,"high"]
            self.assertFalse(no["rates"])

    def test_excludes_future(self):
        w,rows=fixture()
        inv=rows+[rec(300,model=B,output=10**9)]
        self.assertEqual(compare(w,rows),compare(w,inv))
        self.assertEqual(matched.validate(w,rows),matched.validate(w,inv))

    def test_non_overlapping_forward_validation(self):
        w,rows=fixture()
        score=matched.validate(w,rows)
        self.assertEqual(score["folds"],3)
        self.assertEqual(score["records"],45)
        self.assertEqual(score["output_check"]["n"],7)
        self.assertEqual(score["output_check"]["mae_matched"],0)
        self.assertIsNone(score["output_check"]["improvement_pct"])
        self.assertEqual(score["ranking_pairs"],0)
        self.assertEqual(score["mae_v3"],0)

    def test_holdout_output_not_used_to_train(self):
        w,rows=fixture(91)
        pseudo=rows[:75]+[rec(i,output=1100) for i in range(75,91)]
        with patch.object(matched,"_normalized_output",wraps=matched._normalized_output) as predict:
            score=matched.validate(w,pseudo)
            self.assertTrue(all(row[-1]==100 for c in predict.call_args_list for row in c.args[0]))
        self.assertEqual(score["output_check"]["mae_matched"],200)
        self.assertEqual(score["n"],1)
        self.assertGreater(score["mae_v3"],0)


if __name__=="__main__":
    unittest.main()
