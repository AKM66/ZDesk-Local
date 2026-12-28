"""End-to-end entry routing with isolated artifacts and simulated app receipts."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,MagicMock,patch
from PIL import Image

import agent
import cross_app_local as cross
import file_permissions as perm
import recipe_local

class Draft:
    def __init__(self,text=""):self.text=text
    def get(self,*_):return self.text
    def delete(self,*_):self.text=""
    def insert(self,_,text):self.text=text

class ImmediateThread:
    def __init__(self,target,args=(),daemon=True):self.target=target;self.args=args
    def start(self):self.target(*self.args)

class EntryTests(unittest.TestCase):
    def fixture(self,p):
        a=agent.App.__new__(agent.App)
        a.goal=Draft();a.generation=0;a.task_active=False;a.chat_busy=False
        a.voice_enabled=False;a.voice_state="off";a.voice_prepare=Mock()
        a.root=Mock();a.root.after.side_effect=lambda delay,callback,*args:callback(*args) if delay==0 else None
        a.recipe_store=recipe_local.RecipeStore(p/"recipes.json");a.task_context=None
        a.task_progress=None;a.file_grant=None;a.ui=MagicMock();a.log=Mock();a.chat_append=Mock()
        a.set_controls=Mock();a.fill_picker=Mock();a.preview=Mock();a.run=Mock();a._record_context=Mock()
        a.cross_checkpoint=None;a.last_task_summary=None
        outcomes=[]
        def finish(message,outcome=None):
            outcomes.append((outcome,message))
            if a.file_grant:a.file_grant.revoke()
            a.file_grant=None;a.generation+=1;a.task_active=False
        a.finish=Mock(side_effect=finish)
        return a,outcomes

    def test_local_file_cross_app_resume_through_start_chat_once(self):
        with tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="resume-entry-") as tmp,perm.strict_tests():
            p=Path(tmp);source=p/"source.txt";source.write_text("测试资料：17件。",encoding="utf-8")
            out=p/"report.docx"
            a,outcomes=self.fixture(p)
            goal=f'读取文件 "{source}"，然后汇总资料，保存到 "{out}"，然后打开WPS，最后在文件资源管理器中定位该文件'
            self.assertIsNotNone(cross.compile_request(goal))
            calls=[]
            def show(kind,target,stopped,progress):
                calls.append(kind)
                return {"verified":kind!="wps" or calls.count("wps")>1,"target":target,"message":"隔离窗口回执测试"}
            with patch("agent.threading.Thread",ImmediateThread),patch("agent.messagebox.askyesno",return_value=True) as approve,patch("agent.ask_workflow_content",return_value='{"text":"测试资料为17件。","sources":["s1"]}') as model,patch("agent.app_actions.show_verified",side_effect=show):
                a.goal.insert("1.0",goal);a.start_chat()
                self.assertEqual(outcomes[-1][0],"unverified",outcomes[-1])
                self.assertIsNotNone(a.cross_checkpoint)
                self.assertTrue(out.is_file());original=out.read_bytes()
                self.assertEqual(calls,["wps","explorer"])
                self.assertEqual(agent.unified_route("继续上次任务"),"action")
                a.goal.insert("1.0","继续上次任务")
                with patch("office_local.write_new",side_effect=AssertionError("must not re-create")):a.start_chat()
                self.assertEqual(outcomes[-1][0],"verified",outcomes[-1])
                self.assertIsNone(a.cross_checkpoint);self.assertEqual(calls,["wps","explorer","wps"])
                self.assertEqual(original,out.read_bytes());approve.assert_called_once();model.assert_called_once()
                a.goal.insert("1.0","继续上次任务");a.start_chat()
                self.assertEqual(outcomes[-1][0],"blocked")
                self.assertEqual(calls,["wps","explorer","wps"])

    def test_recipe_hit_via_actual_chat_start(self):
        with tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="recipe-entry-") as tmp:
            a,outcomes=self.fixture(Path(tmp))
            goal="计算 25乘36，另外帮我计算 100加9"
            answer=json.dumps({"commands":["计算 25乘36","计算 100加9"]})
            with patch("agent.threading.Thread",ImmediateThread),patch("agent.ask_compound_segments",return_value=answer) as model:
                for _ in range(2):
                    a.goal.insert("1.0",goal);a.start_chat()
                    self.assertEqual(outcomes[-1][0],"verified")
                    self.assertIn("900",outcomes[-1][1]);self.assertIn("109",outcomes[-1][1])
                model.assert_called_once();self.assertEqual(a.recipe_store.count(),1)

    def test_generic_model_schema_lists_real_marker_not_coordinates(self):
        marker={"id":"V1","source":"region","role":"visual_candidate","text":"","rect":(10,12,30,32),"focused":False}
        body=json.dumps({"message":{"content":json.dumps({"action":"click","target":"V1","reason":"preview"})}}).encode()
        with patch("agent.model_local.choose_model",return_value=agent.model_local.BASELINE),patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(body)
            agent.ask_model("打开图标",(100,100),"YWJj",targets=[marker])
            payload=json.loads(urlopen.call_args.args[0].data)
            props=payload["format"]["properties"]
            self.assertIn("V1",props["target"]["enum"]);self.assertNotIn("x",props);self.assertNotIn("y",props)
            self.assertIn("manual preview",payload["messages"][0]["content"])

    def test_generic_legacy_worker_rejects_invented_coordinate(self):
        a=agent.App.__new__(agent.App);a.generation=7;a.visual_session=None
        a.root=Mock();a.root.after.side_effect=lambda delay,callback,*args:callback(*args)
        a.progress=Mock();a.show=Mock()
        frame=Image.new("RGB",(100,100),"gray");box=(0,0,100,100)
        with patch("agent.screen.inspect_for_action",return_value=([],[],{},None,"")),patch("agent.screen.augment_regions",return_value=([],[],.1)),patch("agent.screen.exact_plan",return_value=None),patch("agent.visual_agent.mark_regions",return_value=("YWJj",[])),patch("agent.ask_model",return_value={"action":"click","target":"","x":500,"y":500,"reason":"guess"}):
            a.worker(7,"打开未知图标",100,frame,box,(),0)
        self.assertEqual(a.show.call_args.args[1]["action"],"error")
        self.assertIn("猜测坐标",a.show.call_args.args[1]["reason"])

if __name__=="__main__":unittest.main()
