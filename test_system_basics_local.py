import unittest
from unittest.mock import Mock
import system_basics_local as b
import computer_use_local as e
import task_local as t

class BasicsTests(unittest.TestCase):
 def test_settings_aliases_and_routes(self):
    for text,expected in [
      ("打开电脑的显示设置","显示"),("打开WiFi设置","Wi-Fi"),
      ("打开电脑电源和睡眠设置","电源"),("打开系统的存储设置","存储"),
      ("打开Windows 设置，进入任务栏页面","任务栏"),("进入默认应用设置","默认应用"),
      ("打开锁屏设置","锁屏"),("打开打印机设置","打印机"),("打开代理设置","代理")]:
       with self.subTest(text=text):
        self.assertEqual(b.settings_request(text),expected)
        scope=e.scope(text); self.assertEqual(scope.apps,("Windows 设置",));self.assertTrue(scope.open_only)
        backend=Mock();backend.stop.return_value=False
        backend.settings_page.return_value=e.Result("verified","fixture")
        model=Mock(side_effect=AssertionError("exact page should not need model"))
        self.assertEqual(e.run(scope,backend,model,lambda _:None).outcome,"verified")
        backend.settings_page.assert_called_once_with(expected,None)
    for text in ("怎样打开声音设置","打开未知设置","打开声音设置然后调到50%","关闭Windows更新"):
        self.assertIsNone(b.settings_request(text))
 def test_status_plain_read_and_no_mutation(self):
    cases={"查看CPU使用率":("cpu",""),"查一下内存":None,"查看内存使用情况":("memory",""),
           "C盘还有多少空间":("disk","C"),"查询D盘可用空间":("disk","D"),"查看电脑配置":("summary",""),
           "电池电量":("battery",""),"清理C盘剩余空间":None,"修改内存设置":None,
           "如何查看CPU使用率":None,"打开内存设置":None,"查询C盘并删除文件":None}
    for text,expected in cases.items():
        self.assertEqual(b.status_request(text),expected,text)
 def test_known_folder_routes(self):
    for text,folder in (("打开图片文件夹","Pictures"),("打开音乐目录","Music"),("打开视频文件夹","Videos")):
        result=t.direct_request(text);self.assertEqual(result["kind"],"open_known_folder");self.assertEqual(result["folder"],folder)
 def test_system_volume_is_explicit_and_guarded(self):
    for text,expected in (("系统音量调到30%",("set",30)),("电脑声音大一点",("delta",10)),("系统静音",("mute",True)),("取消系统静音",("mute",False)),("查看系统音量",("read",None)),("声音小一点",None),("酷狗音量调到30%",None),("系统音量调到101%",None)):
        self.assertEqual(b.audio_request(text),expected,text)
    state=[40,True]
    def volume(n):state[0]=n
    def mute(n):state[1]=n
    v=Mock(side_effect=volume);m=Mock(side_effect=mute)
    self.assertEqual(b.audio_transition(("delta",10),lambda:tuple(state),v,m,lambda:True,wait=lambda _:None),(50,True))
    v.assert_called_once_with(50);m.assert_not_called()
    with self.assertRaises(RuntimeError):b.audio_transition(("mute",False),lambda:tuple(state),v,m,lambda:False)
    m.assert_not_called()
 def test_natural_system_settings_use_actual_ui_router_not_chat(self):
    import agent,voice_local
    from unittest.mock import MagicMock
    cases={
      "调高系统音量":("audio","delta",10),
      "调高我的电脑的音量":("audio","delta",10),
      "调高windows电脑的音量":("audio","delta",10),
      "把电脑音量设为百分之四十":("audio","set",40),
      "降低系统音量20%":("audio","delta",-20),
      "调低屏幕亮度":("brightness","delta",-10),
      "把亮度调到50%":("brightness","set",50),
      "查看亮度":("brightness","read",None),
      "把电脑待机息屏时间改成3小时":("power","set","both",("ac","dc"),10800),
      "插电时设置睡眠时间为20分钟":("power","set","sleep",("ac",),1200),
      "查看息屏时间":("power","read","display",("ac","dc"),None)}
    for text,expected in cases.items():
        self.assertEqual(b.setting_request(t.command_text(text)),expected,text)
        self.assertEqual(agent.unified_route(text),"action",text)
        self.assertEqual(voice_local.decision({"text":text,"backend":"neural","ptt":True},agent.unified_route)[0],"submit",text)
        app=MagicMock();app.voice_enabled=False;app.goal.get.return_value=text
        agent.App.start_chat(app)
        app.start.assert_called_once_with(True)
        app.context_answer.assert_not_called()
    for text in ("不要调高系统音量","如何调高系统音量","调高系统音量然后删除文件",
                 "把电脑音量调到120%","调高酷狗音量","设置睡眠时间为500小时","设置亮度然后关机"):
        self.assertIsNone(b.setting_request(t.command_text(text)),text)
    for text in ("设置睡眠时间为永不","设置睡眠时间为10秒","把亮度调到0%","系统音量调到100%"):
        self.assertEqual(voice_local.decision({"text":text,"backend":"neural","ptt":True},agent.unified_route)[0],"review",text)
 def test_brightness_readback_and_unique_monitor(self):
    state={"id":"display1","value":40,"levels":list(range(101))}
    read=lambda:dict(state)
    write=Mock(side_effect=lambda ident,n:state.update(value=n))
    self.assertEqual(b.brightness_transition(("delta",10),read,write,lambda:True,wait=lambda _:None),50)
    write.assert_called_once_with("display1",50)
    with self.assertRaises(RuntimeError):b.brightness_transition(("set",60),read,write,lambda:False)
    self.assertEqual(write.call_count,1)
    stale=Mock(return_value=None)
    with self.assertRaises(RuntimeError):b.brightness_transition(("set",60),read,stale,lambda:True,wait=lambda _:None)
    stale.assert_called_once()
 def test_power_only_writes_selected_sources_and_verifies(self):
    state={"display":{"ac":600,"dc":900},"sleep":{"ac":900,"dc":1200}}
    read=lambda _,field:dict(state[field])
    write=Mock(side_effect=lambda _,field,source,n:state[field].__setitem__(source,n))
    activate=Mock()
    req=b.power_request("插电时设置睡眠时间为20分钟")
    ret=b.power_transition(req,lambda:"scheme",read,write,activate,lambda:True,wait=lambda _:None)
    self.assertEqual(ret,{"sleep":{"ac":1200,"dc":1200}})
    write.assert_called_once_with("scheme","sleep","ac",1200);activate.assert_called_once_with("scheme")
    with self.assertRaises(RuntimeError):b.power_transition(req,lambda:"scheme",read,write,activate,lambda:False)
    self.assertEqual(write.call_count,1)
    stale=Mock()
    with self.assertRaises(RuntimeError):b.power_transition(("set","display",("ac",),90),lambda:"scheme",read,stale,Mock(),lambda:True,wait=lambda _:None)
    stale.assert_called_once()
 def test_window_only_single_dispatch_and_two_reads(self):
    u=Mock();u.IsIconic.side_effect=[False,False,True,True];u.ShowWindowAsync.return_value=1
    self.assertTrue(b.change_window("minimize",123,lambda:True,lambda:True,user32=u,wait=lambda _:None))
    u.ShowWindowAsync.assert_called_once_with(123,6)
    self.assertGreaterEqual(u.IsIconic.call_count,4)
    self.assertEqual(t.safe_window_request("把当前窗口最大化"),"maximize")
 def test_window_human_or_identity_change_stops(self):
    u=Mock();u.IsIconic.return_value=False
    with self.assertRaises(RuntimeError):b.change_window("minimize",123,lambda:False,lambda:True,user32=u)
    u.ShowWindowAsync.assert_not_called()
    valid=Mock(side_effect=[True,False])
    with self.assertRaises(RuntimeError):b.change_window("minimize",123,valid,lambda:True,user32=u,wait=lambda _:None)
    u.ShowWindowAsync.assert_called_once()
 def test_window_already_correct_and_timeout(self):
    u=Mock();u.IsZoomed.return_value=True
    self.assertTrue(b.change_window("maximize",123,lambda:True,lambda:True,user32=u,wait=lambda _:None))
    u.ShowWindowAsync.assert_not_called()
    u.IsZoomed.return_value=False;u.ShowWindowAsync.return_value=1
    self.assertFalse(b.change_window("maximize",123,lambda:True,lambda:True,user32=u,wait=lambda _:None))
    u.ShowWindowAsync.assert_called_once()
if __name__=="__main__":unittest.main()
