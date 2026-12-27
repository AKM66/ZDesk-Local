"""Opt-in isolated actual Windows cursor/SendInput test with verified foreground only."""
import ctypes, json, threading, time
import tkinter as tk
import agent, input_controls

def smoke():
    user=agent.USER
    root=tk.Tk();root.title("ZDesk input primitive QA (isolated)");root.geometry("620x380+280+210")
    canvas=tk.Canvas(root,bg="#24374d",highlightthickness=0);canvas.pack(fill="both",expand=True)
    canvas.create_rectangle(25,25,595,355,outline="#7bdbff",width=3)
    canvas.create_text(310,35,text="ZDesk isolated mouse/keyboard test",fill="white")
    events=[];out={}
    for name,seq in (("move","<Motion>"),("double","<Double-Button-1>"),("right","<Button-3>"),("drag","<B1-Motion>"),("scroll","<MouseWheel>"),("keydown","<KeyPress>"),("keyup","<KeyRelease>")):
        canvas.bind(seq,lambda e,n=name:events.append(n),add="+")
    root.update_idletasks()
    hwnd=user.GetAncestor(root.winfo_id(),2)
    size=(root.winfo_screenwidth(),root.winfo_screenheight())
    def guard():return user.GetForegroundWindow()==hwnd and not bool(user.GetAsyncKeyState(0x77)&0x8000)
    point=lambda x,y:agent.point_belongs(hwnd,x,y)
    def run():
        try:
            if not guard():raise input_controls.InputStopped("test window did not receive actual foreground")
            x=canvas.winfo_rootx()+150;y=canvas.winfo_rooty()+110
            actions=[{"action":"move","x":x,"y":y},{"action":"double_click","x":x,"y":y},
               {"action":"right_click","x":x,"y":y},{"action":"drag","x":x,"y":y,"to_x":x+130,"to_y":y+80,"duration_ms":450},
               {"action":"scroll","x":x,"y":y,"amount":120},{"action":"key_tap","keys":["a"]},
               {"action":"key_hold","keys":["right"],"duration_ms":150}]
            for a in actions:
                input_controls.perform(a,size,guard,point);time.sleep(.4)
            out["dispatch_count"]=len(actions)
        except Exception as exc:out["error"]=str(exc)
        finally:root.after(0,root.destroy)
    def start():
        canvas.focus_set()
        if not guard():user.SetForegroundWindow(hwnd)
        root.after(350,lambda:threading.Thread(target=run,daemon=True).start())
    root.after(600,start)
    root.after(20000,root.destroy)
    root.mainloop()
    out["observed_events"]=sorted(set(events))
    print(json.dumps(out,ensure_ascii=False),flush=True)
    if out.get("dispatch_count")==7:
        assert {"move","double","right","drag","scroll","keydown","keyup"}.issubset(events),out
    else:raise RuntimeError("真实窗口输入测试未完成；没有越过前台保护")
if __name__=="__main__":smoke()
