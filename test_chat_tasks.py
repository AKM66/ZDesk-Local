import io
import json
import unittest
from unittest.mock import patch, MagicMock
import task_local as tasks
import agent
import screen_local as screen

class ChatTasksTests(unittest.TestCase):
    def test_plain_chat_stream_keeps_history(self):
        reply=b'{"message":{"content":"hello "},"done":false}\n{"message":{"content":"world"},"done":true}\n'
        history=[{"role":"user","content":"first"},{"role":"assistant","content":"reply"},{"role":"user","content":"second"}]
        chunks=[]
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(reply)
            self.assertEqual(agent.ask_chat(history,chunks.append),"hello world")
            payload=json.loads(urlopen.call_args.args[0].data)
            self.assertEqual(payload["messages"][1:],history)
            self.assertNotIn("format",payload)
            self.assertTrue(payload["stream"])
            self.assertFalse(any("images" in m for m in payload["messages"]))
            self.assertEqual(chunks,["hello ","world"])
    def test_screen_chat_image_and_evidence_not_retained(self):
        history=[{"role":"user","content":"what is this"}]
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(b'{"message":{"content":"answer"},"done":true}\n')
            agent.ask_chat(history,lambda _:None,image="abc",targets=[{"text":"Save","role":"Button"}],title="Editor")
            msg=json.loads(urlopen.call_args.args[0].data)["messages"][-1]
            self.assertEqual(msg["images"],["abc"])
            self.assertIn("Save",msg["content"])
            self.assertEqual(history,[{"role":"user","content":"what is this"}])
    def test_stop_does_not_call_model(self):
        with patch("agent.urlopen") as urlopen:
            self.assertEqual(agent.ask_chat([{"role":"user","content":"hi"}],lambda _:None,lambda:True),"")
            urlopen.assert_not_called()
    def test_incomplete_stream_is_not_success(self):
        with patch("agent.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value=io.BytesIO(b'{"message":{"content":"partial"},"done":false}\n')
            with self.assertRaises(RuntimeError):agent.ask_chat([{"role":"user","content":"hi"}],lambda _:None)
    def test_open_and_type(self):
        plan=tasks.parse_steps("打开记事本，并输入“你好，然后点击删除”")
        self.assertEqual([x["kind"] for x in plan],["open","type"])
        self.assertEqual(plan[1]["text"],"你好，然后点击删除")
        self.assertTrue(tasks.title_matches(plan[0]["app"],"无标题 - 记事本"))
        self.assertFalse(tasks.title_matches(plan[0]["app"],"Calculator"))
    def test_multi_click(self):
        plan=tasks.parse_steps("点击保存按钮，然后点击确定")
        self.assertEqual([x["kind"] for x in plan],["click","click"])
        self.assertEqual(plan[1]["instruction"],"点击确定")
    def test_reject_ambiguous_and_unsafe_open(self):
        self.assertIsNone(tasks.parse_steps("打开 cmd.exe"))
        self.assertIsNone(tasks.parse_steps("点击下载并运行"))
        self.assertTrue(tasks.needs_review("删除文件"))
        self.assertFalse(tasks.needs_review("帮助"))
    def test_editable_focus(self):
        self.assertFalse(screen.focused_edit([{"source":"uia","role":"Edit","focused":True,"editable":False}]))
        self.assertTrue(screen.focused_edit([{"source":"uia","role":"Document","focused":True,"editable":True}]))
    def test_screen_field_and_button_read_only(self):
        targets=[{"role":"line","text":"连 接 状 态 ： 失 败","source":"ocr","rect":(10,10,120,25)},
                 {"role":"region","text":"重 新 连 接","source":"ocr","rect":(20,70,100,90)},
                 {"role":"region","text":"取 消","source":"ocr","rect":(120,70,180,90)}]
        answer=screen.evidence_answer("连接状态是什么？应该点哪个按钮重新连接？简短回答。",targets)
        self.assertIn("失败",answer)
        self.assertIn("重新连接",answer)
        self.assertNotIn("取消",answer)
        self.assertIsNone(screen.evidence_answer("这张图片是什么？",targets))
    def test_flat_color_panel_detection(self):
        from PIL import Image,ImageDraw
        im=Image.new("RGB",(500,300),"#eee")
        ImageDraw.Draw(im).rectangle((40,120,180,175),fill="#346aa0")
        regions=screen.candidate_regions(im)
        self.assertTrue(any(x0<=40 and x1>=180 and y0<=120 and y1>=175 for x0,y0,x1,y1 in regions))
    def test_explicit_sequence_dispatch(self):
        app=agent.App.__new__(agent.App)
        app.generation=1;app.automatic=True;app.steps=tasks.parse_steps("打开记事本并输入“hello”")
        app.step_index=0;app.open_app=None;app.history=[];app.root=MagicMock();app.take=MagicMock()
        with patch.dict(agent.os.environ,{"SystemRoot":"C:/Windows"}),patch("agent.subprocess.Popen") as launch:
            app.take_if_current(1)
            launch.assert_called_once()
            self.assertFalse(launch.call_args.kwargs["shell"])
            self.assertEqual(app.open_app,"记事本")
        with patch.object(agent.USER,"GetForegroundWindow",return_value=123),patch.object(agent.USER,"GetWindowTextW",side_effect=lambda h,b,n:setattr(b,"value","无标题 - 记事本")),patch("agent.window_pid",return_value=42):
            app.take_if_current(1)
            app.take.assert_called_once()
            self.assertEqual(app.step_index,1)
            self.assertEqual(app.expected_pid,42)

if __name__=="__main__":unittest.main()
