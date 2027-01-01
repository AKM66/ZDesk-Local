"""No real input in these tests. Use the identical general engine for unrelated
apps, changed control IDs, different layouts, and two-stage verification."""
import unittest
from unittest.mock import patch
import computer_use_local as e
import desktop_control_local as d

def row(i,label,role="Button",x=15,**kw):
    return dict(id=i,text=label,role=role,source="uia",rect=(x,20,x+65,45),native_role=role,native_name=label,automation_id=label,runtime_id=[x],process_id=9,focused=False,editable=False,**kw)

class Desk:
    def __init__(self):
        self.mode=0;self.opened=[];self.actions=[];self.n=0
    def open(self,name):
        self.opened.append(name);self.mode=0
    def current(self):pass
    def stop(self):return False
    def wait(self,_):pass
    def image(self,_):return "fixture"
    def observe(self):
        self.n+=1
        if self.mode==0:rows=[row("A"+str(self.n),"Options",x=12),row("B"+str(self.n),"Advanced",x=110)]
        elif self.mode==1:rows=[row("C"+str(self.n),"Display",x=30)]
        else:rows=[row("D"+str(self.n),"Display mode active","Text",x=100)]
        return e.Scene(self.opened[-1] if self.opened else "Fixture",(1,),rows)
    def apply(self,scene,action):
        self.actions.append((action["action"],action["evidence"]["text"]))
        if action["evidence"]["text"]=="Advanced":self.mode=1
        if action["evidence"]["text"]=="Display":self.mode=2

class UniversalTests(unittest.TestCase):
    def test_input_receipt_requires_same_window_field_and_value(self):
        field=row("A","Query","Edit")
        field.update(editable=True,value_known=True,value="")
        before=e.Scene("Fixture",(1,),[field])
        action={"action":"type","text":"example","evidence":field}
        after=dict(field,id="B",value="example")
        self.assertTrue(e.read_action_receipt(before,e.Scene("Fixture",(1,),[after]),action))
        for window,control in [((2,),after),((1,),dict(after,runtime_id=[90])),((1,),dict(after,value="exam"))]:
            self.assertFalse(e.read_action_receipt(before,e.Scene("Fixture",window,[control]),action))

    def test_web_search_keeps_site_and_browser_through_understanding(self):
        goal="打开抖音网页版，然后搜索音乐"
        plan=e.scope(goal)
        self.assertFalse(plan.open_only)
        self.assertEqual(plan.url,"https://www.douyin.com/")
        interpreted=e.understand(plan,lambda *_:{"apps":["抖音网页版"],"conditions":["可见搜索结果"]})
        self.assertEqual(interpreted.apps,("默认浏览器",))
        self.assertEqual(interpreted.url,plan.url)
        self.assertEqual(interpreted.goal,goal)

    def test_web_local_and_unknown_targets_with_followup_actions(self):
        for label in ("bilibili网页版","B站网页版","抖音网页版","未知演示网站","计算器"):
            goal=f"打开{label}，然后搜索音乐，点开第一个视频播放"
            plan=e.scope(goal)
            self.assertEqual(plan.goal,goal)
            self.assertEqual(e.split_actions(e.split_actions(goal)[1]),["搜索音乐","点开第一个视频播放"])
            if label=="计算器":
                self.assertFalse(plan.url)
            else:
                self.assertEqual(plan.apps,("默认浏览器",))
                self.assertEqual(plan.search_only,label=="未知演示网站")

    def test_search_then_play_separates_the_action_from_the_query(self):
        for join in ("并","，并","，然后","并且"):
            self.assertEqual(e.split_actions("搜索肥肥陈不肥"+join+"播放第一个视频"),["搜索肥肥陈不肥","播放第一个视频"])
        self.assertEqual(e.split_actions("搜索“合并播放”"),["搜索“合并播放”"])

    def test_settings_goals_keep_page_and_requested_state(self):
        self.assertEqual(e.scope("打开电脑的显示设置").apps,("Windows 设置",))
        self.assertIn("显示",e.scope("打开电脑的显示设置").goal)
        self.assertEqual(e.scope("关闭夜间模式").goal,"关闭夜间模式")

    def test_scope_is_product_independent(self):
        self.assertEqual(e.scope("打开紫晶工作台，切换到显示模式").apps,("紫晶工作台",))
        self.assertEqual(e.scope("打开星云笔记，然后打开蓝海查看器，查看信息").apps,("星云笔记","蓝海查看器"))
        self.assertTrue(e.scope("打开陌生软件").open_only)
        self.assertIsNone(e.scope("如何打开陌生软件"))
    def test_no_alias_table_needed_and_no_guess(self):
        rows=[dict(Name="蓝海编辑器",AppID="a"),dict(Name="星云工作台",AppID="b")]
        self.assertEqual(e.app_choices("蓝海",rows,lambda *a:None)["AppID"],"a")
        self.assertIsNone(e.app_choices("未安装应用",rows,lambda *a:{"id":"invented"}))
        self.assertIsNone(e.app_choices("蓝海",rows+[dict(Name="蓝海编辑器",AppID="c")],lambda *a:None))
    def test_semantic_alias_binds_only_inventory_id(self):
        rows=[dict(Name="Visual Studio Code",AppID="actual"),dict(Name="Text editor",AppID="other")]
        self.assertEqual(e.app_choices("代码编辑器VSCode",rows,lambda p,s:{"id":"A1"})["AppID"],"actual")
        self.assertIsNone(e.app_choices("代码编辑器VSCode",rows,lambda p,s:{"id":"malicious.exe"}))
    def test_unknown_app_different_ids_and_dynamic_recovery(self):
        for name in ("Alpha Tool","陌生软件"):
            d=Desk();calls=[0]
            def model(prompt,schema,image=None):
                if "conditions" in schema["properties"]:return {"apps":[],"conditions":[]}
                if "verified" in schema["properties"]:return {"verified":True}
                ids=schema["properties"]["target"]["enum"]
                calls[0]+=1
                if calls[0]==1:return dict(action="click",target=next(i for i in ids if i.startswith("A")),reason="test wrong path")
                if d.mode==0:return dict(action="click",target=next(i for i in ids if i.startswith("B")),reason="alternate")
                if d.mode==1:return dict(action="click",target=next(i for i in ids if i.startswith("C")),reason="display")
                return dict(action="done",target=next(i for i in ids if i.startswith("D")),reason="visible proof")
            result=e.run(e.Scope("启用显示模式",(name,)),d,model,lambda t:None)
            self.assertEqual(result.outcome,"verified",result)
            self.assertEqual(d.actions,[("click","Options"),("click","Advanced"),("click","Display")])
            self.assertGreater(d.n,4)
    def test_proof_is_not_action_button_or_single_frame(self):
        one=e.Scene("x",(1,),[row("a","Complete")])
        self.assertIsNone(e.same_fact(one,one,one.rows[0]))
        a=e.Scene("x",(1,),[row("a","Display mode active","Text")])
        b=e.Scene("x",(2,),[row("b","Display mode active","Text")])
        self.assertIsNone(e.same_fact(a,b,a.rows[0]))
        b=e.Scene("x",(1,),[row("b","Display mode inactive","Text")])
        self.assertIsNone(e.same_fact(a,b,a.rows[0]))
    def test_sensitive_duplicate_and_fake_target_are_blocked(self):
        rows=[row("a","发送"),row("b","Options",x=10),row("c","Options",x=110)]
        scene=e.Scene("x",(1,),rows)
        for target in ("a","b","imaginary"):
            with self.assertRaises(ValueError):e.action_for(scene,{"action":"click","target":target},"打开工具")
    def test_general_navigation_does_not_choose_unrelated_function_button(self):
        scene=e.Scene("fixture",(1,),[row("x","平方"),row("y","打开导航菜单",x=110)])
        with self.assertRaises(ValueError):e.action_for(scene,{"action":"click","target":"x"},"切换到科学模式")
        self.assertEqual(e.action_for(scene,{"action":"click","target":"y"},"切换到科学模式")["evidence"]["text"],"打开导航菜单")
    def test_actual_single_navigation_state_stops_before_extra_model_actions(self):
        scope=e.Scope("打开任意工具，切换到专业模式",("任意工具",))
        state=row("a","专业 任意工具模式","Text",label_origin="name")
        scene=e.Scene("任意工具",(1,),[state])
        self.assertIs(e.direct_navigation_proof(scope,scene),state)
        self.assertIsNone(e.direct_navigation_proof(e.Scope("打开任意工具，切换到专业模式，然后输入数据",("任意工具",)),scene))
        selected=row("b","专业模式","ListItem",selected=False,label_origin="name")
        self.assertIsNone(e.direct_navigation_proof(scope,e.Scene("任意工具",(1,),[selected])))
        selected["selected"]=True
        self.assertIs(e.direct_navigation_proof(scope,e.Scene("任意工具",(1,),[selected])),selected)
        class Already:
            def open(self,name):pass
            def stop(self):return False
            def observe(self):return scene
        def model(prompt,schema,image=None):
            self.assertIn("conditions",schema["properties"]) # only initial understanding
            return {"apps":[],"conditions":[]}
        self.assertEqual(e.run(scope,Already(),model,lambda t:None).outcome,"verified")
    def test_native_selection_is_generic_not_label_click(self):
        button=row("a","任意模式","ListItem",selected=False,label_origin="name")
        tooltip=row("t","任意模式","Text",x=130)
        tooltip["source"]="ocr"
        scene=e.Scene("another app",(1,),[button,tooltip])
        action=e.action_for(scene,{"action":"click","target":"a"},"切换到任意模式")
        self.assertEqual(action["action"],"native_state")
        self.assertIs(action["desired_state"],True)
        self.assertIsNone(e.same_fact(scene,scene,tooltip))
    def test_negated_action_must_never_be_clicked(self):
        scene=e.Scene("fixture",(1,),[row("a","开始计时"),row("b","秒表",x=110)])
        with self.assertRaises(ValueError):e.action_for(scene,{"action":"click","target":"a"},"切换到秒表页面，不启动计时")
        self.assertEqual(e.action_for(scene,{"action":"click","target":"b"},"切换到秒表页面，不启动计时")["evidence"]["text"],"秒表")
    def test_dense_controls_keep_actual_navigation_in_context(self):
        rows=[row("X"+str(i),"功能"+str(i),x=100+i*80) for i in range(30)]
        rows.append(row("N","导航菜单",x=12))
        got=e.compact(e.Scene("fixture",(1,),rows),"切换到高级模式",8)
        self.assertIn("N",[x["id"] for x in got])
    def test_no_repeat_after_unknown_dispatch(self):
        d=Desk()
        def reject(*a):raise globals()["d"].PossiblyDispatched("unknown")
        d.apply=reject
        result=e.run(e.Scope("显示模式",("陌生软件",)),d,lambda p,s,i:{"apps":[],"conditions":[]} if "conditions" in s["properties"] else {"action":"click","target":next(x for x in s["properties"]["target"]["enum"] if x.startswith("B")),"reason":"test"},lambda t:None)
        self.assertEqual(result.outcome,"unverified")
    def test_model_can_not_generate_arbitrary_text_or_enter_submit(self):
        field=row("f","Search","Edit",value_known=True,value="")
        field["focused"]=True;field["editable"]=True
        scene=e.Scene("x",(1,),[field])
        with self.assertRaises(ValueError):e.action_for(scene,{"action":"type","text":"not requested"},"搜索原文")
        with self.assertRaises(ValueError):e.action_for(scene,{"action":"key","key":"enter"},"搜索原文")
        self.assertEqual(e.action_for(scene,{"action":"type","text":"原文"},"搜索原文")["text"],"原文")

if __name__=="__main__":unittest.main()
