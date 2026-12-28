import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import agent
import compound_local as compound
import file_permissions as perm
import recipe_local as recipe

class RecipeTests(unittest.TestCase):
    GOAL="计算 25乘36，另外帮我计算 100加9"
    COMMANDS=["计算 25乘36","计算 100加9"]
    def setUp(self):
        self.fixture=tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="recipe-qa-")
        self.addCleanup(self.fixture.cleanup)
        self.path=Path(self.fixture.name)/"recipes.json"
        self.store=recipe.RecipeStore(self.path,clock=lambda:10000000)
        self.plan=compound.validate_model_plan(self.GOAL,self.COMMANDS)
        self.assertIsNotNone(self.plan)
    def test_success_only_keeps_digest_and_offsets(self):
        result=compound.run(self.plan,Mock())
        self.assertTrue(self.store.remember(self.plan,result))
        self.assertEqual(self.store.count(),1)
        obj=json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(set(obj["records"][0]),{"key","spans","at"})
        self.assertNotIn(self.GOAL,self.path.read_text(encoding="utf-8"))
        self.assertEqual(recipe.RecipeStore(self.path,clock=lambda:10000001).recall(self.GOAL),self.plan)
        self.assertIsNone(self.store.recall(self.GOAL.replace("100","101")))
    def test_failed_partial_or_cancelled_never_learns(self):
        for result in (compound.Result("no","failed",(),(),False),
                       compound.Result("fake","verified",(),(),True),
                       compound.run(self.plan,Mock())):
            self.assertFalse(self.store.remember(self.plan,result,lambda:result.completed))
        self.assertFalse(self.path.exists())
    def test_changed_or_corrupted_memory_never_runs(self):
        self.store.remember(self.plan,compound.run(self.plan,Mock()))
        obj=json.loads(self.path.read_text(encoding="utf-8"))
        obj["records"][0]["spans"]=[[0,2],[3,6]]
        self.path.write_text(json.dumps(obj),encoding="utf-8")
        self.assertIsNone(self.store.recall(self.GOAL))
        self.path.write_text("bad",encoding="utf-8")
        self.assertIsNone(self.store.recall(self.GOAL))
    def test_expired_and_deleted_record(self):
        self.store.remember(self.plan,compound.run(self.plan,Mock()))
        expired=recipe.RecipeStore(self.path,clock=lambda:10000000+recipe.LIFETIME+1)
        self.assertIsNone(expired.recall(self.GOAL))
        self.store.clear();self.assertFalse(self.path.exists())
    def test_real_execution_reads_fresh_files_not_cached_results(self):
        source=Path(self.fixture.name)/"fresh.txt"
        source.write_text("旧数据=7",encoding="utf-8")
        cmd1=f'读取文件 "{source}"'
        cmd2="计算 25乘36"
        goal=cmd1+"，另外帮我"+cmd2
        plan=compound.validate_model_plan(goal,[cmd1,cmd2])
        self.assertIsNotNone(plan)
        result=compound.run(plan,Mock())
        self.assertIn("旧数据=7",result.message)
        self.assertTrue(self.store.remember(plan,result))
        source.write_text("新数据=19",encoding="utf-8")
        recalled=self.store.recall(goal)
        self.assertIsNotNone(recalled)
        result2=compound.run(recalled,Mock())
        self.assertIn("新数据=19",result2.message)
        self.assertNotIn("旧数据=7",result2.message)
        self.assertNotIn(str(source),self.path.read_text(encoding="utf-8"))
    def test_agent_worker_uses_model_once_then_current_validated_plan(self):
        a=agent.App.__new__(agent.App)
        a.generation=1;a.recipe_store=self.store;a.root=Mock()
        a.root.after.side_effect=lambda delay,callback,*args:callback(*args)
        a.progress=Mock();a.system_finished=Mock();a._record_context=Mock()
        a.accept_compound_plan=lambda generation,plan:a.compound_worker(generation,plan)
        with patch("agent.ask_compound_segments",return_value=json.dumps({"commands":self.COMMANDS})) as model:
            a.compound_plan_worker(1,self.GOAL)
            first=a.system_finished.call_args
            self.assertEqual(first.args[-1],"verified")
            self.assertEqual(self.store.count(),1)
            a.generation=2;a.compound_plan_worker(2,self.GOAL)
            second=a.system_finished.call_args
            self.assertEqual(second.args[-1],"verified")
            self.assertIn("900",second.args[1]);self.assertIn("109",second.args[1])
            model.assert_called_once()
if __name__=="__main__":unittest.main()
