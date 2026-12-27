import tempfile, unittest, base64, re
from pathlib import Path
from unittest.mock import MagicMock,patch
import agent, app_catalog, compose_local, mission_local as mission, public_web as web, visual_agent as v, screen_local as screen, office_local

class WebTests(unittest.TestCase):
    def test_no_account_no_local(self):
        for url in ("https://chat.deepseek.com/","https://chatgpt.com/","http://127.0.0.1/x","http://192.168.1.1","https://example.com/login","https://example.com/api/x","https://example.com/?token=abc","https://example.com:8080"):
            with self.assertRaises(web.WebError,msg=url):web.clean_url(url)
        self.assertEqual(web.clean_url("https://example.com/"),"https://example.com/")
        with self.assertRaises(web.WebError):web.public_addresses("x.com",443,resolve=lambda *a,**k:[(2,1,6,"",("10.0.0.1",443))])
    def test_anonymous_content_and_redirect(self):
        document=b"<html><head><title>Example</title></head><body><p>This is a sufficiently long public documentation paragraph.</p><script>secret hidden</script></body></html>"
        get=MagicMock(return_value=(200,{"content-type":"text/html; charset=utf-8"},document))
        page=web.fetch("https://example.com",get=get)
        self.assertEqual(page["title"],"Example");self.assertNotIn("secret hidden",page["text"])
        get.assert_called_once()
        redirect=MagicMock(return_value=(302,{"location":"https://chat.deepseek.com/"},b""))
        with self.assertRaises(web.WebError):web.fetch("https://example.com",get=redirect)
        redirect.assert_called_once()
    def test_explicit_public_search_links(self):
        url="https://docs.python.org/3/"
        value="a1"+base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        provider=lambda *a:{"url":"https://www.bing.com/search?q=python","links":[("/ck/a?u="+value,"Python Documentation official"),("https://chat.deepseek.com/","AI result not allowed")]}
        # relative wrapper may be the returned search host; never call it.
        links=web.search_public("Python documentation",fetcher=provider)
        self.assertEqual(links,[(url,"Python Documentation official")])
class MissionTests(unittest.TestCase):
    def test_original_example_missing_topic(self):
        with self.assertRaises(compose_local.ComposeError):mission.compile_request("打开WPS，帮我写一篇文章500字，需要辅助自己打开deepseek网页版问")
    def test_original_example_zero_ai(self):
        p=mission.compile_request("打开WPS然后帮我写一篇关于STM32的500字文章，需要辅助自己打开deepseek网页版问")
        self.assertEqual(p.article.topic,"STM32");self.assertTrue(p.ai_avoided)
        self.assertEqual([s.kind for s in p.steps],["compose_document","open_document"])
        self.assertEqual(agent.unified_route(p.user_goal),"action")
    def test_sources_then_doc_then_open(self):
        with tempfile.TemporaryDirectory() as d:
            p=mission.compile_request("打开WPS，写一篇关于示例域名的100字文章，参考 https://example.com",default_root=Path(d))
            fetch=MagicMock(return_value={"title":"Public source","text":"A public example page containing actual documentation text.","url":"https://example.com/"})
            text="示例域名可以用于软件教学和测试。"+"合理的测试数据有助于验证软件功能和流程。"*5
            opener=MagicMock(return_value="open dispatched")
            gen=MagicMock(return_value=text)
            result=mission.run(p,gen,opener,lambda *a:None,fetcher=fetch)
            self.assertTrue(result["artifact"]["verified"])
            self.assertEqual(result["sources"][0]["url"],"https://example.com/")
            fetch.assert_called_once();opener.assert_called_once()
            self.assertIn("actual documentation",gen.call_args.args[1])
            self.assertEqual(office_local.read_data(result["artifact"]["path"])["text"],text)
    def test_no_source_no_generated_claim(self):
        p=mission.compile_request("总结网页 https://example.com")
        gen=MagicMock()
        with self.assertRaises(web.WebError):mission.run(p,gen,MagicMock(),lambda *a:None,fetcher=MagicMock(side_effect=web.WebError("blocked")))
        gen.assert_not_called()
    def test_paid_ai_must_not_call(self):
        with self.assertRaises(ValueError):mission.compile_request("写一篇关于STM32的500字文章，必须使用DeepSeek网页版辅助")
    def test_ai_query_no_article_blocked(self):
        goal="打开DeepSeek网页版，然后问一下明天天气"
        self.assertEqual(agent.unified_route(goal),"action")
        with self.assertRaises(ValueError):mission.compile_request(goal)
        self.assertTrue(mission.AI_CONTROL.search("AI智能写作"))
        self.assertFalse(mission.AI_CONTROL.search("Daily tasks"))
    def test_browser_and_visual_chain(self):
        self.assertEqual(agent.unified_route("打开WPS，然后双击新建按钮"),"action")
        launch,goal=v.split_launch(v.request("打开WPS，然后双击新建按钮"))
        self.assertEqual(launch[0],"WPS");self.assertEqual(v.input_kind(goal),"double_click")
        self.assertEqual(agent.unified_route("打开GitHub，然后百度搜索 STM32"),"action")
class ExtendedIntegrationTests(unittest.TestCase):
    def t(self,id,label,x):
        return {"id":id,"source":"uia","role":"Button","text":label,"rect":(x,10,x+90,60),"focused":False,"editable":False}
    def test_real_target_double_and_drag(self):
        a,b=self.t("U1","文件",20),self.t("U2","目标",220)
        r=v.action_policy(v.explicit_input("双击文件",[a,b]),[a,b],(0,0,640,480),"双击文件")
        self.assertEqual(r["action"],"double_click");self.assertFalse(r.get("manual_only",False));self.assertEqual(r["x"],65)
        r=v.action_policy(v.explicit_input("拖动文件到目标",[a,b]),[a,b],(0,0,640,480),"拖动文件到目标")
        self.assertEqual(r["to_x"],265);self.assertTrue(r["manual_only"])
        with self.assertRaises(ValueError):screen.resolve_action({"action":"drag","target":"U1","destination":"invented"},[a,b],(0,0,640,480))
    def test_explicit_keys(self):
        r=v.action_policy(v.explicit_input("按下 Ctrl+F",[]),[],(0,0,640,480),"按下 Ctrl+F")
        self.assertEqual(r["keys"],["ctrl","f"])
        with self.assertRaises(ValueError):v.action_policy(v.explicit_input("按下 Win+R",[]),[],(0,0,640,480),"按下 Win+R")
        self.assertEqual(v.explicit_input("按住W键500毫秒",[])["duration_ms"],500)
