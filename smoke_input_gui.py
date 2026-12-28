"""Opt-in real Windows SendInput QA; only targets a new, isolated test window.

The harness requests ordinary foreground once, waits up to 60 s for a normal
user/desktop activation, and does not dispatch any input until its own exact
HWND is foreground. Failure to gain focus is an unverified test, not success.
All fixture contents are synthetic and never saved.
"""
import json, os, threading, time
import tkinter as tk
import agent, input_controls

def smoke():
    user=agent.USER
    root=tk.Tk();root.title("ZDesk input primitive QA (isolated)");root.geometry("620x430+280+210")
    canvas=tk.Canvas(root,bg="#24374d",highlightthickness=0,height=350);canvas.pack(fill="both",expand=True)
    canvas.create_rectangle(25,25,595,320,outline="#7bdbff",width=3)
    canvas.create_text(310,35,text="ZDesk isolated mouse/keyboard test",fill="white")
    hint=tk.Label(root,text="Activate this test window if necessary; no other window is touched.")
    hint.pack(fill="x")
    entry=tk.Entry(root);entry.pack(fill="x",padx=20,pady=10)
    events=[];out={}
    for name,seq in (("move","<Motion>"),("double","<Double-Button-1>"),("right","<Button-3>"),("drag","<B1-Motion>"),("scroll","<MouseWheel>"),("keydown","<KeyPress>"),("keyup","<KeyRelease>")):
        canvas.bind(seq,lambda e,n=name:events.append(n),add="+")
    root.update_idletasks()
    hwnd=user.GetAncestor(root.winfo_id(),2)
    pid=os.getpid()
    size=(root.winfo_screenwidth(),root.winfo_screenheight())
    def guard():
        return bool(user.IsWindow(hwnd) and agent.window_pid(hwnd)==pid and user.GetForegroundWindow()==hwnd and not user.GetAsyncKeyState(0x77)&0x8000)
    point=lambda x,y:agent.point_belongs(hwnd,x,y)
    start_time=time.monotonic()
    done=threading.Event()
    requested=False
    def finish():
        if done.is_set():return
        done.set()
        out["typed"]=entry.get()
        out["observed_events"]=sorted(set(events))
        root.destroy()
    def run(coords):
        try:
            if not guard():raise input_controls.InputStopped("test window did not retain actual foreground")
            x,y,ex,ey=coords
            actions=[{"action":"move","x":x,"y":y},{"action":"double_click","x":x,"y":y},
               {"action":"right_click","x":x,"y":y},{"action":"drag","x":x,"y":y,"to_x":x+130,"to_y":y+80,"duration_ms":450},
               {"action":"scroll","x":x,"y":y,"amount":120},{"action":"key_tap","keys":["a"]},
               {"action":"key_hold","keys":["right"],"duration_ms":150},
               {"action":"click","x":ex,"y":ey},{"action":"type","text":"ZDesk-\u6d4b\u8bd5-123"}]
            out["dispatched_count"]=0
            for a in actions:
                input_controls.perform(a,size,guard,point)
                out["dispatched_count"]+=1
                time.sleep(.35)
        except Exception as exc:out["error"]=str(exc)
        finally:
            if not done.is_set():
                try:root.after(0,finish)
                except tk.TclError:pass
    def poll():
        nonlocal requested
        if done.is_set():return
        if guard():
            canvas.focus_set()
            coords=(canvas.winfo_rootx()+150,canvas.winfo_rooty()+110,
                    entry.winfo_rootx()+20,entry.winfo_rooty()+entry.winfo_height()//2)
            hint.config(text="Test in progress. F8 stops it.")
            out["foreground_confirmed"]=True
            root.after(300,lambda:threading.Thread(target=run,args=(coords,),daemon=True).start())
            return
        if user.GetAsyncKeyState(0x77)&0x8000 or time.monotonic()-start_time>60:
            out["error"]="No actual focus or test cancelled; no input dispatched."
            out["dispatched_count"]=0
            finish();return
        if not requested:
            requested=True
            user.SetForegroundWindow(hwnd) # one ordinary Windows request; never a bypass
        root.after(100,poll)
    def timeout():
        if not done.is_set():
            out.setdefault("error","Test timed out")
            finish()
    root.protocol("WM_DELETE_WINDOW",timeout)
    root.after(600,poll)
    root.after(80000,timeout)
    print(json.dumps({"ready":True,"hwnd":hwnd,"pid":pid},ensure_ascii=False),flush=True)
    root.mainloop()
    print(json.dumps(out,ensure_ascii=False),flush=True)
    required={"move","double","right","drag","scroll","keydown","keyup"}
    if out.get("dispatched_count")==9 and required.issubset(events) and out.get("typed")=="ZDesk-\u6d4b\u8bd5-123":return
    raise RuntimeError("Live GUI acceptance incomplete; foreground guard preserved.")
if __name__=="__main__":smoke()
