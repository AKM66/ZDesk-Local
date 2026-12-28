import struct
import threading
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
        a.stop_voice.assert_called_once_with(quiet=True);a.root.after.assert_not_called()
    def test_release_while_worker_not_ready_cannot_open_mic(self):
        a=agent.App.__new__(agent.App);a.voice_ptt=True;a.voice_token=3;a.ptt_release=threading.Event()
        a.voice_set_state=Mock();a.end_push_to_talk();a.voice_set_state.reset_mock()
        a.ptt_ready(3);a.voice_set_state.assert_not_called()
if __name__=="__main__":unittest.main()
