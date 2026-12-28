"""Task-local navigation learning: current observation, not coordinate replay."""
import tempfile
import unittest
from pathlib import Path
import visual_agent as v
import file_permissions as perm
from test_visual_feedback import target,BOX


class MemoryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="visual-skill-qa-")
        self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/"skills.json"
        self.goal="Complete practice workflow"
        self.app="synthetic fixture"
        self.a=target("U1","Daily tasks",(20,30,180,70))
        self.b=target("U2","Training mode",(20,80,180,120))
        self.c=target("U3","Details",(20,130,180,180))
    def seed(self):
        s=v.Session(self.goal,self.app,path=self.path)
        s.state([self.a],"")
        s.record(v.action_policy({"action":"click","target":"U1"},[self.a],BOX,s.goal))
        s.state([self.b],"changed")
        s.record(v.action_policy({"action":"click","target":"U2"},[self.b],BOX,s.goal))
        s.state([self.c],"changed")
        self.assertTrue(s.done(verified=True))
        return s
    def test_verified_memory_relocates_and_validates_each_new_screen(self):
        self.seed()
        s=v.Session("Please "+self.goal+"!",self.app,path=self.path)
        a=dict(self.a,id="U99",rect=(320,200,480,240))
        state=s.state([a],"fresh layout")
        plan=s.cached_choice(state,[a]);self.assertIsNotNone(plan)
        self.assertEqual(plan["target"],"U99")
        action=v.action_policy(plan,[a],BOX,s.goal)
        self.assertEqual(action["x"],400);self.assertEqual(action["y"],220)
        s.record(action);self.assertEqual(s.cached,0)
        b=dict(self.b,id="U47",rect=(280,200,420,240))
        state=s.state([b],"changed")
        self.assertEqual(s.cached,1)
        plan2=s.cached_choice(state,[b]);self.assertEqual(plan2["target"],"U47")
        self.assertNotIn(self.goal,self.path.read_text(encoding="utf-8"))
    def test_changed_postcondition_invalidates_route_with_no_success_credit(self):
        self.seed()
        s=v.Session(self.goal,self.app,path=self.path)
        state=s.state([self.a],"fresh")
        s.record(v.action_policy(s.cached_choice(state,[self.a]),[self.a],BOX,s.goal))
        unexpected=target("U9","Other screen",(20,200,180,230))
        s.state([unexpected],"different screen")
        self.assertEqual(s.cached,0);self.assertEqual(s.hints,[])
        self.assertEqual(v.count(self.path),0)
        self.assertIn("不再匹配",s.observation_notice)
    def test_terminal_candidate_requires_named_topic_not_unrelated_status(self):
        status=target("O1","Daily practice completed",(10,10,240,40),"ocr","line")
        other=target("O2","Backup completed",(10,50,240,80),"ocr","line")
        entries=v.visible([status,other],"Complete daily practice challenge")
        proof=v.completion_candidate("Complete daily practice challenge",entries)
        self.assertEqual(proof["id"],"O1")
        self.assertTrue(v.strict_terminal_match("Complete the daily practice challenge and stop when it is completed.",proof))
        self.assertFalse(v.strict_terminal_match("Complete daily practice and claim reward",proof))
        self.assertFalse(v.strict_terminal_match("Complete all daily practice challenges",proof))
        self.assertFalse(v.strict_terminal_match("Complete daily practice after opening another tool",proof))
        self.assertTrue(v.strict_terminal_match("完成每日委托",{"label":"每日委托已完成","role":"line","source":"ocr"}))
        self.assertFalse(v.strict_terminal_match("完成每日委托并领取奖励",{"label":"每日委托已完成","role":"line","source":"ocr"}))
        self.assertIsNone(v.completion_candidate("Open help",entries))
        action=v.action_policy({"action":"click","target":"O1"},[status,other],BOX,"Complete daily practice challenge")
        self.assertTrue(action["manual_only"])
    def test_unverified_or_manual_task_cannot_be_learned(self):
        s=v.Session(self.goal,self.app,path=self.path)
        s.state([self.a],"")
        s.record(v.action_policy({"action":"click","target":"U1"},[self.a],BOX,s.goal))
        s.state([self.b],"changed")
        self.assertFalse(s.done())
        s.manual_used=True;self.assertFalse(s.done(verified=True))
        self.assertFalse(self.path.exists())


if __name__=="__main__":unittest.main()
