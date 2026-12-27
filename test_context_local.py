import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import context_local as ctx


class TaskContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=self.root/"task_context.json"
        self.now=1_800_000_000.0
        self.context=ctx.TaskContext(self.store,clock=lambda:self.now)

    def file(self,name,text="fixture"):
        p=self.root/name
        p.write_text(text,encoding="utf-8")
        return p

    def test_exacts_latest_category_and_kind(self):
        first=self.file("old.xlsx")
        report=self.file("生成报告.docx")
        newer_table=self.file("current.xlsx")
        read_table=self.file("input.csv","a,b\n1,2")
        for path,kind in ((first,"created"),(report,"created"),(newer_table,"created"),(read_table,"read")):
            self.assertTrue(self.context.record_file(path,kind))
            self.now+=1
        self.assertEqual(self.context.resolve("打开刚才那个文件"),"打开 "+str(read_table))
        self.assertEqual(self.context.resolve("打开上次生成的表格"),"打开 "+str(newer_table))
        self.assertEqual(self.context.resolve("打开刚才生成的文档"),"打开 "+str(report))
        self.assertEqual(self.context.resolve("读取刚才读取的文件的内容"),"读取文件 "+str(read_table))
        reopened=ctx.TaskContext(self.store,clock=lambda:self.now)
        self.assertEqual(reopened.resolve("打开刚才那个Excel表格"),"打开 "+str(newer_table))
        self.assertEqual(reopened.resolve("打开刚才生成的Word文档"),"打开 "+str(report))

    def test_read_does_not_remove_created_provenance(self):
        p=self.file("data.xlsx")
        self.assertTrue(self.context.record_file(p,"created"))
        self.assertTrue(self.context.record_file(p,"read"))
        self.assertEqual(len(self.context.snapshot()["files"]),2)
        self.assertEqual(self.context.resolve("打开刚才生成的表格"),"打开 "+str(p))

    def test_direct_tools_and_transform(self):
        import agent_core
        import workflow_local
        p=self.file("测试 示例.docx")
        folder=self.root/"local folder"
        folder.mkdir()
        self.assertTrue(self.context.record_file(p,"created"))
        self.assertTrue(self.context.record_directory(folder))
        self.assertEqual(self.context.resolve("打开刚才那个文件夹"),"打开文件夹 "+str(folder))
        self.assertEqual(self.context.resolve("列出刚才那个文件夹中的文件"),"列出目录 "+str(folder))
        result=agent_core.file_request(self.context.resolve("读取刚才那个文件"))
        self.assertEqual(result["kind"],"read_text")
        self.assertEqual(result["path"],str(p))
        self.assertEqual(agent_core.file_request(self.context.resolve("查看刚才那个文件夹"))["kind"],"list_dir")
        dest=self.root/"摘要.txt"
        self.assertEqual(self.context.resolve("把刚才 generated.docx"),"把刚才 generated.docx")
        goal=self.context.resolve("把刚才生成的文档总结并保存到 "+str(dest))
        plan=workflow_local.compile_request(goal)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.source,str(p))
        self.assertEqual(plan.dest,str(dest))

    def test_provenance_and_app_dispatch(self):
        self.assertTrue(self.context.record_app("计算器",launched=True))
        self.assertEqual(self.context.resolve("打开刚才那个应用"),"打开 计算器")
        self.assertTrue(self.context.record_app("VS Code",launched=False))
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才打开的软件")
        self.assertEqual(self.context.resolve("打开刚才请求打开的软件"),"打开 VS Code")
        self.assertEqual(self.context.snapshot()["apps"][-1]["launched"],False)
        self.assertFalse(self.context.record_app("https://example.invalid",launched=False))
        self.assertFalse(self.context.record_app("calc.exe",launched=True))
        self.assertFalse(self.context.record_app("计算器",launched=1))

    def test_opaque_content_never_persisted(self):
        sentinel="file contents must never enter task context"
        p=self.file("report.txt",sentinel)
        self.assertTrue(self.context.record_file(p,"read"))
        raw=self.store.read_text(encoding="utf-8")
        self.assertNotIn(sentinel,raw)
        self.assertNotIn("content",json.loads(raw)["files"][0])
        self.assertEqual(set(self.context.snapshot()["files"][0]),{"path","type","kind","at"})
        credential=self.file("credentials.txt")
        self.assertFalse(self.context.record_file(credential,"read"))
        self.assertFalse(self.context.record_file(self.root/"missing.txt","read"))
        self.assertFalse(self.context.record_file(p,"planned"))
        unsupported=self.file("script.exe")
        self.assertFalse(self.context.record_file(unsupported,"read"))

    def test_negation_quotes_unrelated_and_no_store_io(self):
        examples=(
            "你好，今天很开心",
            "不要打开刚才那个文件",
            "请别转换上次生成的表格",
            "不用读取刚才那个文件",
            "我不想打开刚才那个文件",
            "没有要转换上次那个表格",
            "输入'刚才那个文件'",
            '他说"上次生成的表格"',
            "请解释“刚才那个文件”",
            "他说「刚才那个文件」",
            "把"+chr(96)+"刚才那个文件"+chr(96)+"翻译一下",
            "讲讲刚才那个文件这几个字是什么意思",
            "他说“刚才那个文件",
        )
        with patch.object(self.context,"_transaction",side_effect=AssertionError("unexpected I/O")):
            for goal in examples:
                with self.subTest(goal=goal):
                    self.assertEqual(self.context.resolve(goal),goal)
                    self.assertFalse(ctx.contains_reference(goal))
        self.assertFalse(self.store.exists())
        self.assertTrue(ctx.contains_reference("打开刚才那个文件"))
        self.assertTrue(ctx.contains_reference("打开刚才那两个文件"))

    def test_quoted_negation_does_not_mask_unquoted_reference(self):
        p=self.file("report.txt")
        self.context.record_file(p,"created")
        self.assertIn(str(p),self.context.resolve("打开刚才那个文件，备注“不要执行”"))

    def test_ambiguous_plural_and_partial_implicit_other_rejected(self):
        p=self.file("report.txt")
        self.context.record_file(p,"created")
        for goal in ("打开刚才那两个文件","读取上次生成的多个文档","打开刚才那个文件和表格"):
            with self.subTest(goal=goal), self.assertRaises(ctx.ContextError):
                self.context.resolve(goal)

    def test_missing_or_stale_does_not_fall_back(self):
        old=self.file("old.docx")
        recent=self.file("recent.docx")
        self.context.record_file(old,"created")
        self.context.record_file(recent,"created")
        recent.unlink()
        self.assertEqual(len(self.context.snapshot()["files"]),1)
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才生成的文档")
        self.context.clear()
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才那个文件")

    def test_replaced_identity_and_old_record_rejected(self):
        p=self.file("report.docx")
        self.context.record_file(p,"created")
        p.rename(self.root/"different.docx")
        self.file("report.docx")
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才生成的文档")
        self.context.record_file(p,"created")
        self.now+=ctx.RECENT_SECONDS+1
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才生成的文档")
        self.assertEqual(self.context.resolve("打开上次生成的文档"),"打开 "+str(p))
        self.now+=ctx.LAST_SECONDS+1
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开上次生成的文档")

    def test_no_path_expansion_into_external_operations_or_command_separators(self):
        p=self.file("local.txt")
        self.context.record_file(p,"read")
        for goal in ("百度搜索刚才那个文件","搜刚才那个文件","上传刚才那个文件","输入刚才那个文件的路径"):
            with self.subTest(goal=goal),self.assertRaises(ctx.ContextError):
                self.context.resolve(goal)
        injected=self.file("sample然后打开计算器.txt")
        self.assertTrue(self.context.record_file(injected,"created"))
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才那个文件")

    def test_concurrent_instances_and_bound(self):
        items=[self.file("plain-%02d.txt"%i) for i in range(16)]
        def record(p):
            return ctx.TaskContext(self.store).record_file(p,"created")
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertTrue(all(pool.map(record,items)))
        self.assertEqual(len(self.context.snapshot()["files"]),len(items))
        for i in range(ctx.MAX_FILES+4):
            self.assertTrue(self.context.record_file(self.file("bound-%02d.txt"%i),"created"))
        self.assertEqual(len(self.context.snapshot()["files"]),ctx.MAX_FILES)
        self.context.clear()
        self.assertFalse(self.store.exists())
        self.assertEqual(self.context.snapshot(),{"files":[],"directories":[],"apps":[]})

    def test_cross_process_atomic_updates(self):
        items=[self.file("parallel-%02d.txt"%i) for i in range(8)]
        script="import context_local,sys; c=context_local.TaskContext(sys.argv[1]); assert all(c.record_file(p,'read') for p in sys.argv[2:])"
        children=[]
        try:
            for i in range(0,len(items),2):
                children.append(subprocess.Popen([sys.executable,"-B","-c",script,str(self.store)]+[str(x) for x in items[i:i+2]],
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE))
            for child in children:
                stdout,stderr=child.communicate(timeout=15)
                self.assertEqual(child.returncode,0,(stdout,stderr))
        finally:
            for child in children:
                if child.poll() is None:child.kill();child.wait()
        self.assertEqual(len(self.context.snapshot()["files"]),len(items))
        self.assertEqual(set(x["path"] for x in self.context.snapshot()["files"]),set(map(str,items)))
        self.assertFalse(list(self.root.glob(".task_context-*.tmp")))

    def test_corrupt_metadata_is_not_used(self):
        self.store.write_text('{"schema":1,"files":[{"path":"some corrupted content"}]}',encoding="utf-8")
        self.assertEqual(self.context.snapshot()["files"],[])
        malformed={"schema":1,"files":[{"path":"fake.txt","at":10**400,"kind":"read","type":"document","identity":[1,2]}]}
        self.store.write_text(json.dumps(malformed),encoding="utf-8")
        self.assertEqual(self.context.snapshot()["files"],[])
        with self.assertRaises(ctx.ContextError):
            self.context.resolve("打开刚才那个文件")


if __name__=="__main__":
    unittest.main()
