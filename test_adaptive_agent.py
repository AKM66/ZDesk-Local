import os,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
import adaptive_agent as a
import office_local as office
from skill_registry import Candidate,Registry

class AdaptiveTests(unittest.TestCase):
    def test_multiple_sources_model_selects_next_after_observation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);f=root/"alpha.txt";g=root/"beta.txt";dest=root/"report.docx"
            f.write_text("甲 7 件",encoding="utf-8");g.write_text("乙 9 件",encoding="utf-8")
            scope=a.compile_scope(f"把 {f} 和 {g} 的内容汇总并保存到 {dest}")
            self.assertEqual(scope.mode,"combine")
            observed=[]
            def choose(goal,eligible,trace,attempt):
                observed.append((eligible,trace))
                return "read_1"
            def generate(request,source,sheet):
                self.assertIn("甲 7 件",source);self.assertIn("乙 9 件",source)
                self.assertNotIn(str(dest),request)
                return "甲 7 件，乙 9 件。"
            result=a.run(scope,choose,generate)
            self.assertTrue(result.completed,result.message)
            self.assertEqual(len(observed),1)
            self.assertEqual(result.records,[("read",str(g)),("read",str(f)),("created",str(dest))])
            self.assertEqual(office.read_data(dest)["text"],"甲 7 件，乙 9 件。")
    def test_invalid_choice_replans_without_unapproved_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);f=root/"a.txt";g=root/"b.txt";dest=root/"summary.md"
            f.write_text("A",encoding="utf-8");g.write_text("B",encoding="utf-8")
            scope=a.compile_scope(f"把 {f} 和 {g} 汇总并保存为 {dest}")
            choose=Mock(return_value="launch_arbitrary_shell")
            progress=[]
            outcome=a.run(scope,choose,lambda *_:"A 和 B",progress.append)
            self.assertTrue(outcome.completed,outcome.message)
            self.assertEqual(choose.call_count,2)
            self.assertTrue(any("安全顺序" in p for p in progress))
            self.assertEqual(office.read_data(dest)["text"],"A 和 B")
    def test_registry_rejects_forged_args(self):
        scope=a.Scope("test","combine",("E:/known.txt",))
        s=a.Session(scope,Mock(),Mock(),lambda:False)
        genuine=s.candidates()[0]
        forged=Candidate(genuine.id,genuine.skill,genuine.label,{"path":"E:/not_allowed.txt"})
        with self.assertRaises(ValueError):a.registry().invoke(forged,s)
        self.assertEqual(s.documents,{})
    def test_latest_dynamic_reobserve_file_changed_before_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);f=root/"recent.txt";g=root/"other.txt";dest=root/"report.md"
            f.write_text("原始最近",encoding="utf-8");g.write_text("第二份",encoding="utf-8")
            os.utime(f,(2000,2000));os.utime(g,(1000,1000))
            scope=a.compile_scope(f"找出目录 {root} 中最新修改的 txt 文件并总结保存到 {dest}")
            self.assertEqual(scope.mode,"latest")
            changed=False
            def progress(label):
                nonlocal changed
                if "读取已选文件" in label and not changed:
                    changed=True
                    f.write_text("变化后的最近",encoding="utf-8")
                    os.utime(f,(3000,3000));os.utime(g,(4000,4000))
            def generate(request,source,sheet):
                self.assertIn("第二份",source);self.assertNotIn("变化后的最近",source)
                return "第二份摘要"
            result=a.run(scope,Mock(),generate,progress)
            self.assertTrue(result.completed,result.message)
            self.assertIn(("read",str(g)),result.records)
            self.assertNotIn(("read",str(f)),result.records)
            self.assertEqual(office.read_data(dest)["text"],"第二份摘要")
    def test_directory_counts_and_exclusion(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/"a.txt").write_text("a",encoding="utf-8")
            (root/"b.txt").write_text("b",encoding="utf-8");(root/"c.md").write_text("c",encoding="utf-8")
            sub=root/"sub";sub.mkdir();(sub/"secret.txt").write_text("no recursion",encoding="utf-8")
            dest=root/"counts.xlsx"
            scope=a.compile_scope(f"统计目录 {root} 中 txt 文件并保存到 {dest}")
            self.assertEqual(scope.extension,".txt")
            choose=Mock();generate=Mock()
            result=a.run(scope,choose,generate)
            self.assertTrue(result.completed,result.message)
            self.assertEqual(office.read_data(dest)["sheets"][0]["rows"],[["类型","数量"],[".txt","2"]])
            choose.assert_not_called();generate.assert_not_called()
    def test_tie_no_guessed_latest(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);f=root/"a.txt";g=root/"b.txt";dest=root/"out.md"
            f.write_text("a",encoding="utf-8");g.write_text("b",encoding="utf-8")
            os.utime(f,(1000,1000));os.utime(g,(1000,1000))
            scope=a.compile_scope(f"找出目录 {root} 中最新修改的 txt 文件并总结保存到 {dest}")
            result=a.run(scope,Mock(),Mock())
            self.assertFalse(result.completed)
            self.assertIn("无法确定唯一文件",result.message)
            self.assertFalse(dest.exists())
    def test_actual_stats(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"input.csv";p.write_text("项目,数量\nA,2\nB,4",encoding="utf-8")
            scope=a.compile_scope(f"统计 {p} 的行数和列数")
            result=a.run(scope,Mock(),Mock())
            self.assertTrue(result.completed)
            self.assertIn("行数（含表头） | 3",result.message)
            self.assertIn("最大列数 | 2",result.message)
    def test_bounds_and_destructive_denial(self):
        self.assertIsNone(a.compile_scope("覆盖 E:/secret.txt"))
        self.assertIsNone(a.compile_scope("将 E:/a.txt 和 E:/b.txt 汇总并上传"))
        self.assertIsNone(a.compile_scope("如何统计目录 E:/zd 中的文件"))
        self.assertIsNone(a.compile_scope("总结刚才的文件"))
    def test_no_overwrite_and_failed_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);f=root/"missing.txt";g=root/"existing.txt";g.write_text("do not touch",encoding="utf-8")
            dest=root/"result.md"
            scope=a.compile_scope(f"把 {f} 和 {g} 汇总并保存到 {dest}")
            out=a.run(scope,Mock(return_value="read_0"),Mock())
            self.assertFalse(out.completed);self.assertFalse(dest.exists())
            dest.write_text("existing",encoding="utf-8")
            out=a.run(scope,Mock(),Mock())
            self.assertFalse(out.completed);self.assertEqual(dest.read_text(encoding="utf-8"),"existing")
    def test_cancel(self):
        scope=a.Scope("test","combine",("E:/a.txt",),destination="E:/b.txt")
        res=a.run(scope,Mock(),Mock(),cancelled=lambda:True)
        self.assertFalse(res.completed);self.assertEqual(res.message,"已停止。")
    def test_registry_catalog_and_effect_gate(self):
        r=a.registry()
        self.assertIn("create_verified_file",[s["name"] for s in r.catalog()])
        with self.assertRaises(ValueError):r.register("new","bad","shell",set(),Mock())

if __name__=="__main__":unittest.main()
