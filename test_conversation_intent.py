import unittest
import conversation_intent as intent
import task_local as tasks


class ConversationTests(unittest.TestCase):
    def test_model_arguments_are_grounded(self):
        decision=dict(kind="locate",app="微信",subject="收藏")
        self.assertEqual(intent.interpret("在微信里帮我找找收藏",decision),("action","打开微信，定位收藏"))
        self.assertIsNone(intent.interpret("在微信里找找设置",decision))
        self.assertIsNone(intent.interpret("如何在微信里找到收藏",decision))

    def test_calculator_and_ordinary_chat(self):
        self.assertEqual(intent.interpret("我想用计算器，替我算一下 27乘以14",{"kind":"calculate"}),
                         ("action","打开计算器，算一下27乘14"))
        self.assertIsNone(intent.interpret("聊聊计算器的发展",{"kind":"chat"}))

    def test_inventory_and_ambiguity(self):
        entry={"Name":"酷狗音乐","AppID":"kugou"}
        self.assertIs(tasks.choose_installed("酷狗",[entry]),entry)
        self.assertIsNone(tasks.choose_installed("酷狗",[entry,dict(entry,AppID="other")]))

    def test_sequence_preserves_scope(self):
        self.assertEqual(intent.app_sequence("打开计算器，算一下23乘17，然后打开酷狗"),
                         ("打开计算器，算一下23乘17","打开酷狗"))
        self.assertFalse(intent.app_sequence("打开计算器，然后打开微信并发送文件"))
