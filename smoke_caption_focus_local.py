"""Real ZD pointer test. Only click the title bar of our own test window."""
import threading
import tkinter as tk
import desktop_control_local as desktop
from agent_pointer_local import Pointer
from human_input_local import HumanInputMonitor


def main():
    desktop.U.SetProcessDPIAware()
    root=tk.Tk()
    root.title("ZD title-bar test")
    root.geometry("380x180+90+120")
    root.attributes("-topmost",True)
    other=tk.Toplevel(root)
    other.title("ZD foreground fixture")
    other.geometry("280x120+520+120")
    root.update()
    target=desktop.owner(root.winfo_id())
    monitor=HumanInputMonitor()
    monitor.start()
    pointer=Pointer()
    pointer.enable()
    passed=[]
    def verify():
        try:
            controller=desktop.Desktop(monitor,pointer,lambda:False,print,None).bind(target,())
            lease=controller.idle(timeout=15)
            assert desktop.U.GetForegroundWindow()!=target
            assert controller.activate_caption(lease)
            assert desktop.U.GetForegroundWindow()==target
            observation=controller.observe()
            assert controller.guard(observation)
            print("Verified real title-bar click, target foreground and fresh screenshot",observation.box)
            passed.append(True)
        finally:
            root.after(0,root.destroy)
    other.lift()
    other.focus_force()
    root.after(600,lambda:threading.Thread(target=verify,daemon=True).start())
    root.mainloop()
    pointer.destroy()
    monitor.stop()
    return 0 if passed else 1


if __name__=="__main__":
    raise SystemExit(main())
