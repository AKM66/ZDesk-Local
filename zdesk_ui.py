"""ZDesk's compact, local-only desktop overlay. Native Tk, no remote assets."""
import ctypes
from ctypes import wintypes
import queue
import threading
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageDraw, ImageTk

BG="#111a26"
FIELD="#1b2837"
PANEL="#162232"
TEXT="#eff5fc"
MUTED="#9caec2"
ACCENT="#8ad5ff"
ACCENT_TEXT="#102536"
BORDER="#405c78"
DANGER="#f5a2a8"
KEY="#010203"
USER=ctypes.windll.user32
KERNEL=ctypes.windll.kernel32

class GlobalHotkey:
    """Register only Ctrl+Shift+Space; never poll or record arbitrary keystrokes."""
    def __init__(self):
        self.events=queue.SimpleQueue()
        self.tid=None
        self.closed=False
        threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        self.tid=KERNEL.GetCurrentThreadId()
        msg=wintypes.MSG()
        USER.PeekMessageW(ctypes.byref(msg),None,0,0,0)
        ok=bool(USER.RegisterHotKey(None,0x5A44,0x0002|0x0004|0x4000,0x20))
        self.events.put(("registered",ok))
        if not ok:return
        try:
            if self.closed:return
            while USER.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                if msg.message==0x0312:self.events.put(("toggle",True))
        finally:USER.UnregisterHotKey(None,0x5A44)
    def close(self):
        self.closed=True
        if self.tid:USER.PostThreadMessageW(self.tid,0x0012,0,0)

class Overlay:
    def __init__(self,app,root):
        self.app,self.root=app,root
        self.mode="compact"
        self.busy=False
        self.shortcut=False
        self.drag=None
        self.reply=""
        self.hud_visible=False
        self.hud=None
        self.hud_ok=False
        self.scale=max(1,min(1.45,float(root.tk.call("tk","scaling"))/1.3333))
        self.width=min(self.px(535),root.winfo_screenwidth()-30)
        self.compact_height=self.px(192)
        self.height=self.compact_height
        root.title("ZDesk | 本地桌面助手")
        root.overrideredirect(True)
        root.configure(bg=KEY)
        root.attributes("-topmost",True)
        try:root.attributes("-transparentcolor",KEY)
        except tk.TclError:root.configure(bg=BG)
        x=(root.winfo_screenwidth()-self.width)//2
        root.geometry(f"{self.width}x{self.height}+{x}+{self.px(34)}")
        root.resizable(False,False)
        self.canvas=tk.Canvas(root,bg=KEY,highlightthickness=0,bd=0)
        self.canvas.pack(fill="both",expand=True)
        self.body=tk.Frame(self.canvas,bg=BG,bd=0)
        self.canvas.bind("<Configure>",self.draw)
        self.canvas.bind("<ButtonPress-1>",self.drag_start)
        self.canvas.bind("<B1-Motion>",self.drag_move)
        self.make_header()
        self.make_composer()
        self.make_status()
        self.make_history()
        self.make_details()
        self.hotkey=GlobalHotkey()
        root.after(100,self.poll_hotkey)
        root.bind("<Escape>",self.escape)
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(180,app.goal.focus_set)
    def px(self,n):return max(1,round(n*self.scale))
    def font(self,size=10,weight="normal"):
        return ("Microsoft YaHei UI",size,weight)
    def label(self,parent,text="",fg=MUTED,**kwargs):
        color=kwargs.pop("bg",BG)
        return tk.Label(parent,text=text,font=self.font(),fg=fg,bg=color,bd=0,**kwargs)
    def button(self,parent,text,command,primary=False,danger=False):
        bg=ACCENT if primary else BG
        fg=ACCENT_TEXT if primary else DANGER if danger else TEXT
        b=tk.Button(parent,text=text,command=command,font=self.font(10,"bold" if primary else "normal"),
                    bg=bg,fg=fg,activebackground="#b4e3ff" if primary else FIELD,
                    activeforeground=fg,disabledforeground="#718298",relief="flat",bd=0,
                    highlightthickness=0,padx=self.px(10),pady=self.px(5),cursor="hand2")
        return b
    def make_header(self):
        r=tk.Frame(self.body,bg=BG);r.pack(fill="x",pady=(0,self.px(9)))
        mark=tk.Canvas(r,width=self.px(29),height=self.px(29),bg=BG,highlightthickness=0)
        mark.pack(side="left",padx=(0,self.px(8)))
        n=self.px(29);mark.create_oval(1,1,n-1,n-1,fill="#264c68",outline="#82d6ff",width=1)
        mark.create_line(n*.29,n*.31,n*.70,n*.31,n*.31,n*.68,n*.72,n*.68,fill="#e0f5ff",width=self.px(2),capstyle="round",joinstyle="round")
        name=tk.Label(r,text="ZDesk",font=self.font(12,"bold"),bg=BG,fg=TEXT)
        name.pack(side="left")
        tk.Label(r,text="● 本地",font=self.font(9),fg="#9dd6c4",bg=BG).pack(side="left",padx=self.px(9))
        self.close_btn=self.button(r,"×",self.close);self.close_btn.pack(side="right")
        self.hide_btn=self.button(r,"—",self.hide);self.hide_btn.pack(side="right")
        self.more_btn=self.button(r,"详情",lambda:self.toggle("details"));self.more_btn.pack(side="right")
        self.history_btn=self.button(r,"对话",lambda:self.toggle("history"));self.history_btn.pack(side="right")
        for item in (r,mark,name):
            item.bind("<ButtonPress-1>",self.drag_start);item.bind("<B1-Motion>",self.drag_move)
    def make_composer(self):
        a=self.app
        field=tk.Frame(self.body,bg=FIELD,highlightbackground=BORDER,highlightcolor=ACCENT,highlightthickness=1,bd=0)
        field.pack(fill="x")
        inner=tk.Frame(field,bg=FIELD);inner.pack(fill="x",padx=self.px(10),pady=self.px(8))
        a.goal=tk.Text(inner,height=1,wrap="word",font=self.font(11),fg=TEXT,bg=FIELD,
                       insertbackground=ACCENT,selectbackground="#37617e",selectforeground=TEXT,
                       relief="flat",bd=0,highlightthickness=0,padx=0,pady=0,undo=True)
        a.goal.bind("<Return>",a.enter_chat)
        a.goal.bind("<Shift-Return>",lambda e:None)
        a.chat_send=self.button(inner,"↑  发送",a.start_chat,primary=True)
        pill=Image.new("RGBA",(self.px(70),self.px(32)),(0,0,0,0))
        ImageDraw.Draw(pill).rounded_rectangle((0,0,pill.width-1,pill.height-1),radius=self.px(15),fill=ACCENT)
        self.send_image=ImageTk.PhotoImage(pill)
        a.chat_send.config(image=self.send_image,compound="center",background=FIELD,activebackground=FIELD,padx=0,pady=0)
        a.chat_send.pack(side="right",padx=(self.px(7),0))
        a.chat_screen=self.button(inner,"◉ 看屏",lambda:a.start_chat(True))
        a.chat_screen.config(bg=FIELD,activebackground="#283c50",padx=self.px(5))
        a.chat_screen.pack(side="right")
        a.goal.pack(side="left",fill="both",expand=True)
        self.placeholder=tk.Label(a.goal,text="告诉 ZDesk，你想做什么？",fg="#8396ab",bg=FIELD,font=self.font(11))
        self.placeholder.place(x=0,y=0)
        self.placeholder.bind("<Button-1>",lambda e:a.goal.focus_set())
        a.goal.bind("<<Modified>>",self.sync_placeholder)
        a.goal.edit_modified(False)
    def sync_placeholder(self,event=None):
        a=self.app
        if a.goal.get("1.0","end").strip():self.placeholder.place_forget()
        else:self.placeholder.place(x=0,y=0)
        a.goal.edit_modified(False)
    def make_status(self):
        frame=tk.Frame(self.body,bg=BG);frame.pack(fill="x",pady=(self.px(8),0))
        line=tk.Frame(frame,bg=BG);line.pack(fill="x")
        self.state_text=tk.StringVar(value="● 就绪 · 本地运行")
        self.status=self.label(line,fg="#9dd6c4",anchor="w",textvariable=self.state_text)
        self.status.pack(side="left",fill="x",expand=True)
        self.hint=self.label(line,"Enter 发送  ·  Shift+Enter 换行",fg="#8699ad")
        self.hint.pack(side="right")
        self.app.stop=self.button(line,"■ 停止",lambda:self.app.finish("已停止。"),danger=True)
        self.app.stop.config(state="disabled")
        self.reply_text=tk.StringVar(value="今天想让我帮你做什么？")
        self.reply_label=tk.Label(frame,textvariable=self.reply_text,bg=BG,fg=TEXT,font=self.font(10),
                                  anchor="w",justify="left",wraplength=self.width-self.px(44))
        self.reply_label.pack(fill="x",pady=(self.px(4),0))
        self.reply_label.configure(cursor="hand2")
        self.reply_label.bind("<Button-1>",lambda e:self.toggle("history"))
        # The collapsed form stays compact; full content is always preserved in 对话.
    def make_history(self):
        a=self.app
        self.history=tk.Frame(self.body,bg=BG)
        line=tk.Frame(self.history,bg=BORDER,height=1);line.pack(fill="x",pady=(self.px(6),self.px(10)))
        top=tk.Frame(self.history,bg=BG);top.pack(fill="x")
        self.label(top,"对话记录",TEXT).pack(side="left")
        a.chat_clear=self.button(top,"清空",a.clear_chat);a.chat_clear.pack(side="right")
        a.chat_view=tk.Text(self.history,height=10,state="disabled",wrap="word",font=self.font(11),
                            bg=PANEL,fg=TEXT,padx=self.px(11),pady=self.px(9),
                            relief="flat",bd=0,highlightthickness=0,selectbackground="#3b657f")
        scrollbar=ttk.Scrollbar(self.history,orient="vertical",command=a.chat_view.yview)
        a.chat_view.config(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right",fill="y")
        a.chat_view.pack(fill="both",expand=True)
        a.chat_view.tag_config("user",foreground="#8ad5ff",spacing1=self.px(11),spacing3=self.px(5))
        a.chat_view.tag_config("assistant",foreground=TEXT,spacing3=self.px(2))
    def make_details(self):
        a=self.app
        self.details=tk.Frame(self.body,bg=BG)
        tk.Frame(self.details,bg=BORDER,height=1).pack(fill="x",pady=(self.px(8),self.px(8)))
        row=tk.Frame(self.details,bg=BG);row.pack(fill="x")
        self.label(row,"操作与识屏",TEXT).pack(side="left")
        a.go=self.button(row,"识屏预览",a.start);a.go.pack(side="right")
        a.auto=self.button(row,"强制执行",lambda:a.start(True));a.auto.pack(side="right")
        a.run=self.button(self.details,"确认执行当前步骤",a.approve,primary=True);a.run.config(state="disabled")
        a.run.pack(fill="x",pady=self.px(5))
        pick=tk.Frame(self.details,bg=BG);pick.pack(fill="x")
        a.picker=ttk.Combobox(pick,state="disabled",width=35,font=self.font(9));a.picker.pack(side="left",fill="x",expand=True)
        a.pickbtn=self.button(pick,"预览",a.preview_target);a.pickbtn.config(state="disabled");a.pickbtn.pack(side="right")
        a.picktargets=[]
        a.info=tk.Text(self.details,height=5,wrap="word",bg=PANEL,fg=MUTED,font=self.font(9),
                       padx=self.px(8),pady=self.px(5),relief="flat",bd=0,highlightthickness=0,state="disabled")
        a.info.pack(fill="x",pady=self.px(6))
        a.preview=tk.Label(self.details,bg=PANEL,fg=MUTED,text="识屏预览将在这里显示",font=self.font(9))
        a.preview.pack(fill="both",expand=True)
    def draw(self,event=None):
        w=max(2,self.canvas.winfo_width());h=max(2,self.canvas.winfo_height())
        if (w,h)==getattr(self,"draw_size",None):return
        self.draw_size=(w,h)
        im=Image.new("RGB",(w,h),KEY);d=ImageDraw.Draw(im)
        d.rounded_rectangle((1,1,w-2,h-2),radius=self.px(19),fill=BG,outline=BORDER,width=max(1,self.px(1)))
        d.rounded_rectangle((2,2,w-3,h-3),radius=self.px(18),outline="#233749",width=1)
        self.card=ImageTk.PhotoImage(im)
        self.canvas.delete("card")
        self.canvas.create_image(0,0,image=self.card,anchor="nw",tags="card")
        self.canvas.tag_lower("card")
        inset=self.px(16)
        if hasattr(self,"body_id"):
            self.canvas.itemconfigure(self.body_id,width=w-2*inset,height=h-2*inset)
            self.canvas.coords(self.body_id,inset,inset)
        else:self.body_id=self.canvas.create_window(inset,inset,anchor="nw",window=self.body,width=w-2*inset,height=h-2*inset)
    def toggle(self,mode):
        self.set_mode("compact" if self.mode==mode else mode)
    def set_mode(self,mode):
        self.mode=mode
        self.history.pack_forget();self.details.pack_forget()
        if mode=="history":
            self.history.pack(fill="both",expand=True);height=self.px(495)
        elif mode=="details":
            self.details.pack(fill="both",expand=True);height=self.px(735)
        else:height=self.compact_height
        height=min(height,self.root.winfo_screenheight()-self.px(80))
        self.history_btn.configure(text="对话 ∧" if mode=="history" else "对话")
        self.more_btn.configure(text="详情 ∧" if mode=="details" else "详情")
        x=max(0,self.root.winfo_x());y=max(0,min(self.root.winfo_y(),self.root.winfo_screenheight()-height))
        self.root.geometry(f"{self.width}x{height}+{x}+{y}")
    def drag_start(self,event):
        self.drag=(event.x_root-self.root.winfo_x(),event.y_root-self.root.winfo_y())
    def drag_move(self,event):
        if not self.drag:return
        x=max(0,min(self.root.winfo_screenwidth()-self.width,event.x_root-self.drag[0]))
        y=max(0,min(self.root.winfo_screenheight()-self.root.winfo_height(),event.y_root-self.drag[1]))
        self.root.geometry(f"+{x}+{y}")
    def on_chat(self,text,tag):
        if tag=="user":
            self.reply="";self.reply_text.set("正在处理你的请求…")
        elif tag=="assistant":
            trimmed=text.strip()
            if trimmed in ("桌助：",""):return
            self.reply+=text
            value=self.reply.replace("桌助（任务结果）：","").replace("桌助：","").strip()
            self.reply_text.set(value[:65]+("…  对话 ↗" if len(value)>65 else ""))
    def status_update(self,value):
        first=str(value).splitlines()[0] if value else ""
        if self.busy:short="● "+first[:33]
        elif first.startswith("已请求"):short="✓ 已发出请求"
        elif first.startswith("已执行") or first.startswith("任务结束"):short="✓ 任务已结束"
        elif "失败" in first or "未完成" in first or "错误" in first:short="! 操作未完成"
        elif "停止" in first:short="◇ 已停止"
        elif "回答完成" in first:short="✓ 回答完成"
        else:short="◇ "+first[:22]
        self.state_text.set(short)
        if self.hud_visible:self.hud_text.set(first[:52])
    def set_busy(self,busy):
        self.busy=busy
        if busy:
            self.hint.pack_forget()
            self.app.stop.pack(side="right",padx=(0,self.px(5)))
            self.state_text.set("● 正在处理")
        else:
            self.app.stop.pack_forget()
            self.hint.pack(side="right")
            self.hide_hud()
    def poll_hotkey(self):
        try:
            while True:
                kind,val=self.hotkey.events.get_nowait()
                if kind=="registered":
                    self.shortcut=val
                    self.hint.config(text="Enter 发送  ·  Ctrl+Shift+Space 唤出" if val else "Enter 发送  ·  Shift+Enter 换行")
                    if not val:self.hide_btn.config(text="收起")
                elif kind=="toggle":
                    if self.busy:self.app.finish("已通过快捷键停止。")
                    elif self.root.state()=="withdrawn":self.reveal()
                    else:self.hide()
        except queue.Empty:pass
        self.root.after(100,self.poll_hotkey)
    def reveal(self):
        self.root.deiconify();self.root.lift()
        self.root.update_idletasks()
        hwnd=USER.GetAncestor(self.root.winfo_id(),2)
        if hwnd:USER.SetForegroundWindow(hwnd)
        self.app.goal.focus_force()
    def hide(self):
        if self.busy:self.app.finish("已停止。");return
        if self.shortcut:self.root.withdraw()
        else:self.set_mode("compact")
    def escape(self,event=None):
        if self.busy:self.app.finish("已通过 Esc 停止。")
        elif self.mode!="compact":self.set_mode("compact")
        else:self.hide()
        return "break"
    def close(self):
        self.app.generation+=1
        self.hotkey.close()
        self.hide_hud()
        self.root.destroy()
    def prepare_hud(self):
        if self.hud is not None:return self.hud_ok
        h=tk.Toplevel(self.root);h.withdraw();h.overrideredirect(True);h.attributes("-topmost",True)
        h.configure(bg=BG,highlightthickness=1,highlightbackground=BORDER)
        self.hud=h
        self.hud_text=tk.StringVar(value="正在执行任务…")
        self.label(h,"ZDesk  ●",ACCENT).pack(side="left",padx=self.px(10))
        self.label(h,fg=TEXT,textvariable=self.hud_text,anchor="w").pack(side="left",fill="x",expand=True)
        self.button(h,"■ 停止",lambda:self.app.finish("已停止。"),danger=True).pack(side="right",padx=self.px(4),pady=2)
        w=min(self.px(450),self.root.winfo_screenwidth()-20)
        x=self.root.winfo_screenwidth()-w-self.px(18)
        h.geometry(f"{w}x{self.px(43)}+{x}+{self.px(22)}")
        h.update_idletasks()
        hwnd=USER.GetAncestor(h.winfo_id(),2)
        if not hwnd:return False
        USER.GetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int]
        USER.SetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_long]
        style=USER.GetWindowLongW(hwnd,-20)
        USER.SetWindowLongW(hwnd,-20,style|0x08000000|0x80)
        self.hud_ok=bool(USER.GetWindowLongW(hwnd,-20)&0x08000000)
        try:
            USER.SetWindowDisplayAffinity.argtypes=[ctypes.c_void_p,wintypes.DWORD]
            USER.SetWindowDisplayAffinity(hwnd,0x11)
        except Exception:pass
        return self.hud_ok
    def show_hud(self):
        # Never show an activating overlay: preserve foreground safety checks.
        if not self.prepare_hud():return
        before=USER.GetForegroundWindow()
        self.hud_text.set("本地分析与执行中…")
        self.hud.deiconify();self.hud.update_idletasks()
        if USER.GetForegroundWindow()!=before:
            self.hud.withdraw();return
        self.hud_visible=True
    def hide_hud(self):
        if self.hud_visible and self.hud is not None:
            self.hud.withdraw();self.hud.update_idletasks()
        self.hud_visible=False