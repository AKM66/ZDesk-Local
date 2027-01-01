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

class CountedCommunicationTests(unittest.TestCase):
    def test_counted_generation_preserves_target_and_count(self):
        from computer_use_local import scope
        for goal in ("打开微信给Example随便发2条消息","微信给小明你自己发两条信息",
                     "打开微信，给测试联系人随机发送3条消息"):
            req=w.parse(goal)
            self.assertTrue(req.generate);self.assertFalse(req.wait_for_reply)
            self.assertIn(req.rounds,(2,3));self.assertIsNone(req.body)
            self.assertIsNone(scope(goal))
        req=w.parse("打开微信给Example随便发2条消息")
        self.assertEqual((req.recipient,req.rounds),("Example",2))
        self.assertTrue(w.parse("微信给Example随便发9条消息").error)
        self.assertIsNone(w.parse("不要打开微信给Example随便发2条消息"))
        self.assertIsNone(w.parse("打开微信"))
        conversation=w.parse("打开微信给Example随便聊两句")
        self.assertTrue(conversation.wait_for_reply);self.assertEqual(conversation.rounds,2)
        for text in ("打开微信和Example自动聊3轮","微信跟Example自动聊天","微信给Example自主对话两轮"):
            req=w.parse(text);self.assertTrue(req.generate and req.wait_for_reply);self.assertIn(req.rounds,(2,3))
        self.assertTrue(w.parse("微信和Example自动聊8轮").error)

    def test_user_entry_never_downgrades_to_app_launch(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="wechat-count-qa-") as tmp:
            app,outcomes=EntryTests().fixture(Path(tmp))
            app.wechat_message_worker=Mock();app.universal_worker=Mock()
            with patch("agent.threading.Thread",ImmediateThread),patch("agent.launch_system") as launch:
                app.goal.insert("1.0","打开微信给Example随便发2条消息");app.start_chat()
            app.wechat_message_worker.assert_called_once()
            req=app.wechat_message_worker.call_args.args[1]
            self.assertEqual((req.recipient,req.generate,req.rounds,req.wait_for_reply),("Example",True,2,False))
            app.universal_worker.assert_not_called();launch.assert_not_called()

    def test_direct_send_requires_exact_target_and_planned_body(self):
        from wechat_workflow_local import direct_send_allowed
        req=w.parse("打开微信给Example随便发2条消息")
        receipt=dict(verified=True,planned_body="测试问候")
        self.assertTrue(direct_send_allowed(req,"Example","测试问候",receipt))
        self.assertFalse(direct_send_allowed(req,"Example2","测试问候",receipt))
        self.assertFalse(direct_send_allowed(req,"Example","测试问候",dict(receipt,verified=False)))
        self.assertFalse(direct_send_allowed(req,"Example","旧消息 测试问候",dict(receipt,effective_body="旧消息 测试问候")))
        self.assertFalse(direct_send_allowed(req,"Example","不同正文",receipt))
        self.assertFalse(direct_send_allowed(req,"Example","测试问候",{}))
        literal=w.parse("在微信给Example发消息：你好")
        self.assertTrue(direct_send_allowed(literal,"Example","你好",dict(verified=True,planned_body="你好")))
        self.assertFalse(direct_send_allowed(literal,"Example","其他",dict(verified=True,planned_body="其他")))
        self.assertFalse(direct_send_allowed(w.parse("打开微信给Example发消息"),"Example","你好",dict(verified=True,planned_body="你好")))

    def test_ocr_split_is_only_a_candidate_and_fuzzy_contact_does_not_type(self):
        from unittest.mock import Mock
        import wechat_workflow_local as wf
        self.assertTrue(wf._split_glyph_candidate("你好","亻尔好"))
        self.assertFalse(wf._split_glyph_candidate("你好","再见"))
        self.assertFalse(wf._split_glyph_candidate("你好","亻尔坏"))
        self.assertFalse(wf._split_glyph_candidate("A1","AA1"))
        desk=Mock();req=w.parse("微信给Example随便发2条消息")
        with patch.object(wf,"open_contact",return_value="Wrong"),patch.object(wf,"prepare_draft") as draft,patch.object(wf,"send_once") as send:
            self.assertEqual(wf.run(desk,req,Mock(),Mock(),lambda _:None).outcome,"blocked")
            draft.assert_not_called();send.assert_not_called()

    def test_counted_messages_do_not_wait_or_repeat_dispatch(self):
        from unittest.mock import Mock
        import wechat_workflow_local as wf
        req=w.parse("打开微信给Example随便发2条消息");desk=Mock();desk.stop.return_value=False
        generate=Mock(side_effect=["问候一","问候二"])
        approve=Mock(return_value=True)
        with patch.object(wf,"open_contact",return_value="Example"),patch.object(wf,"prepare_draft",return_value={"verified":True}) as draft,patch.object(wf,"send_once",side_effect=[(True,[],True),(True,[],True)]) as send,patch.object(wf,"wait_reply") as reply:
            result=wf.run(desk,req,generate,approve,lambda _:None)
            self.assertEqual((result.outcome,result.sent),("verified",2))
            self.assertEqual(draft.call_count,2);self.assertEqual(send.call_count,2);reply.assert_not_called()
            self.assertEqual(generate.call_args_list[1].args,(None,"问候一"))
        generate=Mock(return_value="问候")
        with patch.object(wf,"open_contact",return_value="Example"),patch.object(wf,"prepare_draft",return_value={"verified":True}),patch.object(wf,"send_once",return_value=(False,[],False)) as send,patch.object(wf,"wait_reply") as reply:
            result=wf.run(desk,req,generate,approve,lambda _:None)
            self.assertEqual(result.outcome,"draft_ready");send.assert_called_once();reply.assert_not_called();generate.assert_called_once()

if __name__=="__main__":unittest.main()
