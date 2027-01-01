"""General resolution regressions; no real browser, registry writes, or messages."""
import unittest
from unittest.mock import patch
import task_local as t,computer_use_local as e,computer_runtime_local as rt
import wechat_message_local as w,conversation_intent as c,model_local

class GeneralResolution(unittest.TestCase):
    def test_browsers_and_public_sites_are_tools_not_model_guesses(self):
        self.assertEqual(e.scope("打开浏览器").apps,("默认浏览器",))
        self.assertEqual(e.scope("打开edge浏览器").apps,("edge浏览器",))
        self.assertEqual(e.scope("打开抖音网页版").url,"https://www.douyin.com/")
        direct=e.scope("用Edge打开抖音网站")
        self.assertEqual(direct.apps,("Edge",));self.assertEqual(direct.url,"https://www.douyin.com/")
        unknown=e.scope("打开不存在的网站")
        self.assertTrue(unknown.search_only);self.assertTrue(unknown.url.startswith("https://www.bing.com/search?"))
        self.assertIsNone(e.scope("如何打开抖音网站"))
    def test_name_and_generic_category_resolve_real_inventory_id(self):
        rows=[{"Name":"Microsoft Edge","AppID":"MSEdge"},{"Name":"蓝海浏览器","AppID":"BlueOcean"}]
        self.assertEqual(e.app_choices("Edge浏览器",rows,lambda *a:None)["AppID"],"MSEdge")
        self.assertEqual(e.app_choices("蓝海",rows,lambda *a:None)["AppID"],"BlueOcean")
    def test_browser_confirmation_rejects_wrong_host_or_path(self):
        self.assertTrue(rt.Backend._address_matches("www.douyin.com/recommend","https://www.douyin.com/"))
        self.assertFalse(rt.Backend._address_matches("www.douyin.com.example.net","https://www.douyin.com/"))
        self.assertFalse(rt.Backend._address_matches("www.douyin.com/help","https://www.douyin.com/aboutus"))
        self.assertFalse(rt.Backend._address_matches(None,"https://www.example.com/"))
    def test_natural_message_forms_preserve_literal_recipient_and_body(self):
        for text in ("打开微信，给测试联系人发送你好","微信上给测试联系人发消息：你好","微信发消息给测试联系人，内容：你好","跟测试联系人在微信说你好"):
            r=w.parse(text);self.assertEqual(r.recipient,"测试联系人",text);self.assertEqual(r.body,"你好",text)
        for text in ("打开微信，给测试联系人发消息，随便聊几句就行","微信给测试联系人随便聊两句"):
            r=w.parse(text);self.assertTrue(r.generate);self.assertIsNone(r.body)
        self.assertTrue(w.parse("微信发消息").error)
        self.assertIsNone(w.parse("如何在微信给测试联系人发消息"))
        self.assertEqual(w.parse("在微信里给测试联系人发消息：“，你好”").body,"，你好")
    def test_model_intent_does_not_lose_or_invent_recipient(self):
        source="帮我跟测试联系人在微信说你好"
        self.assertEqual(c.interpret(source,{"kind":"message","recipient":"测试联系人","body":"你好"}),("action","在微信给测试联系人发消息：你好"))
        self.assertIsNone(c.interpret(source,{"kind":"message","recipient":"另一个联系人","body":"你好"}))
        self.assertIsNone(c.interpret(source,{"kind":"message","recipient":"测试联系人","body":"我有事"}))
    def test_foreign_model_is_local_and_vision_capable(self):
        self.assertIn("ministral-3:8b",model_local.CANDIDATES)
        self.assertIn("ministral-3:8b",model_local.VISION_MODELS)

if __name__=="__main__":unittest.main()
