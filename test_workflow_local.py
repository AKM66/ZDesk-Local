import tempfile,unittest,zipfile,json
from pathlib import Path
from unittest.mock import Mock
import office_local as office
import workflow_local as work

class WorkflowTests(unittest.TestCase):
    def test_docx_roundtrip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"report.docx"
            result=office.write_new(p,{"text":"标题\n中文 & test\n第二行"})
            self.assertTrue(result["verified"])
            self.assertEqual(office.read_data(p)["text"],"标题\n中文 & test\n第二行")
            self.assertTrue(zipfile.is_zipfile(p))
            with self.assertRaises(FileExistsError):office.write_new(p,{"text":"覆盖"})
    def test_xlsx_numeric_and_formula_literal(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"table.xlsx"
            rows=[["项目","金额"],["甲",12.5],["乙","=1+1"],["丙",True]]
            self.assertTrue(office.write_new(p,{"rows":rows})["verified"])
            with zipfile.ZipFile(p) as z:
                xml=z.read("xl/worksheets/sheet1.xml").decode()
                self.assertNotIn("<f>",xml)
                self.assertIn('t="inlineStr"',xml)
            self.assertEqual(office.read_data(p)["sheets"][0]["rows"],[["项目","金额"],["甲","12.5"],["乙","=1+1"],["丙","1"]])
    def test_conversion_explicit_and_no_model(self):
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/"in.csv";src.write_text("项目,数量\nA,3\nB,4",encoding="utf-8")
            dst=Path(folder)/"out.xlsx"
            plan=work.compile_request(f"把 {src} 转换为 {dst}")
            self.assertEqual(plan.mode,"convert")
            generate=Mock()
            self.assertIn("回读核验",work.run(plan,generate))
            generate.assert_not_called()
            self.assertEqual(office.read_data(dst)["sheets"][0]["rows"],[["项目","数量"],["A","3"],["B","4"]])
    def test_model_retry_and_verified_new_document(self):
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/"facts.txt";src.write_text("A: 12\nB: 34",encoding="utf-8")
            dst=Path(folder)/"summary.xlsx"
            plan=work.compile_request(f"把 {src} 的内容整理成 {dst}")
            self.assertEqual(plan.mode,"transform")
            generate=Mock(side_effect=["not json",json.dumps({"rows":[["名称","值"],["A",12],["B",34]]})])
            self.assertIn("回读核验",work.run(plan,generate))
            self.assertEqual(generate.call_count,2)
    def test_numeric_cells_only_when_exact_and_named(self):
        rows=[["编号","数量","金额"],["0003","3","12.50"],["100","05","2.5"]]
        out=work.numeric_columns(rows)
        self.assertEqual(out,[["编号","数量","金额"],["0003",3,"12.50"],["100","05",2.5]])
    def test_invalid_plan_avoids_guesses(self):
        self.assertIsNone(work.compile_request("如何创建文件 E:/demo.docx"))
        self.assertIsNone(work.compile_request("删除 E:/a.docx 并创建 E:/b.docx"))
        self.assertIsNone(work.compile_request("生成一个文件"))
        self.assertIsNone(work.compile_request("把 E:/a.txt 总结并保存到 E:/a.txt"))
    def test_cancelled_never_creates(self):
        with tempfile.TemporaryDirectory() as folder:
            dst=Path(folder)/"test.docx"
            plan=work.compile_request(f"创建文件 {dst}，内容为“本地测试”")
            self.assertEqual(plan.mode,"literal")
            self.assertEqual(work.run(plan,Mock(),cancelled=lambda:True),"")
            self.assertFalse(dst.exists())
    def test_malformed_model_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            dst=Path(folder)/"report.xlsx"
            plan=work.compile_request(f"生成一份学习计划并保存为 {dst}")
            self.assertEqual(plan.mode,"generate")
            with self.assertRaises(ValueError):work.run(plan,Mock(return_value="错误的 JSON"))
            self.assertFalse(dst.exists())

if __name__=="__main__":unittest.main()
