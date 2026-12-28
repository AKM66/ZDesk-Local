"""Isolated actual workflow state transitions; no desktop input or send."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import wechat_workflow_local as f
import wechat_message_local as msg
import desktop_control_local as d
import agent

RECT=(20,20,80,60);FULL="Fixture (nickname)";BODY="hello"
class FakeDesktop:
    def __init__(self):
        self.stage="home";self.actions=[];self.sent=[];self.body=None;self.stop_flag=False;self.reject_once=False;self.unknown_send=False
    def stop(self):return self.stop_flag
    def observe(self):return SimpleNamespace(frame=self.stage,box=(0,0,800,600))
    def click(self,obs,rect,note=""):
        if self.reject_once:
            self.reject_once=False;raise d.Reobserve("physical input before dispatch")
        self.actions.append(note)
        if note=="搜索框":self.stage="search"
        elif note=="联系人":self.stage="chat"
        elif note=="空编辑区":self.stage="caret"
        elif note=="发送按钮":
            if self.unknown_send:raise d.PossiblyDispatched("uncertain input")
            self.sent.append(self.body);self.body=None;self.stage="chat"
    def type(self,obs,text):
        self.actions.append("type:"+text)
        if self.stage=="search":self.stage="query"
        elif self.stage=="caret":self.stage="draft";self.body=text
        else:raise AssertionError(self.stage)
    def adapter(self):
        def header(frame,box,expected=None):
            return {"rect":RECT,"text":FULL,"full_title":FULL,"ocr_verified":True} if frame in ("chat","caret","draft") else None
        def rows(frame,box,header,composer):
            out=[{"direction":"outgoing","text":x,"content_key":"out:"+x,"rect":(500,100+i*30,650,125+i*30)} for i,x in enumerate(self.sent)]
            if self.sent:out.append({"direction":"incoming","text":"real reply","content_key":"in:real reply","rect":(100,160,280,185)})
            return out
        return patch.multiple(f.ui,
            observe_search_placeholder=lambda frame,box:{"rect":RECT,"text":"搜索"} if frame=="home" else None,
            observe_search_active=lambda frame,box,p:{"rect":RECT,"empty":True} if frame=="search" else None,
            observe_query=lambda frame,box,expected:{"rect":RECT} if frame=="query" else None,
            observe_contact=lambda frame,box,expected:{"rect":RECT,"text":"Fixture"} if frame=="query" else None,
            observe_header=header,
            observe_send=lambda frame,box:{"rect":RECT,"text":"发送(s)","ocr_verified":True} if frame in ("chat","caret","draft") else None,
            composer_region=lambda *a:{"rect":RECT,"point":(40,40),"uniform_patch":True},
            observe_empty=lambda frame,box,comp:{"empty":True} if frame in ("chat","caret") else None,
            observe_caret=lambda frame,box,comp:{"rect":RECT} if frame=="caret" else None,
            observe_draft=lambda frame,box,comp,expected:{"text":expected} if frame=="draft" and self.body==expected else None,
            chat_rows=rows)

class WorkflowTests(unittest.TestCase):
    def test_missing_text_actually_opens_contact_not_sends(self):
        desktop=FakeDesktop()
        with desktop.adapter(),patch("wechat_workflow_local.time.sleep"):
            result=f.run(desktop,msg.Request("Fixture",None,True),lambda *a:None,lambda *a:False,lambda s:None)
        self.assertEqual(result.outcome,"awaiting_input")
        self.assertEqual(desktop.actions,["搜索框","type:Fixture","联系人"])
        self.assertEqual(desktop.sent,[])
    def test_two_rounds_only_new_actual_reply_and_two_confirmations(self):
        desktop=FakeDesktop();calls=[];approvals=[]
        def generate(incoming,previous):
            calls.append((incoming,previous));return BODY if incoming is None else "reply to observed"
        def approve(full,body,receipt):
            approvals.append((full,body));return True
        with desktop.adapter(),patch("wechat_workflow_local.time.sleep"):
            # Fake the wait clock/loop to avoid real waiting; actual new rows
            # are still compared in the production helper.
            result=f.run(desktop,msg.Request("Fixture",None,True,"",True,2),generate,approve,lambda s:None)
        self.assertEqual(result.outcome,"verified",result);self.assertEqual(result.sent,2)
        self.assertEqual(calls,[(None,None),("real reply",BODY)])
        self.assertEqual(approvals,[(FULL,BODY),(FULL,"reply to observed")])
        self.assertEqual(desktop.actions.count("发送按钮"),2)
    def test_decline_preserves_draft_without_dispatch(self):
        desktop=FakeDesktop()
        with desktop.adapter(),patch("wechat_workflow_local.time.sleep"):
            result=f.run(desktop,msg.Request("Fixture",BODY,True),lambda *a:None,lambda *a:False,lambda s:None)
        self.assertEqual(result.outcome,"draft_ready");self.assertEqual(desktop.sent,[]);self.assertEqual(desktop.stage,"draft")
        self.assertNotIn("发送按钮",desktop.actions)
    def test_pre_dispatch_reobserve_and_unknown_send_never_replayed(self):
        desktop=FakeDesktop();desktop.reject_once=True;desktop.unknown_send=True
        with desktop.adapter(),patch("wechat_workflow_local.time.sleep"):
            result=f.run(desktop,msg.Request("Fixture",BODY,True),lambda *a:None,lambda *a:True,lambda s:None)
        self.assertEqual(result.outcome,"unverified");self.assertEqual(desktop.actions.count("搜索框"),1);self.assertEqual(desktop.actions.count("发送按钮"),1)
    def test_exclude_old_or_wrong_direction_reply(self):
        prev={"direction":"incoming","text":"old","content_key":"key","rect":RECT}
        self.assertIsNone(f._new_row([prev],[prev],"incoming"))
        self.assertIsNone(f._new_row([dict(prev,direction="outgoing")],[],"incoming"))
    def test_literal_vs_delegated_body(self):
        p=msg.pending(msg.parse("打开微信，给测试联系人发条消息"))
        x=msg.reply(p,"随便发，替我聊几句");self.assertTrue(x.generate);self.assertEqual(x.rounds,3);self.assertIsNone(x.body)
        explicit=msg.reply(p,"消息内容：随便发，替我聊几句");self.assertFalse(explicit.generate);self.assertEqual(explicit.body,"随便发，替我聊几句")
    def test_user_review_visual_fence_only_allows_blinking_caret(self):
        from PIL import Image,ImageDraw
        a=Image.new("RGB",(220,100),"#f7f7f7");ImageDraw.Draw(a).text((15,20),"Draft",fill="black")
        b=a.copy();ImageDraw.Draw(b).line((60,17,60,44),fill="black",width=1)
        self.assertTrue(f._visual_unchanged(a,b))
        c=a.copy();ImageDraw.Draw(c).rectangle((28,22,37,34),fill="black")
        self.assertFalse(f._visual_unchanged(a,c))
        self.assertFalse(f._visual_unchanged(a,a.resize((100,100))))
    def test_fast_caret_fresh_pixels_identity_and_blink(self):
        from PIL import Image,ImageDraw
        from types import SimpleNamespace
        blank=Image.new("RGB",(800,600),"white")
        active=blank.copy();ImageDraw.Draw(active).line((40,100,40,130),fill="black")
        parts=({"rect":(20,20,90,45)},{"rect":(600,530,690,560)},{"caret_rect":(30,80,80,150)})
        def capture(frame,version=1):return SimpleNamespace(frame=frame,box=(0,0,800,600),hwnd=3,version=version,identity=(3,"wechat"))
        origin=capture(blank);fresh=capture(active)
        self.assertTrue(f._same_editor_context(origin,fresh,parts))
        self.assertFalse(f._same_editor_context(origin,capture(active,2),parts))
        altered=active.copy();ImageDraw.Draw(altered).rectangle((20,20,89,44),fill="black")
        self.assertFalse(f._same_editor_context(origin,capture(altered),parts))
        desk=SimpleNamespace(stop=lambda:False,observe=iter([origin,fresh]).__next__)
        with patch.object(f.ui,"observe_caret",return_value={"empty":True}),patch.object(f.time,"sleep"):
            self.assertIs(f._fast_caret(desk,origin,parts),fresh)
    def test_fast_caret_rejects_changed_foreground_version(self):
        from PIL import Image
        frame=Image.new("RGB",(800,600),"white")
        before=SimpleNamespace(frame=frame,box=(0,0,800,600),hwnd=3,version=1,identity=(3,"wechat"))
        after=SimpleNamespace(frame=frame,box=(0,0,800,600),hwnd=3,version=2,identity=(3,"wechat"))
        desk=SimpleNamespace(stop=lambda:False,observe=lambda:after)
        with patch.object(f.ui,"observe_caret") as verify:
            self.assertIsNone(f._fast_caret(desk,before,({"rect":RECT},{"rect":RECT},{"caret_rect":RECT})))
            verify.assert_not_called()
    def test_taskbar_uses_unique_exact_single_running_button(self):
        a={"role":"Button","text":"微信 - 1 个运行窗口 已固定","rect":RECT,"invokable":True}
        self.assertIs(d.taskbar_match([a],["微信"]),a)
        self.assertIsNone(d.taskbar_match([a,a],["微信"]))
        self.assertIsNone(d.taskbar_match([dict(a,text="微信 - 2 个运行窗口")],["微信"]))
        self.assertIsNone(d.taskbar_match([dict(a,text="微信助手 - 1 个运行窗口")],["微信"]))

if __name__=="__main__":unittest.main()
