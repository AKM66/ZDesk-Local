"""Local screen grounding and safety tests, all synthetic observations."""
import base64,io,json
import unittest
from unittest.mock import Mock,patch
from PIL import Image,ImageDraw
import screen_local as s
import visual_agent as v

BOX=(0,0,800,600)

def target(identity,label,rect=(20,20,120,60),source="uia",role="Button",**extra):
    return dict(id=identity,text=label,rect=rect,source=source,role=role,focused=False,editable=False,**extra)

class VisionGrounding(unittest.TestCase):
    def test_native_named_tooltip_is_revalidated_at_dispatch(self):
        item={"text":"Search","native_name":"","label_origin":"help","native_role":"Button",
              "process_id":123,"automation_id":"SearchToolButton","role":"Button","rect":[20,20,60,60],
              "runtime_id":[1,2],"invokable":True}
        t=s.make_targets({"uia":[item]},BOX)[0]
        self.assertEqual(t["native_name"],""); self.assertEqual(t["label_origin"],"help")
        self.assertEqual(t["process_id"],123)
        with patch.object(s,"helper_command",return_value=["helper"]),patch("screen_local.subprocess.run",return_value=Mock(returncode=0,stdout='{"ok":true}')) as run:
            self.assertTrue(s.invoke_native(123,t))
            payload=json.loads(run.call_args.kwargs["input"])
            self.assertEqual(payload["invoke"]["native_name"],"")
            self.assertEqual(payload["invoke"]["process_id"],123)
            self.assertEqual(payload["invoke"]["automation_id"],"SearchToolButton")
            self.assertEqual(payload["invoke"]["native_role"],"Button")
        result={"action":"click","target":t["id"],"reason":"navigation"}
        self.assertFalse(v.action_policy(result,[t],BOX,"click Search").get("manual_only",False))
        self.assertTrue(v.action_policy(result,[t],BOX,"navigate to reports")["manual_only"])
    def test_unlabelled_native_and_shape_previews_only(self):
        t=s.make_targets({"uia":[{"text":"","native_name":"","label_origin":"unlabeled","role":"Button","rect":[100,100,145,145],"runtime_id":[2,3],"invokable":True}]},BOX)[0]
        self.assertEqual(t["text"],"")
        self.assertTrue(v.action_policy({"action":"click","target":t["id"],"reason":"maybe icon"},[t],BOX,"click plus",True)["manual_only"])
        im=Image.new("RGB",(800,600),"#18253e");d=ImageDraw.Draw(im)
        d.rectangle((100,100,144,144),fill="#34506d");d.rectangle((110,119,135,124),fill="white");d.rectangle((120,109,125,134),fill="white")
        d.rectangle((650,100,694,144),fill="#34506d");d.ellipse((660,110,684,134),outline="white",width=4)
        _,regions=v.mark_regions(im,BOX,[t])
        self.assertTrue(any(r["region_origin"]=="native" for r in regions))
        self.assertTrue(any(r["rect"][0]<672<r["rect"][2] for r in regions))
        self.assertTrue(all(v.action_policy({"action":"click","target":r["id"],"reason":"icon"},regions,BOX,"click plus",True)["manual_only"] for r in regions))
        guessed=s.resolve_action({"action":"click","x":200,"y":200},[],BOX,vision=True)
        self.assertTrue(guessed["manual_only"]);self.assertTrue(guessed["unverified_coordinates"])
    def test_clipping_and_distinct_native_identity(self):
        a={"text":"Next","role":"Button","rect":[-20,20,50,60],"runtime_id":[1,2],"invokable":True}
        clipped=s.make_targets({"uia":[a]},BOX)[0]
        self.assertTrue(clipped["clipped"])
        self.assertTrue(s.resolve_action({"action":"click","target":clipped["id"]},[clipped],BOX)["manual_only"])
        with self.assertRaises(s.StaleControl):s.invoke_native(1,clipped)
        a=target("U1","Next",automation_id="A",process_id=10)
        b=target("U2","Next",automation_id="B",process_id=10)
        self.assertIsNone(s.unique_observed_control([a,b]))
    def test_compact_payload_preserves_distinct_duplicate_labels(self):
        a=target("U1","Next",runtime_id=[1,2],invokable=True)
        b=target("U2","Next",(400,300,490,340),runtime_id=[1,3],invokable=True)
        c=target("O3","Next",(30,31,70,47),"ocr","word")
        ids={x["id"] for x in v.visible([a,b,c],"choose next")}
        self.assertEqual(ids,{"U1","U2"})
        self.assertTrue(s.resolve_action({"action":"click","target":"U1"},[a,b,c],BOX)["manual_only"])
    def test_ocr_word_merging_does_not_bridge_lines(self):
        items=[dict(role="word",text="下",rect=[10,10,28,34],line_id=1),
               dict(role="word",text="一",rect=[30,10,48,34],line_id=1),
               dict(role="word",text="步",rect=[50,10,68,34],line_id=2)]
        phrases=[x["text"] for x in s.merge_ocr_cjk(items)]
        self.assertIn("下一",phrases);self.assertNotIn("下一步",phrases)
    def test_native_selection_change_and_conflicting_focused_edits(self):
        a=target("U1","Details",selected=False,runtime_id=[1,2])
        self.assertNotEqual(v.state_key([a]),v.state_key([dict(a,selected=True)]))
        x={"id":"U1","source":"uia","role":"Edit","rect":[10,10,40,40],"focused":True,"editable":True,"runtime_id":[1,2],"value_known":True,"value":""}
        self.assertTrue(s.focused_empty_edit([x]))
        self.assertFalse(s.focused_empty_edit([x,dict(x,id="U2",runtime_id=[1,3],value="existing")]))
    def test_completion_requires_explicit_spatially_stable_proof(self):
        self.assertFalse(v.completion_proof({"label":"Success","role":"line","source":"ocr"}))
        a=target("O1","Practice completed",(20,20,220,55),"ocr","line")
        proof={"id":"O1","label":a["text"],"role":"line","source":"ocr"}
        self.assertIsNone(v.fresh_completion_proof(proof,[a],[dict(a,id="O2",rect=(400,320,600,350))]))
        self.assertIsNotNone(v.fresh_completion_proof(proof,[a],[dict(a,id="O2")]))
    def test_small_glyph_change_invalidates_large_button(self):
        old=Image.new("RGB",(400,200),"black")
        new=old.copy();ImageDraw.Draw(new).rectangle((10,10,28,28),fill="white")
        a={"action":"click","x":50,"y":50,"evidence":{"rect":(0,0,100,100)}}
        self.assertFalse(s.screen_still_matches(old,new,a))
    def test_thin_borderless_icons_at_high_dpi(self):
        im=Image.new("RGB",(2560,1440),"#1f2937");d=ImageDraw.Draw(im)
        d.rectangle((0,0,2560,90),fill="#243447")
        d.line((96,20,96,58),fill="#e9f0ff",width=3);d.line((77,39,115,39),fill="#e9f0ff",width=3)
        d.ellipse((420,19,454,53),outline="#baf8cf",width=3);d.line((449,48,463,62),fill="#baf8cf",width=3)
        d.rectangle((1770,1335,1808,1373),outline="#e7c477",width=3);d.line((1778,1354,1800,1354),fill="#e7c477",width=3)
        rects=s.glyph_regions(im)
        for x,y in ((96,39),(440,40),(1789,1354)):
            self.assertTrue(any(a<=x<=c and b<=y<=d for a,b,c,d in rects))
        box=(0,0,*im.size);encoded,regions=v.mark_regions(im,box,[],limit=12)
        enlarged=Image.open(io.BytesIO(base64.b64decode(encoded)))
        self.assertGreater(enlarged.height,540)  # actual context map plus detail tiles
        self.assertLessEqual(max(enlarged.size),960)
        for x,y in ((96,39),(440,40),(1789,1354)):
            self.assertTrue(any(r["rect"][0]<=x<=r["rect"][2] and r["rect"][1]<=y<=r["rect"][3] for r in regions))
        for r in regions:
            self.assertTrue(v.action_policy({"action":"click","target":r["id"]},regions,box,"click icon",True)["manual_only"])
    def test_visual_policy_rejects_invented_coordinates(self):
        with self.assertRaisesRegex(ValueError,"实际目标区域"):
            v.action_policy({"action":"click","x":500,"y":500},[],BOX,"click icon",True)
        self.assertNotIn("x",v.schema([],vision=True)["properties"])
        self.assertNotIn("y",v.schema([],vision=True)["properties"])
    def test_anonymous_icon_context_must_not_change(self):
        old=Image.new("RGB",(500,300),"black")
        d=ImageDraw.Draw(old);d.ellipse((200,100,230,130),outline="white",width=3)
        action={"action":"click","x":215,"y":115,"evidence":{"source":"region","rect":(195,95,235,135)}}
        near=old.copy();ImageDraw.Draw(near).rectangle((155,95,185,135),fill="white")
        self.assertFalse(s.screen_still_matches(old,near,action))
        distant=old.copy();ImageDraw.Draw(distant).rectangle((400,225,470,280),fill="white")
        self.assertTrue(s.screen_still_matches(old,distant,action))
    def test_tile_ocr_overlap_and_cut_boundary_filter(self):
        im=Image.new("RGB",(800,600),"black")
        tiles=s.ocr_tiles(im.size)
        self.assertEqual(len(tiles),4)
        self.assertTrue(all(a<=400<=c and b<=300<=d for a,b,c,d in tiles))
        chunk={"ocr":[{"text":"edge","role":"word","rect":[0,0,60,30],"line_id":1}]}
        with patch.object(s,"candidate_regions",return_value=[]),patch.object(s,"probe",return_value=chunk) as probe:
            rows=s.region_ocr(im)
            self.assertEqual(probe.call_count,4)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["rect"],[0,0,30,15])
    def test_accessibility_associated_label_is_preview_only(self):
        t=s.make_targets({"uia":[{"text":"Play","label_origin":"labeled_by","native_name":"","role":"Button",
                                  "class_name":"CustomPlay","rect":[100,100,140,140],"runtime_id":[1,2],"invokable":True}]},BOX)[0]
        self.assertEqual(t["label_origin"],"labeled_by")
        self.assertEqual(t["class_name"],"CustomPlay")
        self.assertTrue(v.action_policy({"action":"click","target":t["id"]},[t],BOX,"click Play")["manual_only"])
        self.assertEqual(v.visible([t],"click Play")[0]["label_source"],"associated_label")
if __name__=="__main__":unittest.main()
