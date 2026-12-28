"""Native state intent, identity, dispatch and independent readback regressions."""
import json,unittest
from unittest.mock import Mock,patch
import screen_local as s,visual_agent as v
BOX=(0,0,800,600)
def control(name="自动换行",role="CheckBox",rid=2,rect=(30,30,150,60),**extra):
    row=dict(source="uia",text=name,native_name=name,label_origin="name",role=role,native_role=role,
             rect=list(rect),runtime_id=[42,rid],process_id=123,automation_id="QA"+str(rid),class_name=role)
    row.update(extra)
    return s.make_targets({"uia":[row]},BOX)[0]

class NativeState(unittest.TestCase):
    def test_literal_intents_and_risk(self):
        cases=[("勾选自动换行","toggle","On"),("取消勾选自动换行","toggle","Off"),("关闭自动换行复选框","toggle","Off"),
               ("选择常规标签页","select",True),("选择单选项详细","select",True),("展开高级菜单","expand","Expanded"),("收起高级菜单","expand","Collapsed")]
        for goal,op,value in cases:
            intent=v.state_intent(goal)
            self.assertEqual((intent["operation"],intent["desired"]),(op,value))
            self.assertEqual(v.request(goal),goal)
        for goal in ("勾选自动保存","关闭防火墙开关","勾选账户","勾选DeepSeek","选择常规标签页并提交","勾选A，然后删除B"):
            self.assertIn("error",v.state_intent(goal))
            self.assertEqual(v.native_state_plan(goal,[])["action"],"error")
        self.assertIsNone(v.state_intent("关闭记事本"))
    def test_dispatch_payload_and_already_noop(self):
        t=control(toggle_state="Off")
        plan=v.native_state_plan("勾选自动换行",[t])
        self.assertEqual(plan["action"],"native_state")
        action=v.action_policy(plan,[t],BOX,"勾选自动换行")
        self.assertEqual(action["desired_state"],"On")
        with patch.object(s,"helper_command",return_value=["helper"]),patch("screen_local.subprocess.run",return_value=Mock(returncode=0,stdout='{"ok":true}')) as run:
            self.assertTrue(s.invoke_state(123,t,"toggle","On"))
            want=json.loads(run.call_args.kwargs["input"])["invoke"]
            self.assertEqual((want["operation"],want["expected_state"],want["desired_state"]),("toggle","Off","On"))
            self.assertEqual(want["runtime_id"],t["runtime_id"])
            with self.assertRaises(s.StaleControl):s.invoke_state(123,control(toggle_state="On"),"toggle","On")
            self.assertEqual(run.call_count,1)
        already=v.native_state_plan("勾选自动换行",[control(toggle_state="On")])
        self.assertEqual(already["action"],"native_state_already")
        self.assertIsNotNone(v.state_readback("勾选自动换行",already["evidence"],[control(toggle_state="On")]))
        self.assertIsNone(v.state_readback("勾选自动换行",already["evidence"],[control(toggle_state="Off")]))
    def test_selection_expand_and_duplicate_identity(self):
        t=control("常规","TabItem",selected=False)
        plan=v.native_state_plan("选择常规标签页",[t])
        self.assertEqual((plan["state_op"],plan["desired_state"]),("select",True))
        self.assertIsNotNone(v.state_readback("选择常规标签页",t,[control("常规","TabItem",selected=True)]))
        self.assertIsNone(v.state_readback("选择常规标签页",t,[control("常规","TabItem",rid=4,selected=True)]))
        x=control("高级","Group",expand_state="Collapsed")
        self.assertEqual(v.native_state_plan("展开高级菜单",[x])["action"],"native_state")
        self.assertIsNotNone(v.state_readback("展开高级菜单",x,[control("高级","Group",expand_state="Expanded",rect=(20,20,150,200))]))
        self.assertEqual(v.native_state_plan("展开高级菜单",[control("高级","Group",expand_state="PartiallyExpanded")])["action"],"error")
        self.assertEqual(v.native_state_plan("勾选自动换行",[control(toggle_state="Indeterminate")])["action"],"error")
    def test_ambiguity_label_origin_and_risk_evidence(self):
        a=control(toggle_state="Off")
        b=control(rid=3,rect=(300,30,420,60),toggle_state="Off")
        self.assertEqual(v.native_state_plan("勾选自动换行",[a,b])["action"],"error")
        fake=dict(a,id="O3",source="ocr",rect=(300,30,420,60))
        self.assertEqual(v.native_state_plan("勾选自动换行",[a,fake])["action"],"error")
        associated=control(toggle_state="Off",label_origin="help",native_name="")
        self.assertEqual(v.native_state_plan("勾选自动换行",[associated])["action"],"error")
        risky=control(toggle_state="Off",automation_id="AutoSave")
        self.assertEqual(v.native_state_plan("勾选自动换行",[risky])["action"],"error")
        self.assertEqual(v.native_state_plan("勾选自动换行",[dict(a,clipped=True)])["action"],"error")
    def test_forged_pattern_or_click_never_fallback(self):
        t=control(toggle_state="Off")
        plan=v.native_state_plan("勾选自动换行",[t])
        with self.assertRaises(ValueError):v.action_policy(dict(plan,desired_state="Off"),[t],BOX,"勾选自动换行")
        with self.assertRaises(ValueError):v.action_policy({"action":"click","target":t["id"]},[t],BOX,"勾选自动换行")
        with self.assertRaises(ValueError):v.action_policy(plan,[t],BOX,"看看当前画面")
    def test_session_target_state_not_generic_change(self):
        goal="勾选自动换行";t=control(toggle_state="Off")
        other=control("其他","CheckBox",rid=3,toggle_state="Off",rect=(300,100,450,130))
        sess=v.Session(goal,"fixture",now=lambda:0);sess.state([t,other],"")
        action=v.action_policy(v.native_state_plan(goal,[t,other],sess),[t,other],BOX,goal)
        sess.record(action)
        for _ in range(2):
            sess.state([t,dict(other,toggle_state="On")],"unrelated dynamic update",settle=True)
            self.assertTrue(sess.observation_pending)
        sess.state([t,dict(other,toggle_state="On")],"unrelated dynamic update",settle=True)
        self.assertFalse(sess.trace[-1]["native_state_verified"])
        self.assertFalse(sess.can_attempt(action))
        self.assertEqual(v.native_state_plan(goal,[t],sess)["action"],"error")
        sess=v.Session(goal,"fixture",now=lambda:0);sess.state([t],"")
        sess.record(action);sess.state([control(toggle_state="On")],"native state verified",settle=True)
        self.assertTrue(sess.trace[-1]["native_state_verified"])
        self.assertFalse(sess.can_attempt(action))
if __name__=="__main__":unittest.main()
