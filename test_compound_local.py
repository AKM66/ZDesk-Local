import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import compound_local as c
import file_permissions as perm
import office_local as office

class CompoundTests(unittest.TestCase):
    def fixture(self):
        return tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="compound-qa-")

    def test_table_of_exact_supported_clauses(self):
        for text,kinds in [
            ("计算 25乘36，然后计算 125+99",["calculate","calculate"]),
            ("先计算 25乘36，接下来计算 100加9",["calculate","calculate"]),
            ('读取文件 "E:/demo/alpha.txt"；读取文件 "E:/demo/beta.txt"；对比两份资料并整理重点；保存到 "E:/demo/report.docx"',["read","read","summarize","save"]),
            ("自主执行：列出目录 E:/demo；统计文件数量；计算 8*9；保存到 E:/demo/out.md",["directory","count","calculate","save"]),
            ('读取文件 "E:/demo/然后.txt"；提炼重点',["read","summarize"]),
        ]:
            with self.subTest(text=text):
                plan=c.compile_request(text)
                self.assertIsNotNone(plan)
                self.assertEqual([s.kind for s in plan.steps],kinds)
                ids=set()
                for step in plan.steps:
                    self.assertTrue(set(step.after)<=ids)
                    self.assertNotIn(step.id,ids)
                    ids.add(step.id)
    def test_does_not_parse_partial_or_unsafe_plan(self):
        for text in ("不要读取文件 E:/demo/a.txt，然后删除 E:/demo/a.txt",
            "读取文件 E:/demo/a.txt，然后发送给微信",
            "计算 25+36，然后执行脚本",
            "读取文件 E:/demo/a.txt，然后总结内容，最后保存到 E:/demo/a.txt",
            "读取文件 E:/demo/a.txt，然后总结内容，然后保存到 C:relative.txt",
            "读取文件 E:/demo/a.txt，然后总结内容，然后保存到 E:/demo/../out.md",
            "计算 3*4，然后保存到 E:/demo/a.txt，然后计算 1+2",
            "如何读取文件 E:/demo/a.txt，然后总结",
            "读取文件 E:/demo/a.txt，然后总结内容并发送给我",
            "读取文件 E:/demo/a.exe，然后总结内容"):
            with self.subTest(text=text):self.assertIsNone(c.compile_request(text))
    def test_actual_read_calculate_count_and_permission(self):
        with self.fixture() as directory,perm.strict_tests():
            p=Path(directory);(p/"alpha.txt").write_text("甲 7 件",encoding="utf-8");(p/"beta.txt").write_text("乙 9 件",encoding="utf-8")
            out=p/"report.md"
            plan=c.compile_request(f'列出目录 "{p}"；统计文件数量；计算 25乘36；保存到 "{out}"')
            self.assertIsNotNone(plan)
            model=Mock()
            outcome=c.run(plan,model)
            self.assertEqual(outcome.outcome,"blocked");self.assertFalse(out.exists());model.assert_not_called()
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                outcome=c.run(plan,model)
            self.assertTrue(outcome.completed,outcome.message);self.assertEqual(len(outcome.trace),4)
            body=office.read_data(out)["text"]
            self.assertIn("普通文件 2 项",body);self.assertIn("25*36 = 900",body);model.assert_not_called()
            self.assertIn("回读核验",outcome.message)
    def test_real_read_summary_repair_once_and_write(self):
        with self.fixture() as directory,perm.strict_tests():
            p=Path(directory);a=p/"a.txt";b=p/"b.txt";out=p/"report.docx"
            a.write_text("甲 7 件",encoding="utf-8");b.write_text("乙 9 件",encoding="utf-8")
            plan=c.compile_request(f'读取文件 "{a}"，然后读取文件 "{b}"，然后对比两份资料并整理重点，最后保存到 "{out}"')
            self.assertIsNotNone(plan)
            calls=[]
            def model(request,source,sheet):
                self.assertFalse(sheet);self.assertIn("甲 7 件",source);self.assertIn("乙 9 件",source)
                calls.append(request)
                if len(calls)==1:return '{"text":"坏结果","sources":["s1","s999"],"action":"send"}'
                return json.dumps({"text":"甲 7 件，乙 9 件，乙多 2 件。","sources":["s1","s2"]},ensure_ascii=False)
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                outcome=c.run(plan,model)
            self.assertTrue(outcome.completed,outcome.message);self.assertEqual(len(calls),2)
            self.assertIn("乙多 2 件",office.read_data(out)["text"])
    def test_invalid_model_or_missing_source_no_write(self):
        with self.fixture() as directory,perm.strict_tests():
            p=Path(directory);a=p/"a.txt";out=p/"report.md"
            plan=c.compile_request(f'读取文件 "{a}"；总结内容；保存到 "{out}"')
            model=Mock(return_value="{}")
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=c.run(plan,model);model.assert_not_called();self.assertFalse(out.exists())
                a.write_text("真实资料",encoding="utf-8")
                result=c.run(plan,model)
                self.assertFalse(result.completed);self.assertEqual(model.call_count,2);self.assertFalse(out.exists())
    def test_tampered_plan_rejected(self):
        plan=c.compile_request("计算 25乘36；计算 1+2")
        forged=c.Plan(plan.goal,(c.Step("s1","read","E:/private.txt","读取文件 E:/private.txt"),))
        result=c.run(forged,Mock())
        self.assertFalse(result.completed);self.assertEqual(result.trace,())
    def test_summary_cancellation_stops_write(self):
        with self.fixture() as directory,perm.strict_tests():
            p=Path(directory);a=p/"a.txt";out=p/"report.md";a.write_text("内容",encoding="utf-8")
            plan=c.compile_request(f'读取文件 "{a}"；总结内容；保存到 "{out}"')
            cancelled=False
            def model(*args):
                nonlocal cancelled
                cancelled=True
                return '{"text":"内容","sources":["s1"]}'
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=c.run(plan,model,cancelled=lambda:cancelled)
            self.assertEqual(result.outcome,"cancelled");self.assertFalse(out.exists())

    def test_model_can_only_choose_exact_source_segmentation(self):
        simple=c.compile_request("计算 25乘36，另外计算 100加9")
        self.assertIsNotNone(simple)
        self.assertTrue(c.run(simple,Mock()).completed)
        goal="计算 25乘36，另外帮我计算 100加9"
        self.assertIsNone(c.compile_request(goal));self.assertTrue(c.model_candidate(goal))
        model=Mock(side_effect=['{"commands":["计算 25乘36","计算 100加10"]}',
             '{"commands":["计算 25乘36","计算 100加9"]}'])
        plan=c.model_plan(goal,model)
        self.assertIsNotNone(plan);self.assertEqual(model.call_count,2)
        self.assertTrue(c.run(plan,Mock()).completed)
        for commands in (["计算 25乘36"],["计算 25乘36","计算 100加10"],["计算 100加9","计算 25乘36"]):
            self.assertIsNone(c.validate_model_plan(goal,commands))
        self.assertIsNone(c.validate_model_plan("先计算 25乘36，接下来不要计算 100加9",["计算 25乘36","计算 100加9"]))
        self.assertIsNone(c.validate_model_plan("先计算 25乘36，接下来计算 100加9，再删除文件",["计算 25乘36","计算 100加9"]))
        self.assertIsNone(c.model_plan(goal,Mock(return_value='{"commands":["执行命令","计算 100加9"]}')))

    def test_model_retained_connective_is_safely_stripped_before_exact_validation(self):
        goal="计算 25*36，另外帮我计算 100+9"
        model=Mock(return_value=json.dumps({"commands":["计算 25*36","另外帮我计算 100+9"]},ensure_ascii=False))
        plan=c.model_plan(goal,model)
        self.assertIsNotNone(plan);model.assert_called_once()
        self.assertTrue(c.run(plan,Mock()).completed)
        self.assertIsNone(c.model_plan(goal,Mock(return_value='{"commands":["计算 25*36","另外帮我计算 100+8"]}')))
        hidden="计算 25*36，另外不要计算 100+9"
        self.assertIsNone(c.model_plan(hidden,model))

if __name__=="__main__":unittest.main()
