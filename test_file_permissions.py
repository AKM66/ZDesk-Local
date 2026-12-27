import tempfile,threading,uuid,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import agent,office_local,agent_core,compose_local,file_permissions as p,memory_local,context_local,visual_agent

class PermissionsTests(unittest.TestCase):
    def test_c_disk_is_denied_without_permission_no_write(self):
        target=Path("C:/")/("ZDesk-permission-denial-"+uuid.uuid4().hex+".txt")
        self.assertFalse(target.exists())
        req=p.intent(target)
        self.assertIn("C 盘",p.describe([req]))
        with self.assertRaises(p.FilePermissionError):office_local.write_new(target,{"text":"not written"})
        self.assertFalse(target.exists())
        with self.assertRaises(p.FilePermissionError):p.require_internal(target)
        # An in-memory approval check is demonstrated only; don't write C:.
        with p.strict_tests(),p.using(p.grant_after_confirmation([req])):
            self.assertEqual(p.require(target).resolved,req.resolved)
        self.assertFalse(target.exists())

    def test_exact_user_file_and_revoke(self):
        with tempfile.TemporaryDirectory() as d,p.strict_tests():
            out=Path(d)/"approved.docx"; other=Path(d)/"other.docx"
            with self.assertRaises(p.FilePermissionError):office_local.write_new(out,{"text":"未批准"})
            self.assertFalse(out.exists())
            cap=p.grant_after_confirmation([p.intent(out)])
            with p.using(cap):
                with self.assertRaises(p.FilePermissionError):office_local.write_new(other,{"text":"越界"})
                r=office_local.write_new(out,{"text":"已批准的测试文档"});self.assertTrue(r["verified"])
                with self.assertRaises(p.FilePermissionError):p.require(out,"delete")
            cap.revoke()
            with p.using(cap):
                with self.assertRaises(p.FilePermissionError):p.require(out)
            self.assertFalse(other.exists())

    def test_default_compose_does_not_touch_c(self):
        plan=compose_local.compile_request("写一篇关于本地权限的100字文章")
        self.assertEqual(Path(plan.dest).drive.casefold(),p.INSTALL.drive.casefold())
        self.assertFalse(p.on_c_drive(plan.dest))
        self.assertFalse(p.on_c_drive(memory_local.FILE))
        self.assertFalse(p.on_c_drive(context_local.DEFAULT_FILE))
        self.assertFalse(p.on_c_drive(visual_agent.STORE))

    def test_cancelled_authorization(self):
        with tempfile.TemporaryDirectory() as d,p.strict_tests():
            target=Path(d)/"cancelled.txt"; live=[True]
            grant=p.grant_after_confirmation([p.intent(target)],lambda:live[0])
            live[0]=False
            with p.using(grant),self.assertRaises(p.FilePermissionError):
                agent_core.run_read_tool({"kind":"create_text","path":str(target),"text":"not saved"})
            self.assertFalse(target.exists())

    def test_user_confirmation_precedes_worker(self):
        with tempfile.TemporaryDirectory() as d,p.strict_tests():
            target=Path(d)/"user.txt"
            app=agent.App.__new__(agent.App);app.root=MagicMock();app.generation=1;app.task_active=True
            app.file_grant=None;app.finish=MagicMock();app.chat_append=MagicMock()
            worker=MagicMock()
            with patch("agent.messagebox.askyesno",return_value=False) as ask:
                app.file_worker(worker,(),[(target,False)])
                self.assertIn(str(target),ask.call_args.args[1])
                self.assertEqual(ask.call_args.kwargs["default"],agent.messagebox.NO)
                worker.assert_not_called();self.assertFalse(target.exists())
            done=threading.Event()
            def run():
                try:office_local.write_new(target,{"text":"只写 E 盘测试"})
                finally:done.set()
            with patch("agent.messagebox.askyesno",return_value=True):
                app.file_worker(run,(),[(target,False)])
                self.assertTrue(done.wait(4));self.assertTrue(target.exists())

    def test_actual_parent_creation_needs_explicit_scope(self):
        with tempfile.TemporaryDirectory() as d,p.strict_tests():
            dest=Path(d)/"not_created"/"sample.docx"
            plan=compose_local.ComposePlan("权限测试",100,str(dest),None,"文章",True,str(dest.parent))
            gen=lambda *a:"这是用于验证权限的原创测试文字。"*7
            with self.assertRaises(p.FilePermissionError):compose_local.run(plan,gen)
            self.assertFalse(dest.parent.exists())
            grant=p.grant_after_confirmation([p.intent(dest,create_parent=True)])
            with p.using(grant):self.assertTrue(compose_local.run(plan,gen)["verified"])
            self.assertTrue(dest.exists())

    def test_gui_no_unknown_save_or_delete(self):
        self.assertTrue(p.gui_write_risk({"action":"click","evidence":{"text":"保存"}},"查看界面","未命名","wps.exe"))
        self.assertTrue(p.gui_write_risk({"action":"key_tap","keys":["ctrl","s"]},"保存","当前窗口","app.exe"))
        self.assertTrue(p.gui_write_risk({"action":"type","text":"测试"},"输入","文档1","wps.exe"))
        self.assertTrue(p.gui_write_risk({"action":"drag"},"拖动文件","文件管理器","explorer.exe"))
        self.assertFalse(p.gui_write_risk({"action":"drag"},"拖动方块","测试程序","fixture.exe"))
        self.assertFalse(p.gui_write_risk({"action":"click","evidence":{"text":"日常任务"}},"查看日常","游戏","starrRail.exe"))
