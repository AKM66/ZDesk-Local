"""Local-only performance policy tests; no HTTP requests, no files."""
import time,unittest
from unittest.mock import Mock
import model_local,latency_local

class ChatBudgetTests(unittest.TestCase):
    def test_plain_short_technical_question_keeps_normal_budget(self):
        p=model_local.chat_profile("qwen3.5:4b-q4_K_M","STM32 中断如何管理？")
        self.assertEqual(p["num_predict"],768)
        self.assertFalse(p["think"])
    def test_only_bare_social_or_explicit_short_uses_lower_budget(self):
        p=model_local.chat_profile("qwen3.5:4b-q4_K_M","你好！")
        self.assertEqual(p["num_predict"],96)
        self.assertEqual(model_local.chat_profile("qwen3.5:4b-q4_K_M","你好，帮我分析风险")["num_predict"],768)
        p=model_local.chat_profile("qwen3.5:4b-q4_K_M","一句话回答什么是 MQTT")
        self.assertEqual(p["num_predict"],192)
        self.assertTrue(p["instruction"])
        self.assertEqual(model_local.chat_profile("qwen3.5:4b-q4_K_M","不要简短回答，应该解释清楚")["num_predict"],768)
    def test_deep_and_detailed_budget_not_sacrificed(self):
        p=model_local.chat_profile("qwen3.5:4b-q4_K_M","请深度思考这个任务")
        self.assertTrue(p["think"]);self.assertEqual(p["num_predict"],2048)
        p=model_local.chat_profile("qwen3.5:4b-q4_K_M","详细讲解",True)
        self.assertFalse(p["think"]);self.assertGreaterEqual(p["num_predict"],512)
        self.assertEqual(model_local.options_for("qwen3.5:4b-q4_K_M",{"num_ctx":512})["options"]["num_ctx"],4096)
    def test_compact_history_keeps_latest_whole_turn(self):
        msgs=[{"role":"system","content":"System instructions"},{"role":"user","content":"旧"*3000},
               {"role":"assistant","content":"旧答"*1000},{"role":"user","content":"最近的问题"},
               {"role":"assistant","content":"最近回答"},{"role":"user","content":"继续"}]
        kept=model_local.compact_chat_messages(msgs,768)
        self.assertEqual(kept,[msgs[0],*msgs[3:]])
        self.assertEqual(model_local.compact_chat_messages([msgs[0],msgs[-1]],768),[msgs[0],msgs[-1]])
    def test_latest_user_and_images_never_trimmed(self):
        latest={"role":"user","content":"长"*5000,"images":["fixture"]}
        result=model_local.compact_chat_messages([{"role":"system","content":"规则"},{"role":"user","content":"以前"},latest],1024)
        self.assertEqual(result[-1],latest)

    def test_standalone_social_keeps_system_and_one_complete_recent_turn(self):
        messages=[{"role":"system","content":"你的名字是 ZDesk，用户保存了偏好"},
                  {"role":"user","content":"旧问题"},{"role":"assistant","content":"旧答案"},
                  {"role":"user","content":"最近的问题"},{"role":"assistant","content":"最近回答"},
                  {"role":"user","content":"谢谢你！"}]
        self.assertEqual(model_local.compact_chat_messages(messages,96),[messages[0],*messages[3:]])
        self.assertEqual(model_local.compact_chat_messages(messages,96,social_fast=False),messages)
    def test_short_followup_and_screen_never_take_social_fast_path(self):
        messages=[{"role":"system","content":"规则"},
                  {"role":"user","content":"代码是 7392"},{"role":"assistant","content":"已记住"},
                  {"role":"user","content":"另一个问题"},{"role":"assistant","content":"回答完毕"},
                  {"role":"user","content":"一句话回答刚才的代码是什么？"}]
        self.assertEqual(model_local.compact_chat_messages(messages,192),messages)
        self.assertEqual(model_local.compact_chat_messages(messages,96),messages)
        messages[-1]={"role":"user","content":"你好","images":["fixture"]}
        self.assertEqual(model_local.compact_chat_messages(messages,96),messages)

class GateTimingTests(unittest.TestCase):
    def setUp(self):latency_local.reset()
    def test_cancelled_wait_does_not_dispatch_or_unlock_owner(self):
        gate=latency_local.ModelGate()
        self.assertTrue(gate.acquire(False))
        try:
            cancelled=Mock(side_effect=[False,True])
            started=time.perf_counter()
            with gate.request(cancelled,poll=.01) as ready:self.assertFalse(ready)
            self.assertTrue(gate.locked())
            self.assertLess(time.perf_counter()-started,1)
        finally:gate.release()
    def test_gate_releases_after_exception(self):
        gate=latency_local.ModelGate()
        with self.assertRaises(RuntimeError):
            with gate.request() as ready:
                self.assertTrue(ready)
                raise RuntimeError("fixture")
        self.assertFalse(gate.locked())
    def test_summary_reports_queue_and_measured_generation_rate(self):
        latency_local.record_queue_wait(0.5)
        latency_local.record("chat","fixture",{"eval_count":12,"eval_duration":2000000000,"message":{"content":"private"}},time.perf_counter())
        summary=latency_local.summary()
        self.assertIn("0.50",summary);self.assertIn("6.0 token/s",summary);self.assertNotIn("private",summary)
