import unittest,tempfile
from pathlib import Path
from unittest.mock import MagicMock,patch
import agent,app_actions,screen_local

class AppActionTests(unittest.TestCase):
    def test_browser_explicit_requests(self):
        self.assertEqual(app_actions.browser_request("在当前网页查找“STM32”")["text"],"STM32")
        self.assertEqual(app_actions.browser_request("切换到下一个标签页")["command"],"next_tab")
        self.assertEqual(app_actions.browser_request("在当前标签页打开https://example.org")["url"],"https://example.org")
        self.assertIsNone(app_actions.browser_request("在当前标签页打开javascript:alert(1)"))
        self.assertIsNone(app_actions.browser_request("怎么刷新网页"))
        self.assertEqual(agent.unified_route("在当前网页查找“STM32”"),"action")
    def test_browser_popup_same_owner_only(self):
        with patch("app_actions.is_browser",return_value=True),patch.object(app_actions.U,"GetAncestor",side_effect=[100,100]):
            self.assertTrue(app_actions.same_browser_window(1,2))
        with patch("app_actions.is_browser",return_value=True),patch.object(app_actions.U,"GetAncestor",side_effect=[100,200]):
            self.assertFalse(app_actions.same_browser_window(1,2))
    def test_browser_input_verified_specific_field(self):
        field={"source":"uia","editable":True,"focused":True,"text":"地址和搜索栏","automation_id":"addressEditBox"}
        self.assertTrue(app_actions.browser_input_matches([field],"navigate"))
        self.assertFalse(app_actions.browser_input_matches([field],"find"))
        field["text"]="在页面上查找";field["automation_id"]="findBox"
        self.assertTrue(app_actions.browser_input_matches([field],"find"))
        self.assertFalse(app_actions.browser_input_matches([field],"navigate"))
    def test_code_uses_literal_argv(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);p=root/"project";p.mkdir()
            request=app_actions.code_request("在 VS Code 中打开文件夹 "+str(p))
            self.assertEqual(request["kind"],"open_code")
            with patch("app_actions.find_code",return_value=root/"Code.exe"),patch("app_actions.subprocess.Popen") as pop:
                app_actions.open_code(request)
                self.assertEqual(pop.call_args.args[0], [str(root/"Code.exe"),"--reuse-window",str(p)])
                self.assertFalse(pop.call_args.kwargs["shell"])
    def test_native_dispatch_uses_evidence_not_coordinates(self):
        app=agent.App.__new__(agent.App);app.target=123;app.size=(500,300);app.generation=2;app.task_active=True;app.expected_pid=10;app.expected_window=123
        target={"source":"uia","invokable":True,"runtime_id":[1,2,3],"text":"测试","rect":[1,2,3,4]}
        action={"action":"click","evidence":target}
        with patch.object(agent.USER,"GetForegroundWindow",return_value=123),patch.object(agent.USER,"IsWindow",return_value=True),patch.object(agent.USER,"GetAsyncKeyState",return_value=0),patch("agent.window_pid",return_value=10),patch("agent.window_owner",return_value=123),patch("agent.screen.invoke_native") as native,patch("agent.perform") as mouse:
            app.perform_current(action)
            native.assert_called_once_with(123,target)
            mouse.assert_not_called()
        with patch.object(agent.USER,"GetForegroundWindow",return_value=42),patch.object(agent.USER,"IsWindow",return_value=True),patch.object(agent.USER,"GetAsyncKeyState",return_value=0),patch("agent.window_pid",return_value=10),patch("agent.window_owner",return_value=123),patch("agent.screen.invoke_native") as native:
            with self.assertRaises(RuntimeError):app.perform_current(action)
            native.assert_not_called()
    def test_browser_value_unique_and_url_identity(self):
        t={"source":"uia","editable":True,"focused":True,"text":"地址和搜索栏","value_known":True,"value":"https://example.org/a?q=1"}
        self.assertEqual(app_actions.browser_field_value([t],"navigate"),t["value"])
        self.assertIsNone(app_actions.browser_field_value([t,t],"navigate"))
        self.assertFalse(app_actions.browser_input_matches([t,t],"navigate"))
        self.assertTrue(app_actions.same_url("example.org/a?q=1","https://example.org/a?q=1"))
        self.assertFalse(app_actions.same_url("https://example.org.evil/a?q=1","https://example.org/a?q=1"))
        self.assertFalse(app_actions.same_url("https://example.org/a?q=2","https://example.org/a?q=1"))
    def test_browser_input_guard_stops_on_generation_or_other_pid(self):
        app=agent.App.__new__(agent.App);app.generation=2;app.task_active=True
        with patch.object(agent.USER,"IsWindow",return_value=True),patch.object(agent.USER,"GetAsyncKeyState",return_value=0),patch.object(agent.USER,"GetForegroundWindow",return_value=123),patch("agent.window_pid",return_value=10),patch("agent.window_owner",return_value=123):
            guard=app.target_guard(2,123,10,123,True);self.assertTrue(guard())
            app.generation=3;self.assertFalse(guard())
        app.generation=2
        with patch.object(agent.USER,"IsWindow",return_value=True),patch.object(agent.USER,"GetAsyncKeyState",return_value=0),patch.object(agent.USER,"GetForegroundWindow",return_value=999),patch("agent.window_pid",side_effect=[10,999]),patch("agent.window_owner",return_value=123):
            self.assertFalse(app.target_guard(2,123,10,123,True)())
    def test_observation_stable_id_and_value(self):
        data={"uia":[{"role":"Button","text":"继续","rect":[10,10,80,50],"runtime_id":[1,2,3],"invokable":True},
                     {"role":"Edit","text":"搜索框","rect":[20,90,150,120],"runtime_id":[1,2,4],"focused":True,"editable":True,"value":"abc"}]}
        r=screen_local.make_targets(data,(0,0,200,200))
        self.assertTrue(r[0]["invokable"]);self.assertEqual(r[0]["runtime_id"],[1,2,3])
        self.assertEqual(r[1]["value"],"abc")

if __name__=="__main__":unittest.main()
