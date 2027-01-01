import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from PIL import Image
import agent,agent_core,memory_local,model_local,task_local

class CoreTests(unittest.TestCase):
    def test_grouped_open_and_chain(self):
        chain=agent_core.tool_chain("打开计算器和记事本")
        self.assertEqual([r["app"] for r in chain],["计算器","记事本"])
        chain=agent_core.tool_chain("打开GitHub，然后百度搜索STM32")
        self.assertEqual(len(chain),2)
        self.assertIn("github.com",chain[0]["url"])
        self.assertIn("STM32",chain[1]["url"])
        self.assertIsNone(agent_core.tool_chain("不要打开GitHub"))
        self.assertIsNone(agent_core.tool_chain("打开计算器，然后执行未知脚本"))
    def test_model_plan_authority(self):
        goal="打开计算器，同时打开GitHub"
        self.assertEqual(len(agent_core.validate_model_chain(goal,["打开计算器","打开GitHub"])),2)
        self.assertEqual(len(agent_core.validate_model_chain(goal,["open_app: 计算器","open_app: GitHub"])),2)
        self.assertEqual(len(agent_core.validate_model_chain(goal,["打开计算器","打开 GitHub"])),2)
        self.assertIsNone(agent_core.validate_model_chain(goal,["open_app: 计算器","open_url: https://example.com"]))
        self.assertIsNone(agent_core.validate_model_chain(goal,["打开计算器","打开https://example.com"]))
        self.assertIsNone(agent_core.validate_model_chain(goal,["打开计算器"]))
        self.assertIsNone(agent_core.validate_model_chain("不要打开计算器",["打开计算器"]))
    def test_model_planning_integration(self):
        response={"message":{"content":json.dumps({"commands":["打开计算器","打开GitHub"]},ensure_ascii=False)}}
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(json.dumps(response).encode())
            chain=agent.ask_tool_plan("打开计算器，同时打开GitHub")
            self.assertEqual(len(chain),2)
            self.assertIn("format",json.loads(urlopen.call_args.args[0].data))
    def test_paths_and_read(self):
        self.assertIsNone(agent_core.local_path(r"\\server\share"))
        self.assertIsNone(agent_core.local_path(r"E:\a\..\b"))
        self.assertIsNone(agent_core.local_path(r"E:\test.txt:secret"))
        self.assertIsNone(agent_core.file_request("读取文件 E:/abc.exe"))
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"sample.txt";p.write_text("本地测试编号A7",encoding="utf-8")
            req=agent_core.file_request("读取文件 "+str(p))
            self.assertIn("编号A7",agent_core.run_read_tool(req))
            self.assertEqual(agent_core.run_read_tool(req,lambda:True),"")
            req=agent_core.file_request("列出目录 "+directory)
            self.assertIn("sample.txt",agent_core.run_read_tool(req))
    def test_new_file_verified_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"new.txt"
            req=agent_core.file_request("新建文件 "+str(p)+"，内容为“你好\nZDesk”")
            self.assertIn("回读核验",agent_core.run_read_tool(req))
            self.assertEqual(p.read_bytes(),"你好\nZDesk".encode("utf-8"))
            with self.assertRaises(FileExistsError):agent_core.run_read_tool(req)
            self.assertEqual(p.read_bytes(),"你好\nZDesk".encode("utf-8"))
    def test_profile_write_only_installed(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"profile.json"
            with self.assertRaises(ValueError):model_local.save_profile("remote:cloud",model_local.BASELINE,p,{model_local.BASELINE})
            model_local.save_profile(model_local.BASELINE,model_local.BASELINE,p,{model_local.BASELINE})
            self.assertEqual(model_local.load_profile(p),(model_local.BASELINE,model_local.BASELINE))
    def test_chain_halts_on_failure(self):
        app=agent.App.__new__(agent.App);app.root=MagicMock();app.generation=2
        app.run_tool=MagicMock(side_effect=["请求已发出",ValueError("缺少目标"),"不应执行"])
        app.chain_worker(2,[{"label":"A"},{"label":"B"},{"label":"C"}])
        self.assertEqual(app.run_tool.call_count,2)
        self.assertIn("执行中止",app.root.after.call_args.args[-1])
    def test_profile_invalid_and_independent_visual_route(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"profile.json"
            p.write_text('{"text_model":"remote:cloud","vision_model":"qwen2.5vl:3b"}')
            self.assertEqual(model_local.load_profile(p),(model_local.BASELINE,model_local.BASELINE))
            p.write_text('{"text_model":"qwen3:4b-instruct","vision_model":"qwen2.5vl:3b"}')
            self.assertEqual(model_local.load_profile(p),("qwen3:4b-instruct",model_local.BASELINE))
    def test_new_default_and_legacy_profile_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"profile.json"
            self.assertEqual(model_local.BASELINE,"qwen3.5:4b-q4_K_M")
            self.assertEqual(model_local.load_profile(path),(model_local.BASELINE,model_local.BASELINE))
            self.assertTrue(model_local.cpu_required(model_local.BASELINE,path))
            path.write_text('{"text_model":"qwen2.5vl:3b","vision_model":"qwen2.5vl:3b"}')
            self.assertEqual(model_local.load_profile(path),(model_local.BASELINE,model_local.BASELINE))
            self.assertNotIn("qwen2.5vl:3b",model_local.CANDIDATES)
    def test_memory_retains_turn_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"mem.json"
            memory_local.store_turn("测试问题","测试回答",p)
            self.assertEqual(memory_local.load(p)[-1]["content"],"测试回答")
            memory_local.store_turn("我的密码12345","收到",p)
            self.assertEqual(len(memory_local.load(p)),2)
            memory_local.clear(p)
            self.assertEqual(memory_local.load(p),[])
            note=Path(directory)/"prefs.json"
            memory_local.remember("记住我喜欢简短回答",note)
            self.assertEqual(memory_local.preferences(note),["我喜欢简短回答"])
            memory_local.remember("记住密码12345",note)
            self.assertEqual(len(memory_local.preferences(note)),1)
            memory_local.clear_preferences(note)
            self.assertEqual(memory_local.preferences(note),[])
    def test_screen_delta_is_not_completion(self):
        a=Image.new("RGB",(100,100),"white")
        b=Image.new("RGB",(100,100),"black")
        self.assertIn("未检测",agent_core.observation_delta(a,a))
        self.assertIn("可见变化",agent_core.observation_delta(a,b))
    def test_routing_screen_and_file(self):
        self.assertEqual(task_local.route_intent("屏幕上是什么错误"),"screen")
        self.assertEqual(task_local.route_intent("读取文件 E:/abc.txt"),"action")
        self.assertEqual(task_local.direct_request("你能不能帮我把计算器打开一下")["app"],"计算器")
        self.assertEqual(task_local.direct_request("请打开一下记事本")["app"],"记事本")
        self.assertEqual(task_local.route_intent("为什么打开文件慢"),"chat")

if __name__=="__main__":unittest.main()
