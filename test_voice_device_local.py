import unittest
from unittest.mock import Mock,patch
import ptt_local as p
import voice_local as v
import voice_neural_worker as n

class SelectionTests(unittest.TestCase):
    def test_virtual_default_prefers_actual_array(self):
        devices=[(0,"麦克风 (ToDesk Virtual Audio)"),(1,"Steam Streaming Microphone"),(2,"麦克风阵列 (Realtek Audio)")]
        self.assertEqual(p.choose_physical(devices[0][1],devices),2)
        self.assertEqual(p.choose_physical(devices[2][1],devices),p.WAVE_MAPPER)
        with self.assertRaises(RuntimeError):p.choose_physical(devices[0][1],devices[:2])
    def test_portaudio_select_same_host_unique_array(self):
        sd=Mock();sd.default.device=[1,9]
        rows=[dict(name="Microsoft Sound Mapper",hostapi=0,max_input_channels=2),dict(name="ToDesk Virtual Audio",hostapi=0,max_input_channels=2),dict(name="Steam Streaming Microphone",hostapi=0,max_input_channels=8),dict(name="麦克风阵列 (Realtek Audio)",hostapi=0,max_input_channels=2),dict(name="Microphone Array (Realtek Audio)",hostapi=1,max_input_channels=2)]
        sd.query_devices.side_effect=lambda i=None:rows if i is None else rows[i]
        self.assertEqual(n.select_capture_device(sd),3)
        sd.default.device=[3,9];self.assertEqual(n.select_capture_device(sd),3)
    def test_wake_uses_selected_neural_input(self):
        b=v.VoiceBackend(prefer_physical=True)
        try:
            with patch.object(b,"_input_selection",return_value=(2,"Realtek","ToDesk")),patch("voice_local.neural_helper_command",return_value=["local"]),patch.object(b,"_run_neural",return_value={"text":"嗨高高","ok":True}) as run:
                r=b.call("wake")
            self.assertEqual(run.call_args.args[1],"recognize")
            self.assertEqual(r["backend"],"neural")
            self.assertEqual(v.wake_tail(r["text"]),"")
        finally:b.dispose()
    def test_native_fallback_does_not_open_wrong_default(self):
        b=v.VoiceBackend(prefer_physical=True)
        try:
            with patch.object(b,"_input_selection",return_value=(2,"Realtek","ToDesk")),patch("voice_local.neural_helper_command",return_value=None),patch.object(b,"_native_selected_input",return_value={"ok":True,"text":""}) as run:
                b.call("wake")
            self.assertEqual(run.call_args.args[:2],("wake",2))
        finally:b.dispose()
if __name__=="__main__":unittest.main()
