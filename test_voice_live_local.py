import unittest,threading,time,struct,ctypes as c
from types import SimpleNamespace
from unittest.mock import Mock,MagicMock,patch
import agent
import ptt_local as p
import voice_local as v

class Goal:
    def __init__(self):self.text=""
    def get(self,*args):return self.text+"\n"
    def insert(self,where,text):self.text=text
    def delete(self,*args):self.text=""
    def see(self,*args):pass

class LiveTests(unittest.TestCase):
    def app(self):
        return SimpleNamespace(voice_token=4,voice_enabled=True,voice_state="ptt_recording",
            goal=Goal(),_voice_preview=None,_voice_preview_blocked=None,log=Mock())
    def test_preview_replaces_only_own_text_and_not_stale_or_final(self):
        app=self.app()
        agent.App.voice_preview(app,4,"打开")
        self.assertEqual(app.goal.text,"打开")
        agent.App.voice_preview(app,4,"打开计算器")
        self.assertEqual(app.goal.text,"打开计算器")
        agent.App.voice_preview(app,3,"错误旧任务")
        self.assertEqual(app.goal.text,"打开计算器")
        # Enter while the speculative draft is visible cannot dispatch it.
        agent.App.start_chat(app)
        app.log.assert_called_once()
        app.voice_state="ptt_decoding"
        agent.App.voice_preview(app,4,"不应出现")
        self.assertEqual(app.goal.text,"打开计算器")
        agent.App.clear_voice_preview(app,4)
        self.assertEqual(app.goal.text,"")
    def test_manual_edit_survives_partial_and_finalize(self):
        app=self.app();agent.App.voice_preview(app,4,"你好");app.goal.text="我打的字"
        agent.App.voice_preview(app,4,"你好你好")
        self.assertEqual(app.goal.text,"我打的字")
        agent.App.clear_voice_preview(app,4)
        self.assertEqual(app.goal.text,"我打的字")
        app.goal.text=""
        agent.App.voice_preview(app,4,"旧录音")
        self.assertEqual(app.goal.text,"")
    def test_latest_only_and_close(self):
        begin=threading.Event();release=threading.Event();delivered=[];decoded=[]
        def decode(data,rate,cancel):
            decoded.append(data);begin.set()
            while not release.wait(.01):
                if cancel():return ""
            return data.decode()
        live=v.LatestPreview(decode,delivered.append,lambda:False)
        try:
            live.offer(b"one",16000);self.assertTrue(begin.wait(1))
            live.offer(b"two",16000);live.offer(b"three",16000);release.set()
            end=time.monotonic()+1
            while len(delivered)<2 and time.monotonic()<end:time.sleep(.01)
            self.assertEqual(decoded,[b"one",b"three"])
            self.assertEqual(delivered,["one","three"])
        finally:self.assertTrue(live.close())
        live.offer(b"late",16000);self.assertEqual(delivered,["one","three"])
    def test_live_capture_order_and_driver_closes(self):
        dll=MagicMock();released=threading.Event();captured=[];queued=[]
        def opened(handle,*args):handle._obj.value=7;return 0
        def add(handle,hdr,size):
            h=hdr._obj
            # Native driver fills and completes each header exactly once.
            n=len(queued)+1;queued.append(n)
            c.memmove(h.data,struct.pack("<h",n)* (h.length//2),h.length)
            h.recorded=h.length;h.flags|=1
            return 0
        dll.waveInOpen.side_effect=opened;dll.waveInAddBuffer.side_effect=add
        for name in ("waveInStart","waveInPrepareHeader","waveInStop","waveInReset","waveInUnprepareHeader","waveInClose"):
            getattr(dll,name).return_value=0
        def snapshot(raw,rate):captured.append(raw);released.set()
        with patch.object(p.ct,"WinDLL",return_value=dll):
            pcm,status=p.capture_pcm_live(released,lambda:False,snapshot=snapshot,device_id=2)
        self.assertEqual(status,"speech");self.assertEqual(len(captured),1)
        vals=struct.unpack("<"+"h"*(len(pcm)//2),pcm)
        block=round(16000*.16)
        self.assertEqual([vals[i] for i in range(0,len(vals),block)],list(range(1,len(vals)//block+1)))
        self.assertGreaterEqual(len(captured[0]),32000)
        dll.waveInClose.assert_called_once()
        self.assertEqual(dll.waveInUnprepareHeader.call_count,4)
    def test_ptt_preview_cancellation_reenters_backend_lock_and_final_completes(self):
        # Exercise the actual persistent worker protocol from the PTT entry
        # point with a synthetic buffer. No microphone or render endpoint.
        import sys
        source = (
            "import json,os,sys\n"
            "print(json.dumps({'event':'ready','ok':True,'worker_pid':os.getpid()}),flush=True)\n"
            "for line in sys.stdin:\n"
            " r=json.loads(line)\n"
            " print(json.dumps({'ok':True,'worker_pid':os.getpid(),'id':r['id'],'text':r['kind']}),flush=True)\n"
        )
        b=v.VoiceBackend();released=threading.Event();previewed=threading.Event()
        drafts=[];out=[]
        raw=struct.pack("<h",2000)*16000
        def deliver(text):
            drafts.append(text);previewed.set()
        def capture(released,cancelled,ready,*,device_id,snapshot):
            ready();snapshot(raw,16000)
            if not previewed.wait(4):
                raise RuntimeError("preview never returned")
            released.set()
            return raw,"speech"
        def run():
            try:out.append(b.push_to_talk(released,partial=deliver))
            except Exception as exc:out.append(exc)
        with patch("voice_local.neural_helper_command",return_value=[sys.executable,"-B","-c",source]),patch("ptt_local.capture_pcm_live",side_effect=capture):
            worker=threading.Thread(target=run,daemon=True)
            worker.start();worker.join(9)
            if worker.is_alive():self.fail("PTT hung in preview cancellation/state lock")
        try:
            self.assertEqual(drafts,["preview_pcm"])
            self.assertEqual(len(out),1)
            self.assertIsInstance(out[0],dict)
            self.assertEqual(out[0]["text"],"transcribe_pcm")
        finally:b.dispose()

    def test_final_ptt_routine_commands_submit_without_second_confirmation(self):
        # Actual UI result handler + real text router, mocked dispatch.
        for phrase in ("把声音调高一点","把声音调低一点","暂停播放","系统音量调到40",
                       "打开微信","打开酷狗","打开Edge","查看CPU使用率","打开显示设置"):
            app=self.app();app.voice_ptt=True;app.voice_selfcheck_active=False;app.wake_mode=False
            app.voice_set_state=Mock();app.start_chat=Mock();app.ui=Mock()
            agent.App.voice_result(app,4,{"text":phrase,"backend":"neural","ptt":True,"listen_outcome":"speech"},None)
            self.assertEqual(app.goal.text,phrase)
            app.start_chat.assert_called_once()
            app.voice_set_state.assert_called_once_with("thinking")
    def test_final_ptt_sensitive_or_uncertain_commands_still_require_review(self):
        for phrase in ("打开微信给测试联系人发送你好","删除桌面文件","打开DeepSeek网页版",
                       "系统音量调到100","打开记事本然后输入你好","整理桌面文件","播放上一首"):
            disposition,_=v.decision({"text":phrase,"backend":"neural","ptt":True},lambda _: "action")
            self.assertEqual(disposition,"review",phrase)
        self.assertEqual(v.decision({"text":"把声音调高一点","backend":"neural"},agent.unified_route)[0],"review")
        self.assertEqual(v.decision({"text":"把声音调高一点","backend":"windows","ptt":True,"confidence":.2},agent.unified_route)[0],"review")
        self.assertEqual(v.decision({"text":"把声音调高一点","backend":"neural","ptt":True,"listen_outcome":"unclear"},agent.unified_route)[0],"empty")

    def test_partial_protocol_does_not_replace_final(self):
        # No live audio: emulate a local worker emitting two text-only partial
        # events, then a final receipt for the exact same request ID.
        import sys
        source="""import json,os,sys
print(json.dumps({'event':'ready','ok':True,'worker_pid':os.getpid()}),flush=True)
for raw in sys.stdin:
 r=json.loads(raw)
 for text in ('ni','ni hao'):
  print(json.dumps({'event':'partial','ok':True,'worker_pid':os.getpid(),'id':r['id'],'text':text}),flush=True)
 print(json.dumps({'ok':True,'worker_pid':os.getpid(),'id':r['id'],'text':'final'}),flush=True)
"""
        b=v.VoiceBackend();drafts=[]
        try:
            with patch("voice_local.neural_helper_command",return_value=[sys.executable,"-B","-c",source]):
                result=b.recognize(partial=drafts.append)
            self.assertEqual(drafts,["ni","ni hao"]);self.assertEqual(result["text"],"final")
        finally:b.dispose()
if __name__=="__main__":unittest.main()
