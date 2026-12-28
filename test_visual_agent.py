import tempfile, unittest
from pathlib import Path
import visual_agent as v

def target(id,label,rect,source="ocr",role="line"):
    return {"id":id,"text":label,"rect":rect,"source":source,"role":role,"focused":False,"editable":False}

def button(id,label,x=30):
    return target(id,label,[x,20,x+100,55],"uia","Button")

class VisualTask(unittest.TestCase):
    def test_routing(self):
        self.assertEqual(v.request("自主操作：完成当前界面的日常任务"),"完成当前界面的日常任务")
        self.assertEqual(v.request("打开星海，然后完成日常"),"打开星海，然后完成日常")
        self.assertIsNone(v.request("你能不能自动完成日常吗"))
        self.assertIsNone(v.request("不要自动完成任务"))
        self.assertIsNone(v.request("自动完成"))
        self.assertEqual(v.split_launch("打开星海，然后完成日常")[0][0],"星海")
        self.assertIsNone(v.split_launch("打开https://example.com，然后完成日常")[0])
    def test_unique_and_move(self):
        a=button("U1","Practice")
        b=button("U7","Practice",180)
        self.assertIsNone(v.unique_label([a,b],"Practice"))
        self.assertEqual(v.state_key([a]),v.state_key([b]))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"skills.json"
            sess=v.Session("complete practice","fixture.exe",path=path)
            sess.state([a],"");sess.record({"action":"click","evidence":a})
            sess.state([button("U2","Details")],"actual state changed")
            self.assertTrue(sess.done(verified=True))
            hints=v.load("fixture.exe","complete practice",path)
            self.assertIsNone(v.lookup(hints,v.state_key([a]),[a,b],set()))
            self.assertEqual(v.lookup(hints,v.state_key([b]),[b],set())["target"],"U7")
    def test_safety(self):
        box=(0,0,640,480)
        safe=target("O1","Daily tasks",[30,20,130,50])
        risk=button("U3","Purchase")
        unknown=button("U4","Unrelated custom feature")
        for t,manual in [(safe,False),(risk,True),(unknown,True)]:
            result=v.action_policy({"action":"click","target":t["id"],"reason":"navigation"},[t],box,"complete daily")
            self.assertEqual(bool(result.get("manual_only")),manual)
        with self.assertRaisesRegex(ValueError,"实际目标区域"):
            v.action_policy({"action":"click","target":"","x":500,"y":500},[],box,"complete daily",True)
        self.assertTrue(v.action_policy({"action":"key","keys":["enter"]},[],box,"complete daily")["manual_only"])
    def test_no_action_replay_and_save_after_verified_only(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"skills.json"
            a,b=button("U1","Practice"),button("U2","Finish")
            sess=v.Session("complete practice","fixture.exe",path=path)
            state=sess.state([a],"")
            sess.record({"action":"click","evidence":a})
            sess.state([a],"animation")
            self.assertIn((state,v.canonical("Practice")),sess.failed)
            self.assertFalse(sess.done());self.assertFalse(path.exists())
            sess=v.Session("complete practice","fixture.exe",path=path)
            sess.state([a],"");sess.record({"action":"click","evidence":a})
            sess.state([b],"actual screen changed");sess.record({"action":"click","evidence":b})
            sess.state([button("U3","Practice complete")],"actual screen changed")
            self.assertFalse(sess.done())  # independent completion permit required
            self.assertTrue(sess.done(verified=True))
            self.assertNotIn("complete practice",path.read_text())
            other=v.Session("complete practice","fixture.exe",path=path)
            self.assertEqual(len(other.hints),1)  # irreversible Finish never cached
            self.assertEqual(v.load("different.exe","complete practice",path),[])
            v.clear(path);self.assertFalse(path.exists())
    def test_budget(self):
        sess=v.Session("practice","test.exe",now=lambda:0)
        sess.dispatched=v.MAX_STEPS
        with self.assertRaises(RuntimeError):sess.check_budget()
    def test_completion_cannot_be_button_or_negative(self):
        self.assertFalse(v.completion_proof({"role":"Button","label":"Daily practice completed"}))
        self.assertFalse(v.completion_proof({"role":"line","label":"Daily practice not completed"}))
        self.assertFalse(v.completion_proof({"role":"line","label":"Finish practice"}))
        self.assertTrue(v.completion_proof({"role":"line","label":"Daily practice completed"}))
    def test_strict_ocr_corrections(self):
        self.assertEqual(v.nav_label("DaiIy tasks"),"Daily tasks")
        self.assertEqual(v.nav_label("Sta rt practice"),"start practice")
        self.assertEqual(v.nav_label("Purchase Sta rt practice"),"")
    def test_proof_prompt_contains_explicit_id(self):
        p=v.verify_prompt("complete daily",[{"id":"T2","label":"Complete"}],"T2")
        self.assertIn("ALREADY",p);self.assertIn("NOT completion proof",p)
