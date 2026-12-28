import json
import tempfile
import threading
import time
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock,MagicMock,patch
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

    @staticmethod
    def fixture_command():
        source="""
import json,os,sys,time
pid=os.getpid()
print(json.dumps({"event":"ready","ok":True,"worker_pid":pid}),flush=True)
for raw in sys.stdin:
    request=json.loads(raw)
    if request.get("text")=="slow":time.sleep(8)
    response={"ok":True,"id":request["id"],"worker_pid":pid,"text":"hello","confidence":0.99}
    print(json.dumps(response),flush=True)
"""
        return [sys.executable,"-B","-c",source]

    def test_successful_neural_call_never_claims_calibrated_confidence(self):
        with patch("voice_local.neural_helper_command",return_value=self.fixture_command()):
            backend=voice.VoiceBackend()
            try:
                first=backend.recognize()
                second=backend.recognize()
                self.assertIsNone(first["confidence"])
                self.assertEqual(first["backend"],"neural")
                self.assertEqual(first["grammar"],"neural")
                self.assertEqual(first["worker_pid"],second["worker_pid"])
                self.assertNotEqual(first["id"],second["id"])
                self.assertEqual(backend.neural_pid,first["worker_pid"])
            finally:backend.dispose()

    def test_runtime_error_falls_back_to_windows_and_does_not_retry_bad_kind(self):
        native={"ok":True,"text":"你好","confidence":.7}
        with patch("voice_local.neural_helper_command",return_value=["local-python","worker"]), \
             patch("voice_local.helper_command",return_value=["powershell.exe","script"]):
            backend=voice.VoiceBackend()
            try:
                with patch.object(backend,"_run_neural",side_effect=RuntimeError("device missing")) as neural, \
                     patch.object(backend,"_run",side_effect=lambda *args:dict(native)) as fallback:
                    self.assertEqual(backend.recognize()["backend"],"windows")
                    self.assertEqual(backend.recognize()["backend"],"windows")
                    neural.assert_called_once()
                    self.assertEqual(fallback.call_count,2)
                backend.stop()
                # A new explicitly enabled voice session can retry the neural model.
                with patch.object(backend,"_run_neural",return_value=dict(native)) as neural:
                    self.assertEqual(backend.recognize()["backend"],"neural")
                    neural.assert_called_once()
            finally:backend.dispose()

    def wait_for_pid(self,backend,seconds=5):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            if backend.neural_pid:return backend.neural_pid
            time.sleep(.015)
        self.fail("worker did not finish handshake")

    def test_cancelled_neural_turn_does_not_fall_back_and_restarts(self):
        with patch("voice_local.neural_helper_command",return_value=self.fixture_command()):
            backend=voice.VoiceBackend()
            cancel_result=[]
            def run():
                try:backend.call("recognize","slow")
                except Exception as exc:cancel_result.append(exc)
            thread=threading.Thread(target=run,daemon=True)
            try:
                with patch.object(backend,"_run",side_effect=AssertionError("unexpected native fallback")):
                    thread.start()
                    old_pid=self.wait_for_pid(backend)
                    backend.cancel()
                    thread.join(timeout=4)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(len(cancel_result),1)
                    self.assertIsInstance(cancel_result[0],voice.VoiceCancelled)
                    self.assertIsNone(backend.neural_pid)
                    resumed=backend.recognize()
                    self.assertNotEqual(resumed["worker_pid"],old_pid)
                    self.assertEqual(resumed["text"],"hello")
            finally:backend.dispose()

    def test_idle_retires_and_dispose_refuses_late_audio(self):
        with patch("voice_local.neural_helper_command",return_value=self.fixture_command()):
            backend=voice.VoiceBackend(idle_seconds=.15)
            try:
                pid=backend.probe()["worker_pid"]
                until=time.monotonic()+4
                while backend.neural_pid is not None and time.monotonic()<until:
                    time.sleep(.025)
                self.assertIsNone(backend.neural_pid)
                self.assertNotEqual(backend.probe()["worker_pid"],pid)
            finally:backend.dispose()
            with self.assertRaises(voice.VoiceCancelled):backend.recognize()

    def test_worker_lazily_caches_models_and_resets_vad(self):
        import voice_neural_worker as worker
        with patch.object(worker,"asr_model",return_value=Mock()) as asr, \
             patch.object(worker,"tts_model",return_value=Mock()) as tts, \
             patch.object(worker,"vad_model",return_value=Mock()) as vad:
            runtime=worker.Runtime(None)
            self.assertEqual(runtime.loads,{"asr":0,"tts":0,"vad":0})
            a=runtime.asr();self.assertIs(runtime.asr(),a)
            t=runtime.tts();self.assertIs(runtime.tts(),t)
            v=runtime.vad();self.assertIs(runtime.vad(),v)
            runtime.reset_audio()
            self.assertEqual(v.reset.call_count,3)
            self.assertEqual(runtime.loads,{"asr":1,"tts":1,"vad":1})
            asr.assert_called_once()
            tts.assert_called_once()
            vad.assert_called_once()

    def test_first_sentence_begins_before_second_synthesis_without_opening_input(self):
        import voice_neural_worker as worker
        fake=MagicMock()
        fake.PortAudioError=RuntimeError
        audio=Mock();audio.reshape.return_value=audio
        events=[]
        def synth(root,text,runtime):
            events.append(("synth",text))
            return audio,24000
        stream=fake.OutputStream.return_value.__enter__.return_value
        stream.write.side_effect=lambda _:events.append(("play",None))
        with patch.dict(sys.modules,{"sounddevice":fake}), \
             patch.object(worker,"synthesize",side_effect=synth), \
             patch.object(worker,"resample",return_value=audio):
            worker.speak(None,"第一句。第二句。",Mock())
        self.assertEqual(events,[("synth","第一句。"),("play",None),("synth","第二句。"),("play",None)])
        fake.InputStream.assert_not_called()
        fake.OutputStream.assert_called_once()
        self.assertTrue(all(len(c)<=100 for c in worker.speech_chunks("字"*260+"。")))

    def test_endpoint_holds_short_pause_merges_followup_and_refuses_partial(self):
        from voice_neural_worker import TurnEndpoint,WINDOW,RATE
        endpoint=TurnEndpoint()
        self.assertEqual(endpoint.update(False,[RATE//5]),"listening")
        for _ in range(9):self.assertEqual(endpoint.update(False),"listening")
        for _ in range(25):self.assertEqual(endpoint.update(True),"listening")
        self.assertEqual(endpoint.update(False,[RATE]),"listening")
        for _ in range(12):self.assertEqual(endpoint.update(False),"listening")
        self.assertEqual(endpoint.update(False),"listening")
        self.assertEqual(endpoint.update(False),"speech")
        self.assertEqual(endpoint.speech_samples,RATE+RATE//5)
        endpoint=TurnEndpoint();endpoint.elapsed=endpoint.TURN_SAMPLES-WINDOW
        endpoint.last_segment_at=0
        self.assertEqual(endpoint.update(True),"too_long")
        endpoint=TurnEndpoint();endpoint.elapsed=endpoint.WAIT_SAMPLES-WINDOW
        self.assertEqual(endpoint.update(False),"silence")

    def test_no_partial_or_empty_transcript_becomes_action(self):
        for status in ("too_long","silence","unclear"):
            self.assertEqual(voice.decision({**self.result("打开记事本"),"listen_outcome":status},
                                            tasks.route_intent),("empty",""))

    def test_short_unreliable_language_guess_is_reviewed(self):
        for text in ("How。","口。"):
            result={**self.result(text),"speech_seconds":.51}
            self.assertEqual(voice.decision(result,tasks.route_intent)[0],"review")
        result={**self.result("好"),"speech_seconds":.51}
        self.assertEqual(voice.decision(result,tasks.route_intent)[0],"submit")

    def test_cooldown_and_retired_worker_release_gate(self):
        backend=voice.VoiceBackend()
        backend._audio_tail_seconds=.06
        ticket={"done":threading.Event(),"audio":True,"exited":False}
        backend._retired.append(ticket)
        calls=[];errors=[]
        try:
            def resume():
                try:backend.recognize()
                except Exception as exc:errors.append(exc)
            with patch("voice_local.neural_helper_command",return_value=None),                  patch.object(backend,"_run",side_effect=lambda *a:(calls.append(time.monotonic()) or {"ok":True})):
                thread=threading.Thread(target=resume,daemon=True);thread.start()
                time.sleep(.12);self.assertFalse(calls)
                released=time.monotonic();ticket["exited"]=True;ticket["done"].set()
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive());self.assertFalse(errors)
                self.assertEqual(len(calls),1)
                self.assertGreaterEqual(calls[0]-released,backend._audio_tail_seconds-.005)
                backend._listen_after=time.monotonic()+.08
                start=time.monotonic();backend.recognize()
                self.assertGreaterEqual(calls[-1]-start,.07)
            bad={"done":threading.Event(),"audio":True,"exited":False};bad["done"].set()
            backend._retired.append(bad)
            with patch.object(backend,"_run") as spawn:
                with self.assertRaisesRegex(RuntimeError,"未确认退出"):backend.recognize()
                spawn.assert_not_called()
        finally:backend.dispose()

    def test_failed_neural_speak_does_not_replay_on_native_engine(self):
        backend=voice.VoiceBackend()
        try:
            with patch("voice_local.neural_helper_command",return_value=["worker"]),                  patch.object(backend,"_run_neural",side_effect=RuntimeError("partial output")) as neural,                  patch.object(backend,"_run") as native:
                with self.assertRaises(RuntimeError):backend.speak("你好")
                neural.assert_called_once();native.assert_not_called()
                self.assertGreater(backend._listen_after,time.monotonic())
        finally:backend.dispose()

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
