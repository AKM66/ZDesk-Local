import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import voice_local as voice
import task_local as tasks


class NeuralVoiceTests(unittest.TestCase):
    def result(self,text):
        return {"text":text,"backend":"neural","grammar":"neural","confidence":None}

    def test_no_confidence_for_neural_commands(self):
        for phrase in ("打开计算器","打开记事本","帮我打开计算器"):
            self.assertEqual(voice.decision(self.result(phrase),tasks.route_intent)[0],"submit")
        for phrase in ("打开微信","打开DeepSeek网页版","打开记事本然后输入你好"):
            self.assertEqual(voice.decision(self.result(phrase),lambda _: "action")[0],"review")
        # Expanded application workflow routing may classify an utterance as an
        # action even when the original task router would consider it a chat.
        self.assertEqual(voice.decision(self.result("整理桌面文件"),lambda _:"action")[0],"review")
        self.assertEqual(voice.decision(self.result("记住我喜欢中文"),lambda _:"chat")[0],"review")

    def test_chat_stop_and_empty(self):
        self.assertEqual(voice.decision(self.result("你好，今天有什么建议"),tasks.route_intent)[0],"submit")
        self.assertEqual(voice.decision(self.result("停止语音"),tasks.route_intent)[0],"stop")
        self.assertEqual(voice.decision(self.result(""),tasks.route_intent)[0],"empty")

    def process(self,value,returncode=0):
        process=Mock()
        process.returncode=returncode
        process.poll.return_value=None
        process.communicate.return_value=(json.dumps(value,ensure_ascii=False).encode(),"".encode())
        return process

    def test_successful_neural_call_never_claims_calibrated_confidence(self):
        p=self.process({"ok":True,"text":"你好","confidence":.99})
        with patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
             patch("voice_local.subprocess.Popen",return_value=p) as spawn:
            result=voice.VoiceBackend().recognize()
        self.assertIsNone(result["confidence"])
        self.assertEqual(result["backend"],"neural")
        self.assertEqual(result["grammar"],"neural")
        self.assertEqual(spawn.call_args.args[0],["local-python","worker"])

    def test_runtime_error_falls_back_to_windows_and_does_not_retry_bad_kind(self):
        fail=self.process({"ok":False,"error":"device missing"})
        native=self.process({"ok":True,"text":"你好","confidence":.7})
        with patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
             patch("voice_local.helper_command",return_value=["powershell.exe","script"]), \
             patch("voice_local.subprocess.Popen",side_effect=[fail,native,native]) as spawn:
            backend=voice.VoiceBackend()
            self.assertEqual(backend.recognize()["backend"],"windows")
            self.assertEqual(backend.recognize()["backend"],"windows")
        self.assertEqual([c.args[0][0] for c in spawn.call_args_list],
                         ["local-python","powershell.exe","powershell.exe"])

    def test_cancelled_neural_turn_does_not_fall_back(self):
        backend=voice.VoiceBackend()
        p=self.process({"ok":False,"error":"aborted"})
        p.communicate.side_effect=lambda **_: (backend.cancel() or b'{"ok":false}',b"")
        with patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
             patch("voice_local.subprocess.Popen",return_value=p) as spawn:
            with self.assertRaises(voice.VoiceCancelled):backend.recognize()
        p.terminate.assert_called_once()
        spawn.assert_called_once()

    def test_missing_or_stale_marker_disables_neural(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            signature={"fixed_model":123}
            with patch("voice_local.neural_runtime",return_value=root), \
                 patch("voice_local.neural_signature",return_value=signature):
                self.assertIsNone(voice.neural_helper_command())
                (root/voice.NEURAL_MARKER).write_text(json.dumps(
                    {"schema":voice.NEURAL_SCHEMA,"validated":True,"files":{"fixed_model":99}}))
                self.assertIsNone(voice.neural_helper_command())
                (root/voice.NEURAL_MARKER).write_text(json.dumps(
                    {"schema":voice.NEURAL_SCHEMA,"validated":True,"files":signature}))
                command=voice.neural_helper_command()
                self.assertIsNotNone(command)
                self.assertEqual(command[0],str(root/"venv"/"Scripts"/"python.exe"))

    def test_validator_rejects_failed_roundtrip_without_marking(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            valid={"ok":True,"text":"你好，请打开计算器。","confidence":None,
                   "speech_segments":1,"samples":2000}
            bad={**valid,"text":"完全错误"}
            signature={"fixed_model":123}
            with patch("voice_local.neural_runtime",return_value=root), \
                 patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
                 patch("voice_local.neural_signature",return_value=signature), \
                 patch("voice_local.subprocess.run",return_value=Mock(returncode=0,
                     stdout=json.dumps(bad,ensure_ascii=False).encode())):
                with self.assertRaises(RuntimeError):voice.validate_neural()
                self.assertFalse((root/voice.NEURAL_MARKER).exists())
            with patch("voice_local.neural_runtime",return_value=root), \
                 patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
                 patch("voice_local.neural_signature",return_value=signature), \
                 patch("voice_local.subprocess.run",return_value=Mock(returncode=0,
                     stdout=json.dumps(valid,ensure_ascii=False).encode())):
                self.assertEqual(voice.validate_neural()["text"],valid["text"])
                self.assertTrue(json.loads((root/voice.NEURAL_MARKER).read_text())["validated"])


if __name__=="__main__":unittest.main()
