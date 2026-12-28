import struct
import threading
import time
import sys
import base64
import unittest
from unittest.mock import Mock,patch
import agent
import ptt_local
import voice_local

class PttTests(unittest.TestCase):
    def test_already_released_does_not_open_device(self):
        released=threading.Event();released.set()
        with patch.object(ptt_local.ct,"WinDLL") as dll:
            self.assertEqual(ptt_local.capture_pcm(released,lambda:False),(b"","silence"))
            dll.assert_not_called()
    def test_wavein_release_closes_device_before_return(self):
        from unittest.mock import MagicMock
        import ctypes as ct
        dll=MagicMock();events=[];released=threading.Event()
        def opened(ptr,*args):
            ptr._obj.value=55;events.append("open");return 0
        def queued(handle,ptr,size):
            self.header=ptr._obj;events.append("queue");return 0
        def start(handle):
            events.append("start");return 0
        def stop(handle):
            ct.memset(self.header.data,7,8000)
            self.header.recorded=8000;events.append("stop");return 0
        def closed(handle):
            events.append("close");return 0
        dll.waveInOpen.side_effect=opened;dll.waveInAddBuffer.side_effect=queued
        dll.waveInStart.side_effect=start;dll.waveInStop.side_effect=stop
        dll.waveInClose.side_effect=closed
        for name in ("waveInPrepareHeader","waveInReset","waveInUnprepareHeader"):
            getattr(dll,name).return_value=0
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            pcm,status=ptt_local.capture_pcm(released,lambda:False,released.set)
        self.assertEqual(events,["open","queue","start","stop","close"])
        self.assertEqual(status,"speech");self.assertEqual(len(pcm),8000)
        dll.waveInReset.assert_called();dll.waveInUnprepareHeader.assert_called_once()
    def test_capture_only_then_decode_in_memory(self):
        b=voice_local.VoiceBackend();released=threading.Event()
        pcm=struct.pack("<h",1000)*4000
        def capture(event,cancelled,ready):
            self.assertFalse(event.is_set());event.set()
            return pcm,"speech"
        try:
            with patch("ptt_local.capture_pcm",side_effect=capture),patch.object(b,"call",return_value={"text":"你好"}) as call:
                result=b.push_to_talk(released)
                self.assertTrue(released.is_set());self.assertEqual(result["text"],"你好")
                self.assertEqual(call.call_args.args[0],"transcribe_pcm")
                import base64
                self.assertEqual(base64.b64decode(call.call_args.args[1]),pcm)
        finally:b.dispose()
    def test_silence_and_too_long_never_decode(self):
        b=voice_local.VoiceBackend()
        try:
            for pcm,status in ((b"\0"*8000,"speech"),(b"","too_long")):
                with patch("ptt_local.capture_pcm",return_value=(pcm,status)),patch.object(b,"call") as call:
                    b.push_to_talk(threading.Event());call.assert_not_called()
        finally:b.dispose()
    def test_release_sets_signal_not_cancel(self):
        a=agent.App.__new__(agent.App);a.voice_ptt=True;a.ptt_release=threading.Event()
        a.voice_set_state=Mock();a.voice_backend=Mock()
        a.end_push_to_talk()
        self.assertTrue(a.ptt_release.is_set());a.voice_set_state.assert_called_once_with("ptt_decoding")
        a.voice_backend.cancel.assert_not_called()
    def test_playback_completion_does_not_relisten(self):
        a=agent.App.__new__(agent.App);a.voice_ptt=True;a.voice_enabled=True;a.voice_token=9
        a.root=Mock();a.stop_voice=Mock()
        a.voice_spoken(9,True,None)
        a.stop_voice.assert_called_once_with(quiet=True,preserve_idle=True);a.root.after.assert_not_called()
    def test_release_while_worker_not_ready_cannot_open_mic(self):
        a=agent.App.__new__(agent.App);a.voice_ptt=True;a.voice_token=3;a.ptt_release=threading.Event()
        a.voice_set_state=Mock();a.end_push_to_talk();a.voice_set_state.reset_mock()
        a.ptt_ready(3);a.voice_set_state.assert_not_called()
    def test_fallback_format_resamples_after_close(self):
        from unittest.mock import MagicMock
        import ctypes as ct
        dll=MagicMock();rates=[];released=threading.Event();events=[]
        raw=struct.pack("<h",1200)*12000
        def opened(handle,dev,fmt,*rest):
            rates.append(fmt._obj.rate)
            if fmt._obj.rate==16000:return 32
            handle._obj.value=55;return 0
        def queued(handle,ptr,size):
            self.header=ptr._obj;return 0
        def stopped(handle):
            ct.memmove(self.header.data,raw,len(raw))
            self.header.recorded=len(raw);return 0
        dll.waveInOpen.side_effect=opened;dll.waveInAddBuffer.side_effect=queued
        dll.waveInStop.side_effect=stopped;dll.waveInClose.side_effect=lambda *_:events.append("closed") or 0
        for name in ("waveInStart","waveInPrepareHeader","waveInReset","waveInUnprepareHeader"):
            getattr(dll,name).return_value=0
        original=ptt_local.pcm_to_16k
        def converted(data,rate):
            self.assertEqual(events,["closed"])
            return original(data,rate)
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll),patch.object(ptt_local,"pcm_to_16k",side_effect=converted):
            pcm,status=ptt_local.capture_pcm(released,lambda:False,released.set)
        self.assertEqual(rates,[16000,48000])
        self.assertEqual((pcm,status),(struct.pack("<h",1200)*4000,"speech"))
        self.assertEqual(original(struct.pack("<h",-900)*4410,44100),struct.pack("<h",-900)*1600)
    def test_release_while_format_negotiating_never_starts(self):
        from unittest.mock import MagicMock
        dll=MagicMock();released=threading.Event()
        def opened(*args):released.set();return 32
        dll.waveInOpen.side_effect=opened
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            self.assertEqual(ptt_local.capture_pcm(released,lambda:False),(b"","silence"))
        dll.waveInOpen.assert_called_once();dll.waveInStart.assert_not_called()
    def test_release_during_prepare_closes_without_start(self):
        from unittest.mock import MagicMock
        dll=MagicMock();released=threading.Event()
        def opened(ptr,*args):ptr._obj.value=55;return 0
        dll.waveInOpen.side_effect=opened
        dll.waveInPrepareHeader.side_effect=lambda *_:released.set() or 0
        for name in ("waveInReset","waveInUnprepareHeader","waveInClose"):
            getattr(dll,name).return_value=0
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            self.assertEqual(ptt_local.capture_pcm(released,lambda:False),(b"","silence"))
        dll.waveInStart.assert_not_called();dll.waveInUnprepareHeader.assert_called_once();dll.waveInClose.assert_called_once()
    def test_release_during_old_output_tail_does_not_capture(self):
        b=voice_local.VoiceBackend();release=threading.Event()
        b._listen_after=time.monotonic()+2
        timer=threading.Timer(.06,release.set);timer.start();start=time.monotonic()
        try:
            with patch("ptt_local.capture_pcm") as capture:
                out=b.push_to_talk(release)
                self.assertEqual(out["listen_outcome"],"silence")
                capture.assert_not_called()
                self.assertLess(time.monotonic()-start,1.5)
        finally:timer.join();b.dispose()
    def test_capture_generation_cannot_be_reused_after_cancel(self):
        b=voice_local.VoiceBackend();release=threading.Event()
        pcm=struct.pack("<h",1000)*4000
        original=base64.b64encode
        def encoder(raw):
            b.cancel() # exactly between device close and decode call
            return original(raw)
        try:
            with patch("ptt_local.capture_pcm",return_value=(pcm,"speech")),                  patch("voice_local.base64.b64encode",side_effect=encoder),patch.object(b,"_run_neural") as neural,patch.object(b,"_run") as native:
                with self.assertRaises(voice_local.VoiceCancelled):b.push_to_talk(release)
                neural.assert_not_called();native.assert_not_called()
        finally:b.dispose()
    def test_short_speech_in_long_silent_hold_not_discarded(self):
        import array
        samples=array.array("h",[0]*(16000*5)+[160]*(16000//5)+[0]*(16000*3))
        self.assertTrue(voice_local.has_pcm_activity(samples))
        samples=array.array("h",[0]*16000+[32767]+[0]*16000)
        self.assertFalse(voice_local.has_pcm_activity(samples))
    def test_native_ptt_result_requires_review_even_with_high_confidence(self):
        native={"ptt":True,"backend":"windows","grammar":"command","confidence":.99}
        for text in ("打开记事本","今天有什么建议"):
            self.assertEqual(voice_local.decision({**native,"text":text},lambda _:"action")[0],"review")
        self.assertEqual(voice_local.decision({**native,"text":"停止语音"},lambda _:"action")[0],"stop")
    def test_finish_turn_retains_idle_model_and_explicit_stop_retires(self):
        from test_voice_neural import NeuralVoiceTests
        b=voice_local.VoiceBackend(idle_seconds=10)
        try:
            with patch("voice_local.neural_helper_command",return_value=NeuralVoiceTests.fixture_command()):
                first=b.call("transcribe_pcm","hello")
                pid=first["worker_pid"]
                b.finish_turn()
                self.assertEqual(b.neural_pid,pid)
                second=b.call("transcribe_pcm","hello")
                self.assertEqual(second["worker_pid"],pid)
                b.finish_turn()
                b.stop();self.assertIsNone(b.neural_pid)
        finally:b.dispose()
    def test_finish_turn_busy_cancels_worker(self):
        from test_voice_neural import NeuralVoiceTests
        b=voice_local.VoiceBackend()
        try:
            with patch("voice_local.neural_helper_command",return_value=NeuralVoiceTests.fixture_command()):
                b.call("transcribe_pcm","hello");self.assertIsNotNone(b.neural_pid)
                with b._serial:b.finish_turn()
                self.assertIsNone(b.neural_pid)
        finally:b.dispose()
if __name__=="__main__":unittest.main()
