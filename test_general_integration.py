"""Entry routing and executor generation fences. No real application or GUI calls."""
import unittest
from unittest.mock import MagicMock,patch
import agent,task_progress

class GeneralIntegrationTests(unittest.TestCase):
    def test_routes_general_and_original(self):
        cases={
            "打开计算器，算一下25乘36":"action",
            "打开浏览器，搜索STM32资料，然后整理重点":"action",
            "打开WPS，写500字嵌入式开发文章":"action",
            "打开我的崩铁，然后看下我今天的日常完成没":"action",
            "帮我把桌面文件按类型整理一下":"action",
            "把当前网页的内容总结一下":"screen",
            "请帮我在当前软件里找到设置并打开":"action",
            "看我屏幕上的错误并帮我修好":"screen",
            "打开微信看看谁给我发了消息":"action",
            "生成一个简单的Python项目":"action",
            "在当前网页查找“STM32”":"action",
            "打开DeepSeek网页版":"action",
            "怎么打开DeepSeek网页版":"chat",
            "不要整理桌面文件":"chat",
        }
        for prompt,expect in cases.items():
            with self.subTest(prompt=prompt):self.assertEqual(agent.unified_route(prompt),expect)
    def test_stale_progress_and_pause_callbacks_do_not_dispatch(self):
        app=agent.App.__new__(agent.App)
        app.generation=3;app.task_progress=task_progress.Tracker();app.task_progress.begin(3,True)
        app.ui=MagicMock();app.log=MagicMock();app.root=MagicMock();app.automatic=True;app.task_active=True
        app.take=MagicMock();app.visual_session=MagicMock()
        app.progress(2,"stale")
        app.log.assert_not_called()
        app.take_if_current(2)
        app.take.assert_not_called()
        app.task_progress.request_pause(3);app.target=123;app.run=MagicMock()
        app.take_if_current(3)
        app.take.assert_not_called()
        self.assertEqual(app.task_progress.snapshot().phase,"paused")
        app.take_if_current(3)
        app.take.assert_not_called()
