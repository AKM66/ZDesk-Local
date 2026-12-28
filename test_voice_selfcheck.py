import ctypes as ct
import struct
import threading
import time
import unittest
from unittest.mock import MagicMock,Mock,patch
import ptt_local
import voice_local as voice


class VoiceSelfcheckTests(unittest.TestCase):
    def test_only_exact_request_arms(self):
        for text in ("语音自检"," 语音自检。 "):
            self.assertTrue(voice.is_selfcheck_request(text))
        for text in ("语音自检是什么","执行语音自检后删除","语音自检？","不要语音自检",None):
            self.assertFalse(voice.is_selfcheck_request(text))

    def test_transcript_is_never_a_command_in_diagnostic(self):
        b=voice.VoiceBackend()
        release=threading.Event()
        pcm=struct.pack("<h",1000)*4000
        def capture(event,cancelled,ready,metrics):
            event.set()
            metrics.update(device_opened=True,capture_started=True,device_closed=True,
                           source_rate=16000,capture_seconds=.25,open_ms=2.0,
                           _release_observed_at=time.perf_counter())
            return pcm,"speech"
        try:
            with patch("ptt_local.capture_pcm",side_effect=capture),patch.object(
                    b,"call",return_value={"text":"请删除文件","backend":"neural","listen_outcome":"speech",
                                           "speech_seconds":.20}) as call,patch.object(b,"speak") as speak:
                result=b.ptt_selfcheck(release)
                call.assert_called_once();speak.assert_not_called()
            self.assertTrue(result["selfcheck"]);self.assertTrue(result["device_closed"])
            self.assertEqual(result["text"],"请删除文件")
            self.assertGreaterEqual(result["decode_ms"],0)
            self.assertGreaterEqual(result["release_to_result_ms"],0)
            self.assertNotIn("_release_observed_at",result)
            route=Mock(side_effect=AssertionError("diagnostic must not route"))
            self.assertEqual(voice.decision(result,route),("empty",""));route.assert_not_called()
            display=voice.format_selfcheck(result)
            self.assertIn("仅展示结果，不执行命令",display)
            self.assertIn("转写：请删除文件",display)
            self.assertIn("已确认关闭",display)
            self.assertIn("实际采样时长：0.250 秒",display)
            self.assertIn("音频仅内存处理",display)
        finally:b.dispose()

    def test_already_released_diagnostic_never_opens_device(self):
        b=voice.VoiceBackend();re=threading.Event();re.set()
        try:
            with patch("ptt_local.capture_pcm") as capture,patch.object(b,"call") as call:
                result=b.ptt_selfcheck(re)
                capture.assert_not_called();call.assert_not_called()
            self.assertTrue(result["selfcheck"])
            self.assertFalse(result["device_opened"])
            self.assertEqual(result["listen_outcome"],"silence")
        finally:b.dispose()

    def test_diagnostic_device_error_reports_stage_and_stops(self):
        b=voice.VoiceBackend()
        def capture(event,cancelled,ready,metrics):
            metrics.update(error_stage="打开",error_code=4)
            raise ptt_local.MicrophoneError("打开",4)
        try:
            with patch("ptt_local.capture_pcm",side_effect=capture),patch.object(b,"stop",wraps=b.stop) as stop,patch.object(b,"call") as call:
                result=b.ptt_selfcheck(threading.Event())
                stop.assert_called_once();call.assert_not_called()
            self.assertTrue(result["selfcheck"])
            self.assertEqual(result["listen_outcome"],"error")
            self.assertEqual(result["error_code"],4)
            self.assertIn("可能被其他程序占用",voice.format_selfcheck(result))
        finally:b.dispose()

    def test_diagnostic_cancel_discards_result(self):
        b=voice.VoiceBackend()
        def capture(event,cancelled,ready,metrics):
            b.cancel();return struct.pack("<h",400)*4000,"speech"
        try:
            with patch("ptt_local.capture_pcm",side_effect=capture),patch.object(b,"call") as call:
                with self.assertRaises(voice.VoiceCancelled):b.ptt_selfcheck(threading.Event())
                call.assert_not_called()
        finally:b.dispose()

    def test_capability_query_never_creates_capture_handle(self):
        dll=MagicMock()
        dll.waveInGetNumDevs.return_value=2
        def caps(device,ptr,size):
            ptr._obj.name="Mock mapper";ptr._obj.channels=2;return 0
        dll.waveInGetDevCapsW.side_effect=caps
        def query(handle,device,fmt,callback,instance,flags):
            self.assertIsNone(handle);self.assertEqual(flags,ptt_local.WAVE_FORMAT_QUERY)
            self.assertEqual(device,ptt_local.WAVE_MAPPER)
            return 0 if fmt._obj.rate in (16000,48000) else 32
        dll.waveInOpen.side_effect=query
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            result=voice.voice_device_status()
        self.assertEqual(result["query_rates"],[16000,48000])
        self.assertEqual(result["format_errors"],{"44100":32,"32000":32})
        self.assertEqual(result["device_test"],"not_recorded")
        for name in ("waveInStart","waveInAddBuffer","waveInClose"):
            getattr(dll,name).assert_not_called()
        self.assertIn("不能证明有声音",voice.format_device_status(result))

    def test_capture_diagnostics_only_after_confirmed_close(self):
        dll=MagicMock();re=threading.Event();metrics={};raw=struct.pack("<h",800)*4000
        def opened(handle,*args):
            handle._obj.value=7;return 0
        def queued(handle,hdr,size):
            self.hdr=hdr._obj;return 0
        def stop(handle):
            ct.memmove(self.hdr.data,raw,len(raw));self.hdr.recorded=len(raw);return 0
        def getid(handle,device):
            device._obj.value=1;return 0
        def caps(device,ptr,size):
            self.assertEqual(device,1)
            ptr._obj.name="Mock input";ptr._obj.channels=1;return 0
        dll.waveInOpen.side_effect=opened;dll.waveInAddBuffer.side_effect=queued
        dll.waveInStop.side_effect=stop;dll.waveInGetID.side_effect=getid
        dll.waveInGetDevCapsW.side_effect=caps
        for name in ("waveInStart","waveInPrepareHeader","waveInReset","waveInUnprepareHeader","waveInClose"):
            getattr(dll,name).return_value=0
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            pcm,status=ptt_local.capture_pcm(re,lambda:False,re.set,metrics)
        self.assertEqual((pcm,status),(raw,"speech"))
        self.assertEqual(metrics["device_name"],"Mock input")
        self.assertEqual(metrics["capture_seconds"],.25)
        self.assertTrue(metrics["device_opened"]);self.assertTrue(metrics["capture_started"])
        self.assertTrue(metrics["device_closed"])
        dll.waveInClose.assert_called_once()
        # Never report confirmed closure or return PCM when closing fails.
        dll.waveInClose.return_value=33
        re.clear();metrics={}
        with patch.object(ptt_local.ct,"WinDLL",return_value=dll):
            with self.assertRaises(ptt_local.MicrophoneError):
                ptt_local.capture_pcm(re,lambda:False,re.set,metrics)
        self.assertFalse(metrics["device_closed"]);self.assertEqual(metrics["error_stage"],"关闭设备")


if __name__=="__main__":unittest.main()
