"""Independent application-entry regression for build, durable resume and native state."""
import hashlib
from pathlib import Path
import tempfile
import unittest
import threading
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
import agent
import durable_resume_local
import file_permissions as perm
import visual_agent as visual
from test_optimization_integration import EntryTests,ImmediateThread
from test_native_state import control,BOX

def inline():return patch.object(agent,"threading",SimpleNamespace(Thread=ImmediateThread,Event=threading.Event))

class StageThreeTests(unittest.TestCase):
    def fixture(self):return tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="stage-three-qa-")
    def test_full_build_decline_does_not_run_compiler_or_read_source(self):
        with self.fixture() as tmp:
            p=Path(tmp);a,results=EntryTests().fixture(p)
            with inline(),patch("agent.messagebox.askyesno",return_value=False),patch("agent.dev_edit_local.scan") as scan,patch("dev_verify_local.validate") as verifier:
                a.goal.insert("1.0",f'完整构建项目 "{p}"');a.start_chat()
            self.assertEqual(results[-1][0],"cancelled")
            scan.assert_not_called();verifier.assert_not_called()
    def test_user_pure_function_cases_actual_result(self):
        with self.fixture() as tmp:
            p=Path(tmp);src=p/"calc.py";src.write_text("def add(a,b):\n    return a+b\n",encoding="utf-8")
            a,results=EntryTests().fixture(p)
            with inline(),patch("agent.ask_developer_json") as model:
                a.goal.insert("1.0",f'测试函数 "{src}"，用例 assert add(7,8)==15');a.start_chat()
                self.assertEqual(results[-1][0],"verified",results[-1])
                self.assertIn("实际：15",results[-1][1])
                a.goal.insert("1.0",f'测试函数 "{src}"，用例 assert add(7,8)==16');a.start_chat()
                self.assertEqual(results[-1][0],"failed",results[-1])
                self.assertIn("实际：15",results[-1][1]);self.assertIn("期望：16",results[-1][1])
            model.assert_not_called()
    def test_long_workflow_16_actual_steps_via_entry(self):
        with self.fixture() as tmp:
            a,results=EntryTests().fixture(Path(tmp))
            goal="；".join("计算 %d+%d"%(i,i) for i in range(1,17))
            with inline(),patch("agent.ask_compound_segments") as plan:
                a.goal.insert("1.0",goal);a.start_chat()
            self.assertEqual(results[-1][0],"verified",results[-1])
            for i in range(1,17):self.assertIn("= "+str(i*2),results[-1][1])
            self.assertIn("s16",results[-1][1]);plan.assert_not_called()
    def test_durable_resume_across_new_app_no_duplicate_creation(self):
        with self.fixture() as tmp,perm.strict_tests():
            p=Path(tmp);src=p/"source.txt";src.write_text("合成资料，17件。",encoding="utf-8");out=p/"report.docx"
            a,results=EntryTests().fixture(p);a.durable_resume=durable_resume_local.Store(p)
            goal=f'读取文件 "{src}"，然后汇总资料，保存到 "{out}"，然后打开WPS，最后在文件资源管理器中定位该文件'
            shown=[]
            def show(kind,target,stopped,progress):
                shown.append(kind);return {"verified":kind!="wps" or shown.count("wps")>1,"target":target,"message":"isolated window receipt"}
            with inline(),patch("agent.messagebox.askyesno",return_value=True) as approve,patch("agent.ask_workflow_content",return_value='{"text":"合成资料17件。","sources":["s1"]}') as model,patch("agent.app_actions.show_verified",side_effect=show):
                a.goal.insert("1.0",goal);a.start_chat()
                self.assertEqual(results[-1][0],"unverified",results[-1])
                self.assertIsNone(a.cross_checkpoint);self.assertTrue(a.durable_resume.has_pending())
                self.assertIn(str(out),a.context_answer("查看未完成任务"))
                original=hashlib.sha256(out.read_bytes()).hexdigest()
                b,second=EntryTests().fixture(p);b.durable_resume=durable_resume_local.Store(p)
                with patch("office_local.write_new",side_effect=AssertionError("no duplicate write")):
                    b.goal.insert("1.0","继续上次任务");b.start_chat()
                self.assertEqual(second[-1][0],"verified",second[-1])
                self.assertEqual(shown,["wps","explorer","wps"])
                self.assertFalse(b.durable_resume.has_pending())
                self.assertEqual(original,hashlib.sha256(out.read_bytes()).hexdigest())
                model.assert_called_once();approve.assert_called_once()
    def test_native_state_already_and_after_dispatch_independent_readback(self):
        a=agent.App.__new__(agent.App);a.generation=2;a.root=Mock()
        a.root.after.side_effect=lambda delay,cb,*args:cb(*args) if delay==0 else None
        a.progress=Mock();a.show=Mock();a.target_recovery=None;a.target_title="Fixture"
        frame=Image.new("RGB",(800,600),"white")
        before=control(toggle_state="Off");after=control(toggle_state="On")
        sess=visual.Session("勾选自动换行","fixture")
        with patch("agent.USER") as user,patch("agent.screen.inspect_frame",return_value=([before],[],.01)),patch("agent.ask_visual_choice") as model:
            user.GetForegroundWindow.return_value=22
            a.visual_worker(2,sess,22,frame,BOX,(),0)
            action=a.show.call_args.args[1];self.assertEqual(action["action"],"native_state")
            model.assert_not_called()
        # Actual dispatch is separately guarded; synthetic same-ID new
        # observation proves state, not a model claim or pixel difference.
        sess.record(action)
        a.show.reset_mock()
        with patch("agent.USER") as user,patch("agent.screen.inspect_frame",return_value=([after],[],.01)),patch("agent.screen.grab_frame",return_value=(frame,BOX)),patch("agent.ask_visual_choice") as model:
            user.GetForegroundWindow.return_value=22
            a.visual_worker(2,sess,22,frame,BOX,(),0)
            result=a.show.call_args.args[1]
            self.assertEqual(result["action"],"status_result")
            self.assertIn("仅派发一次",result["reason"])
            model.assert_not_called()
            fresh=visual.Session("勾选自动换行","fixture")
            a.visual_worker(2,fresh,22,frame,BOX,(),0)
            self.assertIn("未重复操作",a.show.call_args.args[1]["reason"])
    def test_native_action_uses_only_guarded_provider(self):
        a=agent.App.__new__(agent.App);a.generation=1;a.task="勾选自动换行";a.target_title="Fixture"
        a.target=77;a.expected_pid=123;a.expected_window=77;a.target_guard=Mock(return_value=lambda:True)
        action=visual.native_state_plan(a.task,[control(toggle_state="Off")])
        with patch("agent.app_actions.window_executable",return_value="fixture.exe"),patch("agent.app_actions.is_browser",return_value=False),patch("agent.screen.invoke_state") as native,patch("agent.input_controls.perform") as mouse:
            a.perform_current(action)
        native.assert_called_once_with(77,action["evidence"],"toggle","On");mouse.assert_not_called()
if __name__=="__main__":unittest.main()
