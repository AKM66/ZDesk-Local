"""Opt-in real Windows ZDesk UI acceptance against an isolated, randomized canvas fixture."""
import ctypes, json, os, subprocess, sys, tempfile, time
from pathlib import Path
import tkinter as tk
from PIL import ImageTk
import agent, visual_agent as v
from benchmark_visual_agent import PAGES, GOAL, build

def fixture(state,seed):
    root=tk.Tk();root.title("ZDesk autonomous QA canvas");root.geometry("880x560+220+160")
    root.resizable(False,False);canvas=tk.Canvas(root,width=880,height=560,highlightthickness=0);canvas.pack()
    stage=0;regions={};wanted=None;photo=None
    def render():
        nonlocal regions,wanted,photo
        image,regions,wanted=build(stage,seed);photo=ImageTk.PhotoImage(image)
        canvas.delete("all");canvas.create_image(0,0,anchor="nw",image=photo)
        root.update_idletasks()
        hwnd=agent.USER.GetAncestor(root.winfo_id(),2)
        state.write_text(json.dumps({"hwnd":hwnd,"stage":stage}),encoding="utf-8")
    def click(e):
        nonlocal stage
        if wanted:
            l,t,r,b=regions[wanted]
            if l<=e.x<=r and t<=e.y<=b:stage+=1;render()
    canvas.bind("<Button-1>",click)
    render();root.lift()
    root.mainloop()

def smoke():
    with tempfile.TemporaryDirectory(prefix="ZDesk-visual-QA-") as d:
        path=Path(d);state=path/"fixture.json"
        original=v.Session
        v.Session=lambda goal,app:original(goal,app,path=path/"skills.json")
        agent.memory_local.load=lambda:[]
        root=tk.Tk();app=agent.App(root);root.withdraw()
        child=subprocess.Popen([sys.executable,"-B",__file__,"--fixture",str(state),"66"],
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        started=time.monotonic();entered=False;focus_requested=False;outcome={}
        def step():
            nonlocal entered,focus_requested
            try:
                elapsed=time.monotonic()-started
                if elapsed>140:
                    outcome["error"]="timeout";app.ui.close();return
                try:info=json.loads(state.read_text(encoding="utf-8"))
                except (OSError,ValueError):root.after(150,step);return
                if not entered:
                    hwnd=info["hwnd"]
                    if agent.USER.GetForegroundWindow()!=hwnd:
                        if not focus_requested:
                            focus_requested=True;agent.USER.SetForegroundWindow(hwnd)
                        if elapsed>12:
                            outcome["error"]="fixture did not acquire foreground: no actions dispatched";app.ui.close();return
                        root.after(150,step);return
                    entered=True
                    app.last_hwnd=hwnd
                    app.goal.delete("1.0","end")
                    app.goal.insert("1.0","自主操作："+GOAL)
                    app.start_chat()
                elif app.resume_auto and not app.automatic:
                    outcome.update(error="manual review",stage=info["stage"],detail=app.detail,action=app.action);app.ui.close();return
                elif not app.task_active and app.last_task_summary:
                    outcome.update(stage=info["stage"],summary=app.last_task_summary,seconds=round(elapsed,2))
                    app.ui.close();return
                root.after(150,step)
            except Exception as exc:
                outcome["error"]=str(exc);app.ui.close()
        root.after(400,step)
        try:root.mainloop()
        finally:
            child.terminate();child.wait(timeout=5)
        print(json.dumps(outcome,ensure_ascii=False),flush=True)
        assert outcome.get("stage")==len(PAGES)-1 and "自主任务已通过当前画面核验" in outcome.get("summary",""),outcome
if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--fixture":fixture(Path(sys.argv[2]),int(sys.argv[3]))
    else:smoke()
