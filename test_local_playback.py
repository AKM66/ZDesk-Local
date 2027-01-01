import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import conversation_intent
import general_local
import local_playback


class LocalPlaybackTests(unittest.TestCase):
    def test_player_transport_and_per_app_volume_intents(self):
        for command,detail in [("暂停","pause"),("播放上一首","previous"),("声音小一点","delta:-10"),
                               ("音量调高","delta:10"),("打开酷狗，音量调到30%","volume:30")]:
            goal=general_local.compile_goal(command)
            self.assertEqual((goal.kind,goal.detail),("media_control",detail))
        self.assertEqual(general_local.compile_goal("下一首").detail,"catalogue:next")

    def test_compact_app_action(self):
        import general_local,task_local
        for app in ("酷狗","酷狗音乐"):
            goal=general_local.compile_goal("帮我打开"+app+"播放舍得")
            self.assertEqual((goal.kind,goal.app,goal.subject),("player_track",app,"舍得"))
        self.assertIsNone(task_local.direct_request("打开酷狗播放舍得"))
        self.assertEqual(general_local.split_app("打开WPS搜索年度报告"),("WPS","搜索年度报告"))
        self.assertEqual(task_local.direct_request("打开酷狗播放器")["label"],"酷狗播放器")

    def test_parse_original_and_file(self):
        goal=general_local.compile_goal("打开酷狗，播放我是真的爱上你")
        self.assertEqual((goal.kind,goal.app,goal.subject),("player_track","酷狗","我是真的爱上你"))
        self.assertEqual(general_local.compile_goal("打开酷狗，播放本地歌曲示例").kind,"local_playback")
        self.assertEqual(general_local.compile_goal("打开酷狗，播放“D:/音乐/A.wav”").path,"D:/音乐/A.wav")

    def test_search_then_play_separates_title(self):
        for command in ("打开酷狗搜索QA示例并播放第一首歌曲","打开酷狗，搜索QA示例，然后播放单曲下的第一个音乐"):
            goal=general_local.compile_goal(command)
            self.assertEqual((goal.kind,goal.subject),("player_track","QA示例"))
        video=general_local.compile_goal("打开浏览器，搜索QA示例并播放第一个视频")
        self.assertTrue(video is None or video.kind!="player_track")

    def test_matches_keep_distinct_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ("甲 - 歌曲.mp3","乙 - 歌曲.flac","歌曲精选.wav","歌曲.exe"):
                (root/name).touch()
            self.assertEqual(len(local_playback.matches("歌曲",[root,root],lambda:False)),2)

    def test_receipt_requires_consecutive_reads(self):
        with patch.object(local_playback,"playing",side_effect=[True,False,True,True]) as read,patch.object(local_playback.time,"sleep"):
            self.assertTrue(local_playback.verify("A",{"player"},lambda:False))
            self.assertEqual(read.call_count,4)

    def test_unknown_app_task_preserves_tail(self):
        source="打开酷狗，看看界面里有哪些栏目"
        self.assertIsNone(conversation_intent.interpret(source,dict(kind="open",app="酷狗",subject="")))
        self.assertEqual(conversation_intent.interpret(source,dict(kind="desktop",app="酷狗",subject="")),
                         ("action","自主操作：打开酷狗，看看界面里有哪些栏目"))


class CatalogueHandoffTests(unittest.TestCase):
    def _scene(self,rows):
        import computer_use_local as engine
        return engine.Scene("Test player",(1,),rows,object())

    def test_search_scope_restored_and_double_read(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from test_general_search_profile import row
        import computer_runtime_local as runtime
        import computer_use_local as engine
        field=row("F","Search",focused=True,value="")
        filled=dict(field,value="QA track")
        heading=row("H","Search results QA track","Text",x=10,y=80)
        result=row("R","QA track","ListItem",y=140)
        views=[self._scene([field]),self._scene([filled]),self._scene([heading,result]),self._scene([heading,result])]
        backend=SimpleNamespace(goal="播放QA track",stop=lambda:False,observe=Mock(side_effect=views),wait=Mock(),progress=Mock(),d=SimpleNamespace(guard=lambda raw:True))
        actions=[]
        def apply(scene,action):
            self.assertEqual(backend.goal,"搜索QA track")
            actions.append(action)
            if action["action"]=="key_tap":
                engine.action_for(scene,{"action":"key","key":"enter"},backend.goal)
        backend.apply=apply
        result=runtime.Backend.locate_track(backend,"QA track")
        self.assertIn("尚未核验播放",result)
        self.assertEqual([a["action"] for a in actions],["type","key_tap"])
        self.assertEqual(backend.goal,"播放QA track")
        self.assertEqual(backend.observe.call_count,4)

    def test_uncertain_enter_not_repeated(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from test_general_search_profile import row
        import computer_runtime_local as runtime
        import desktop_control_local as desktop
        filled=row("F","Search",focused=True,value="QA track")
        backend=SimpleNamespace(goal="播放QA track",stop=lambda:False,observe=Mock(return_value=self._scene([filled])),wait=Mock(),progress=Mock(),d=SimpleNamespace(guard=lambda raw:True),apply=Mock(side_effect=desktop.PossiblyDispatched("unknown")))
        self.assertIn("不明确",runtime.Backend.locate_track(backend,"QA track"))
        self.assertEqual(backend.apply.call_count,1)
        self.assertEqual(backend.goal,"播放QA track")

    def test_cancelled_receipt_never_succeeds(self):
        active=[True,True,False]
        with patch.object(local_playback,"playing",return_value=True),patch.object(local_playback.time,"sleep"):
            self.assertFalse(local_playback.verify("QA track",{"player"},lambda:not active.pop(0)))


    def test_worker_dispatches_only_unique_local_file_and_verifies(self):
        import agent
        from types import SimpleNamespace
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); target=root/"QA track.wav"; target.touch()
            goal=general_local.compile_goal('打开酷狗，播放“'+str(target)+'”')
            lease=SimpleNamespace(version=11)
            d=SimpleNamespace(hwnd=17,valid=lambda:True,activate=lambda:lease,lease_guard=lambda version,hwnd:(version,hwnd)==(11,17))
            backend=SimpleNamespace(d=d,target_item={"AppID":"Kugou","Name":"酷狗"},stop=lambda:False)
            fake=SimpleNamespace(generation=1,root=SimpleNamespace(after=Mock()),open_task_app=Mock(return_value=backend),wait_human_worker=lambda generation:True,system_finished=Mock(),progress=Mock())
            with patch.object(agent.app_actions,"window_executable_path",return_value=str(root/"KuGou.exe")),patch.object(agent,"known_folder_path",return_value=str(root)),patch.object(agent.local_playback,"library_roots",return_value=[root]),patch.object(agent.local_playback,"verify",return_value=True) as verify,patch.object(agent.subprocess,"Popen") as launch:
                agent.App.local_playback_worker(fake,1,goal)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0],[str(root/"KuGou.exe"),str(target)])
            self.assertEqual(verify.call_args.args[0],"QA track")
            self.assertEqual(fake.root.after.call_args.args[-1],"verified")


    def test_single_click_requires_library_authorization_and_live_guard(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        control=SimpleNamespace(guard=Mock(return_value=True),click=Mock())
        scene=SimpleNamespace(raw=object());row={"text":"QA track","rect":(10,20,90,40),"source":"uia","role":"ListItem"}
        self.assertFalse(local_playback.dispatch_verified_library_row(control,scene,row))
        control.click.assert_not_called()
        self.assertTrue(local_playback.dispatch_verified_library_row(control,scene,row,authorized_library=True))
        control.click.assert_called_once_with(scene.raw,row["rect"],"已核验的媒体列表项",double=False)
        control.guard.return_value=False
        self.assertFalse(local_playback.dispatch_verified_library_row(control,scene,row,authorized_library=True))
        self.assertEqual(control.click.call_count,1)


    def test_filled_search_box_detected_with_contour_and_not_fixed_position(self):
        from types import SimpleNamespace
        from PIL import Image,ImageDraw
        for dx,dy in ((0,0),(125,90)):
            f=Image.new("RGB",(1500,1000),(55,60,144));d=ImageDraw.Draw(f)
            d.rounded_rectangle((345+dx,45+dy,570+dx,93+dy),radius=5,fill=(65,70,149),outline=(72,77,155))
            rows=[dict(source="ocr",role="line",text="Q 旧歌名",rect=(357+dx,58+dy,455+dx,80+dy)),
                  dict(source="ocr",role="word",text="Q",rect=(357+dx,58+dy,379+dx,80+dy))]
            scene=SimpleNamespace(raw=SimpleNamespace(frame=f,box=(dx,dy,1300+dx,900+dy)),rows=rows)
            field=local_playback.catalogue_search_box(scene)
            self.assertIsNotNone(field)
            self.assertEqual(field["value"],"旧歌名")
            self.assertTrue(field["rect"][0]<field["click"][0]<field["rect"][2])
            f2=Image.new("RGB",(1500,1000),(55,60,144));scene.raw.frame=f2
            self.assertIsNone(local_playback.catalogue_search_box(scene))
    def test_highlighted_search_field_without_ocr_words(self):
        from types import SimpleNamespace
        from PIL import Image,ImageDraw
        f=Image.new("RGB",(1300,900),(55,60,144));d=ImageDraw.Draw(f)
        d.rounded_rectangle((345,45,795,93),radius=5,fill=(65,70,149),outline=(72,77,155))
        d.ellipse((357,58,376,77),outline=(247,247,247),width=2)
        d.line((373,74,379,80),fill=(247,247,247),width=2)
        d.rectangle((392,57,475,82),fill=(155,202,235))
        scene=SimpleNamespace(rows=[],raw=SimpleNamespace(frame=f,box=(0,0,1300,900)))
        hit=local_playback.catalogue_search_box(scene)
        self.assertIsNotNone(hit)
        self.assertIsNone(hit["value"])
        self.assertGreater(hit["rect"][2]-hit["rect"][0],350)
    def test_exact_query_rejects_append_and_partial_ocr(self):
        from PIL import Image
        import screen_local as screen
        f=Image.new("RGB",(200,100));field=dict(editor=(0,0,140,40))
        def batch(*words):return {"ocr":[dict(text=w,role="word",line_id=1,rect=(15*i,0,15*i+10,20)) for i,w in enumerate(words)]}
        with patch.object(screen,"probe_batch",return_value=[batch("旧歌","新歌")]*4):
            self.assertFalse(local_playback.catalogue_query_exact(f,field,"新歌"))
        with patch.object(screen,"probe_batch",return_value=[batch("新","歌"),batch("新歌"),batch(""),batch("旧")]):
            self.assertTrue(local_playback.catalogue_query_exact(f,field,"新歌"))
    def test_second_and_next_are_not_part_of_title(self):
        goal=general_local.compile_goal("打开酷狗搜索QA示例并播放第二首歌曲")
        self.assertEqual((goal.subject,goal.detail),("QA示例","catalogue:2"))
        goal=general_local.compile_goal("打开酷狗，播放下一首")
        self.assertEqual((goal.kind,goal.detail),("catalogue_navigation","catalogue:next"))
        goal=general_local.compile_goal("打开酷狗，搜索歌曲QA示例")
        self.assertEqual((goal.kind,goal.subject),("catalogue_search","QA示例"))

    def test_number_crop_requires_two_reads_and_actual_query(self):
        from types import SimpleNamespace
        from PIL import Image
        import screen_local as screen
        def r(text,x,y,w=45,h=20):return dict(text=text,source="ocr",role="line",rect=(x,y,x+w,y+h))
        rows=[r("Q QA",220,30),r("综合",100,100),r("单曲",200,100),r("视频",300,100),r("歌单",400,100),r("专辑",500,100),r("播放全部",150,170,80),r("囤下载全部",280,170,90),r("QA Track",220,300,120),r("QA Live",220,410,120),r("单曲",100,240)]
        frame=Image.new("RGB",(900,600))
        scene=SimpleNamespace(rows=rows,raw=SimpleNamespace(frame=frame,box=(0,0,900,600)))
        def fake(images):
            return [{"ocr":[dict(text="01",rect=[1,39*k,10,41*k]),dict(text="02",rect=[1,149*k,10,151*k])]} for k in (3,4)]
        with patch.object(screen,"probe_batch",side_effect=fake):
            self.assertEqual(local_playback.single_result(scene,"QA",1)["text"],"QA Track")
            self.assertEqual(local_playback.single_result(scene,"QA",2)["text"],"QA Live")
            self.assertIsNone(local_playback.single_result(scene,"OTHER",1))
        with patch.object(screen,"probe_batch",return_value=[{"ocr":[]},{"ocr":[]} ]):
            self.assertIsNone(local_playback.single_result(scene,"QA",1))


    def test_default_first_and_change_one_only_in_recent_catalogue_context(self):
        self.assertEqual(general_local.compile_goal("打开酷狗播放QA示例").detail,"catalogue:1")
        cursor=("酷狗","QA示例",1,False,100.0)
        self.assertEqual(general_local.catalogue_followup("换一个",cursor,"已核验单曲列表第1首",120.0),"打开酷狗，播放下一首")
        self.assertIsNone(general_local.catalogue_followup("换一个",cursor,"计算器结果",120.0))
        self.assertIsNone(general_local.catalogue_followup("换一个",cursor,"已核验单曲列表第1首",500.0))
