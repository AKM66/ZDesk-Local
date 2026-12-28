"""Synthetic local recipe QA, no actual application or model use."""
import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
import compound_local as compound
import file_permissions as perm
import recipe_local as recipe
import visual_memory_local as visual

def digest(label):return hashlib.sha256(label.encode()).hexdigest()
def nav(label,before,after,**kwargs):
    result={"label":label,"state":digest(before),"after_state":digest(after),"action":"click","navigation_changed":True}
    result.update(kwargs);return result

class EquivalentMemoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="recipe-equivalent-qa-")
        self.addCleanup(self.fixture.cleanup);self.root=Path(self.fixture.name)
        self.store=recipe.RecipeStore(self.root/"recipe.json",clock=lambda:123456)
    def learn(self,goal,clauses):
        plan=compound.validate_model_plan(goal,clauses)
        self.assertIsNotNone(plan)
        result=compound.run(plan,Mock())
        self.assertTrue(result.completed,result)
        self.assertTrue(self.store.remember(plan,result))
        return plan
    def test_equivalent_current_arithmetic_and_connectors_only(self):
        self.learn("计算 25乘36，另外帮我计算 100加9",["计算 25乘36","计算 100加9"])
        new="计算 25*36，另外请你算一下 100+9"
        plan=self.store.recall(new)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.goal,new)
        self.assertEqual(plan.clauses,("计算 25*36","算一下 100+9"))
        result=compound.run(plan,Mock())
        self.assertIn("900",result.message);self.assertIn("109",result.message)
        for bad in (new.replace("100","101"),new+"；发送结果",new.replace("25*36","900+0"),
                    "不要"+new,new.replace("另外请你","另外不要"),new+"；删除文件"):
            self.assertIsNone(self.store.recall(bad),bad)
        data=(self.root/"recipe.json").read_text()
        self.assertNotIn("25*36",data);self.assertNotIn("100加9",data)
    def test_paths_and_data_are_current_and_never_persisted(self):
        path=self.root/"另一个帮我计算 文件.txt"
        path.write_text("旧测试文本",encoding="utf-8")
        c1=f'读取文件 "{path}"';c2="计算 2加3"
        self.learn(c1+"，另外帮我"+c2,[c1,c2])
        path.write_text("新测试文本",encoding="utf-8")
        current=f'查看文件 "{path}"，另外请你算一下 2+3'
        plan=self.store.recall(current)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.goal,current)
        answer=compound.run(plan,Mock())
        self.assertIn("新测试文本",answer.message);self.assertNotIn("旧测试文本",answer.message)
        self.assertIsNone(self.store.recall(current.replace(str(path),str(path.with_name("其他文件.txt")))))
        data=(self.root/"recipe.json").read_text()
        self.assertNotIn("文件.txt",data);self.assertNotIn("旧测试文本",data)
    def test_equivalent_memory_does_not_save_or_reuse_permission(self):
        target=self.root/"output.txt";a="计算 2加3";b=f'保存到 "{target}"'
        goal=a+"，另外帮我"+b;plan=compound.validate_model_plan(goal,[a,b])
        self.assertIsNotNone(plan)
        with perm.strict_tests():
            with perm.using(perm.grant_after_confirmation([perm.intent(target,"create")])):
                result=compound.run(plan,Mock())
            self.assertTrue(result.completed)
            self.assertTrue(self.store.remember(plan,result))
            target.unlink()
            current=f'算一下 2+3，另外请你输出到 "{target}"'
            recalled=self.store.recall(current)
            self.assertIsNotNone(recalled)
            current_result=compound.run(recalled,Mock())
            self.assertFalse(current_result.completed);self.assertFalse(target.exists())
    def test_schema_contract_and_expiry(self):
        goal="计算 25乘36，另外帮我计算 100加9"
        self.learn(goal,["计算 25乘36","计算 100加9"])
        alternate="计算 25*36，另外请你算一下 100+9"
        expired=recipe.RecipeStore(self.root/"recipe.json",clock=lambda:123456+recipe.LIFETIME+1)
        self.assertIsNone(expired.recall(alternate))
        obj=json.loads((self.root/"recipe.json").read_text());obj["contract"]="stale"
        (self.root/"recipe.json").write_text(json.dumps(obj))
        self.assertIsNone(self.store.recall(goal));self.assertIsNone(self.store.recall(alternate))

class VisualMemoryTests(unittest.TestCase):
    def setUp(self):
        fixture=tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="visual-memory-qa-")
        self.addCleanup(fixture.cleanup);self.path=Path(fixture.name)/"visual-memory.json";self.clock=lambda:123456
        self.app="fixture-private.exe";self.goal="完成我的练习任务"
    def remember(self,trace,verified=True):return visual.remember(self.app,self.goal,trace,self.path,verified=verified,clock=self.clock)
    def load(self,app=None,goal=None):return visual.load(app or self.app,goal or self.goal,self.path,clock=self.clock)
    def test_verified_only_salted_exact_pre_and_post_observations(self):
        trace=[nav("Practice","state 1","state 2"),nav("Details","state 2","state 3"),nav("Finish","state 3","state 4")]
        self.assertFalse(self.remember(trace,False));self.assertFalse(self.path.exists())
        self.assertTrue(self.remember(trace))
        hints=self.load()
        self.assertEqual([h["label"] for h in hints],["practice","details"])
        self.assertTrue(visual.matches_state(hints[0],digest("state 1")))
        self.assertTrue(visual.matches_after(hints[0],digest("state 2")))
        self.assertFalse(visual.matches_after(hints[0],digest("state 3")))
        self.assertFalse(visual.matches_state(hints[0],digest("other")))
        self.assertEqual(hints,self.load(goal="请帮我"+self.goal+"。"))
        self.assertEqual(self.load(goal="不要"+self.goal),[])
        self.assertEqual(self.load("another.exe"),[])
        raw=self.path.read_text(encoding="utf-8")
        self.assertNotIn(self.app,raw);self.assertNotIn(self.goal,raw)
        self.assertNotIn(digest("state 1"),raw);self.assertNotIn("_salt",raw)
        self.assertEqual(visual.count(self.path,clock=self.clock),1)
        self.assertTrue(visual.invalidate(self.app,self.goal,self.path,clock=self.clock));self.assertEqual(self.load(),[])
    def test_non_navigation_or_unsafe_labels_never_saved(self):
        for label in ("start","finish","continue","next","购买","载入私人文件名", "领取", "完成"):
            self.assertFalse(self.remember([nav(label,"a","b")]),label)
        self.assertFalse(self.remember([nav("menu","a","b",navigation_changed=False)]))
        self.assertFalse(self.remember([nav("menu","a","b",action="type")]))
        self.assertFalse(self.remember([nav("menu","a","a")]))
        self.assertFalse(self.path.exists())
    def test_wrong_state_chain_and_expiry(self):
        self.assertTrue(self.remember([nav("menu","a","b"),nav("details","different","c")]))
        self.assertEqual(len(self.load()),1)
        self.assertEqual(visual.load(self.app,self.goal,self.path,clock=lambda:123456+visual.LIFETIME+1),[])
        self.path.write_text('{"legacy":[]}')
        self.assertEqual(self.load(),[]);visual.clear(self.path);self.assertFalse(self.path.exists())
    def test_bounded_records_and_tampered_post(self):
        for i in range(visual.LIMIT+2):
            self.assertTrue(visual.remember("app.exe",f"查看第{i}组任务",[nav("menu","a","b")],self.path,verified=True,clock=self.clock))
        self.assertEqual(visual.count(self.path,clock=self.clock),visual.LIMIT)
        self.assertEqual(visual.load("app.exe","查看第0组任务",self.path,clock=self.clock),[])
        obj=json.loads(self.path.read_text());obj["records"][-1]["hints"][0]["after_state"]="not-a-hash"
        self.path.write_text(json.dumps(obj))
        self.assertEqual(visual.count(self.path,clock=self.clock),visual.LIMIT-1)
if __name__=="__main__":unittest.main()
