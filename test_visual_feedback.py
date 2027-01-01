"""Synthetic observation tests: no live GUI, model requests or user files."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import screen_local as screen
import visual_agent as visual


BOX=(0,0,800,600)


def target(id,text,rect=(20,20,140,70),source="uia",role="Button",**kwargs):
    return dict(id=id,text=text,rect=rect,source=source,role=role,focused=False,editable=False,**kwargs)


def click(t):
    return {"action":"click","evidence":t}


def result(t):
    return {"action":"click","target":t["id"],"reason":"navigate"}


class GroundingTests(unittest.TestCase):
    def test_dense_cjk_substrings_do_not_hide_later_observed_button(self):
        rows=[]
        for line in range(8):
            for col,char in enumerate("这是一行很长的中文说明文字"):
                x,y=20+col*16,20+line*28
                rows.append(dict(role="word",text=char,rect=[x,y,x+15,y+18],line_id=line))
        rows.append(dict(role="word",text="Export",rect=[400,400,480,428],line_id=12))
        targets=screen.make_targets({"ocr":rows},BOX)
        self.assertIsNotNone(screen.exact_click("点击Export",targets))
        rows.append(dict(role="word",text="Export",rect=[480,490,550,520],line_id=13))
        self.assertIsNone(screen.exact_click("点击Export",screen.make_targets({"ocr":rows},BOX)))

    def test_native_and_contained_ocr_are_same_real_control(self):
        uia=target("U1","Next",runtime_id=[1,2],invokable=True)
        ocr=target("O3","Next",(50,35,95,55),"ocr","word")
        self.assertIs(visual.unique_label([ocr,uia],"Next"),uia)
        action=visual.action_policy(result(ocr),[ocr,uia],BOX,"Go to next page")
        self.assertEqual(action["target"],"U1")
        self.assertEqual(action["evidence"]["runtime_id"],[1,2])
        self.assertFalse(action.get("manual_only",False))

    def test_different_physical_ocr_match_keeps_ambiguity(self):
        uia=target("U1","Help",runtime_id=[1,2],invokable=True)
        ocr=target("O3","Help",(400,300,460,330),"ocr","word")
        self.assertIsNone(visual.unique_label([ocr,uia],"Help"))
        self.assertIsNone(screen.exact_click("点击帮助",[ocr,uia]))
        self.assertTrue(visual.action_policy(result(uia),[ocr,uia],BOX,"Open Help")["manual_only"])

    def test_distinct_native_runtime_ids_cannot_be_merged(self):
        a=target("U1","Next",runtime_id=[1,2],invokable=True)
        b=target("U2","Next",runtime_id=[1,3],invokable=True)
        self.assertIsNone(visual.unique_label([a,b],"Next"))
        self.assertEqual(len(screen.make_targets({"uia":[a,b]},BOX)),2)
        self.assertEqual(len(screen.merge_targets([a],[b])),2)

    def test_risky_parent_or_explicitly_negated_action_rejected(self):
        clipped=target("O1","Next",(60,30,100,50),"ocr","word")
        enclosing=target("O2","Delete Next",(20,20,140,70),"ocr","line")
        self.assertTrue(visual.action_policy(result(clipped),[clipped,enclosing],BOX,"Go to next page")["manual_only"])
        next_button=target("U1","下一步")
        with self.assertRaises(ValueError):visual.action_policy(result(next_button),[next_button],BOX,"打开帮助，不要点击下一步")
        self.assertFalse(screen.goal_supports_target("保存文档，不要点击取消","Cancel"))

    def test_full_observed_state_not_truncated_model_prompt(self):
        labels=[target("U"+str(i),"label"+str(i),(15,20+i*10,100,27+i*10)) for i in range(50)]
        changed=labels[:-1]+[target("U49","different final observation",(15,510,100,517))]
        self.assertNotEqual(visual.state_key(labels),visual.state_key(changed))
        self.assertNotEqual(visual.state_key([labels[0]]),visual.state_key([labels[0],dict(labels[0],rect=(300,200,380,220))]))
        self.assertEqual(visual.state_key([labels[0],target("O1","12:34:56",source="ocr",role="line")]),
                         visual.state_key([labels[0],target("O1","12:34:57",source="ocr",role="line")]))


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"skills.json"
        self.a=target("U1","Next")
        self.b=target("U2","Details")

    def session(self):
        return visual.Session("complete practice","fixture.exe",path=self.path)

    def test_loading_frames_preserve_pending_click_until_destination(self):
        sess=self.session()
        sess.state([self.a],"")
        sess.record(click(self.a))
        labels=[target("O1","正在加载…",source="ocr",role="line"),target("O2","加载",source="ocr",role="word")]
        for _ in range(visual.MAX_LOADING_READS):
            self.assertTrue(sess.wait_for_loading(labels))
        with self.assertRaisesRegex(RuntimeError,"持续显示加载"):
            sess.wait_for_loading(labels)
        self.assertFalse(sess.trace)
        self.assertFalse(sess.wait_for_loading(labels+[self.b]))
        sess.state([self.b],"destination",settle=True)
        self.assertTrue(sess.trace[0]["navigation_changed"])
        self.assertEqual(sess.dispatched,1)
        self.assertTrue(sess.wait_for_loading(labels))

    def test_delayed_observation_has_bounded_no_dispatch_wait(self):
        sess=self.session()
        state=sess.state([self.a],"")
        sess.record(click(self.a))
        sess.state([self.a],"pixels changed",settle=True)
        self.assertTrue(sess.observation_pending)
        self.assertFalse(sess.can_attempt(click(self.b),state))
        self.assertEqual(sess.trace,[])
        sess.state([self.b],"page changed",settle=True)
        self.assertFalse(sess.observation_pending)
        self.assertTrue(sess.trace[0]["navigation_changed"])
        self.assertTrue(sess.can_attempt(click(self.b)))
        self.assertEqual(sess.dispatched,1)

    def test_identical_scene_and_animation_are_not_progress(self):
        sess=self.session()
        state=sess.state([self.a],"")
        sess.record(click(self.a))
        for _ in range(visual.MAX_SETTLE_READS):
            self.assertEqual(sess.state([self.a],"animation only",settle=True),state)
            self.assertTrue(sess.observation_pending)
        sess.state([self.a],"animation only",settle=True)
        self.assertFalse(sess.observation_pending)
        self.assertEqual(sess.trace[0]["outcome"],"no_observed_progress")
        self.assertFalse(sess.can_attempt(click(self.a)))
        self.assertTrue(sess.can_attempt(click(self.b)))
        self.assertIn("next",sess.failure_labels())
        self.assertFalse(sess.done())

    def test_empty_after_dispatch_does_not_authorize_learning(self):
        sess=self.session()
        sess.state([self.a],"")
        sess.record(click(self.a))
        for _ in range(visual.MAX_SETTLE_READS+1):sess.state([],"unreadable",settle=True)
        self.assertFalse(sess.trace[0]["changed"])
        self.assertEqual(sess.trace[0]["outcome"],"no_evidence")
        self.assertFalse(sess.done())

    def test_same_scene_cycle_does_not_replay_previously_dispatched_action(self):
        sess=self.session()
        first=sess.state([self.a],"")
        sess.record(click(self.a))
        sess.state([self.b],"new page")
        sess.record(click(self.b))
        now=sess.state([dict(self.a,id="U9")],"returned page")
        self.assertEqual(first,now)
        self.assertFalse(sess.can_attempt(click(dict(self.a,id="U9"))))
        self.assertIn("next",sess.failure_labels(now))

    def test_focus_value_change_not_persisted_as_navigation(self):
        sess=self.session()
        edit=dict(target("U3","Entry",role="Edit"),focused=True,editable=True,value_known=True,value="")
        sess.state([edit],"")
        sess.record({"action":"type","text":"private text"})
        sess.state([dict(edit,value="private text")],"changed")
        self.assertTrue(sess.trace[0]["changed"])
        self.assertFalse(sess.trace[0]["navigation_changed"])
        self.assertEqual(sess.trace[0]["outcome"],"focus_changed")
        self.assertNotIn("private text",str(sess.trace))
        self.assertFalse(sess.done())

    def test_last_budgeted_input_can_still_be_observed(self):
        sess=self.session()
        sess.dispatched=visual.MAX_STEPS
        sess.check_budget(for_dispatch=False)
        self.assertFalse(sess.can_attempt(click(self.a)))
        with self.assertRaises(RuntimeError):sess.check_budget()


class CompletionFeedbackTests(unittest.TestCase):
    def test_fresh_read_ids_can_change_but_literal_proof_must_survive(self):
        a=target("O1","Daily practice completed",source="ocr",role="line")
        b=dict(a,id="O9")
        proof={"id":"O1","label":a["text"],"source":a["source"],"role":a["role"]}
        self.assertEqual(visual.fresh_completion_proof(proof,[a],[b])["id"],"O9")
        self.assertIsNone(visual.fresh_completion_proof(proof,[a],[dict(b,text="Daily practice not completed")]))
        self.assertIsNone(visual.fresh_completion_proof(proof,[a],[dict(b,role="Button",source="uia")]))
        self.assertIsNone(visual.fresh_completion_proof(proof,[a],[b,dict(b,id="O10",rect=(400,200,650,230))]))

    def test_partial_completion_word_overlapping_negative_fails(self):
        a=target("O1","completed",(60,30,120,50),"ocr","word")
        neg=target("O2","not completed",(20,20,140,70),"ocr","line")
        proof={"id":"O1","label":"completed","source":"ocr","role":"word"}
        self.assertIsNone(visual.fresh_completion_proof(proof,[a,neg],[a,neg]))
        self.assertFalse(visual.completion_proof({"label":"not successful","role":"line"}))
        self.assertFalse(visual.completion_proof({"label":"unsuccessful","role":"line"}))
        self.assertFalse(visual.completion_proof({"label":"Success rate","role":"line"}))


if __name__=="__main__":unittest.main()
