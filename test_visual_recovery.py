"""Synthetic recovery tests; no real app input, API or user files."""
import unittest
from pathlib import Path
import tempfile
import visual_agent as v


def control(id,label,x=10,source="uia",role="Button"):
    return {"id":id,"text":label,"rect":(x,20,x+70,60),"source":source,"role":role,"focused":False,"editable":False}


def act(target,kind="click"):
    return {"action":kind,"target":target["id"],"evidence":target}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="zdesk-recovery-")
        self.addCleanup(self.temp.cleanup)
        self.s=v.Session("complete practice","fixture.exe",path=Path(self.temp.name)/"skills.json")
        self.a=control("U1","Next")
        self.b=control("U2","Details",120)

    def test_recovery_requires_fresh_nonempty_observation(self):
        first=self.s.state([self.a,self.b],"")
        self.assertTrue(self.s.recover("invalid_candidate"))
        self.assertTrue(self.s.recovery_pending)
        self.assertFalse(self.s.can_attempt(act(self.b),first))
        self.assertFalse(self.s.recover("planning_failure"))
        self.s.state([],"empty")
        self.assertTrue(self.s.recovery_pending)
        self.assertFalse(self.s.can_attempt(act(self.b)))
        new=control("U9","Details",240)
        self.s.state([new],"fresh")
        self.assertFalse(self.s.recovery_pending)
        self.assertTrue(self.s.can_attempt(act(new)))
        self.assertEqual(self.s.dispatched,0)

    def test_two_global_recoveries_one_per_scene(self):
        self.s.state([self.a],"")
        self.assertTrue(self.s.recover("planning_failure"))
        self.s.state([self.a],"fresh capture")
        self.assertFalse(self.s.recover("invalid_candidate"))
        self.s.state([self.b],"new state")
        self.assertTrue(self.s.recover("no_progress"))
        self.s.state([control("U8","Help")],"new state again")
        self.assertFalse(self.s.recover("planning_failure"))
        self.assertEqual(self.s.recoveries,v.MAX_RECOVERIES)
        self.assertEqual(self.s.recovery_history[0]["reason"],"planning_failure")

    def test_reject_plan_no_dispatch_blocks_same_label_in_fresh_scene(self):
        scene=self.s.state([self.a,self.b],"")
        self.assertTrue(self.s.reject_plan("invalid_candidate",{"action":"click","target":"U1"},[self.a,self.b],scene))
        self.assertTrue(self.s.recover("invalid_candidate",scene))
        newer=control("U8","Next")
        alternate=control("U9","Details",120)
        self.s.state([newer,alternate],"same scene fresh")
        self.assertFalse(self.s.can_attempt(act(newer)))
        self.assertTrue(self.s.can_attempt(act(alternate)))
        self.assertIn("next",self.s.failure_labels())
        self.assertEqual(self.s.trace,[])
        self.assertEqual(self.s.dispatched,0)

    def test_no_progress_exclusion_survives_unrelated_dynamic_ui_change(self):
        self.s.state([self.a,control("O1","Score 1",200,"ocr","line")],"")
        self.s.record(act(self.a))
        self.s.state([self.a,control("O1","Score 1",200,"ocr","line")],"animation only")
        self.assertEqual(self.s.trace[-1]["outcome"],"no_observed_progress")
        self.assertTrue(self.s.recover("no_progress"))
        changed=control("U7","Next")
        self.s.state([changed,control("O4","Score 2",200,"ocr","line"),self.b],"new pixels")
        self.assertFalse(self.s.can_attempt(act(changed)))
        self.assertFalse(self.s.can_attempt(act(changed,"double_click")))
        self.assertTrue(self.s.can_attempt(act(self.b)))
        self.assertIn("next",self.s.failure_labels())

    def test_nonrepeatable_input_cannot_be_reissued_via_another_action_kind(self):
        finish=control("U1","Finish practice")
        self.s.state([finish],"")
        self.s.record(act(finish))
        fresh=control("U9","Finish practice",210)
        self.s.state([fresh,self.b],"changed page")
        self.assertFalse(self.s.can_attempt(act(fresh)))
        self.assertFalse(self.s.can_attempt(act(fresh,"double_click")))
        self.assertTrue(self.s.can_attempt(act(self.b)))

    def test_real_navigation_progress_allows_next_on_new_page(self):
        self.s.state([self.a,control("O1","Page 1",200,"ocr","line")],"")
        self.s.record(act(self.a))
        current=control("U3","Next")
        self.s.state([current,control("O2","Page 2",200,"ocr","line")],"new page")
        self.assertTrue(self.s.can_attempt(act(current)))

    def test_uncertain_provider_dispatch_terminal_no_completion(self):
        self.s.state([self.a,self.b],"")
        self.s.mark_dispatch_unknown(act(self.a))
        self.assertTrue(self.s.dispatch_uncertain)
        self.assertEqual(self.s.dispatched,1)
        self.assertEqual(self.s.trace[-1]["outcome"],"dispatch_unknown")
        self.s.state([self.b],"changed evidence")
        self.assertFalse(self.s.recover("planning_failure"))
        self.assertFalse(self.s.can_attempt(act(self.b)))
        self.assertFalse(self.s.done())
        with self.assertRaises(RuntimeError):self.s.check_budget(for_dispatch=False)

    def test_uncertain_provider_with_pending_action_not_double_counted(self):
        self.s.state([self.a],"")
        self.s.record(act(self.a))
        self.assertFalse(self.s.recover("no_progress"))
        self.s.mark_dispatch_unknown()
        self.s.mark_dispatch_unknown()
        self.assertIsNone(self.s.pending)
        self.assertEqual(self.s.dispatched,1)
        self.assertEqual(len(self.s.trace),1)

    def test_prompt_requests_different_fresh_alternative_without_success_claim(self):
        prompt=v.prompt("complete practice",[{"id":"U9","label":"Details"}],[{"label":"Next","action":"click","changed":False,"outcome":"no_observed_progress"}],["next"])
        self.assertIn("no_observed_progress",prompt)
        self.assertIn("different currently visible",prompt)
        self.assertIn("NOT task completion",prompt)
        self.assertIn("next",prompt)


if __name__=="__main__":unittest.main()
