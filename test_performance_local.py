import io,json,time,unittest
from unittest.mock import Mock,MagicMock,patch
from PIL import Image
import model_local,latency_local,agent,screen_local as screen

class PerformanceTests(unittest.TestCase):
    def test_constant_context_across_requests(self):
        self.assertEqual(model_local.options_for(model_local.BASELINE,{"num_ctx":2048,"temperature":0})["options"]["num_ctx"],4096)
        self.assertEqual(model_local.options_for(model_local.BASELINE,{"num_ctx":3072})["options"]["num_ctx"],4096)
    def test_prewarm_local_only_and_memory_guard(self):
        name="qwen3.5:4b-q4_K_M"
        opener=Mock()
        opener.open.side_effect=[io.BytesIO(b'{"models":[]}'),io.BytesIO(json.dumps({"models":[{"name":name,"size":3000000000}]}).encode()),io.BytesIO(b'{"done":true}')]
        with patch("model_local.choose_model",return_value=name),patch("model_local.cpu_required",return_value=True):
            self.assertTrue(model_local.prewarm_if_idle(opener,8*1024**3))
        request=opener.open.call_args.args[0]
        self.assertEqual(request.full_url,"http://127.0.0.1:11435/api/generate")
        payload=json.loads(request.data)
        self.assertEqual(payload["prompt"],"")
        self.assertEqual(payload["options"]["num_gpu"],0)
        self.assertEqual(payload["options"]["num_ctx"],model_local.CONTEXT_SIZE)
        opener=Mock();opener.open.side_effect=[io.BytesIO(b'{"models":[]}'),io.BytesIO(json.dumps({"models":[{"name":name,"size":3000000000}]}).encode())]
        with patch("model_local.choose_model",return_value=name):
            self.assertFalse(model_local.prewarm_if_idle(opener,1024))
        self.assertEqual(opener.open.call_count,2)
        opener=Mock();opener.open.return_value=io.BytesIO(b'{"models":[{"name":"other"}]}')
        self.assertFalse(model_local.prewarm_if_idle(opener,8*1024**3))
        self.assertEqual(opener.open.call_count,1)
    def test_timing_only_numbers(self):
        latency_local.reset()
        latency_local.record("chat","model",{"message":{"content":"private-123"},"load_duration":3000000,"eval_duration":240000000},time.perf_counter(),.125)
        summary=latency_local.summary()
        self.assertIn("首字 0.12",summary)
        self.assertNotIn("private-123",summary)
        latency_local.reset()
        self.assertEqual(latency_local.summary(),"")
    def test_lazy_screen_exact_full_ocr_skips_crop(self):
        image=Image.new("RGB",(200,100))
        target={"source":"ocr","role":"phrase","rect":(10,10,100,40),"text":"重新连接","focused":False,"editable":False,"id":"O1"}
        with patch("screen_local.inspect_frame",side_effect=[([],[],.1),([target],[],.2)]) as inspect,patch("screen_local.augment_regions") as crop:
            targets,errors,timings,plan,source=screen.inspect_for_action(1,image,(0,0,200,100),"点击重新连接")
            self.assertEqual(plan["action"],"click")
            self.assertEqual(inspect.call_count,2)
            self.assertEqual(inspect.call_args.args[0],0)
            crop.assert_not_called()
    def test_lazy_uia_only_when_exact(self):
        image=Image.new("RGB",(200,100))
        target={"source":"uia","role":"Button","rect":(10,10,100,40),"text":"保存","focused":False,"editable":False,"id":"U1"}
        with patch("screen_local.inspect_frame",return_value=([target],[],.1)) as inspect:
            self.assertEqual(screen.inspect_for_action(1,image,(0,0,200,100),"点击保存")[3]["action"],"click")
            inspect.assert_called_once()
    def test_blank_input_requires_known_empty_value(self):
        field={"source":"uia","focused":True,"editable":True,"value":""}
        self.assertFalse(screen.focused_empty_edit([field]))
        field["value_known"]=True
        self.assertTrue(screen.focused_empty_edit([field]))
        field["value"]="用户已有的草稿"
        self.assertFalse(screen.focused_empty_edit([field]))
    def test_native_invoke_stale_vs_uncertain(self):
        evidence={"source":"uia","invokable":True,"runtime_id":[1,2],"text":"按钮","rect":[1,2,10,20]}
        with patch("screen_local.subprocess.run",return_value=Mock(returncode=0,stdout='{"ok":false,"dispatched":false,"error":"control disappeared"}')):
            with self.assertRaises(screen.StaleControl):screen.invoke_native(123,evidence)
        with patch("screen_local.subprocess.run",return_value=Mock(returncode=0,stdout='{"ok":false,"dispatched":true,"error":"unknown"}')):
            with self.assertRaises(RuntimeError) as ctx:screen.invoke_native(123,evidence)
            self.assertNotIsInstance(ctx.exception,screen.StaleControl)

class GuardTests(unittest.TestCase):
    def test_focus_guard_blocks_lost_mid_input(self):
        guards=Mock(side_effect=[True,False])
        with patch.object(agent.USER,"SendInput",side_effect=lambda n,arr,size:n) as send:
            with self.assertRaises(RuntimeError):agent.type_text("你好"*20,guards)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0],24)
    def test_input_batch_preserves_utf16_code_units(self):
        units=[]
        def fake_send(n,arr,size):
            units.extend((arr[i].data.key.scan,arr[i].data.key.flags) for i in range(n))
            return n
        with patch.object(agent.USER,"SendInput",side_effect=fake_send):
            agent.type_text("A中")
        self.assertEqual(units,[(65,4),(65,6),(ord("中"),4),(ord("中"),6)])
    def test_click_does_not_hit_foreign_window(self):
        with patch.object(agent.USER,"SetCursorPos") as move,patch.object(agent.USER,"mouse_event") as click:
            with self.assertRaises(RuntimeError):agent.perform({"action":"click","x":10,"y":10},(100,100),point_guard=lambda x,y:False)
            move.assert_not_called();click.assert_not_called()
    def test_focus_waits_for_confirmed_window(self):
        app=agent.App.__new__(agent.App);app.last_hwnd=10;app.own_hwnd=20
        with patch.object(agent.USER,"IsWindow",return_value=True),patch.object(agent.USER,"GetForegroundWindow",side_effect=[20,20,20,10]),patch.object(agent.USER,"SetForegroundWindow") as activate,patch("agent.window_pid",return_value=12345),patch("agent.time.sleep"):
            app.focus_last_window()
            activate.assert_called_once_with(10)
    def test_speech_click_interrupts_then_resumes(self):
        app=agent.App.__new__(agent.App);app.voice_enabled=True;app.voice_state="speaking";app.voice_token=7
        app.voice_backend=Mock();app.goal=Mock();app.goal.get.return_value="";app.root=Mock()
        app.voice_set_state=Mock();app.log=Mock();app.voice_listen=Mock()
        app.toggle_voice()
        self.assertEqual(app.voice_token,8)
        app.voice_backend.cancel.assert_called_once()
        app.voice_backend.stop.assert_not_called()
        app.root.after.assert_called_once_with(250,app.voice_listen,8)

if __name__=="__main__":unittest.main()
