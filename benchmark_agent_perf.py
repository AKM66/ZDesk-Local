"""Opt-in synthetic cold/warm timing. No user files, no screen capture, no audio device."""
import argparse,json,tempfile,time
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageFont
import agent,adaptive_agent,office_local,screen_local as screen,model_local

class Meter:
    def __init__(self):self.requests=[];self.real=agent.urlopen
    def open(self,req,timeout=90):
        started=time.perf_counter()
        response=self.real(req,timeout=timeout)
        record={"wall_s":None,"first_delta_s":None,"load_s":None,"prompt_s":None,"eval_s":None,"eval_count":None}
        self.requests.append(record)
        class Proxy:
            def __enter__(self):self.inner=response.__enter__();return self
            def __exit__(self,*args):
                record["wall_s"]=round(time.perf_counter()-started,3)
                return response.__exit__(*args)
            def _observe(self,data):
                try:
                    chunk=json.loads(data)
                    if chunk.get("message",{}).get("content") and record["first_delta_s"] is None:
                        record["first_delta_s"]=round(time.perf_counter()-started,3)
                    for key,name in (("load_duration","load_s"),("prompt_eval_duration","prompt_s"),("eval_duration","eval_s")):
                        if key in chunk:record[name]=round(chunk[key]/1e9,3)
                    if "eval_count" in chunk:record["eval_count"]=chunk["eval_count"]
                except (ValueError,TypeError,AttributeError):pass
            def read(self,*args):
                data=self.inner.read(*args);self._observe(data);return data
            def __iter__(self):
                for line in self.inner:
                    self._observe(line);yield line
        return Proxy()

def timed_agent():
    try:
        with agent.LOCAL_OPENER.open("http://127.0.0.1:11435/api/ps",timeout=3) as r:
            resident=[x["name"] for x in json.load(r).get("models",[])]
    except Exception:resident=[]
    print(json.dumps({"resident_before":resident,"profile":model_local.load_profile()},ensure_ascii=False),flush=True)
    for i in range(2):
        meter=Meter()
        with tempfile.TemporaryDirectory(prefix="ZDesk-Perf-") as folder,patch("agent.urlopen",side_effect=meter.open):
            root=Path(folder);a=root/"a.txt";b=root/"b.txt";dest=root/"report.docx"
            a.write_text("测试资料：温度传感器共有7个。",encoding="utf-8");b.write_text("测试资料：继电器共有9个。",encoding="utf-8")
            scope=adaptive_agent.compile_scope(f"把 {a} 和 {b} 的资料汇总并保存到 {dest}")
            t=time.perf_counter()
            res=adaptive_agent.run(scope,agent.ask_adaptive_skill,agent.ask_workflow_content)
            elapsed=round(time.perf_counter()-t,3)
            text=office_local.read_data(dest)["text"] if res.completed and dest.exists() else ""
            ok=bool(res.completed and ("7" in text or "七" in text) and ("9" in text or "九" in text) and a.read_text(encoding="utf-8")=="测试资料：温度传感器共有7个。" and b.read_text(encoding="utf-8")=="测试资料：继电器共有9个。")
            print(json.dumps({"benchmark":"workflow","round":i+1,"verified":ok,"elapsed_s":elapsed,"model_requests":meter.requests},ensure_ascii=False),flush=True)
    meter=Meter()
    starts=[]
    with patch("agent.urlopen",side_effect=meter.open):
        t=time.perf_counter()
        text=agent.ask_chat([{"role":"user","content":"请用一句话说明你是本地电脑助手。"}],lambda d:starts.append(time.perf_counter()-t) if not starts else None,fallback=False)
        print(json.dumps({"benchmark":"chat","valid":bool(text.strip()),"first_delta_s":round(starts[0],3) if starts else None,"elapsed_s":round(time.perf_counter()-t,3),"requests":meter.requests},ensure_ascii=False),flush=True)

def timed_screen():
    image=Image.new("RGB",(860,480),"#273747")
    d=ImageDraw.Draw(image)
    font=ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc",32)
    d.text((70,65),"连接状态：失败",font=font,fill="white")
    d.rounded_rectangle((66,170,310,234),radius=8,fill="#4a88d0")
    d.text((100,177),"重新连接",font=font,fill="white")
    d.rounded_rectangle((380,170,580,234),radius=8,fill="#c0c0c0")
    d.text((416,177),"取消",font=font,fill="black")
    box=(0,0,image.width,image.height)
    for deep in (False,True):
        results=[]
        for _ in range(2):
            t=time.perf_counter()
            targets,errors,_=screen.inspect_frame(0,image,box,deep=deep)
            plan=screen.exact_plan("点击重新连接",targets)
            results.append({"elapsed_s":round(time.perf_counter()-t,3),"recognized":any("重新连接" in screen.canonical(x["text"]) for x in targets),"valid_plan":bool(plan and plan.get("action")=="click"),"errors":len(errors)})
        print(json.dumps({"benchmark":"screen_deep" if deep else "screen_full","results":results},ensure_ascii=False),flush=True)
    results=[]
    for _ in range(2):
        t=time.perf_counter()
        targets,errors,phases,plan,source=screen.inspect_for_action(0,image,box,"点击重新连接")
        results.append({"elapsed_s":round(time.perf_counter()-t,3),"valid_plan":bool(plan and plan.get("action")=="click"),"phases":{k:round(v,3) for k,v in phases.items()},"errors":len(errors)})
    print(json.dumps({"benchmark":"screen_lazy","results":results},ensure_ascii=False),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--screen-only",action="store_true");parser.add_argument("--agent-only",action="store_true")
    args=parser.parse_args()
    if not args.screen_only:timed_agent()
    if not args.agent_only:timed_screen()
