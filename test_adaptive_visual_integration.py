"""Application worker recovery regression; fixture pixels/controls, no desktop input."""
import io
import json
import unittest
from unittest.mock import Mock,patch
from PIL import Image
import agent
import visual_agent as visual
from test_visual_feedback import target,BOX


class AdaptiveEntryTests(unittest.TestCase):
    def fixture(self,goal="完成练习流程"):
        app=agent.App.__new__(agent.App);app.generation=1
        app.root=Mock()
        app.root.after.side_effect=lambda delay,cb,*args:cb(*args) if delay==0 else None
        app.progress=Mock();app.show=Mock();app.log=Mock();app.take_if_current=Mock()
        app.target_recovery=None;app.target_title="Isolated fixture"
        app.visual_session=visual.Session(goal,"isolated-fixture.exe")
        app.visual_reobserve=Mock()
        return app,app.visual_session,Image.new("RGB",(800,600),"white")
    def worker(self,app,sess,frame,targets):
        with patch("agent.screen.inspect_frame",return_value=(targets,[],.01)),patch("agent.USER.GetForegroundWindow",return_value=77):
            app.visual_worker(1,sess,77,frame,BOX,(),0)
    def test_enhanced_text_is_tried_before_visual_model(self):
        app,sess,frame=self.fixture()
        a=target("U1","Details")
        b=target("O2","Continue",(200,50,300,85),"ocr","line")
        with patch("agent.ask_visual_choice",side_effect=[{"action":"vision","reason":"no entry"},{"action":"click","target":"O2","reason":"continue"}]) as model,patch("agent.screen.augment_regions",return_value=([a,b],[],.12)) as deep,patch("agent.visual_agent.mark_regions") as mark:
            self.worker(app,sess,frame,[a])
        self.assertEqual(model.call_count,2);self.assertFalse(any("image" in c.kwargs for c in model.call_args_list))
        mark.assert_not_called();deep.assert_called_once()
        action=app.show.call_args.args[1]
        self.assertEqual(action["action"],"click");self.assertEqual(action["target"],"O2")
        self.assertNotIn("manual_only",action)
    def test_invalid_candidate_reobserves_and_uses_fresh_id(self):
        app,sess,frame=self.fixture()
        a=target("U1","Next")
        b=target("U9","Continue",(200,50,300,85))
        with patch("agent.ask_visual_choice",return_value={"action":"click","target":"invented","reason":"no valid id"}):
            self.worker(app,sess,frame,[a])
        app.show.assert_not_called();app.visual_reobserve.assert_called_once()
        self.assertTrue(sess.recovery_pending);self.assertEqual(sess.dispatched,0)
        with patch("agent.ask_visual_choice",return_value={"action":"click","target":"U9","reason":"different safe route"}),patch("agent.screen.augment_regions",return_value=([b],[],.12)):
            self.worker(app,sess,frame,[b])
        self.assertFalse(sess.recovery_pending)
        self.assertEqual(app.show.call_args.args[1]["target"],"U9")
        self.assertEqual(sess.dispatched,0)
    def test_no_progress_enters_one_fresh_recovery_then_alternative(self):
        app,sess,frame=self.fixture()
        a=target("U1","Next");b=target("U2","Details",(180,20,280,70))
        sess.state([a,b],"")
        sess.record(visual.action_policy({"action":"click","target":"U1"},[a,b],BOX,sess.goal))
        for _ in range(visual.MAX_SETTLE_READS):sess.state([a,b],"unchanged",settle=True)
        with patch("agent.ask_visual_choice") as model:self.worker(app,sess,frame,[a,b])
        model.assert_not_called();app.visual_reobserve.assert_called_once();self.assertEqual(sess.recoveries,1)
        self.assertTrue(sess.recovery_pending)
        with patch("agent.ask_visual_choice",return_value={"action":"click","target":"U2","reason":"alternative"} ) as model,patch("agent.screen.augment_regions",return_value=([a,b],[],.12)):
            self.worker(app,sess,frame,[a,b])
        self.assertIn("next",model.call_args.args[3])
        action=app.show.call_args.args[1];self.assertEqual(action["target"],"U2")
        self.assertFalse(sess.can_attempt(visual.action_policy({"action":"click","target":"U1"},[a,b],BOX,sess.goal)))
        self.assertTrue(sess.can_attempt(action));self.assertEqual(sess.dispatched,1)
    def test_explicit_alternative_avoids_unneeded_ocr_conflicts(self):
        app,sess,frame=self.fixture("Complete practice workflow. If Next is ineffective, open Details instead.")
        a=target("U1","Next");b=target("U2","Details",(180,20,280,70))
        heading=target("O3","Practice",(20,100,120,130),"ocr","word")
        rows=[a,b,heading]
        sess.state(rows,"");sess.record(visual.action_policy({"action":"click","target":"U1"},rows,BOX,sess.goal))
        for _ in range(visual.MAX_SETTLE_READS):sess.state(rows,"unchanged",settle=True)
        self.worker(app,sess,frame,rows)
        self.assertTrue(sess.recovery_pending)
        with patch("agent.ask_visual_choice") as model,patch("agent.screen.augment_regions") as deep:
            self.worker(app,sess,frame,rows)
        model.assert_not_called();deep.assert_not_called()
        action=app.show.call_args.args[1];self.assertEqual(action["target"],"U2")
        self.assertFalse(action.get("manual_only"));self.assertTrue(sess.can_attempt(action))
    def test_blank_recovery_accepts_real_enriched_observation(self):
        app,sess,frame=self.fixture()
        a=target("O7","Continue",(180,20,280,70),"ocr","line")
        sess.state([], "")
        self.assertTrue(sess.recover("planning_failure"))
        with patch("agent.screen.augment_regions",return_value=([a],[],.12)),patch("agent.ask_visual_choice",return_value={"action":"click","target":"O7","reason":"continue"}):
            self.worker(app,sess,frame,[])
        self.assertFalse(sess.recovery_pending);self.assertEqual(app.show.call_args.args[1]["target"],"O7")
    def test_unverified_done_recovers_once_then_stops(self):
        app,sess,frame=self.fixture();a=target("U1","Next")
        with patch("agent.ask_visual_choice",return_value={"action":"done","target":"U1","reason":"claimed done"}),patch("agent.screen.augment_regions",return_value=([a],[],.12)):
            self.worker(app,sess,frame,[a]);app.show.assert_not_called()
            self.worker(app,sess,frame,[a])
        self.assertEqual(sess.recoveries,1);self.assertEqual(app.show.call_args.args[1]["action"],"error")
        self.assertNotIn("_verified",app.show.call_args.args[1])
    def test_unknown_dispatch_is_never_replanned(self):
        app,sess,frame=self.fixture();a=target("U1","Next")
        sess.state([a],"")
        result=visual.action_policy({"action":"click","target":"U1"},[a],BOX,sess.goal)
        app.ui=Mock();app.ui.hud_visible=False;app.history=[];app.target=77
        app.frame=frame;app.box=BOX;app.verify=Mock()
        app.perform_current=Mock(side_effect=RuntimeError("native provider outcome unknown"))
        app.finish=Mock();app.detail="fixture";app.steps=None
        with patch("agent.USER.GetForegroundWindow",return_value=77),patch("agent.USER.GetAsyncKeyState",return_value=0):
            app.auto_step(result)
        app.perform_current.assert_called_once();app.visual_reobserve.assert_not_called()
        self.assertTrue(sess.dispatch_uncertain);self.assertFalse(sess.can_attempt(result))
        self.assertEqual(app.finish.call_args.kwargs["outcome"],"unverified")
    def test_uncertain_ocr_never_becomes_confirmation(self):
        import status_agent
        positive=target("O1","Practice completed",(10,10,260,60),"ocr","line")
        daily=target("O2","每日委托 3/3",(20,100,220,140),"ocr","line")
        for flags in ({"ambiguous":True},{"ocr_conflicted":True},{"ocr_variant":"contrast"}):
            row=dict(positive,**flags)
            proof={"id":"O1","label":row["text"],"source":"ocr","role":"line",**flags}
            self.assertFalse(visual.completion_proof(proof))
            self.assertIsNone(visual.fresh_completion_proof(proof,[row],[row]))
            self.assertEqual(status_agent.status_rows([dict(daily,**flags)],"查看每日委托"),[])
            self.assertIsNone(visual.located_readonly("查找Practice completed",[row]))
    def test_failed_target_is_removed_from_model_schema(self):
        rows=[{"id":"U1","label":"Next","role":"Button","source":"uia"},{"id":"U2","label":"Details","role":"Button","source":"uia"},{"id":"O8","label":"D eta 临","role":"region","source":"ocr","preview_only":True}]
        answer={"message":{"content":json.dumps({"action":"click","target":"U2","reason":"alternative"})}}
        payloads=[]
        def send(req,timeout):
            payloads.append(json.loads(req.data));return io.BytesIO(json.dumps(answer).encode())
        with patch("agent.urlopen",side_effect=send),patch("agent.latency_local.record"),patch("agent.model_local.cpu_required",return_value=True):
            agent.ask_visual_choice("Next failed; open Details",rows,[],["next"])
        ids=payloads[0]["format"]["properties"]["target"]["enum"]
        self.assertNotIn("U1",ids);self.assertNotIn("O8",ids);self.assertIn("U2",ids)
    def test_model_prompt_bounded_without_losing_proof_or_region(self):
        rows=[{"id":"U"+str(i),"label":"控件内容"*20,"role":"Button","source":"uia","center":[i,i]} for i in range(40)]
        marker={"id":"V1","label":"unlabelled","role":"visual_candidate","source":"region"}
        answer={"message":{"content":json.dumps({"action":"vision","target":"V1","reason":"look"})}}
        payloads=[]
        def send(req,timeout):
            payloads.append(json.loads(req.data));return io.BytesIO(json.dumps(answer).encode())
        with patch("agent.urlopen",side_effect=send),patch("agent.latency_local.record"),patch("agent.model_local.cpu_required",return_value=True):
            agent.ask_visual_choice("Go to next page",rows+[marker],[],[],image="dummy_image")
            answer["message"]["content"]=json.dumps({"verified":True,"proof":"U39"})
            agent.ask_visual_choice("Go to next page",rows,[],[],proof="U39")
        self.assertEqual(len(payloads),2)
        p=payloads[0];self.assertIn("V1",p["format"]["properties"]["target"]["enum"])
        self.assertLess(len(p["format"]["properties"]["target"]["enum"]),42)
        self.assertIn("U39",payloads[1]["format"]["properties"]["proof"]["enum"])


if __name__=="__main__":unittest.main()
