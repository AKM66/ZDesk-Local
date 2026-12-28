"""Adaptive local screen tests; --smoke does real OCR / isolated own WPF only."""
import base64,subprocess,sys,time,unittest
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageFont
import screen_local as s
BOX=(0,0,2560,1440)
def ocr(i,text,x,y,**extra):
    return dict(id="O"+str(i),text=text,source="ocr",role="word",rect=(x,y,x+40,y+12),focused=False,editable=False,**extra)

def small_text_image():
    im=Image.new("RGB",(2560,1440),"#252a32");d=ImageDraw.Draw(im)
    labels=[((34,80),"Vision settings",12,"#a2a7b0"),((1500,120),"高级设置",12,"#c5c8d0"),((180,900),"显示面板",13,"#9ba2aa"),((1900,1100),"Export results",10,"#f7f7f7"),((200,1300),"Search tools",10,"#7b838d"),((2100,80),"运行模式",14,"#9299a1")]
    for pos,t,sz,c in labels:d.text(pos,t,font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",sz),fill=c)
    return im,labels

class Adaptive(unittest.TestCase):
    def test_small_real_text_strip_geometry_and_budget(self):
        im,labels=small_text_image()
        strips=s.text_strip_regions(im)
        for pos,label,sz,c in labels[:4]:
            if label=="高级设置":continue
            self.assertTrue(any(r[0]<=pos[0]+3<=r[2] and r[1]<=pos[1]+8<=r[3] for r in strips),label)
        seed=[dict(id="U1",source="uia",role="Button",text="",runtime_id=[7,8],rect=(100,200,180,235))]
        specs=s.adaptive_crops(im,BOX,seed)
        self.assertLessEqual(len(specs),8)
        self.assertTrue(any(mode=="native" and r[0]<=100<=r[2] for r,mode in specs))
        self.assertTrue(any(mode=="tile" for r,mode in specs))
    def test_batch_coordinates_and_cut_fragments(self):
        im=Image.new("RGB",(800,600),"black");box=(0,0,*im.size)
        specs=[((200,100,400,200),"strip"),((0,0,200,100),"tile")]
        with patch.object(s,"adaptive_crops",return_value=specs),patch.object(s,"probe_batch",return_value=[
            {"ocr":[{"text":"edge","role":"word","rect":[0,10,60,30],"line_id":1},
                    {"text":"label","role":"word","rect":[20,20,60,40],"line_id":1}]},
            {"ocr":[{"text":"top","role":"word","rect":[0,0,80,40],"line_id":1}]}]) as run:
            batches,errors=s.adaptive_region_ocr(im,box,[])
        self.assertFalse(errors);self.assertEqual(run.call_count,1)
        self.assertEqual([r["text"] for r in batches[0]],["label"])
        self.assertEqual(batches[0][0]["rect"],[220,120,260,140])
        self.assertEqual(batches[1][0]["rect"],[0,0,40,20])
        self.assertNotEqual(batches[0][0]["line_id"],batches[1][0]["line_id"])
    def test_full_budget_preserves_new_literal_and_existing_ids(self):
        seed=[ocr(i,"irrelevant "+str(i),i*2,10) for i in range(1,s.MAX_TARGETS+1)]
        added=ocr(1,"Wanted",100,200,ocr_origin="strip")
        new=s.merge_targets(seed,[added],"点击Wanted")
        self.assertEqual(len(new),s.MAX_TARGETS)
        hit=next(t for t in new if t["text"]=="Wanted")
        self.assertNotEqual(hit["id"],"O1")
        self.assertEqual(next(t for t in new if t["text"]=="irrelevant 1")["id"],"O1")
        self.assertEqual(len({t["id"] for t in new}),len(new))
    def test_distinct_duplicates_not_hidden_by_capacity(self):
        seed=[ocr(i,"irrelevant "+str(i),i,10) for i in range(1,s.MAX_TARGETS+1)]
        a=ocr(1,"Help",50,200);b=ocr(2,"Help",350,300)
        rows=s.merge_targets(seed,[a,b],"点击帮助")
        self.assertEqual(len([t for t in rows if t["text"]=="Help"]),2)
        self.assertIsNone(s.exact_click("点击帮助",rows))
    def test_conflicting_or_enhanced_only_ocr_never_auto(self):
        a=ocr(1,"Help",30,50)
        b=ocr(2,"Held",31,51,ocr_origin="strip")
        rows=s.merge_targets([a],[b],"点击Help")
        hit=next(t for t in rows if t["text"]=="Help")
        self.assertTrue(hit["ocr_conflicted"])
        self.assertIsNone(s.exact_click("点击Help",rows))
        self.assertTrue(s.resolve_action({"action":"click","target":hit["id"]},rows,BOX)["manual_only"])
        enhanced=ocr(3,"Clear",100,200,ocr_variant="contrast")
        self.assertIsNone(s.exact_click("点击Clear",[enhanced]))
        raw=ocr(4,"Clear",100,200,ocr_variant="raw")
        merged=s.merge_targets([enhanced],[raw],"点击Clear")
        self.assertIsNotNone(s.exact_click("点击Clear",merged))
    def test_uncertain_evidence_never_readonly_proof(self):
        a=ocr(1,"进度：已完成",20,20,ocr_variant="contrast")
        b=ocr(2,"进度：已完成",200,100,ocr_conflicted=True)
        c=ocr(3,"Next",300,150,ambiguous=True)
        self.assertFalse(s.trustworthy_observation(a))
        self.assertFalse(s.trustworthy_observation(b))
        self.assertFalse(s.trustworthy_observation(c))
        self.assertIsNone(s.unique_observed_control([a]))
        self.assertIsNone(s.unique_observed_control([c]))
        self.assertFalse(s.chat_evidence([a,b,c]))
        self.assertIsNone(s.evidence_answer("进度是什么",[a,b]))
        trustworthy=ocr(4,"Next",20,20)
        uncertain_duplicate=ocr(5,"Next",400,300,ocr_variant="contrast")
        self.assertIsNone(s.unique_observed_control([trustworthy,uncertain_duplicate]))
    def test_failed_batch_preserves_existing_evidence(self):
        im=Image.new("RGB",(800,600),"black");seed=[ocr(1,"Next",20,20)]
        with patch.object(s,"adaptive_crops",return_value=[((0,0,400,300),"tile")]),patch.object(s,"probe_batch",side_effect=RuntimeError("fixture")):
            result,errors,_=s.augment_regions(im,(0,0,*im.size),seed,"点击Next")
        self.assertEqual(result[0]["id"],"O1");self.assertTrue(errors)

FIXTURE=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase
$w=[Windows.Window]::new();$w.Title='ZDesk isolated dense UIA fixture'
$w.ShowActivated=$false;$w.ShowInTaskbar=$false;$w.Width=540;$w.Height=320
$w.Left=[Windows.SystemParameters]::WorkArea.Right-545;$w.Top=[Windows.SystemParameters]::WorkArea.Bottom-325
$w.WindowStyle='None';$w.ResizeMode='NoResize';$w.Topmost=$false
$c=[Windows.Controls.Canvas]::new();$w.Content=$c
for($i=0;$i -lt 165;$i++){
 $t=[Windows.Controls.TextBlock]::new();$t.Text='Cell '+$i;$t.FontSize=10
 [Windows.Controls.Canvas]::SetLeft($t,8+($i%15)*35)
 [Windows.Controls.Canvas]::SetTop($t,8+[Math]::Floor($i/15)*18)
 $c.Children.Add($t)|Out-Null
}
foreach($i in @(0,1)){
 $b=[Windows.Controls.Button]::new();$b.Content='Late action '+$i;$b.Width=150;$b.Height=36
 [Windows.Automation.AutomationProperties]::SetAutomationId($b,'QA_Late'+$i)
 [Windows.Controls.Canvas]::SetLeft($b,20+$i*180);[Windows.Controls.Canvas]::SetTop($b,260)
 $c.Children.Add($b)|Out-Null
}
$w.Show();$w.UpdateLayout()
$hwnd=([Windows.Interop.WindowInteropHelper]::new($w)).Handle
[Console]::WriteLine('HWND '+$hwnd.ToInt64());[Console]::Out.Flush()
$close=[Windows.Threading.DispatcherTimer]::new();$close.Interval=[TimeSpan]::FromSeconds(12)
$close.Add_Tick({$close.Stop();$w.Close();[Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()})
$close.Start();[Windows.Threading.Dispatcher]::Run()
"""

def smoke():
    im,labels=small_text_image()
    t=time.perf_counter();seed,errors,_=s.inspect_frame(0,im,BOX);print("full OCR",round(time.perf_counter()-t,2),errors)
    t=time.perf_counter();legacy=s.make_targets({"ocr":s.region_ocr(im)},BOX);print("legacy OCR",round(time.perf_counter()-t,2))
    t=time.perf_counter();deep,errors,_=s.augment_regions(im,BOX,seed,"点击Export results");print("adaptive OCR",round(time.perf_counter()-t,2),errors)
    def has(rows,pos,label):return any(s.canonical(x["text"])==s.canonical(label) and abs(x["rect"][0]-pos[0])<20 and abs(x["rect"][1]-pos[1])<20 for x in rows)
    for pos,label,_,_ in labels:
        print(label,*[has(rows,pos,label) for rows in (seed,legacy,deep)])
    assert has(deep,labels[3][0],labels[3][1])
    fg=s.USER.GetForegroundWindow()
    proc=subprocess.Popen(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-STA","-EncodedCommand",base64.b64encode(FIXTURE.encode("utf-16-le")).decode("ascii")],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        line=proc.stdout.readline().strip();assert line.startswith("HWND "),line
        hwnd=int(line.split()[1]);t=time.perf_counter();data=s.probe(hwnd)
        found=[r for r in data["uia"] if r.get("automation_id") in ("QA_Late0","QA_Late1")]
        print("dense UIA",round(time.perf_counter()-t,2),data.get("uia_scan"),len(data["uia"]),[(r["text"],r["runtime_id"]) for r in found])
        assert len(found)==2,[(r.get("role"),r.get("automation_id"),r.get("text")) for r in data["uia"]]
        assert all(r["invokable"] for r in found)
        assert s.USER.GetForegroundWindow()==fg,"fixture unexpectedly activated"
    finally:
        if proc.poll() is None:proc.terminate()
        proc.wait(timeout=5)
    print("PASS isolated dense UIA, foreground unchanged, fixture closed")

if __name__=="__main__":
    if "--smoke" in sys.argv:smoke()
    else:unittest.main()
