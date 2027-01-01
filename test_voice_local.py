import unittest
from unittest.mock import patch, MagicMock
import task_local as tasks
import voice_local as voice
import agent

class VoiceTests(unittest.TestCase):
    def test_wake_phrase_only_accepts_a_leading_call(self):
        for phrase in ("Hi，高高！","嗨高高","嘿，高 高"):
            self.assertEqual(voice.wake_tail(phrase),"")
        self.assertEqual(voice.wake_tail("Hi，高高，打开计算器"),"打开计算器")
        self.assertIsNone(voice.wake_tail("我刚刚说了嗨高高"))

    def test_wake_standby_ignores_ambient_and_consumes_one_turn(self):
        app=MagicMock()
        app.voice_enabled=app.wake_mode=True
        app.voice_token=3
        app.wake_until=0
        app.voice_ptt=app.voice_selfcheck_active=False
        app.root.state.return_value="normal"
        app.goal.get.return_value=""
        def hear(text):
            agent.App.voice_result(app,3,{"text":text,"backend":"neural","listen_outcome":"speech"},None)
        hear("打开计算器")
        app.start_chat.assert_not_called()
        hear("嗨，高高")
        app.voice_after.assert_called_once()
        hear("打开计算器")
        app.goal.insert.assert_called_once_with("1.0","打开计算器")
        app.start_chat.assert_called_once()
        self.assertEqual(app.wake_until,0)
        hear("打开记事本")
        app.start_chat.assert_called_once()

    def test_clear_command_uses_existing_router(self):
        result={"text":"打开记事本","confidence":.68,"grammar":"command"}
        disposition,text=voice.decision(result,tasks.route_intent)
        self.assertEqual(disposition,"submit")
        self.assertEqual(tasks.direct_request(text)["kind"],"open_builtin")
    def test_low_confidence_action_requires_review(self):
        self.assertEqual(voice.decision({"text":"打开微信","confidence":.31,"grammar":"dictation"},tasks.route_intent)[0],"review")
        self.assertEqual(voice.decision({"text":"打开记事本","confidence":.45,"grammar":"command"},tasks.route_intent)[0],"review")
    def test_spoken_sequence_and_alias(self):
        text=voice.normalize_spoken("打开记事本，然后输入你好")
        self.assertEqual([x["kind"] for x in tasks.parse_steps(text)],["open","type"])
        self.assertEqual(tasks.parse_steps(text)[1]["text"],"你好")
        self.assertEqual(tasks.direct_request(voice.normalize_spoken("打开深度求索"))["url"],"https://chat.deepseek.com/")
    def test_questions_do_not_launch(self):
        for query in ("打开微信吗？","打开deepseek网页版是什么意思","请不要打开浏览器","你能打开 DeepSeek 吗？只回答，不要打开。"):
            self.assertEqual(tasks.route_intent(query),"chat")
            self.assertIsNone(tasks.direct_request(query))
    def test_window_tool_and_document_request(self):
        self.assertEqual(tasks.route_intent("把计算器打开"),"action")
        self.assertEqual(tasks.direct_request("把计算器打开")["kind"],"open_builtin")
        self.assertEqual(tasks.safe_window_request("最大化当前窗口"),"maximize")
        self.assertEqual(tasks.direct_request("打开 E:/docs/a.txt")["kind"],"open_path")
    def test_no_audio_recording_file_or_cloud_request(self):
        with patch("voice_local.neural_helper_command",return_value=None), patch("voice_local.subprocess.Popen") as spawn:
            p=spawn.return_value
            p.communicate.return_value=(b'{"ok":true,"text":"hello","confidence":0.9}',b'')
            p.returncode=0
            backend=voice.VoiceBackend()
            self.assertEqual(backend.recognize()["text"],"hello")
            args=spawn.call_args.args[0]
            self.assertEqual(args[0],"powershell.exe")
            self.assertNotIn("http",str(args))
    def test_stop_and_empty(self):
        self.assertEqual(voice.decision({"text":"停止语音","confidence":.8,"grammar":"command"},tasks.route_intent)[0],"stop")
        self.assertEqual(voice.decision({"text":"","confidence":0},tasks.route_intent)[0],"empty")
    def test_speech_text(self):
        self.assertNotIn("https:",voice.speech_text("看 https://github.com/example"))
        self.assertIn("代码见文字记录",voice.speech_text("回答 \x60\x60\x60python\nprint(1)\n\x60\x60\x60"))
if __name__=="__main__":unittest.main()