"""Bounded UIA viewport navigation: mock dispatch and synthetic observations."""
import json,unittest
from unittest.mock import patch,Mock
import screen_local as s,visual_agent as v
BOX=(0,0,800,600)
def container(percent=0,ident=7,**extra):
    obj=dict(text="",native_name="",label_origin="unlabeled",role="ScrollContainer",native_role="Pane",
             rect=[10,20,790,580],runtime_id=[42,ident],process_id=123,class_name="ScrollViewer",
             automation_id="Viewport",scroll_vertical=True,scroll_v_percent=percent,scroll_v_view=20)
    obj.update(extra)
    return s.make_targets({"uia":[obj]},BOX)[0]
def label(text="Details",id="O2",rect=(30,50,150,90)):
    return dict(id=id,text=text,source="ocr",role="word",rect=rect,focused=False,editable=False)
class NativeNavigation(unittest.TestCase):
    def test_unnamed_native_container_kept_and_dispatch_payload(self):
        t=container(20)
        self.assertEqual(t["text"],"")
        self.assertTrue(t["scroll_vertical"])
        self.assertTrue(s.can_scroll(t,-480))
        self.assertFalse(s.can_scroll(container(100),-480))
        self.assertFalse(s.can_scroll(container(0),480))
        self.assertFalse(s.can_scroll(t,0))
        with patch.object(s,"helper_command",return_value=["helper"]),patch("screen_local.subprocess.run",return_value=Mock(returncode=0,stdout='{"ok":true}')) as run:
            self.assertTrue(s.invoke_scroll(123,t,-480))
            want=json.loads(run.call_args.kwargs["input"])["invoke"]
            self.assertEqual((want["operation"],want["amount"],want["scroll_v_percent"],want["scroll_v_view"]),("scroll",-480,20,20))
            self.assertEqual(want["runtime_id"],t["runtime_id"])
            with self.assertRaises(s.StaleControl):s.invoke_scroll(123,container(100),-480)
            self.assertEqual(run.call_count,1)
        self.assertTrue(v.visible([t],"查找详情")[0]["scroll_vertical"])
        self.assertEqual(v.visible([t],"查找详情")[0]["scroll_v_percent"],20)
    def test_no_arbitrary_wheel_or_click_from_scroll_container(self):
        t=container(0)
        plan={"action":"scroll","target":t["id"],"amount":-480}
        real=v.action_policy(plan,[t],BOX,"查找详情")
        self.assertTrue(real["native_scroll"])
        self.assertFalse(real.get("manual_only",False))
        self.assertTrue(v.action_policy(plan,[t],BOX,"做其他事情")["manual_only"])
        self.assertTrue(v.action_policy(plan,[t],BOX,"查找密码")["manual_only"])
        with self.assertRaises(ValueError):s.resolve_action({"action":"click","target":t["id"]},[t],BOX)
        o=label()
        self.assertTrue(s.resolve_action({"action":"scroll","target":o["id"],"amount":-480},[o],BOX)["manual_only"])
    def test_same_container_direction_required(self):
        a,b=container(10),container(40)
        self.assertTrue(s.scroll_progress(a,[b],-480))
        self.assertFalse(s.scroll_progress(a,[b],480))
        self.assertFalse(s.scroll_progress(a,[container(40,ident=8)],-480))
        self.assertFalse(s.scroll_progress(a,[container(10)],-480))
        self.assertNotEqual(v.state_key([a]),v.state_key([b]))
        off={"id":"U2","source":"uia","role":"ToggleButton","rect":(20,20,40,40),"text":"","toggle_state":"Off","runtime_id":[1,2]}
        self.assertNotEqual(v.state_key([off]),v.state_key([dict(off,toggle_state="On")]))
    def test_session_rejects_dynamic_content_not_scroll_movement(self):
        a=container(0);sess=v.Session("查找详情","fixture",now=lambda:0)
        state=sess.state([a,label("original")],"")
        plan=v.seek_navigation(sess.goal,[a],sess)
        action=v.action_policy(plan,[a],BOX,sess.goal)
        sess.record(action)
        for title in ["animated A","animated B"]:
            sess.state([a,label(title)],"pixel changed",settle=True)
            self.assertTrue(sess.observation_pending)
        sess.state([a,label("animated C")],"pixel changed",settle=True)
        self.assertFalse(sess.trace[-1]["changed"])
        self.assertIsNone(v.seek_navigation(sess.goal,[a],sess))
        self.assertFalse(sess.can_attempt(action))
    def test_bounded_seek_progress_and_visible_target(self):
        goal="查找详情";sess=v.Session(goal,"fixture",now=lambda:0)
        a=container(0)
        for page in (0,15,30,45,60,75):
            a=container(page);sess.state([a],"")
            plan=v.seek_navigation(goal,[a],sess)
            self.assertEqual(plan["amount"],-480)
            action=v.action_policy(plan,[a],BOX,goal);self.assertTrue(sess.can_attempt(action))
            sess.record(action);sess.state([container(page+15)],"")
            self.assertTrue(sess.trace[-1]["changed"])
        self.assertIsNone(v.seek_navigation(goal,[container(90)],sess))
        self.assertFalse(sess.can_attempt(v.action_policy({"action":"scroll","target":"U1","amount":-480},[container(90)],BOX,goal)))
        sess=v.Session(goal,"fixture",now=lambda:0);sess.state([a],"")
        self.assertIsNone(v.seek_navigation(goal,[a,container(30,ident=99)],sess))
        # Direct target visible; no needless scroll or guessed alternative.
        t=label("详情")
        self.assertIsNone(v.seek_navigation(goal,[a,t],sess))
        self.assertIsNotNone(v.located_readonly(goal,[a,t]))
        self.assertIsNotNone(v.fresh_located(goal,[a,t],[a,dict(t,id="O9")]))
        self.assertIsNone(v.fresh_located(goal,[a,t],[a,dict(t,id="O9",rect=(400,50,520,90))]))
        other=label("详情","O3",(400,400,500,450))
        self.assertIsNone(v.located_readonly(goal,[a,t,other]))
        with self.assertRaises(ValueError):v.action_policy({"action":"click","target":t["id"]},[a,t],BOX,goal)
    def test_literal_click_after_search_is_unique_and_once(self):
        goal="点击详情";sess=v.Session(goal,"fixture",now=lambda:0);c=container(0);t=label("详情")
        sess.state([c],"")
        action=v.action_policy(v.seek_navigation(goal,[c],sess),[c],BOX,goal);sess.record(action)
        c2=container(20);sess.state([c2,t],"native movement")
        plan=v.literal_click(goal,[c2,t],sess)
        self.assertEqual(plan["target"],t["id"])
        self.assertIsNone(v.literal_click(goal,[c2,t,label("详情","O3",(300,50,420,100))],sess))
        action=v.action_policy(plan,[c2,t],BOX,goal);sess.record(action)
        sess.state([c2,t],"click result")
        self.assertIsNone(v.literal_click(goal,[c2,t],sess))
    def test_direction_boundary_and_guarded_seek(self):
        goal="向上滚动查找详情";sess=v.Session(goal,"fixture",now=lambda:0)
        self.assertIsNone(v.seek_navigation(goal,[container(0)],sess))
        t=container(90);sess.state([t],"")
        plan=v.seek_navigation(goal,[t],sess);self.assertEqual(plan["amount"],480)
        self.assertIsNone(v.seek_intent("点击详情，然后提交"))
        self.assertIsNone(v.seek_intent("点击付款"))
        a=label("Next")
        self.assertTrue(v.action_policy({"action":"click","target":a["id"]},[a],BOX,"点击详情")["manual_only"])
if __name__=="__main__":unittest.main()
