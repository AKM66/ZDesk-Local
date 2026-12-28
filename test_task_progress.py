"""Pure tests of task phases and pause protocol; no system input or file writes."""
import unittest
from task_progress import Tracker, legacy_status


class TaskProgressTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.progress = Tracker(clock=lambda: self.now)

    def test_explicit_phases_and_terminal_status(self):
        p = self.progress
        self.assertIsNone(p.snapshot())
        s = p.begin(3)
        self.assertEqual(s.phase, "planning")
        self.assertNotIn("✓", s.compact())
        s = p.advance(3, "executing", "已发出启动请求", 1, 4)
        self.assertEqual(s.step_label, "1/4")
        self.assertNotIn("✓", s.compact())
        s = p.advance(3, "verifying", "等待真实窗口", 1, 4)
        self.assertNotIn("完成", s.status_label)
        self.now += 2.5
        s = p.finish(3, "unverified", "只发出了打开请求")
        self.assertEqual(s.elapsed, 2.5)
        self.assertIn("未核验", s.status_label)
        self.assertNotIn("✓", s.compact())
        self.now += 7.
        self.assertEqual(p.snapshot().elapsed, 2.5)
        self.assertIsNone(p.advance(3, "executing", "迟到事件"))
        self.assertEqual(p.snapshot().phase, "unverified")

    def test_verified_status_only_explicit_executor_outcome(self):
        p = self.progress
        p.begin(1)
        s = p.advance(1, "executing", "任务完成")
        self.assertNotIn("✓", s.compact())
        with self.assertRaises(ValueError):
            p.advance(1, "verified", "非法成功")
        s = p.finish(1, "verified", "实际窗口状态与目标一致")
        self.assertIn("✓", s.compact())
        self.assertIn("实际窗口状态", s.details())

    def test_generation_fence(self):
        p = self.progress
        p.begin(2)
        p.advance(2, "executing", "旧")
        p.begin(4)
        self.assertIsNone(p.begin(4))
        self.assertIsNone(p.begin(3))
        self.assertIsNone(p.advance(2, "verifying", "过期"))
        self.assertIsNone(p.finish(2, "verified", "过期"))
        self.assertEqual(p.snapshot().generation, 4)
        self.assertEqual(p.snapshot().phase, "planning")

    def test_pause_requires_executor_checkpoint(self):
        p = self.progress
        p.begin(1, resumable=True)
        p.advance(1, "executing", "当前动作在途", 3, 7)
        self.assertTrue(p.snapshot().can_pause)
        s = p.request_pause(1)
        self.assertEqual(s.phase, "pausing")
        self.assertFalse(s.can_resume)
        self.assertFalse(s.can_pause)
        s = p.advance(1, "verifying", "正在等待动作反馈", 3, 7)
        self.assertEqual(s.phase, "pausing")
        self.assertFalse(p.checkpoint(0))
        self.assertTrue(p.checkpoint(1))
        self.assertTrue(p.checkpoint(1))  # late callback is still fenced
        self.assertEqual(p.snapshot().phase, "paused")
        self.assertTrue(p.snapshot().can_resume)
        self.assertIsNone(p.advance(1, "executing", "不允许"))
        self.assertIsNone(p.resume(1, 1))
        s = p.resume(1, 2)
        self.assertEqual(s.phase, "replanning")
        self.assertIn("重新观察", s.label)
        self.assertIsNone(s.current)
        self.assertIsNone(p.advance(1, "executing", "旧窗口"))
        self.assertTrue(p.snapshot().can_pause)

    def test_unresumable_and_cancelled_do_not_offer_resume(self):
        p = self.progress
        p.begin(1)
        self.assertIsNone(p.request_pause(1))
        self.assertFalse(p.checkpoint(1))
        self.assertFalse(p.snapshot().can_pause)
        p.set_resumable(1, True)
        p.request_pause(1)
        p.checkpoint(1)
        s = p.finish(1, "cancelled", "用户取消")
        self.assertTrue(s.terminal)
        self.assertFalse(s.can_resume)
        self.assertIsNone(p.resume(1, 2))
        self.assertIn("已取消", s.status_label)

    def test_distinct_blocked_failed_and_bounded_history(self):
        p = self.progress
        p.begin(1)
        for i in range(100):
            p.advance(1, "observing", "读取\n" + "X"*1000, i)
        s = p.snapshot()
        self.assertLessEqual(len(s.history), 12)
        self.assertLessEqual(len(s.label), 160)
        self.assertNotIn("\n", s.label)
        self.assertEqual(s.step_label, "第 99 步")
        self.assertEqual(p.finish(1, "blocked", "需要明确路径").status_label, "任务受阻")
        p.begin(2)
        self.assertEqual(p.finish(2, "failed", "未达到条件").status_label, "执行失败")

    def test_old_text_reports_never_claim_verified_execution(self):
        for report in ("已请求打开计算器", "已执行 3 个步骤，请核对", "智能体任务完成",
                       "已完成本地工作流", "已处理 5 个工具步骤", "任务结束"):
            self.assertNotIn("✓", legacy_status(report))
        self.assertIn("待核验", legacy_status("已请求打开计算器"))
        self.assertEqual(legacy_status("任务未完成"), "! 操作未完成")
        self.assertEqual(legacy_status("已通过 F8 停止。"), "◇ 已停止")
        self.assertIn("3.2秒", legacy_status("已执行一步\n总耗时 3.2 秒"))
        self.assertTrue(legacy_status("执行第 1 步", True).startswith("●"))

    def test_invalid_counts_are_rejected_not_guessed(self):
        p = self.progress
        p.begin(1)
        for counts in ((1,0), (3,2), (-1,None), (None,3), (True,3), (0,201)):
            with self.assertRaises(ValueError):
                p.advance(1,"executing","步骤",*counts)


if __name__ == "__main__":
    unittest.main()
