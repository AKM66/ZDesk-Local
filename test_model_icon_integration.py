"""Synthetic app-path tests for safe fast JSON and nonstandard visual previews."""
import base64,io,json,unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
import agent
import visual_agent as visual
import screen_local as screen

def response(content,reason="stop"):
    return io.BytesIO(json.dumps({"message":{"content":content},"done_reason":reason}).encode())

class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.rows=[{"id":"U1","source":"uia","role":"Button","text":"Help","rect":(10,10,50,50),"focused":False}]
    def test_short_json_limit_retries_same_model_with_full_budget(self):
        replies=[response('{"action":"click"',reason="length"),response(json.dumps({"action":"click","target":"U1","reason":"exact match"}))]
        payloads=[]
        def send(req,timeout):
            payloads.append(json.loads(req.data));return replies.pop(0)
        with patch("agent.model_local.choose_model",return_value="qwen3.5:4b-q4_K_M"),patch("agent.model_local.cpu_required",return_value=True),patch("agent.urlopen",side_effect=send):
            result=agent.ask_model("Open Help.",(100,100),targets=self.rows,fallback=False)
        self.assertEqual(result["target"],"U1");self.assertEqual([p["options"]["num_predict"] for p in payloads],[128,256])
        self.assertEqual({p["model"] for p in payloads},{"qwen3.5:4b-q4_K_M"})
        self.assertEqual(payloads[0]["format"],payloads[1]["format"])
    def test_repeated_bad_json_cannot_be_dispatched(self):
        with patch("agent.urlopen",side_effect=[response('{"action":"click"}'),response('{"action":"click","target":"invented","reason":"wrong"}')]) as url:
            with self.assertRaises(ValueError):agent.ask_model("Open Help.",(100,100),targets=self.rows,fallback=False)
        self.assertEqual(url.call_count,2)
    def test_cancelled_planner_never_reserves_runtime_or_invokes_model(self):
        with patch("agent.urlopen") as url,patch("agent.model_local.choose_model") as model:
            result=agent.ask_model("Open Help.",(100,100),targets=self.rows,cancelled=lambda:True)
        self.assertEqual(result["action"],"error");model.assert_not_called();url.assert_not_called()
    def test_compound_budget_refuses_oversize_without_model_or_partial_commands(self):
        with patch("agent.urlopen") as url:
            with self.assertRaises(ValueError):agent.ask_compound_segments("原文"*900,source="文件"*900)
        url.assert_not_called()
    def test_marked_icon_contact_sheet_uses_real_ids_and_manual_preview(self):
        img=Image.new("RGB",(1920,1080),"#303944");d=ImageDraw.Draw(img)
        d.ellipse((375,42,399,66),outline="#8492a0",width=3)
        d.line((398,65,409,76),fill="#8492a0",width=3)
        d.line((81,50,107,50),fill="#8999a9",width=2);d.line((94,37,94,63),fill="#8999a9",width=2)
        box=(0,0,*img.size)
        encoded,regions=visual.mark_regions(img,box,[],limit=8)
        self.assertTrue(any(t["rect"][0]<=390<=t["rect"][2] and t["rect"][1]<=54<=t["rect"][3] for t in regions))
        sheet=Image.open(io.BytesIO(base64.b64decode(encoded)))
        self.assertLessEqual(max(sheet.size),960)
        rows=visual.region_evidence(regions)
        self.assertEqual({r["id"] for r in rows},{r["id"] for r in regions})
        self.assertTrue(all(r["preview_only"] and r["source"]=="region" for r in rows))
        chosen=regions[0]
        action=visual.action_policy({"action":"click","target":chosen["id"],"reason":"icon preview"},regions,box,"click icon",True)
        self.assertTrue(action["manual_only"]);self.assertFalse(visual.completion_proof(rows[0]))
        with self.assertRaises(ValueError):visual.action_policy({"action":"click","target":"V99","x":500,"y":500},regions,box,"click icon",True)

if __name__=="__main__":unittest.main()
