import unittest, tempfile,json
from pathlib import Path
import general_local as g
import organize_local as o
import project_local as p
import file_permissions as perm
from unittest.mock import Mock

class RouteTests(unittest.TestCase):
    def test_previous_missed_goals(self):
        cases={
            "打开计算器，算一下25乘36":"calculate",
            "打开浏览器，搜索STM32资料，然后整理重点":"research",
            "帮我把桌面文件按类型整理一下":"organize",
            "把当前网页的内容总结一下":"screen_read",
            "请帮我在当前软件里找到设置并打开":"current_visual",
            "看我屏幕上的错误并帮我修好":"screen_diagnose",
            "打开微信看看谁给我发了消息":"app_read",
            "生成一个简单的Python项目":"project",
        }
        for prompt,kind in cases.items():
            with self.subTest(prompt=prompt):self.assertEqual(g.compile_goal(prompt).kind,kind)
        p1=g.compile_goal("打开微信看看谁给我发了消息")
        self.assertEqual((p1.app,p1.subject),("微信","看看谁给我发了消息"))
    def test_questions_and_negative_not_actions(self):
        for prompt in ("怎么创建一个 Python 项目","不要整理桌面文件","解释一下如何生成工程","记住我喜欢简短回答","今天天气怎么样"):
            self.assertIsNone(g.compile_goal(prompt))
    def test_calculation_rejects_code(self):
        self.assertEqual(g.calculate("算一下25乘36"),("25*36",900))
        for value in ("计算 __import__('os')","计算 2**100","计算 1/0","计算 1//2"):
            with self.assertRaises((ValueError,ZeroDivisionError,SyntaxError)):g.calculate(value)
    def test_unsupported_tasks_do_not_claim_chat_completion(self):
        self.assertEqual(g.compile_goal("把电脑中的文档全部删除").kind,"unhandled")
        self.assertIn("没有能可靠执行",g.clarification(g.compile_goal("把电脑中的文档全部删除")))

class ProjectTests(unittest.TestCase):
    def test_missing_unsupported_project_asks(self):
        for text in ("生成一个简单的Python项目","创建一个STM32工程"):
            with self.assertRaises(ValueError):p.compile_project(text)
    def test_authorization_then_exact_verified_files(self):
        with tempfile.TemporaryDirectory() as tmp,perm.strict_tests():
            plan=p.compile_project("生成一个Python记账项目",default_root=Path(tmp))
            target=Path(plan.root);self.assertFalse(target.exists())
            content=json.dumps({"main.py":"def main():\n    print('fixture')\n","README.md":"Use Python locally."})
            gen=Mock(return_value=content)
            with self.assertRaises(perm.FilePermissionError):p.run(plan,gen)
            gen.assert_not_called()
            self.assertFalse(target.exists())
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,gen)
            self.assertTrue(result["verified"],result)
            self.assertEqual(sorted(x.name for x in target.iterdir()),["README.md","main.py"])
            self.assertIn("未运行代码",result["message"])
            with self.assertRaises(FileExistsError):p.intents(plan)
    def test_model_cannot_invent_new_file_or_run(self):
        for raw in ('{"main.py":"pass","README.md":"ok","evil.py":"pass"}','{"main.py":"invalid!","README.md":"ok"}'):
            with self.assertRaises((ValueError,SyntaxError)):p.parse_content(raw)
    def test_invalid_model_no_output(self):
        with tempfile.TemporaryDirectory() as tmp,perm.strict_tests():
            plan=p.compile_project("生成一个Python计数器项目",default_root=Path(tmp))
            gen=Mock(return_value='not json')
            with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(ValueError):p.run(plan,gen)
            self.assertFalse(Path(plan.root).exists())
    def test_cancel_before_generation(self):
        with tempfile.TemporaryDirectory() as tmp,perm.strict_tests():
            plan=p.compile_project("生成一个Python记账项目",default_root=Path(tmp))
            gen=Mock()
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,gen,cancelled=lambda:True)
            self.assertFalse(result["verified"]);gen.assert_not_called();self.assertFalse(Path(plan.root).exists())

class OrganizeTests(unittest.TestCase):
    def test_preview_not_mutation_exact_confirm_and_move(self):
        with tempfile.TemporaryDirectory() as tmp,perm.strict_tests():
            root=Path(tmp);(root/"a.txt").write_text("a");(root/"b.png").write_bytes(b"img");(root/"unknown.exe").write_bytes(b"x")
            plan=o.preview(root)
            self.assertEqual(len(plan.moves),2)
            with self.assertRaises(perm.FilePermissionError):o.run(plan)
            self.assertTrue((root/"a.txt").exists());self.assertFalse((root/"ZDesk-文档").exists())
            with perm.using(perm.grant_after_confirmation(o.intents(plan))):
                result=o.run(plan)
            self.assertTrue(result["verified"],result)
            self.assertEqual((root/"ZDesk-文档"/"a.txt").read_text(),"a")
            self.assertEqual((root/"ZDesk-图片"/"b.png").read_bytes(),b"img")
            self.assertTrue((root/"unknown.exe").exists())
    def test_changed_source_and_destination_collision_stop_before_move(self):
        with tempfile.TemporaryDirectory() as tmp,perm.strict_tests():
            root=Path(tmp);(root/"a.txt").write_text("a");(root/"b.txt").write_text("b")
            plan=o.preview(root);gr=perm.grant_after_confirmation(o.intents(plan))
            (root/"b.txt").write_text("changed")
            with perm.using(gr),self.assertRaises(RuntimeError):o.run(plan)
            self.assertTrue((root/"a.txt").exists());self.assertFalse((root/"ZDesk-文档").exists())
    def test_link_or_unknown_type_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"a.txt").write_text("a");(root/"a.exe").write_bytes(b"x")
            try:(root/"link.txt").symlink_to(root/"a.txt")
            except OSError:pass
            plan=o.preview(root);self.assertEqual(len(plan.moves),1)

if __name__=="__main__":unittest.main()
