import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
import cross_app_local as cross
import file_permissions as perm
import office_local as office

PAGE={"url":"https://www.iana.org/domains/example","title":"Example Domains","text":"Example domains are maintained for use as illustrative examples in documents. The source is an actual synthetic fixture for tool tests."}
SECOND={"url":"https://example.org/overview","title":"Second","text":"This test second source provides a sufficiently long public-document body with a distinct fact."}

class CrossAppTests(unittest.TestCase):
    def fixture(self):
        return tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="cross-app-qa-")
    def plan(self,out):
        return cross.compile_request(f'打开浏览器，搜索STM32资料，然后用WPS整理成报告，保存到 "{out}"，最后在文件管理器中定位该文件')
    def test_compile_full_chain_and_explicit_refs(self):
        for goal,kinds in [
            ('打开浏览器搜索STM32资料，然后整理成报告，保存到 "E:/demo/report.docx"，然后用WPS打开报告，最后在文件资源管理器中定位该文件',
             ["public_search","show_browser","summarize","save","show_wps","show_explorer"]),
            ('打开浏览器，搜索STM32资料，然后用WPS整理成报告，保存到 "E:/demo/report.docx"，最后在文件管理器中查看该文件',
             ["public_search","show_browser","summarize","save","show_wps","show_explorer"]),
            ('读取文件 "E:/demo/a.txt"，然后总结内容，保存到 "E:/demo/report.md"，最后在VS Code中打开报告，打开生成文件所在目录',
             ["read","summarize","save","show_vscode","show_explorer"]),
            ('读取公开网页 https://www.iana.org/domains/example，然后整理重点，保存到 E:/demo/report.docx，然后打开WPS',
             ["public_url","summarize","save","show_wps"]),
            ('用浏览器打开https://www.iana.org/domains/example，然后读取文件 "E:/demo/a.txt"，然后汇总资料，保存到 "E:/demo/report.docx"，打开Word',
             ["public_url","show_browser","read","summarize","save","show_word"]),
            ('联网搜索STM32，然后整理重点，保存到 E:/demo/report.docx，然后打开WPS',
             ["public_search","summarize","save","show_wps"]),
        ]:
            with self.subTest(goal=goal):
                p=cross.compile_request(goal)
                self.assertIsNotNone(p)
                self.assertEqual([s.kind for s in p.steps],kinds)
                ids=set()
                for s in p.steps:
                    self.assertTrue(set(s.after)<=ids)
                    ids.add(s.id)
                self.assertEqual(len(cross.paths(p)),1)

    def test_unsafe_or_uncovered_steps_not_compiled(self):
        for goal in [
            '打开浏览器搜索密码，然后整理重点，保存到 E:/demo/report.docx，然后打开WPS',
            '用浏览器打开 https://chatgpt.com/，然后整理重点，保存到 E:/demo/report.docx，然后打开WPS',
            '用浏览器打开 http://127.0.0.1/，然后整理重点，保存到 E:/demo/report.docx，然后打开WPS',
            '打开浏览器搜索资料，然后整理重点，保存到 E:/demo/report.docx，最后发送文件',
            '读取文件 E:/demo/a.txt，然后整理重点，保存到 E:/demo/a.txt，然后打开WPS',
            '读取文件 E:/demo/a.txt，然后整理重点，保存到 E:/demo/report.docx，然后在WPS打开 E:/demo/other.docx',
            '读取文件 E:/demo/a.txt，然后整理重点，保存到 E:/demo/report.docx，然后在VS Code打开报告',
            '读取文件 E:/demo/a.txt，然后整理重点，保存到 E:/demo/report.docx，然后在WPS打开文件夹',
            '读取文件 E:/demo/a.txt，然后生成报告 E:/demo/other.txt，保存到 E:/demo/report.docx，然后打开WPS',
            '打开浏览器搜索 STM32，然后整理重点，保存到 E:/demo/report.docx，然后删除原文件，最后打开WPS',
        ]:
            with self.subTest(goal=goal):self.assertIsNone(cross.compile_request(goal))

    def test_public_flow_actual_file_writer_and_display_callback(self):
        with self.fixture() as root,perm.strict_tests():
            out=Path(root)/"report.docx"
            plan=self.plan(out);self.assertIsNotNone(plan)
            shown=[];model=Mock(return_value=json.dumps({"text":"公开资料说明示例域名用于文档演示。","sources":["s1"]},ensure_ascii=False))
            retrieve=Mock(return_value=[PAGE,SECOND])
            def show(kind,target,cancelled):
                if kind=="browser":
                    self.assertEqual(target,PAGE["url"]);self.assertFalse(out.exists())
                else:
                    self.assertEqual(Path(target),out)
                    body=office.read_data(out)["text"]
                    self.assertIn(PAGE["url"],body);self.assertIn(SECOND["url"],body)
                shown.append(kind)
                return {"verified":True,"message":"fixture: exact display receipt", "target":target}
            denied=cross.run(plan,model,show,researcher=retrieve)
            self.assertEqual(denied.outcome,"blocked");retrieve.assert_not_called();model.assert_not_called()
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,show,researcher=retrieve)
            self.assertTrue(result.completed,result.message)
            self.assertEqual(shown,["browser","wps","explorer"])
            self.assertEqual(result.outputs,(str(out),))
            retrieve.assert_called_once()
            self.assertIn("程序附录",office.read_data(out)["text"])

    def test_partial_display_retains_verified_file_without_claiming_all_complete(self):
        with self.fixture() as root,perm.strict_tests():
            out=Path(root)/"report.docx";plan=self.plan(out)
            model=Mock(return_value='{"text":"资料摘要","sources":["s1"]}')
            calls=[]
            def show(kind,target,cancelled):
                calls.append(kind)
                return {"verified":kind=="explorer","message":"fixture: observed" if kind=="explorer" else "fixture: dispatch only"}
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,show,researcher=lambda *_:[PAGE])
            self.assertEqual(result.outcome,"unverified");self.assertFalse(result.completed);self.assertTrue(out.is_file())
            self.assertEqual(calls,["browser","wps","explorer"])
            self.assertIn("保留原结果",result.message)
            self.assertNotIn("全部编排步骤已执行并核验",result.message)
            # second same plan never overwrites or retries the write.
            show_again=Mock()
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                second=cross.run(plan,model,show_again,researcher=lambda *_:[PAGE])
            self.assertEqual(second.outcome,"blocked");show_again.assert_not_called();model.assert_called_once()

    def test_local_mix_preserves_actual_source_dependencies(self):
        with self.fixture() as root,perm.strict_tests():
            p=Path(root);source=p/"source.txt";source.write_text("本地数据 17 件",encoding="utf-8");out=p/"report.txt"
            plan=cross.compile_request(f'用浏览器打开{PAGE["url"]}，然后读取文件 "{source}"，然后汇总资料，保存到 "{out}"，打开Word')
            self.assertIsNotNone(plan)
            def model(req,data,sheet):
                self.assertIn(PAGE["url"],data)
                self.assertIn("17 件",data)
                return '{"text":"公开资料与本地数据17件","sources":["s1","s3"]}'
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,lambda k,t,c:{"verified":True,"message":"fixture actual window","target":t},fetcher=lambda *_:PAGE)
            self.assertTrue(result.completed,result.message)
            self.assertIn("17件",office.read_data(out)["text"])

    def test_misreported_target_unverified_and_fake_source_rejected_once(self):
        with self.fixture() as root,perm.strict_tests():
            out=Path(root)/"report.docx";plan=self.plan(out)
            model=Mock(side_effect=[
                '{"text":"新资料 https://fake.example/","sources":["s1"]}',
                '{"text":"资料摘要","sources":["s1"]}'])
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,lambda kind,target,c:{"verified":True,"message":"fixture mismatched target","target":"E:/wrong.txt"},researcher=lambda *_:[PAGE])
            self.assertEqual(model.call_count,2);self.assertEqual(result.outcome,"unverified")
            self.assertNotIn("fake.example",office.read_data(out)["text"])

    def test_failed_source_or_summary_does_not_write_or_show_document(self):
        with self.fixture() as root,perm.strict_tests():
            out=Path(root)/"report.docx";plan=self.plan(out)
            show=Mock(return_value={"verified":True,"message":"fixture verified"})
            model=Mock(return_value='{"text":"bad","sources":["unknown"]}')
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,show,researcher=lambda *_:[])
                self.assertFalse(result.completed);self.assertFalse(out.exists());show.assert_not_called();model.assert_not_called()
                result=cross.run(plan,model,show,researcher=lambda *_:[PAGE])
                self.assertFalse(result.completed);self.assertFalse(out.exists());self.assertEqual(show.call_count,1);self.assertEqual(model.call_count,2)

    def test_large_aggregate_uses_all_sources_in_bounded_extractions(self):
        with self.fixture() as root,perm.strict_tests():
            p=Path(root);source=p/"source.txt";source.write_text("本地资料17件。"+"合成内容"*620,encoding="utf-8");out=p/"report.txt"
            plan=cross.compile_request(f'用浏览器搜索STM32资料，然后读取文件 "{source}"，然后汇总资料，保存到 "{out}"，打开Word')
            self.assertIsNotNone(plan)
            first={**PAGE,"text":PAGE["text"]*35}
            second={**SECOND,"text":SECOND["text"]*35}
            calls=[]
            def model(req,data,sheet):
                ids=[row["id"] for row in json.loads(data)]
                calls.append(ids)
                if len(ids)==1:return json.dumps({"text":"资料中已有实际证据","sources":ids},ensure_ascii=False)
                return json.dumps({"text":"两份输入证据汇总","sources":ids},ensure_ascii=False)
            with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
                result=cross.run(plan,model,lambda k,t,c:{"verified":True,"message":"fixture verified","target":t},researcher=lambda *_:[first,second])
            self.assertTrue(result.completed,result.message)
            self.assertEqual(calls,[["s1"],["s3"],["s1","s3"]])
            body=office.read_data(out)["text"]
            self.assertIn(PAGE["url"],body);self.assertIn(SECOND["url"],body)

if __name__=="__main__":unittest.main()
