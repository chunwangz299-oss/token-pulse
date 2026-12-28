"""No live requests; the protocol tests substitute a synthetic local process."""
import json
from pathlib import Path
import queue
import subprocess
import sys
import time
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import reset_reader as rr


def bucket(minutes=10080, used=24, plan="prolite"):
    return {"limitId":"codex", "planType":plan, "primary":{
        "windowDurationMins":minutes, "usedPercent":used, "resetsAt":1800000000}}


class ResetFields(TestCase):
    def test_no_counts_or_id(self):
        for value in (None,{},{"rateLimitResetCredits":None},{"rateLimitResetCredits":{"credits":[]}}):
            got=rr._clean(value)
            self.assertFalse(got["valid"])
            self.assertIsNone(got["available"])
            self.assertFalse(got["account"])

    def test_known_windows_credits_unknown(self):
        got=rr._clean({"rateLimits":bucket()})
        self.assertTrue(got["valid"])
        self.assertIsNone(got["available"])

    def test_zero_is_confirmed(self):
        got=rr._clean({"rateLimitResetCredits":{"availableCount":0,"credits":[]}})
        self.assertEqual(got["available"],0)
        self.assertTrue(got["valid"])
        self.assertIsNone(got["expires"])

    def test_unknown_details(self):
        for detail in (None,[],42):
            got=rr._clean({"rateLimitResetCredits":{"availableCount":3,"credits":detail}})
            self.assertEqual(got["available"],3)
            self.assertIsNone(got["expires"])

    def test_authoritative_count_and_future_detail(self):
        now=int(time.time())
        details=[{"status":"used","expiresAt":now+10},{"status":"available","expiresAt":None},
                 {"status":"available","expiresAt":now-100},
                 {"status":"available","expiresAt":now+800,"id":"private-reset-1"},
                 {"status":"available","expiresAt":now+200,"id":"private-reset-2"}]
        got=rr._clean({"rateLimitResetCredits":{"availableCount":7,"credits":details}})
        self.assertEqual(got["available"],7)
        self.assertEqual(got["expires"],now+200)
        self.assertNotIn("private-reset",json.dumps(got))

    def test_no_malformed_count(self):
        for value in (False, True, 1.5, -1, "8"):
            self.assertIsNone(rr._clean({"rateLimitResetCredits":{"availableCount":value}})["available"])

    def test_two_windows_and_bucket_precedence(self):
        weekly=bucket()
        daily=bucket(300,82.5,"plus")
        daily["secondary"]=weekly["primary"]
        got=rr._clean({"rateLimits":weekly, "rateLimitsByLimitId":{"codex":daily,"other":bucket(42)}})
        self.assertEqual([x["minutes"] for x in got["windows"]],[300,10080])
        self.assertEqual(got["plan"],"plus")
        self.assertEqual(got["windows"][0]["used"],82.5)

    def test_anonymous_identity(self):
        def label(identity):
            got=rr._clean({"accountId":identity,"rateLimits":bucket()})
            self.assertNotIn(identity,json.dumps(got))
            return got["account"]
        a=label("test-account-a")
        self.assertTrue(a)
        self.assertEqual(a,label("test-account-a"))
        self.assertNotEqual(a,label("test-account-b"))

    def test_bad_windows(self):
        for value in (float("nan"), float("inf"), True, "20", -1, 120):
            self.assertFalse(rr._clean({"rateLimits":bucket(used=value)})["valid"])
        self.assertFalse(rr._clean({"rateLimits":{**bucket(),"limitId":"premium"}})["valid"])

    def test_fail_closed(self):
        with patch.object(rr,"_codex_path",side_effect=FileNotFoundError()):
            got=rr.read()
        self.assertFalse(got["valid"])
        self.assertIsNone(got["available"])


class PipeProtocol(TestCase):
    def response(self,snippet,timeout=3):
        self.children=[]
        real=subprocess.Popen
        def mock_popen(cmd,**kw):
            self.assertEqual(cmd,["synthetic-cli","app-server","--stdio"])
            self.assertNotIn("OPENAI_API_KEY",kw["env"])
            self.assertNotIn("CODEX_API_KEY",kw["env"])
            child=real([sys.executable,"-E","-s","-S","-B","-c",snippet],**kw)
            self.children.append(child)
            return child
        try:
            with patch.object(rr.subprocess,"Popen",side_effect=mock_popen):
                return rr._query("synthetic-cli",timeout)
        finally:
            self.assertEqual(len(self.children),1)
            self.assertIsNotNone(self.children[0].poll())

    def test_handshake_and_only_read(self):
        data=self.response("""
import sys,json
def take():return json.loads(sys.stdin.readline())
def send(data):print(json.dumps(data),flush=True)
assert take()["method"]=="initialize"
send({"method":"server/notification"})
send({"id":1,"result":{}})
assert take()["method"]=="initialized"
assert take()["method"]=="account/rateLimits/read"
send({"id":2,"result":{"rateLimitResetCredits":{"availableCount":2,"credits":None}}})
assert not sys.stdin.readline()
""")
        self.assertEqual(data["available"],2)
        self.assertEqual(self.children[0].returncode,0)

    def test_error(self):
        with self.assertRaises(ValueError):
            self.response("""import sys,json;sys.stdin.readline();print(json.dumps({"id":1,"error":{"message":"private"}}),flush=True)""")

    def test_timeout(self):
        with self.assertRaises(queue.Empty):
            self.response("import time;time.sleep(30)",.1)


if __name__=="__main__":
    main()
