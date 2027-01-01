"""Pure read-only WeChat recognition fixtures, no actual app interaction."""
import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageFont
import wechat_ui_local as w

BOX=(647,325,1912,1114)
FRAME=Image.new("RGB",(2000,1200),"#f5f5f5")
def row(text,rect):
    return dict(text=w.normalize(text),rect=rect,role="line")
def header():
    return dict(text="测试联系人(测试别名)",full_title="测试联系人(测试别名)",rect=(1102,355,1250,372),ocr_verified=True)
def send():
    return dict(text="发送(s)",rect=(1759,1060,1826,1082),ocr_verified=True)

class WechatEvidence(unittest.TestCase):
    def test_search_and_query_exact_dual(self):
        search=row("搜 索",(782,373,817,390))
        with patch.object(w,"_dual",return_value=[[search],[search]]):
            self.assertEqual(w.observe_search_placeholder(FRAME,BOX)["text"],"搜索")
        with patch.object(w,"_dual",return_value=[[search],[]]):
            self.assertIsNone(w.observe_search_placeholder(FRAME,BOX))
        query=row("测试联系人",(790,371,890,391))
        with patch.object(w,"_dual",return_value=[[query],[query]]):
            self.assertIsNotNone(w.observe_query(FRAME,BOX,"测试联系人"))
            self.assertIsNone(w.observe_query(FRAME,BOX,"测试"))
        with patch.object(w,"_dual",return_value=[[query],[row("测试联络人",query["rect"])]]):
            self.assertIsNone(w.observe_query(FRAME,BOX,"测试联系人"))
    def test_active_search_requires_actual_clear_and_blank(self):
        frame=FRAME.copy();d=ImageDraw.Draw(frame)
        placeholder=dict(text="搜索",rect=(782,373,817,390),ocr_verified=True)
        d.rectangle((740,354,1030,403),fill="white")
        d.line((994,377,1004,387),fill="#606060",width=2)
        d.line((994,387,1004,377),fill="#606060",width=2)
        with patch.object(w,"_dual",return_value=[[],[]]):
            active=w.observe_search_active(frame,BOX,placeholder)
            self.assertIsNotNone(active)
            self.assertTrue(active["empty"])
        with patch.object(w,"_dual",return_value=[[row("搜索",placeholder["rect"])],[]]):
            self.assertIsNone(w.observe_search_active(frame,BOX,placeholder))
        with patch.object(w,"_dual",return_value=[None,[]]):
            self.assertIsNone(w.observe_search_active(frame,BOX,placeholder))
        d.text((820,377),"typed",fill="black")
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertIsNone(w.observe_search_active(frame,BOX,placeholder))
        d.rectangle((740,354,1030,403),fill="white")
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertIsNone(w.observe_search_active(frame,BOX,placeholder))
    def test_gray_circle_clear_icon_has_actual_inner_cross(self):
        frame=FRAME.copy();d=ImageDraw.Draw(frame)
        placeholder=dict(text="搜索",rect=(782,373,817,390),ocr_verified=True)
        d.rectangle((740,354,1030,403),fill="#eeeeee")
        d.ellipse((966,375,979,388),fill="#b5b5b5")
        d.line((970,379,975,384),fill="#eeeeee",width=1);d.line((970,384,975,379),fill="#eeeeee",width=1)
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertIsNotNone(w.observe_search_active(frame,BOX,placeholder))
        d.ellipse((966,375,979,388),fill="#b5b5b5")
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertIsNone(w.observe_search_active(frame,BOX,placeholder))
    def test_result_truncation_only_not_chat_header(self):
        heading=row("联系人",(743,433,799,450));boundary=row("聊天记录",(743,568,810,585))
        a=row("测试联系人（爱，，",(810,500,985,520))
        b=row("测试联系人（爱…",(810,501,983,520))
        with patch.object(w,"_dual",side_effect=[[[heading,boundary],[heading,boundary]],[[a],[b]]]):
            hit=w.observe_contact(FRAME,BOX,"测试联系人")
            self.assertTrue(hit["truncated_alias"])
            self.assertIsNone(hit["full_title"])
        with patch.object(w,"_dual",return_value=[[a],[a]]):
            self.assertIsNone(w.observe_header(FRAME,BOX,"测试联系人"))
    def test_contact_requires_real_section_unique_full_identity(self):
        heading=row("联系人",(743,433,799,450));boundary=row("聊天记录",(743,568,810,585))
        hit=row("测试联系人（测试别名）",(810,500,985,520))
        other=row("测试联系人（另一别名）",(810,620,985,642))
        with patch.object(w,"_dual",return_value=[[heading,hit,boundary,other],[heading,hit,boundary,other]]):
            result=w.observe_contact(FRAME,BOX,"测试联系人")
            self.assertEqual(result["full_title"],"测试联系人(测试别名)")
            self.assertEqual(result["rect"],hit["rect"])
        duplicate=row("测试联系人（另一个）",(810,535,985,553))
        with patch.object(w,"_dual",return_value=[[heading,hit,duplicate,boundary],[heading,hit,duplicate,boundary]]):
            self.assertIsNone(w.observe_contact(FRAME,BOX,"测试联系人"))
        with patch.object(w,"_dual",return_value=[[heading,boundary,other],[heading,boundary,other]]):
            self.assertIsNone(w.observe_contact(FRAME,BOX,"测试联系人"))
        with patch.object(w,"_dual",return_value=[[heading,hit],[heading,hit]]):
            self.assertIsNone(w.observe_contact(FRAME,BOX,"测试联系人"))
    def test_header_and_send_no_substring_or_extra_alias(self):
        title=row("测试联系人（测试别名）",header()["rect"])
        with patch.object(w,"_dual",return_value=[[title],[title]]):
            self.assertEqual(w.observe_header(FRAME,BOX,"测试联系人")["full_title"],header()["full_title"])
            self.assertIsNone(w.observe_header(FRAME,BOX,"测试"))
        ext=row("测试联系人（测试别名）（追加）",header()["rect"])
        with patch.object(w,"_dual",return_value=[[ext],[ext]]):
            self.assertIsNone(w.observe_header(FRAME,BOX,header()["full_title"]))
        button=row("发送（s）",send()["rect"])
        with patch.object(w,"_dual",return_value=[[button],[button]]):
            self.assertEqual(w.observe_send(FRAME,BOX)["rect"],send()["rect"])
    def test_title_same_text_shifted_ocr_geometry_rechecks_two_real_scales(self):
        primary1=row("某某联系人",(1102,369,1264,404));primary2=row("某某联系人",(1102,348,1263,378))
        fallback1=row("某某联系人",(1102,348,1263,378));fallback2=row("某某联系人",(1101,345,1263,377))
        with patch.object(w,"_dual",side_effect=[[[primary1],[primary2]],[[fallback1],[fallback2]]]):
            self.assertEqual(w.observe_header(FRAME,BOX,"某某联系人")["text"],"某某联系人")
        with patch.object(w,"_dual",return_value=[[primary1],[row("其他联系人",primary2["rect"])]]):
            self.assertIsNone(w.observe_header(FRAME,BOX,"某某联系人"))
    def test_composer_blank_caret_and_nonempty(self):
        frame=FRAME.copy()
        composer=w.composer_region(frame,BOX,header(),send())
        self.assertTrue(composer["uniform_patch"])
        x,y=composer["point"]
        self.assertTrue(composer["rect"][0]<x<composer["rect"][2])
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertIsNotNone(w.observe_empty(frame,BOX,composer))
            self.assertIsNone(w.observe_caret(frame,BOX,composer))
            d=ImageDraw.Draw(frame);d.line((1100,970,1100,991),fill="black",width=1)
            self.assertIsNotNone(w.observe_caret(frame,BOX,composer))
            d.text((1115,980),"draft",fill="black")
            self.assertIsNone(w.observe_empty(frame,BOX,composer))
        with patch.object(w,"_dual",return_value=[None,[]]):
            self.assertIsNone(w.observe_empty(FRAME,BOX,composer))
    def test_draft_requires_exact_two_reads_no_punctuation_trim(self):
        composer=w.composer_region(FRAME,BOX,header(),send())
        a=row("你好。",(1105,970,1155,990))
        with patch.object(w,"_dual",return_value=[[a],[a]]):
            self.assertIsNotNone(w.observe_draft(FRAME,BOX,composer,"你好。"))
            self.assertIsNone(w.observe_draft(FRAME,BOX,composer,"你好"))
        b=row("你好。\\",(1105,970,1160,990))
        with patch.object(w,"_dual",return_value=[[a],[b]]):
            self.assertIsNone(w.observe_draft(FRAME,BOX,composer,"你好。"))
    def test_bubble_direction_requires_actual_color_and_alignment(self):
        frame=FRAME.copy();d=ImageDraw.Draw(frame)
        # Real visually distinct bubbles in the anchored conversation region.
        d.rounded_rectangle((1110,475,1240,525),8,fill="#ffffff")
        d.text((1130,490),"incoming",fill="black")
        d.rounded_rectangle((1710,570,1855,620),8,fill="#95ec69")
        d.text((1730,585),"outgoing",fill="black")
        incoming=row("incoming",(1128,488,1192,507));outgoing=row("outgoing",(1728,583,1794,602))
        composer=w.composer_region(frame,BOX,header(),send())
        with patch.object(w,"_dual",return_value=[[incoming,outgoing],[incoming,outgoing]]):
            rows=w.chat_rows(frame,BOX,header(),composer)
        self.assertEqual([x["direction"] for x in rows],["incoming","outgoing"])
        self.assertTrue(all(x["signature"] and x["content_key"] for x in rows))
        with patch.object(w,"_dual",return_value=[[incoming,outgoing],[incoming]]):
            rows=w.chat_rows(frame,BOX,header(),composer)
        self.assertIsNone(rows)
        broken=row("测试亻尔好",incoming["rect"])
        with patch.object(w,"_dual",return_value=[[broken],[broken]]):
            self.assertIsNone(w.chat_rows(frame,BOX,header(),composer))
        with patch.object(w,"_dual",side_effect=[[[incoming],[incoming]],[[row("different",incoming["rect"])],[row("different",incoming["rect"])]]]):
            self.assertIsNone(w.chat_rows(frame,BOX,header(),composer))
        # Plain background at same OCR location is not an incoming message.
        with patch.object(w,"_dual",return_value=[[incoming],[incoming]]):
            self.assertIsNone(w.chat_rows(FRAME,BOX,header(),composer))
        with patch.object(w,"_dual",return_value=[[],[]]):
            self.assertEqual(w.chat_rows(FRAME,BOX,header(),composer),[])
    def test_ocr_failure_not_empty_and_window_guard(self):
        with patch("wechat_ui_local.screen.probe",side_effect=RuntimeError("fixture")):
            self.assertIsNone(w._read(FRAME,(700,350,900,420)))
        self.assertIsNone(w.observe_search_placeholder(FRAME,(0,0,200,100)))
        self.assertEqual(w.normalize("你好 , 今天怎么样 ?"),"你好,今天怎么样?")
        self.assertEqual(w.normalize("hello, world!"),"hello, world!")
class IndependentReceiptTests(unittest.TestCase):
    def frames(self):
        before=FRAME.copy();d=ImageDraw.Draw(before)
        # Unrelated older unreadable bubbles remain visible.
        d.rounded_rectangle((1110,475,1240,525),8,fill="#ffffff")
        d.text((1130,490),"old",fill="black")
        d.rounded_rectangle((1710,570,1855,620),8,fill="#95ec69")
        d.text((1730,585),"old outgoing",fill="black")
        after=before.copy();draw=ImageDraw.Draw(after)
        draw.rounded_rectangle((1675,700,1855,750),8,fill="#95ec69")
        draw.text((1690,715),"new outgoing",fill="black")
        reply=after.copy();dr=ImageDraw.Draw(reply)
        dr.rounded_rectangle((1110,780,1255,830),8,fill="#ffffff")
        dr.text((1130,795),"new reply",fill="black")
        return before,after,reply

    def test_visual_occurrence_ignores_old_history_and_position(self):
        before,after,reply=self.frames()
        comp=w.composer_region(before,BOX,header(),send())
        first=w.bubble_shapes(before,BOX,header(),comp,"outgoing")
        second=w.bubble_shapes(after,BOX,header(),comp,"outgoing")
        self.assertEqual(len(first),1);self.assertEqual(len(second),2)
        self.assertIsNotNone(w.new_bubble_shape(first,second))
        self.assertIsNone(w.new_bubble_shape(second,second))
        moved=[dict(first[0],rect=(1710,700,1855,750))]
        self.assertIsNone(w.new_bubble_shape(first,moved))
        self.assertIsNotNone(w.new_bubble_shape(first,[first[0],dict(first[0],rect=(1710,700,1855,750))]))
        new=w.new_bubble_shape(w.bubble_shapes(after,BOX,header(),comp,"incoming"),w.bubble_shapes(reply,BOX,header(),comp,"incoming"))
        self.assertIsNotNone(new)

    def test_sent_receipt_does_not_require_whole_history_ocr(self):
        import wechat_workflow_local as wf
        from types import SimpleNamespace
        from unittest.mock import Mock
        before,after,reply=self.frames();comp=w.composer_region(before,BOX,header(),send())
        parts=(header(),send(),comp)
        class Desk:
            clicks=0
            def observe(self):return SimpleNamespace(frame=after if self.clicks else before,box=BOX,identity=(1,))
            def stop(self):return False
            def click(self,*args):self.clicks+=1
        desk=Desk()
        with patch.object(wf,"_composer",return_value=parts),patch.object(wf,"_draft_composer",return_value=parts),patch.object(w,"chat_rows",return_value=None),patch.object(w,"observe_empty",return_value=True),patch.object(w,"localized_bubble_text",return_value="new outgoing"):
            clicked,baseline,verified=wf.send_once(desk,"测试联系人","测试联系人","new outgoing",{"verified":True},lambda *args:True,lambda _:None)
        self.assertTrue(clicked);self.assertTrue(verified);self.assertEqual(desk.clicks,1)
        self.assertIsNotNone(baseline["incoming"])
        replydesk=Mock();replydesk.stop.return_value=False;replydesk.observe.return_value=SimpleNamespace(frame=reply,box=BOX,identity=(1,))
        with patch.object(wf,"_composer",return_value=parts),patch.object(w,"localized_bubble_text",return_value="new reply"):
            text=wf.wait_reply(replydesk,"测试联系人","测试联系人",baseline,lambda _:None,timeout=2,sleep=lambda _:None)
        self.assertEqual(text,"new reply")
        # Same old pixels cannot satisfy a second dispatch receipt.
        desk=Desk()
        old_observe=desk.observe
        desk.observe=lambda:SimpleNamespace(frame=before,box=BOX,identity=(1,))
        with patch.object(wf,"_composer",return_value=parts),patch.object(wf,"_draft_composer",return_value=parts),patch.object(w,"chat_rows",return_value=None),patch.object(w,"observe_empty",return_value=True),patch.object(w,"localized_bubble_text",return_value="new outgoing"),patch.object(wf.time,"sleep"):
            clicked,_,verified=wf.send_once(desk,"测试联系人","测试联系人","new outgoing",{"verified":True},lambda *args:True,lambda _:None)
        self.assertTrue(clicked);self.assertFalse(verified);self.assertEqual(desk.clicks,1)

if __name__=="__main__":unittest.main()
