"""Application-entry integration for developer workflows and one-shot voice testing."""
import json,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import agent
import file_permissions as perm
from test_optimization_integration import EntryTests,ImmediateThread

def sync_threads():return patch.object(agent,"threading",SimpleNamespace(Thread=ImmediateThread,Event=threading.Event))

class DeveloperEntryTests(unittest.TestCase):
    def fixture(self):
        return tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="dev-entry-qa-")
    def test_explicit_dev_routes_and_missing_path(self):
        for goal,kind in [('分析项目 "E:/sample"','dev_analyze'),('修改代码 "E:/sample/main.py"，把值改成9','dev_edit'),
                          ('编译检查项目 "E:/sample"','dev_verify'),('编译并修复工程 E:/sample','dev_edit'),
                          ('修改项目','clarify'),('修改项目 "E:/a/../b"，改成9','clarify')]:
            with self.subTest(goal=goal):
                self.assertEqual(agent.general_local.compile_goal(goal).kind,kind)
                self.assertEqual(agent.unified_route(goal),"action")
        self.assertEqual(agent.general_local.compile_goal("在当前软件里找到设置").subject,"找到设置")
        self.assertEqual(agent.unified_route("计算一下25乘36"),"action")
    def test_existing_edit_real_bytes_only_after_complete_review(self):
        with self.fixture() as tmp,perm.strict_tests():
            p=Path(tmp);src=p/"main.py";src.write_text("def answer():\n    return 7\n",encoding="utf-8")
            a,results=EntryTests().fixture(p)
            a.review_source_changes=Mock(return_value=True)
            response=json.dumps({"changes":[{"path":"main.py","content":"def answer():\n    return 9\n"}]})
            with sync_threads(),patch("agent.ask_developer_json",return_value=response) as model:
                a.goal.insert("1.0",f'修改代码 "{src}"，将返回值改成9')
                a.start_chat()
            self.assertEqual(results[-1][0],"verified",results[-1])
            self.assertIn("return 9",src.read_text(encoding="utf-8"))
            model.assert_called_once()
            summary,intents,review=a.review_source_changes.call_args.args
            self.assertEqual(len(intents),1);self.assertEqual(intents[0].operation,"modify")
            self.assertEqual(intents[0].requested,str(src))
            self.assertIn("-    return 7",review);self.assertIn("+    return 9",review)
    def test_rejected_diff_no_write_and_no_apply(self):
        with self.fixture() as tmp,perm.strict_tests():
            p=Path(tmp);src=p/"main.py";src.write_text("x = 7\n",encoding="utf-8")
            a,results=EntryTests().fixture(p);a.review_source_changes=Mock(return_value=False)
            response=json.dumps({"changes":[{"path":"main.py","content":"x = 9\n"}]})
            with sync_threads(),patch("agent.ask_developer_json",return_value=response),patch("agent.dev_edit_local.apply") as apply:
                a.goal.insert("1.0",f'修改代码 "{src}"，将x改成9');a.start_chat()
            self.assertEqual(results[-1][0],"cancelled");self.assertEqual(src.read_text(encoding="utf-8"),"x = 7\n")
            apply.assert_not_called()
    def test_python_static_check_uses_actual_source_not_model(self):
        with self.fixture() as tmp:
            p=Path(tmp);src=p/"bad.py";src.write_text("if True print(1)\n",encoding="utf-8")
            a,results=EntryTests().fixture(p)
            with sync_threads(),patch("agent.ask_developer_json") as model:
                a.goal.insert("1.0",f'编译检查项目 "{p}"');a.start_chat()
            self.assertEqual(results[-1][0],"failed",results[-1]);model.assert_not_called()
            self.assertEqual(src.read_text(encoding="utf-8"),"if True print(1)\n")
    def test_stale_approval_cannot_grant(self):
        a=agent.App.__new__(agent.App);a.generation=3;a.task_active=True;a.file_grant=None
        a.root=Mock();a.finish=Mock();a.chat_append=Mock()
        with self.fixture() as tmp:
            i=perm.intent(Path(tmp)/"new.py")
            def choose(*args,**kwargs):a.generation=4;a.task_active=False;return True
            with patch("agent.messagebox.askyesno",side_effect=choose):
                self.assertFalse(a.approve_file_intents([i]))
            self.assertIsNone(a.file_grant)
    def test_selfcheck_only_reports_never_routes_dangerous_spoken_text(self):
        a=agent.App.__new__(agent.App);a.generation=1;a.voice_token=2;a.voice_enabled=True
        a.voice_selfcheck_active=True;a.voice_ptt=True;a.ui=Mock()
        a.stop_voice=Mock();a.log=Mock();a.start_chat=Mock();a.goal=Mock();a.chat_append=Mock()
        result={"selfcheck":True,"text":"请打开计算器","device_opened":True,"device_closed":True,"listen_outcome":"speech"}
        a.voice_result(2,result,None)
        a.start_chat.assert_not_called();a.goal.insert.assert_not_called()
        a.stop_voice.assert_called_once_with(quiet=True,preserve_idle=True)
        a.chat_append.assert_called_once()
    def test_armed_selfcheck_does_not_open_mic(self):
        with self.fixture() as tmp:
            a,_=EntryTests().fixture(Path(tmp));a.ui.busy=False;a.voice_enabled=False
            a.voice_backend=Mock();a.goal.insert("1.0","语音自检")
            a.start_chat()
            self.assertGreater(a.voice_selfcheck_until,0)
            a.voice_backend.push_to_talk.assert_not_called();a.voice_backend.ptt_selfcheck.assert_not_called()
if __name__=="__main__":unittest.main()
