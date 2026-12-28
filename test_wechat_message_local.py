"""User's exact blocked command plus negative/clarification cases, no sends."""
from pathlib import Path
import tempfile,unittest
from unittest.mock import patch
import agent
import wechat_message_local as w
import file_permissions as perm
import task_progress
from test_optimization_integration import EntryTests,ImmediateThread

# Fictional Qa nickname; the actual user's contact name isn't stored in tests.
GOAL="帮我打开微信，给测试联系人发条消息"
class ParserTests(unittest.TestCase):
    def test_missing_text_and_exact_contact(self):
        p=w.parse(GOAL)
        self.assertEqual(p.recipient,"测试联系人");self.assertTrue(p.launch);self.assertIsNone(p.body)
        self.assertEqual(agent.unified_route(GOAL),"action")
        self.assertIsNone(w.parse("帮我打开微信"))
    def test_literal_content_and_nickname_with_send_character(self):
        p=w.parse("在微信给小发财发消息：你好！")
        self.assertEqual(p.recipient,"小发财");self.assertEqual(p.body,"你好！")
        p=w.parse("打开微信，给测试联系人发一句“晚安。”")
        self.assertEqual(p.body,"晚安。")
    def test_negative_and_unrelated(self):
        self.assertIsNone(w.parse("不要打开微信，给测试联系人发条消息"))
        self.assertIsNone(w.parse("怎么在微信给测试联系人发消息"))
        self.assertIsNone(w.parse("打开微信聊天记录"))
        p=w.parse("微信给所有人发消息：你好")
        self.assertTrue(p.error)
    def test_reply_memory_expiry_and_cancel(self):
        p=w.pending(w.parse(GOAL),now=lambda:1)
        self.assertEqual(w.reply(p,"你好！",now=lambda:2).body,"你好！")
        self.assertEqual(w.reply(p,"消息内容：打开记事本",now=lambda:2).body,"打开记事本")
        self.assertIsNone(w.reply(p,"打开记事本",now=lambda:2))
        self.assertIsNone(w.reply(p,"取消发送",now=lambda:2))
        self.assertIsNone(w.reply(p,"你好",now=lambda:400))
    def test_nondispatch_terminal_labels(self):
        t=task_progress.Tracker();t.begin(1)
        x=t.finish(1,"awaiting_input","请提供正文")
        self.assertTrue(x.terminal);self.assertIn("等待补充信息",x.compact())
        t.begin(2);x=t.finish(2,"draft_ready","未发送")
        self.assertIn("未发送",x.compact())
class EntryTestsWechat(unittest.TestCase):
    def test_original_shape_opens_once_and_clarifies_then_previews_not_sends(self):
        with tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="wechat-qa-") as tmp:
            a,outcomes=EntryTests().fixture(Path(tmp))
            with patch("agent.threading.Thread",ImmediateThread),patch("agent.launch_system",return_value="已请求启动：微信") as launch,patch("agent.ask_tool_plan") as planner,patch("agent.ask_visual_choice") as model,patch("agent.perform") as inp:
                a.goal.insert("1.0",GOAL);a.start_chat()
                self.assertEqual(outcomes[-1][0],"awaiting_input")
                self.assertIn("测试联系人",outcomes[-1][1]);self.assertIn("什么内容",outcomes[-1][1])
                self.assertIn("尚未发送",outcomes[-1][1]);self.assertIsNotNone(a.pending_wechat)
                launch.assert_called_once()
                a.goal.insert("1.0","消息内容：你好！");a.start_chat()
                self.assertEqual(outcomes[-1][0],"draft_ready")
                self.assertIn("你好！",outcomes[-1][1]);self.assertIn("未发送",outcomes[-1][1])
                self.assertIsNone(a.pending_wechat);launch.assert_called_once()
                planner.assert_not_called();model.assert_not_called();inp.assert_not_called()
    def test_cancel_pending_no_input_or_model(self):
        with tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="wechat-qa-") as tmp:
            a,outcomes=EntryTests().fixture(Path(tmp))
            with patch("agent.threading.Thread",ImmediateThread),patch("agent.launch_system",return_value="已请求启动：微信") as launch,patch("agent.ask_tool_plan") as planner:
                a.goal.insert("1.0",GOAL);a.start_chat()
                a.goal.insert("1.0","取消发送");a.start_chat()
                self.assertIsNone(a.pending_wechat);launch.assert_called_once();planner.assert_not_called()

if __name__=="__main__":unittest.main()
