import json
import io
import unittest
from unittest.mock import patch
from PIL import Image, ImageDraw
import agent
import screen_local as screen

class LocalTests(unittest.TestCase):
    def test_click(self):
        with patch.object(agent,"USER") as user:
            user.SetCursorPos.return_value=1
            agent.perform({"action":"click","x":10,"y":20},(100,100))
            user.SetCursorPos.assert_called_once_with(10,20)
            self.assertEqual([c.args[0] for c in user.mouse_event.call_args_list],[2,4])
            with self.assertRaises(ValueError):agent.perform({"action":"click","x":100,"y":0},(100,100))
            self.assertEqual(user.SetCursorPos.call_count,1)
    def test_exact_uia_click(self):
        data={"uia":[{"source":"uia","text":"保存","role":"Button","rect":[100,60,180,100]}]}
        ts=screen.make_targets(data,(0,0,640,360))
        r=screen.exact_click("点击保存按钮",ts)
        self.assertEqual(r["target"],ts[0]["id"])
        action=screen.resolve_action(r,ts,(0,0,640,360))
        self.assertEqual((action["x"],action["y"]),(140,80))
        self.assertEqual(screen.exact_click("点击保存按钮",ts,[action])["action"],"done")
        self.assertIsNone(screen.exact_click("点击保存然后退出",ts))
    def test_ocr_crop_offset_and_cjk(self):
        data={"ocr":[{"text":"保","role":"word","rect":[15,18,32,40]},
                     {"text":"存","role":"word","rect":[32,18,50,40]}]}
        ts=screen.make_targets(data,(100,200,500,500))
        r=screen.exact_click("点击保存",ts)
        self.assertIsNotNone(r)
        action=screen.resolve_action(r,ts,(100,200,500,500))
        self.assertEqual((action["x"],action["y"]),(132,229))
    def test_ambiguous_exact_match_is_not_a_click(self):
        ts=screen.make_targets({"uia":[{"text":"保存","role":"Button","rect":[0,0,20,20]},
                                       {"text":"保存","role":"Button","rect":[100,100,140,140]}]},(0,0,200,200))
        self.assertIsNone(screen.exact_click("点击保存",ts))
    def test_model_coordinates_guard(self):
        with self.assertRaises(ValueError):screen.resolve_action({"action":"click","x":824,"y":180},[],(0,0,640,360))
        with self.assertRaises(ValueError):screen.resolve_action({"action":"click","x":0.5,"y":0.5},[],(0,0,640,360),vision=True)
        r=screen.resolve_action({"action":"click","x":500,"y":500},[],(100,200,500,500),vision=True)
        self.assertTrue(r["manual_only"])
        self.assertEqual((r["x"],r["y"]),(300,350))
    def test_stale_target(self):
        old=Image.new("RGB",(200,150),"white")
        new=old.copy()
        a={"action":"click","x":50,"y":50,"evidence":{"rect":(20,20,80,80)}}
        self.assertTrue(screen.screen_still_matches(old,new,a))
        ImageDraw.Draw(new).rectangle((20,20,80,80),fill="black")
        self.assertFalse(screen.screen_still_matches(old,new,a))
    def test_model_text_and_vision(self):
        content=json.dumps({"action":"done","reason":"ok"})
        body=json.dumps({"message":{"content":content},"load_duration":1000000}).encode()
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(body)
            result=agent.ask_model("test",(100,100))
            self.assertEqual(result["action"],"done")
            payload=json.loads(urlopen.call_args.args[0].data)
            self.assertNotIn("images",payload["messages"][0])
            self.assertEqual(payload["keep_alive"],agent.model_local.KEEP_ALIVE)
            self.assertEqual(payload["options"]["num_ctx"],agent.model_local.CONTEXT_SIZE)
            self.assertTrue(urlopen.call_args.args[0].full_url.startswith("http://127.0.0.1:11435/"))
            urlopen.return_value.__enter__.return_value=io.BytesIO(body)
            agent.ask_model("test",(100,100),"YWJj")
            payload=json.loads(urlopen.call_args.args[0].data)
            self.assertEqual(payload["messages"][0]["images"],["YWJj"])
    def test_type_no_focus_requires_confirmation(self):
        self.assertTrue(screen.resolve_action({"action":"type","text":"abc"},[],(0,0,100,100))["manual_only"])

    def test_exact_input_and_english_alias(self):
        a=screen.exact_plan("在当前编辑框输入“hello”，文字出现后停止",[])
        self.assertEqual(a["text"],"hello")
        self.assertEqual(screen.exact_plan("输入“hello”",[],[a])["action"],"done")
        ts=screen.make_targets({"uia":[{"text":"Save","role":"Button","rect":[10,10,80,40]}]},(0,0,100,100))
        self.assertEqual(screen.exact_click("点击保存",ts)["target"],ts[0]["id"])
    def test_target_negation_and_validation(self):
        self.assertFalse(screen.goal_supports_target("保存当前修改，不要取消","Cancel"))
        self.assertTrue(screen.goal_supports_target("Open Help.","Help"))
        self.assertTrue(screen.goal_supports_target("应用修改","Apply changes"))
    def test_simple_schema_requires_target(self):
        ts=[{"id":"U1","source":"uia","role":"Button","text":"Help","rect":(10,10,50,50),"focused":False}]
        body=json.dumps({"message":{"content":json.dumps({"action":"click","target":"U1","reason":"ok"})}}).encode()
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(body)
            result=agent.ask_model("Open Help.",(100,100),targets=ts)
            payload=json.loads(urlopen.call_args.args[0].data)
            self.assertEqual(result["target"],"U1")
            self.assertIn("target",payload["format"]["required"])
            self.assertEqual(payload["format"]["properties"]["target"]["enum"],["U1",""])

if __name__=="__main__":unittest.main()
