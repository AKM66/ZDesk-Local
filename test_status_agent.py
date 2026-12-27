import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from PIL import Image
import agent, app_catalog, status_agent as status, visual_agent, task_local, memory_local

GOAL="去打开我的崩铁，然后看下我今天的日常完成没"

def text(label,rect=(20,10,180,40),id="O1",role="line",source="ocr"):
    return {"id":id,"text":label,"rect":rect,"role":role,"source":source,"focused":False,"editable":False}

class StatusTests(unittest.TestCase):
    def test_actual_user_phrase(self):
        self.assertEqual(agent.unified_route(GOAL),"action")
        request,query=visual_agent.split_launch(visual_agent.request(GOAL))
        self.assertEqual(request[0],"崩铁")
        self.assertEqual(request[1]["name"],"崩铁")
        self.assertTrue(status.requested(query))
        for goal in ("帮我去打开我的崩铁，然后看一下日常是否完成了？","打开我的崩铁，日常进度是多少？","查一下今天的日常完成了吗"):
            self.assertEqual(agent.unified_route(goal),"action",goal)
        self.assertIsNone(visual_agent.request("我应该如何完成每日委托"))
        self.assertIsNone(visual_agent.request("不要打开游戏"))
        self.assertFalse(status.requested("帮我完成日常任务"))
        self.assertEqual(task_local.direct_request("去打开我的崩铁")["name"],"崩铁")
        prefix=visual_agent.request("自主操作：打开崩铁，然后查看日常")
        self.assertEqual(visual_agent.split_launch(prefix)[0][0],"崩铁")
    def test_no_proof_no_numbers(self):
        self.assertEqual(status.status_rows([text("2/3")],"查看日常"),[])
        self.assertEqual(status.status_rows([text("每日委托")],"查看日常"),[])
        self.assertEqual(status.status_rows([text("每日委托 2/3",role="Button",source="uia")],"查看日常"),[])
        self.assertNotIn("2/3",status.report([]))
    def test_literal_state(self):
        rows=status.status_rows([text("每日委托 2/3")],"查看日常")
        self.assertEqual(rows[0]["status"],"未完成")
        self.assertIn("每日委托 2/3",status.report(rows))
        self.assertEqual(status.status_rows([text("每日委托 3/3")],"查看日常")[0]["status"],"已完成（该可见条目）")
        self.assertFalse(status.same_rows(rows,status.status_rows([text("每日委托 3/3")],"查看日常")))
        self.assertTrue(status.same_rows(rows,status.status_rows([text("每日委托 2 / 3")],"查看日常")))
    def test_other_challenge_and_ocr_fragments(self):
        self.assertEqual(status.status_rows([text("挑战进度 2/3")],"查看日常"),[])
        a=text("每日委",(20,10,100,40),"O1")
        b=text("每日委托",(20,10,140,40),"O2")
        c=text("2/3",(160,10,200,40),"O3")
        rows=status.status_rows([a,b,c],"查看日常")
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["raw"],"每日委托 | 2/3")
    def test_neighbor_evidence(self):
        a=text("每日委托",(10,10,100,40))
        b=text("2/3",(130,10,170,40),"O2")
        self.assertEqual(status.status_rows([a,b],"查看日常")[0]["raw"],"每日委托 | 2/3")
        wrong=text("2/3",(130,160,170,190),"O3")
        self.assertEqual(status.status_rows([a,wrong],"查看日常"),[])
        self.assertEqual(status.status_rows([a,b,text("3/3",(180,10,220,40),"O3")],"查看日常"),[])
    def test_conflicting_readback(self):
        a=text("每日委托 2/3")
        b=text("每日委托 3/3",id="O2")
        self.assertEqual(status.status_rows([a,b],"查看日常"),[])
        self.assertEqual(status.status_rows([text("每日委托 3/3 未完成")],"查看日常")[0]["status"],"可见状态冲突，需人工核对")
        self.assertEqual(status.status_rows([text("每日委托 9/3")],"查看日常"),[])
    def test_read_only_actions(self):
        for name in ("开始练习","领取奖励","完成委托","确认","签到","daily reward"):
            t=text(name)
            self.assertEqual(status.navigation_policy({"action":"click","evidence":t},[t])["action"],"error")
        t=text("任务列表")
        self.assertEqual(status.navigation_policy({"action":"click","evidence":t},[t])["action"],"click")
        other=text("任务列表",(300,10,400,40),"O2")
        self.assertEqual(status.navigation_policy({"action":"click","evidence":t},[t,other])["action"],"error")
        self.assertEqual(status.navigation_policy({"action":"key","keys":["enter"]},[])["action"],"error")
        partial=text("任务",(60,10,100,40),"O3")
        parent=text("完成任务",(20,10,110,40),"O4")
        self.assertEqual(status.navigation_policy({"action":"click","evidence":partial},[partial,parent])["action"],"error")
    def test_catalog_signature(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);launcher=root/"launcher.exe";launcher.touch()
            exe=root/"games"/"Star Rail Game"/"StarRail.exe";exe.parent.mkdir(parents=True);exe.touch()
            apps=[{"Name":"米哈游启动器","AppID":str(launcher)}]
            self.assertIsNone(app_catalog.resolve("崩铁",apps,lambda *a:False))
            self.assertEqual(app_catalog.resolve("崩铁",apps,lambda *a:True)["AppID"],str(exe.resolve()))
            self.assertIsNone(app_catalog.resolve("不存在的应用",apps,lambda *a:True))
        self.assertTrue(app_catalog.window_matches("崩铁","崩坏：星穹铁道","StarRail.exe"))
        self.assertFalse(app_catalog.window_matches("崩铁","崩坏：星穹铁道","launcher.exe"))
    def test_real_dispatch_code_not_chat(self):
        req=visual_agent.split_launch(visual_agent.request(GOAL))[0][1]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"StarRail.exe";p.touch()
            identity=[]
            with patch("agent.installed_apps",return_value=[]),patch("agent.app_catalog.resolve",return_value={"Name":"崩铁","AppID":str(p),"catalog":True}),patch("agent.subprocess.Popen") as popen:
                result=agent.launch_system(req,launched=identity)
                popen.assert_called_once_with([str(p)],shell=False,cwd=str(p.parent))
                self.assertEqual(identity,[str(p.resolve())]);self.assertIn("已请求启动",result)
    def test_visual_worker_uses_only_verified_ocr(self):
        img=Image.new("RGB",(640,480));box=(0,0,640,480)
        objs=[text("每日委托 2/3")]
        ui=SimpleNamespace(root=MagicMock(),generation=1,progress=lambda *args:None,show=lambda *args:None,take_if_current=lambda *args:None)
        ui.root.after.side_effect=lambda delay,callback,*args:callback(*args)
        session=visual_agent.Session("查看日常","fixture.exe")
        with patch("agent.screen.inspect_frame",return_value=(objs,[],.1)),patch("agent.screen.grab_frame",return_value=(img,box)),patch("agent.USER.GetForegroundWindow",return_value=99),patch("agent.ask_visual_choice") as model:
            ui.show=MagicMock()
            agent.App.visual_worker(ui,1,session,99,img,box,(),.1)
            model.assert_not_called()
            result=ui.show.call_args.args[1]
            self.assertEqual(result["action"],"status_result")
            self.assertIn("2/3",result["reason"])
        ui.show=MagicMock()
        other=[text("普通物品 2/3")]
        with patch("agent.screen.inspect_frame",return_value=(other,[],.1)),patch("agent.screen.augment_regions",return_value=(other,[],.1)),patch("agent.ask_visual_choice",return_value={"action":"done","target":"O1","reason":"每日委托 2/3"}):
            agent.App.visual_worker(ui,1,session,99,img,box,(),.1)
            result=ui.show.call_args.args[1]
            self.assertEqual(result["action"],"error")
            self.assertNotIn("2/3",result["reason"])
    def test_old_chat_fabrication_quarantined(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"memory.json"
            p.write_text(json.dumps([{"role":"user","content":GOAL},{"role":"assistant","content":"每日委托 2/3"}]),encoding="utf-8")
            self.assertIn("没有实际启动",memory_local.load(p)[1]["content"])
            self.assertNotIn("2/3",memory_local.load(p)[1]["content"])
            self.assertIn("2/3",p.read_text(encoding="utf-8"))
