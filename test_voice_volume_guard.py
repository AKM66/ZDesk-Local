import unittest
from unittest.mock import Mock,patch
from threading import Event
import voice_local as v
import voice_volume_guard as g

class VolumeTests(unittest.TestCase):
    def fixture(self,volume=.37,mute=False):
        state=[volume,mute]
        read=lambda:tuple(state)
        write=Mock(side_effect=lambda n:state.__setitem__(0,n))
        return state,read,write
    def test_normal_restore_and_preserves_mute(self):
        for muted in (False,True):
            state,read,write=self.fixture(.37,muted)
            with g.muted_volume(read,write) as receipt:
                self.assertEqual(state,[0,muted]);self.assertEqual(receipt["before"],37)
            self.assertEqual(state,[.37,muted]);self.assertTrue(receipt["restored"])
            self.assertEqual([c.args for c in write.call_args_list],[(0.0,),(.37,)])
    def test_exception_restores_and_manual_change_not_overwritten(self):
        state,read,write=self.fixture()
        with self.assertRaises(RuntimeError):
            with g.muted_volume(read,write):raise RuntimeError("capture failed")
        self.assertEqual(state[0],.37)
        with g.muted_volume(read,write) as receipt:state[0]=.71
        self.assertEqual(state[0],.71);self.assertTrue(receipt["user_changed"])
    def test_initial_zero_not_modified(self):
        state,read,write=self.fixture(0,True)
        with g.muted_volume(read,write):self.assertEqual(state,[0,True])
        write.assert_not_called()
    def test_failed_write_readback_is_recovered(self):
        state,read,write=self.fixture()
        count=[0]
        def intermittently_fail():
            count[0]+=1
            if count[0]==2:raise OSError("temporary read failure")
            return read()
        with self.assertRaises(OSError):
            with g.muted_volume(intermittently_fail,write):pass
        self.assertEqual(state[0],.37)
    def test_frozen_helper_is_companion_not_python_source(self):
        from pathlib import Path
        with patch("voice_volume_guard.sys.frozen",True,create=True),patch("voice_volume_guard.sys.executable",r"E:/ZDesk/ZDesk.exe"),patch.object(Path,"is_file",return_value=True):
            command=g.helper_command()
        self.assertEqual(Path(command[0]).name,"ZDeskVoiceVolume.exe")
        self.assertEqual(command[1:],[ "--helper"])
    def test_ptt_warns_if_final_restore_not_confirmed(self):
        class Lease:
            ready_receipt={"ok":True,"event":"ready","changed":True}
            receipt={"ok":False,"event":"error"}
            def __init__(self,*_):pass
            def __enter__(self):return self
            def __exit__(self,*_):pass
        b=v.VoiceBackend(zero_volume_ptt=True)
        try:
            with patch("voice_volume_guard.VolumeLease",Lease),patch("ptt_local.capture_pcm",return_value=(b"", "silence")),patch.object(b,"call") as call:
                with self.assertRaisesRegex(RuntimeError,"音量恢复未核验"):
                    b.push_to_talk(Event())
                call.assert_not_called()
        finally:b.dispose()
    def test_ptt_restores_before_final_decode(self):
        trace=[]
        class Lease:
            receipt={"ok":True,"event":"ready"}
            def __init__(self,*_):pass
            def __enter__(self):trace.append("zero");return self
            def __exit__(self,*_):trace.append("restore")
        b=v.VoiceBackend(zero_volume_ptt=True)
        try:
            raw=(800).to_bytes(2,"little",signed=True)*8000
            def capture(*args,**kwargs):trace.append("record");return raw,"speech"
            def final(*args,**kwargs):trace.append("decode");return {"text":"hello"}
            with patch("voice_volume_guard.VolumeLease",Lease),patch("ptt_local.capture_pcm",side_effect=capture),patch.object(b,"call",side_effect=final):
                self.assertEqual(b.push_to_talk(Event())["text"],"hello")
            self.assertEqual(trace,["zero","record","restore","decode"])
        finally:b.dispose()
if __name__=="__main__":unittest.main()
