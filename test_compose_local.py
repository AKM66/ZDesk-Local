import tempfile
from pathlib import Path
from unittest.mock import Mock
import unittest
import compose_local as c
import office_local as office


SAMPLE=("智能家居通过互联设备改善家庭生活。"
        "传感器收集环境状态，控制器根据需要调节灯光和温度。"
        "合理的系统设计还需要考虑隐私保护、设备兼容性和故障应对。"
        "使用者应保持对自动化规则的知情与控制。")


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def plan(self,text):
        return c.compile_request(text,default_root=self.root)

    def article(self,target):
        # Synthetic, deterministic test content. No local or cloud model call.
        out=""
        while c.count_chars(out)+c.count_chars(SAMPLE)<=target:
            out+=SAMPLE+"\n"
        for symbol in SAMPLE:
            if c.count_chars(out)>=target:break
            out+=symbol
        return out.strip()

    def test_explicit_path_and_original_topic(self):
        dest=self.root/"智能家居文章.docx"
        plan=self.plan("帮我写一篇关于智能家居的500字文章并保存到"+str(dest))
        self.assertEqual(plan.topic,"智能家居")
        self.assertEqual(plan.target_chars,500)
        self.assertEqual(Path(plan.dest),dest)
        self.assertIsNone(plan.open_app)
        self.assertFalse(dest.exists())

    def test_wps_optional_ai_assist_is_metadata_not_topic(self):
        plan=self.plan("打开WPS，帮我写一篇关于STM32的500字文章，需要辅助自己打开deepseek网页版问")
        self.assertEqual((plan.topic,plan.target_chars,plan.open_app),("STM32",500,"WPS"))
        self.assertTrue(plan.external_ai_hint)
        self.assertTrue(plan.automatic_path)
        self.assertEqual(Path(plan.dest).parent,self.root)
        with self.assertRaisesRegex(c.ComposeError,"主题"):
            self.plan("打开WPS，帮我写一篇文章500字，需要辅助自己打开deepseek网页版问")
        dest=self.root/"assisted.docx"
        plan=self.plan("打开WPS，帮我写一篇关于STM32的500字文章，需要辅助自己打开deepseek网页版问，然后保存到"+str(dest))
        self.assertEqual(Path(plan.dest),dest)
        another=self.root/"aux2.docx"
        plan=self.plan("写一篇关于STM32的500字文章，需要辅助自己打开deepseek网页版问然后保存到"+str(another))
        self.assertEqual(Path(plan.dest),another)

    def test_natural_length_and_topic_order(self):
        cases=[
            "帮我写一篇500字的关于智能家居的文章",
            "请写一篇智能家居的500字文章",
            "帮我写一篇500字文章，主题是智能家居",
            "写一篇关于智能家居的文章，500字左右",
            "写一篇《智能家居》的五百字文章",
            "帮我写一篇关于智能家居的500字文章，然后用WPS打开",
        ]
        for query in cases:
            with self.subTest(query=query):
                plan=self.plan(query)
                self.assertEqual(plan.topic,"智能家居")
                self.assertEqual(plan.target_chars,500)
        self.assertEqual(self.plan(cases[-1]).open_app,"WPS")
        self.assertEqual(self.plan("帮我写一篇关于STM32的文章").target_chars,c.DEFAULT_CHARS)

    def test_false_actions_and_missing_topic(self):
        for query in ("不要写一篇关于智能家居的文章","怎样写一篇文章","输入“帮我写一篇关于智能家居的文章”",
                      "创建文件 E:/foo.txt，内容为“hello”","写一个Python脚本"):
            self.assertIsNone(self.plan(query))
        for query in ("帮我写一篇文章","打开WPS，帮我写一篇文章500字","写一篇五万字文章"):
            with self.assertRaises(c.ComposeError):self.plan(query)
        self.assertTrue(c.contains_request("帮我写一篇文章"))
        self.assertFalse(c.contains_request("怎样写一篇文章"))

    def test_no_external_accounts_overwrite_or_invalid_dest(self):
        p=self.root/"exists.docx";p.write_bytes(b"preserve")
        for query in ("写一篇关于STM32的文章并保存到"+str(p),
                      "打开DeepSeek，写一篇关于STM32的文章",
                      "写一篇关于STM32的文章并上传到网站",
                      "写一篇关于STM32的文章并保存到"+str(self.root/"bad.exe"),
                      "写一篇关于STM32的文章并保存到"+str(self.root/"missing"/"a.docx")):
            with self.subTest(query=query),self.assertRaises(c.ComposeError):self.plan(query)
        self.assertEqual(p.read_bytes(),b"preserve")

    def test_real_office_roundtrip_and_count(self):
        dest=self.root/"report.docx"
        plan=self.plan("打开WPS，写一篇关于智能家居的500字文章并保存到"+str(dest))
        text=self.article(500)
        generate=Mock(return_value=text)
        result=c.run(plan,generate)
        self.assertTrue(result["verified"])
        self.assertTrue(dest.is_file())
        self.assertEqual(office.read_data(dest)["text"],text)
        self.assertEqual(result["char_count"],c.count_chars(text))
        self.assertEqual(result["target_count"],500)
        self.assertTrue(result["length_met"])
        self.assertEqual(result["open_app"],"WPS")
        generate.assert_called_once()
        prompt,source,table=generate.call_args.args
        self.assertIn("智能家居",prompt)
        self.assertNotIn(str(dest),prompt)
        self.assertEqual(source,"")
        self.assertFalse(table)

    def test_bounded_length_retry_and_honesty(self):
        plan=self.plan("写一篇关于智能家居的500字文章")
        short=self.article(230);ok=self.article(500)
        generate=Mock(side_effect=[short,ok])
        result=c.run(plan,generate)
        self.assertTrue(result["length_met"])
        self.assertEqual(generate.call_count,2)
        self.assertEqual(office.read_data(result["path"])["text"],ok)
        second=self.plan("写一篇关于STM32的500字文章")
        too_short=self.article(270)
        generate=Mock(side_effect=[too_short,short])
        result=c.run(second,generate)
        self.assertFalse(result["length_met"])
        self.assertIn("偏差",result["message"])
        self.assertEqual(office.read_data(result["path"])["text"],too_short)
        self.assertEqual(generate.call_count,2)

    def test_invalid_model_status_never_creates_file(self):
        plan=self.plan("写一篇关于STM32的500字文章")
        generate=Mock(return_value="已保存到文件，任务完成。")
        with self.assertRaises(c.ComposeError):c.run(plan,generate)
        self.assertFalse(Path(plan.dest).exists())
        self.assertEqual(generate.call_count,2)

    def test_race_no_overwrite(self):
        dest=self.root/"new.txt";plan=self.plan("写一篇关于STM32的500字文章保存到"+str(dest))
        dest.write_text("preserve",encoding="utf-8")
        generate=Mock(return_value=self.article(500))
        with self.assertRaises(c.ComposeError):c.run(plan,generate)
        generate.assert_not_called()
        self.assertEqual(dest.read_text(encoding="utf-8"),"preserve")

    def test_default_output_directory_created_only_during_run(self):
        default=self.root/"Documents"/"ZDesk"
        plan=c.compile_request("写一篇关于STM32的500字文章",default_root=default)
        self.assertFalse(default.exists())
        generate=Mock(return_value=self.article(500))
        result=c.run(plan,generate)
        self.assertTrue(default.is_dir())
        self.assertEqual(Path(result["path"]).parent,default)

    def test_cancel_does_not_generate_or_create(self):
        plan=self.plan("写一篇关于STM32的500字文章")
        generate=Mock(return_value=self.article(500))
        self.assertIsNone(c.run(plan,generate,cancelled=lambda:True))
        generate.assert_not_called()
        self.assertFalse(Path(plan.dest).exists())
        state={"cancel":False}
        def cancel_after_generation(*args):
            state["cancel"]=True
            return self.article(500)
        self.assertIsNone(c.run(plan,cancel_after_generation,cancelled=lambda:state["cancel"]))
        self.assertFalse(Path(plan.dest).exists())

    def test_public_sources_are_input_only_and_no_fabricated_link(self):
        plan=self.plan("写一篇关于智能家居的500字文章并参考最新数据")
        self.assertTrue(plan.requires_sources)
        self.assertEqual(plan.topic,"智能家居")
        generate=Mock(return_value=self.article(500))
        with self.assertRaises(c.ComposeError):c.run(plan,generate)
        generate.assert_not_called()
        source={"title":"Public source","url":"https://example.org/source","text":"公开资料样本。"}
        result=c.run(plan,generate,sources=[source])
        self.assertTrue(result["verified"])
        self.assertIn("公开资料样本",generate.call_args.args[1])
        self.assertIn("https://example.org/source",generate.call_args.args[1])
        other=self.plan("写一篇关于智能家居的500字文章")
        with self.assertRaises(c.ComposeError):
            c.run(other,Mock(return_value=self.article(500)+"\n资料来源：https://not-provided.invalid"))
        self.assertFalse(Path(other.dest).exists())

    def test_count_chinese_and_ascii_words_excludes_punctuation(self):
        self.assertEqual(c.count_chars("你好，STM32 你好！"),5)


if __name__=="__main__":unittest.main()
