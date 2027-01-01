import unittest
from unittest.mock import patch
import desktop_navigation as navigation
import visual_agent as visual
import wechat_ui_local as contacts
import test_adaptive_visual_integration as fixtures


def tab(name, number):
    return dict(id="U"+str(number),source="uia",text=name,native_name=name,role="TabItem",
                native_role="TabItem",label_origin="name",runtime_id=[1,number],process_id=9,
                selected=False,rect=(number*100,30,number*100+90,55))


class NavigationTests(unittest.TestCase):
    def test_wechat_home_needs_search_and_distinct_conversation_rows(self):
        from PIL import Image
        box=(0,0,1265,789)
        frame=Image.new("RGB",(1265,789))
        rows=[dict(text="10:24",rect=(330,100,385,120)),dict(text="昨天",rect=(330,175,370,195))]
        with patch.object(contacts,"observe_search_placeholder",return_value=True):
            self.assertTrue(contacts.conversation_list(frame,box,rows))
            self.assertFalse(contacts.conversation_list(frame,box,[rows[0],rows[0]]))
        with patch.object(contacts,"observe_search_placeholder",return_value=False):
            self.assertFalse(contacts.conversation_list(frame,box,rows))
    def test_login_uses_visible_controls_across_apps(self):
        for name,label in (("飞书","登录"),("Example","Sign in")):
            self.assertEqual(visual.request("登录"+name),"打开"+name+"，登录当前应用")
            button=dict(tab(label,1),role="Button")
            self.assertEqual(navigation.login_scene([button]),("login",button))
            self.assertEqual(navigation.login_scene([button,dict(tab("验证码",2),role="Edit")])[0],"identity")
            self.assertEqual(navigation.login_scene([dict(button,text="Sign out")]),("ready","signout"))
            self.assertEqual(navigation.login_scene([button,dict(button,id="U2",runtime_id=[1,2])])[0],"unknown")
    def test_planner_selects_observed_tab_and_cannot_replay_it(self):
        case=fixtures.AdaptiveEntryTests()
        app,session,frame=case.fixture("定位蓝色图例")
        rows=[tab("概览",1),tab("图表",2)]
        with patch("agent.screen.augment_regions",return_value=(rows,[],0)),patch("agent.ask_visual_choice",return_value={"action":"click","target":"U2"}):
            case.worker(app,session,frame,rows)
        plan=app.show.call_args.args[1]
        self.assertEqual((plan["state_op"],plan["desired_state"]),("select",True))
        session.record(plan)
        session.state([rows[0],dict(rows[1],selected=True)],"",settle=True)
        self.assertTrue(session.trace[-1]["native_state_verified"])
        options=navigation.navigation_options(rows,session.trace,visual.state_risky)
        self.assertEqual(set(options),{"U1"})
        self.assertTrue(session.can_attempt(options["U1"]))

    def test_sequence_requires_a_readback_for_each_clause(self):
        self.assertEqual(visual.verified_sequence("选择标签页图表，然后定位蓝色图例"),("选择标签页图表","定位蓝色图例"))
        self.assertFalse(visual.verified_sequence("选择标签页图表，然后发送文件"))

    def test_name_collision_and_scope(self):
        row=lambda text,y:dict(text=text,rect=(10,y,90,y+8))
        section=row("联系人",10)
        rows=[row("Examplee",28),row("Unrelated",43),row("Example",80)]
        self.assertIs(contacts.closest_contact(rows,"Example",section,70),rows[0])
        rows.append(row("Examples",55))
        self.assertIsNone(contacts.closest_contact(rows,"Example",section,70))

    def test_two_native_entries_with_same_name_require_disambiguation(self):
        a=dict(tab("联系人甲",1),role="ListItem")
        b=dict(tab("联系人甲",2),role="ListItem")
        self.assertIs(navigation.named_item([a],"联系人甲"),a)
        self.assertIsNone(navigation.named_item([a,b],"联系人甲"))
