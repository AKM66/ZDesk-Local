"""ZDesk's compact, local-only desktop overlay. Native Tk, no remote assets."""
import ctypes
from ctypes import wintypes
import queue
import threading
import tkinter as tk
from tkinter import ttk, colorchooser
from PIL import Image, ImageDraw, ImageTk
import model_local
import task_progress
import appearance_local as appearance
from tray_local import TrayIcon

BG="#19222f"
FIELD="#273442"
FIELD_FOCUS="#31475b"
FIELD_FOCUS_RIM="#b5e6ff"
FIELD_FOCUS_HALO="#658caf"
PANEL="#202c3b"
TEXT="#eff5fc"
MUTED="#9caec2"
ACCENT="#8ad5ff"
ACCENT_TEXT="#102536"
BORDER="#647b90"
DANGER="#f5a2a8"
KEY="#010203"
USER=ctypes.windll.user32
KERNEL=ctypes.windll.kernel32

def composer_image(w,h,focused=False,scale=1,color=lambda c:c):
    """Render only the composer shell; focus does not change its geometry."""
    im=Image.new("RGB",(w,h),color(BG));d=ImageDraw.Draw(im)
    if focused:
        d.rounded_rectangle((0,0,w-1,h-1),radius=h//2,fill=color(FIELD_FOCUS_HALO))
        d.rounded_rectangle((1,1,w-2,h-2),radius=h//2-1,fill=color(FIELD_FOCUS),outline=color(FIELD_FOCUS_RIM),width=max(2,round(2*scale)))
        d.rounded_rectangle((4,4,w-5,h-5),radius=max(1,h//2-4),outline=color("#4c718b"),width=1)
    else:
        d.rounded_rectangle((1,1,w-2,h-2),radius=h//2-1,fill=color(FIELD),outline=color("#5b8299"),width=1)
        d.rounded_rectangle((3,3,w-4,h-4),radius=h//2-3,outline=color("#3b5368"),width=1)
    return im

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
        self.appearance=appearance.load();self.palette=appearance.Palette(self.appearance)
        self.settings_window=None;self.screen_size=None
        self.voice_state="off"
        self.tip_window=None
        self.tip_timer=None
        self.busy=False
        self.task_snapshot=None
        self.shortcut=False
        self._voice_hotkey_down=False
        self.tray_ready=False
        self.user_hidden=False
        self.reply=""
        self.hud_visible=False
        self.hud=None
        self.hud_ok=False
        self.scale=max(1,min(1.45,float(root.tk.call("tk","scaling"))/1.3333))
        self.width=max(1,min(self.px(510),root.winfo_screenwidth()))
        self.compact_height=min(self.px(185),root.winfo_screenheight())
        self.height=self.compact_height
        root.title("ZDesk | 本地桌面助手")
        root.overrideredirect(True)
        root.configure(bg=KEY)
        root.attributes("-topmost",True)
        try:
            root.attributes("-transparentcolor",KEY)
            root.attributes("-alpha",self.appearance.opacity/100)
        except tk.TclError:root.configure(bg=self.color(BG))
        x=(root.winfo_screenwidth()-self.width)//2
        x=self.appearance.x if self.appearance.x is not None else x
        y=self.appearance.y if self.appearance.y is not None else self.px(34)
        self.place_overlay(x,y,self.height)
        root.resizable(False,False)
        self.canvas=tk.Canvas(root,bg=KEY,highlightthickness=0,bd=0)
        self.canvas.pack(fill="both",expand=True)
        self.body=tk.Frame(self.canvas,bg=self.color(BG),bd=0)
        self.canvas.bind("<Configure>",self.draw)
        self.make_header()
        self.make_composer()
        self.make_status()
        self.make_history()
        self.make_details()
        self.bind_voice_shortcut()
        self.hotkey=GlobalHotkey()
        self.tray=TrayIcon()
        root.after(100,self.poll_hotkey)
        root.bind("<Escape>",self.escape)
        root.bind("<F8>",lambda e:self.app.finish("已通过 F8 停止。") if self._has_active_task() else None)
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(180,app.goal.focus_set)
        root.after(1000,self.check_screen_bounds)
    def color(self,value):
        palette=getattr(self,"palette",None)
        return palette.color(value) if palette else value
    def px(self,n):return max(1,round(n*self.scale))
    def font(self,size=10,weight="normal"):
        return ("Microsoft YaHei UI",size,weight)
    def label(self,parent,text="",fg=None,**kwargs):
        color=kwargs.pop("bg",self.color(BG))
        if fg is None:fg=self.color(MUTED)
        return tk.Label(parent,text=text,font=self.font(),fg=fg,bg=color,bd=0,**kwargs)
    def icon_image(self,kind,active=False,danger=False,primary=False):
        # Draw reusable, high-DPI glyphs, not emoji/font-dependent symbols.
        size=self.px(32);scale=3
        im=Image.new("RGBA",(size*scale,size*scale),(0,0,0,0));d=ImageDraw.Draw(im)
        u=size*scale/32
        def pt(x,y):return (round(x*u),round(y*u))
        def line(points,color=None,width=2):
            d.line([pt(x,y) for x,y in points],fill=color or fg,width=max(1,round(width*u)),joint="curve")
        def rect(box,color=None,radius=3,width=2,fill=None):
            d.rounded_rectangle((*pt(box[0],box[1]),*pt(box[2],box[3])),radius=round(radius*u),outline=color or fg,width=max(1,round(width*u)),fill=fill)
        def ellipse(box,color=None,width=2,fill=None):
            d.ellipse((*pt(box[0],box[1]),*pt(box[2],box[3])),outline=color or fg,width=max(1,round(width*u)),fill=fill)
        fg=self.color("#d9eaff") if not danger else self.color("#ffb0b5")
        if primary or active:
            fill=self.color("#9adfff") if primary else self.color("#3c6980")
            d.ellipse((*pt(1,1),*pt(31,31)),fill=fill,outline=self.color("#c7edff"),width=max(1,round(.6*u)))
            fg=self.color("#103146") if primary else self.color("#ecfbff")
        if kind=="send":
            line([(16,23),(16,9)]);line([(10,15),(16,9),(22,15)])
        elif kind=="mic":
            rect((12,6,20,19),radius=4);line([(8,15),(8,17),(10,22),(16,24),(22,22),(24,17),(24,15)]);line([(16,24),(16,28)]);line([(12,28),(20,28)])
        elif kind=="eye":
            line([(5,16),(9,10),(16,8),(23,10),(27,16),(23,22),(16,24),(9,22),(5,16)]);ellipse((12,12,20,20),fill=fg)
        elif kind=="history":
            rect((6,7,26,23),radius=4);line([(10,23),(10,28),(15,23)]);line([(10,13),(22,13)]);line([(10,18),(19,18)])
        elif kind=="details":
            for y,x in ((9,12),(16,21),(23,14)):
                line([(6,y),(26,y)],width=1.6);ellipse((x-2,y-2,x+2,y+2),fill=fg)
        elif kind=="hide":line([(9,17),(23,17)])
        elif kind=="close":line([(10,10),(22,22)]);line([(22,10),(10,22)])
        elif kind=="stop":rect((10,10,22,22),radius=2,fill=fg)
        elif kind=="pause":
            rect((10,8,13,24),radius=1,fill=fg);rect((19,8,22,24),radius=1,fill=fg)
        elif kind=="resume":
            d.polygon([pt(11,7),pt(25,16),pt(11,25)],fill=fg)
        elif kind=="trash":
            line([(8,10),(24,10)]);line([(13,7),(19,7)]);rect((10,12,22,26),radius=2)
            line([(14,15),(14,22)],width=1.5);line([(18,15),(18,22)],width=1.5)
        elif kind=="preview":
            for points in ([(7,13),(7,7),(13,7)],[(19,7),(25,7),(25,13)],[(25,19),(25,25),(19,25)],[(13,25),(7,25),(7,19)]):line(points)
            ellipse((13,13,19,19),width=1.5)
        elif kind=="force":
            line([(17,5),(8,18),(15,18),(13,27),(24,12),(17,12),(17,5)])
        elif kind=="model":
            rect((8,8,24,24),radius=3)
            rect((12,12,20,20),radius=1,width=1.4)
            for x in (11,16,21):
                line([(x,4),(x,8)],width=1.4);line([(x,24),(x,28)],width=1.4)
                line([(4,x),(8,x)],width=1.4);line([(24,x),(28,x)],width=1.4)
        elif kind=="confirm":line([(8,16),(14,22),(25,10)],width=2.6)
        else:ellipse((9,9,23,23))
        return ImageTk.PhotoImage(im.resize((size,size),Image.Resampling.LANCZOS))
    def hide_tip(self,event=None):
        if self.tip_timer is not None:
            try:self.root.after_cancel(self.tip_timer)
            except tk.TclError:pass
            self.tip_timer=None
        if self.tip_window is not None:
            try:self.tip_window.destroy()
            except tk.TclError:pass
            self.tip_window=None
    def schedule_tip(self,b):
        self.hide_tip()
        self.tip_timer=self.root.after(350,lambda:self.show_tip(b))
    def show_tip(self,b):
        self.tip_timer=None
        if not b.winfo_ismapped():return
        tip=tk.Toplevel(self.root);tip.overrideredirect(True);tip.attributes("-topmost",True)
        tip.configure(bg=self.color("#30516b"))
        label=tk.Label(tip,text=b._hint,font=self.font(9),fg=self.color("#f3f8ff"),bg=self.color("#263a4d"),padx=9,pady=5)
        label.pack(padx=1,pady=1);tip.update_idletasks()
        x=b.winfo_rootx()+(b.winfo_width()-tip.winfo_reqwidth())//2
        y=b.winfo_rooty()-tip.winfo_reqheight()-5
        if y<0:y=b.winfo_rooty()+b.winfo_height()+5
        x=max(0,min(self.root.winfo_screenwidth()-tip.winfo_reqwidth(),x))
        tip.geometry(f"+{x}+{y}")
        self.tip_window=tip
    def button(self,parent,text,command,primary=False,danger=False,icon=None):
        icons={"×":"close","—":"hide","详情":"details","对话":"history","↑  发送":"send",
               "◉ 看屏":"eye","■ 停止":"stop","清空":"trash","识屏预览":"preview",
               "强制执行":"force","确认执行当前步骤":"confirm","预览":"preview"}
        icon=icon or icons.get(text,"preview")
        image=self.icon_image(icon,primary=primary,danger=danger)
        b=tk.Button(parent,text=text,image=image,compound="none",command=command,bg=self.color(BG),
                    activebackground=self.color(FIELD),relief="flat",bd=0,highlightthickness=0,padx=self.px(2),pady=self.px(1),
                    cursor="hand2",takefocus=True)
        b._icon,b._hint,b._image,b._primary,b._danger=icon,text,image,primary,danger
        b.bind("<Enter>",lambda e:self.schedule_tip(b))
        b.bind("<Leave>",self.hide_tip)
        b.bind("<ButtonPress-1>",self.hide_tip,add="+")
        b.bind("<FocusIn>",lambda e:self.schedule_tip(b))
        b.bind("<FocusOut>",self.hide_tip)
        return b
    def icon_state(self,b,active=False,hint=None):
        b._active=active
        b._image=self.icon_image(b._icon,active=active,danger=b._danger,primary=b._primary)
        b.config(image=b._image)
        if hint is not None:b._hint=hint
    def make_header(self):
        r=tk.Frame(self.body,bg=self.color(BG));r.pack(fill="x",pady=(0,self.px(9)))
        mark=tk.Canvas(r,width=self.px(29),height=self.px(29),bg=self.color(BG),highlightthickness=0)
        mark.pack(side="left",padx=(0,self.px(8)))
        n=self.px(29);self.mark=mark;self.mark_ring=mark.create_oval(1,1,n-1,n-1,fill=self.color("#264c68"),outline=self.color("#82d6ff"),width=1)
        mark.create_line(n*.29,n*.31,n*.70,n*.31,n*.31,n*.68,n*.72,n*.68,fill=self.color("#e0f5ff"),width=self.px(2),capstyle="round",joinstyle="round")
        name=tk.Label(r,text="ZDesk",font=self.font(12,"bold"),bg=self.color(BG),fg=self.color(TEXT))
        name.pack(side="left")
        tk.Label(r,text="● 本地",font=self.font(9),fg=self.color("#9dd6c4"),bg=self.color(BG)).pack(side="left",padx=self.px(9))
        self.close_btn=self.button(r,"×",self.close);self.close_btn._hint="退出 ZDesk";self.close_btn.pack(side="right")
        self.hide_btn=self.button(r,"—",self.hide);self.hide_btn._hint="隐藏到系统托盘";self.hide_btn.pack(side="right")
        self.more_btn=self.button(r,"详情",lambda:self.toggle("details"));self.more_btn._hint="识屏与操作详情";self.more_btn.pack(side="right")
        self.history_btn=self.button(r,"对话",lambda:self.toggle("history"));self.history_btn._hint="对话记录";self.history_btn.pack(side="right")
        self.model_btn=self.button(r,"切换本地模型",self.model_settings,icon="model");self.model_btn.pack(side="right")
        self.pulse_index=0;self.root.after(450,self.pulse_status)
    def pulse_status(self):
        try:
            pulse=(self.color("#72b2e0"),self.color("#8ad5ff"),self.color("#d7f6ff"),self.color("#8ad5ff"))
            if self.busy or self.voice_state!="off":
                self.pulse_index=(self.pulse_index+1)%len(pulse)
                color=pulse[self.pulse_index]
                fill={"listening":self.color("#285a64"),"speaking":self.color("#395779"),"review":self.color("#756042")}.get(self.voice_state,self.color("#264c68"))
                self.mark.itemconfigure(self.mark_ring,outline=color,fill=fill,width=2)
            else:self.mark.itemconfigure(self.mark_ring,outline=self.color("#82d6ff"),fill=self.color("#264c68"),width=1)
            self.root.after(350,self.pulse_status)
        except tk.TclError:pass
    def model_settings(self):
        if self.busy or self.voice_state!="off":
            self.app.log("请先完成任务或停止语音，再切换模型。");return
        try:installed=model_local.installed_models()
        except Exception as exc:
            self.app.log("本地模型服务不可用："+str(exc));return
        if not installed:
            self.app.log("未检测到受支持的本地模型。");return
        self.hide_tip()
        win=tk.Toplevel(self.root);win.title("ZDesk 本地模型");win.configure(bg=self.color(BG))
        win.transient(self.root);win.attributes("-topmost",True);win.resizable(False,False)
        pane=tk.Frame(win,bg=self.color(BG),padx=16,pady=14);pane.pack()
        self.label(pane,"模型选择（全部本地）",self.color(TEXT)).pack(anchor="w")
        self.label(pane,"只显示已经安装的模型，不自动下载。").pack(anchor="w",pady=(4,10))
        text,vision=model_local.load_profile()
        t=tk.StringVar(value=text if text in installed else sorted(installed)[0])
        views=sorted(installed&model_local.VISION_MODELS)
        v=tk.StringVar(value=vision if vision in views else (views[0] if views else ""))
        self.label(pane,"文本对话 / 任务规划").pack(anchor="w")
        ttk.Combobox(pane,textvariable=t,values=sorted(installed),state="readonly",width=34).pack(fill="x",pady=(3,10))
        self.label(pane,"视觉识屏").pack(anchor="w")
        ttk.Combobox(pane,textvariable=v,values=views,state="readonly",width=34).pack(fill="x",pady=(3,8))
        self.label(pane,"未验证模型可能较慢或不稳定。").pack(anchor="w")
        status=self.label(pane,"",self.color(DANGER));status.pack(anchor="w",pady=(2,5))
        row=tk.Frame(pane,bg=self.color(BG));row.pack(fill="x")
        def apply():
            try:
                model_local.save_profile(t.get(),v.get(),installed=installed)
                self.app.log("已切换："+t.get()+" / "+v.get())
                win.destroy()
            except (OSError,ValueError) as exc:status.config(text=str(exc))
        self.button(row,"确认模型设置",apply,primary=True,icon="confirm").pack(side="right")
        self.button(row,"关闭模型设置",win.destroy,icon="close").pack(side="right")
        win.bind("<Escape>",lambda e:win.destroy())
        win.geometry("+%d+%d"%(self.root.winfo_x()+20,self.root.winfo_y()+self.root.winfo_height()+10))
        win.grab_set()
    def make_composer(self):
        a=self.app
        self.composer_focused=False
        field=tk.Canvas(self.body,bg=self.color(BG),height=self.px(49),highlightthickness=0,bd=0,cursor="xterm")
        self.composer_field=field
        field.pack(fill="x")
        inner=tk.Frame(field,bg=self.color(FIELD),bd=0,cursor="xterm")
        self.composer_inner=inner
        def draw_field(event=None):
            w,h=max(2,field.winfo_width()),max(2,field.winfo_height())
            if w<20 or h<20:return
            im=composer_image(w,h,self.composer_focused,self.scale,self.color)
            field._photo=ImageTk.PhotoImage(im)
            field.delete("glass")
            field.create_image(0,0,image=field._photo,anchor="nw",tags=("glass",))
            field.tag_lower("glass")
            inset=self.px(12);vy=self.px(6)
            if hasattr(field,"_inner"):
                field.itemconfigure(field._inner,width=w-2*inset,height=h-2*vy)
            else:field._inner=field.create_window(inset,vy,anchor="nw",window=inner,width=w-2*inset,height=h-2*vy)
        self.redraw_composer=draw_field
        field.bind("<Configure>",draw_field)
        field.bind("<Button-1>",lambda e:a.goal.focus_set())
        inner.bind("<Button-1>",lambda e:a.goal.focus_set())
        a.goal=tk.Text(inner,height=1,wrap="word",font=self.font(11),fg=self.color(TEXT),bg=self.color(FIELD),
                       insertbackground=self.color("#e8f8ff"),insertwidth=self.px(2),insertontime=650,insertofftime=400,
                       cursor="xterm",selectbackground=self.color("#37617e"),selectforeground=self.color(TEXT),
                       relief="flat",bd=0,highlightthickness=0,padx=0,pady=0,undo=True)
        a.goal.bind("<Return>",a.enter_chat)
        a.goal.bind("<Shift-Return>",lambda e:None)
        a.goal.bind("<FocusIn>",lambda e:self.set_composer_focus(True),add="+")
        a.goal.bind("<FocusOut>",lambda e:self.set_composer_focus(False),add="+")
        a.chat_send=self.button(inner,"↑  发送",a.start_chat,primary=True)
        a.chat_send._hint="发送 / 执行（Enter）"
        a.chat_send.config(bg=self.color(FIELD),activebackground=self.color(FIELD))
        a.chat_send.pack(side="right",padx=(self.px(5),0))
        a.voice_button=self.button(inner,"语音模式",a.toggle_voice,icon="mic")
        a.voice_button._hint=self.voice_hint("off")
        a.voice_button.config(bg=self.color(FIELD),activebackground=self.color("#35495b"))
        a.voice_button.pack(side="right",padx=self.px(2))
        a.chat_screen=self.button(inner,"◉ 看屏",lambda:a.start_chat(True))
        a.chat_screen._hint="看屏问答"
        a.chat_screen.config(bg=self.color(FIELD),activebackground=self.color("#35495b"))
        a.chat_screen.pack(side="right")
        a.goal.pack(side="left",fill="both",expand=True)
        self.placeholder=tk.Label(a.goal,text="告诉 ZDesk，你想做什么？",fg=self.color("#9caec2"),bg=self.color(FIELD),font=self.font(11),cursor="xterm")
        self.placeholder.place(x=0,y=0)
        def focus_placeholder(event):
            a.goal.focus_set()
            return "break"
        self.placeholder.bind("<Button-1>",focus_placeholder)
        a.goal.bind("<<Modified>>",self.sync_placeholder)
        a.goal.edit_modified(False)
    def set_composer_focus(self,focused):
        self.composer_focused=bool(focused)
        color=self.color(FIELD_FOCUS) if self.composer_focused else self.color(FIELD)
        self.composer_inner.configure(bg=color)
        self.app.goal.configure(bg=color)
        self.placeholder.configure(bg=color)
        for button in (self.app.chat_send,self.app.voice_button,self.app.chat_screen):
            button.configure(bg=color,activebackground=self.color("#415a70") if focused else self.color("#35495b"))
        self.redraw_composer()
        self._sync_composer_placeholder()
        if hasattr(self,"hint"):
            self.hint.configure(text="输入中 · Enter ↵" if focused else "Enter ↵",fg=self.color(ACCENT) if focused else self.color("#8699ad"))
    def _sync_composer_placeholder(self):
        # When the empty composer owns the focus, its blinking caret must not
        # be covered by the placeholder label at the exact same position.
        if self.composer_focused or self.app.goal.get("1.0","end").strip():
            self.placeholder.place_forget()
        else:self.placeholder.place(x=0,y=0)
    def sync_placeholder(self,event=None):
        self._sync_composer_placeholder()
        self.app.goal.edit_modified(False)
    def make_status(self):
        frame=tk.Frame(self.body,bg=self.color(BG));frame.pack(fill="x",pady=(self.px(8),0))
        line=tk.Frame(frame,bg=self.color(BG));line.pack(fill="x")
        self.state_text=tk.StringVar(value="● 就绪 · 本地运行")
        self.status=self.label(line,fg=self.color("#9dd6c4"),anchor="w",textvariable=self.state_text)
        self.status.pack(side="left",fill="x",expand=True)
        self.hint=self.label(line,"输入中 · Enter ↵" if self.composer_focused else "Enter ↵",fg=self.color(ACCENT) if self.composer_focused else self.color("#8699ad"))
        self.hint.pack(side="right")
        self.app.stop=self.button(line,"■ 停止",lambda:self.app.finish("已停止。"),danger=True)
        self.app.stop.config(state="disabled")
        self.pause_btn=self.button(line,"在安全检查点暂停",lambda:self._task_request("pause_task"),icon="pause")
        self.resume_btn=self.button(line,"重新观察后继续",lambda:self._task_request("resume_task"),icon="resume")
        self.reply_text=tk.StringVar(value="今天想让我帮你做什么？")
        self.reply_label=tk.Label(frame,textvariable=self.reply_text,bg=self.color(BG),fg=self.color(TEXT),font=self.font(10),
                                  anchor="w",justify="left",wraplength=self.width-self.px(46))
        self.reply_label.pack(fill="x",pady=(self.px(4),0))
        self.reply_label.configure(cursor="hand2")
        self.reply_label.bind("<Button-1>",lambda e:self.toggle("history"))
        # The collapsed form stays compact; full content is always preserved in 对话.
    def make_history(self):
        a=self.app
        self.history=tk.Frame(self.body,bg=self.color(BG))
        line=tk.Frame(self.history,bg=self.color(BORDER),height=1);line.pack(fill="x",pady=(self.px(6),self.px(10)))
        top=tk.Frame(self.history,bg=self.color(BG));top.pack(fill="x")
        self.label(top,"对话记录",self.color(TEXT)).pack(side="left")
        a.chat_clear=self.button(top,"清空",a.clear_chat);a.chat_clear._hint="清除对话和本地记忆";a.chat_clear.pack(side="right")
        a.chat_view=tk.Text(self.history,height=10,state="disabled",wrap="word",font=self.font(11),
                            bg=self.color(PANEL),fg=self.color(TEXT),padx=self.px(11),pady=self.px(9),
                            relief="flat",bd=0,highlightthickness=0,selectbackground=self.color("#3b657f"))
        scrollbar=ttk.Scrollbar(self.history,orient="vertical",command=a.chat_view.yview)
        a.chat_view.config(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right",fill="y")
        a.chat_view.pack(fill="both",expand=True)
        a.chat_view.tag_config("user",foreground=self.color("#8ad5ff"),spacing1=self.px(11),spacing3=self.px(5))
        a.chat_view.tag_config("assistant",foreground=self.color(TEXT),spacing3=self.px(2))
    def make_details(self):
        a=self.app
        self.details=tk.Frame(self.body,bg=self.color(BG))
        tk.Frame(self.details,bg=self.color(BORDER),height=1).pack(fill="x",pady=(self.px(8),self.px(8)))
        row=tk.Frame(self.details,bg=self.color(BG));row.pack(fill="x")
        self.label(row,"操作与识屏",self.color(TEXT)).pack(side="left")
        self.progress_anchor=row
        self.progress_frame=tk.Frame(self.details,bg=self.color(BG))
        self.label(self.progress_frame,"本次任务进度（最近状态）",self.color(ACCENT)).pack(anchor="w")
        self.progress_details=tk.Text(self.progress_frame,height=4,wrap="word",bg=self.color(PANEL),fg=self.color(TEXT),
                                      font=self.font(9),padx=self.px(8),pady=self.px(5),relief="flat",
                                      bd=0,highlightthickness=0,state="disabled")
        self.progress_details.pack(fill="x",pady=(2,self.px(5)))
        a.go=self.button(row,"识屏预览",a.start);a.go.pack(side="right")
        a.auto=self.button(row,"强制执行",lambda:a.start(True));a.auto.pack(side="right")
        a.run=self.button(self.details,"确认执行当前步骤",a.approve,primary=True);a.run.config(state="disabled")
        a.run.pack(anchor="e",pady=self.px(3))
        pick=tk.Frame(self.details,bg=self.color(BG));pick.pack(fill="x")
        a.picker=ttk.Combobox(pick,state="disabled",width=35,font=self.font(9));a.picker.pack(side="left",fill="x",expand=True)
        a.pickbtn=self.button(pick,"预览",a.preview_target);a.pickbtn.config(state="disabled");a.pickbtn.pack(side="right")
        a.picktargets=[]
        a.info=tk.Text(self.details,height=5,wrap="word",bg=self.color(PANEL),fg=self.color(MUTED),font=self.font(9),
                       padx=self.px(8),pady=self.px(5),relief="flat",bd=0,highlightthickness=0,state="disabled")
        a.info.pack(fill="x",pady=self.px(6))
        a.preview=tk.Label(self.details,bg=self.color(PANEL),fg=self.color(MUTED),text="识屏预览将在这里显示",font=self.font(9))
        a.preview.pack(fill="both",expand=True)
    def draw(self,event=None):
        w=max(2,self.canvas.winfo_width());h=max(2,self.canvas.winfo_height())
        # Before Tk has mapped the first frame, defer drawing to Configure.
        if w<20 or h<20:return
        if (w,h)==getattr(self,"draw_size",None):return
        self.draw_size=(w,h)
        im=Image.new("RGB",(w,h),KEY);d=ImageDraw.Draw(im)
        radius=min(h//2-2,self.px(32 if self.mode=="compact" else 25))
        d.rounded_rectangle((1,1,w-2,h-2),radius=radius,fill=self.color("#425c74"),outline=self.color("#92bed1"),width=1)
        d.rounded_rectangle((3,3,w-4,h-4),radius=max(1,radius-2),fill=self.color(BG),outline=self.color("#4b6379"),width=1)
        d.rounded_rectangle((5,5,w-6,h-6),radius=max(1,radius-4),outline=self.color("#283847"),width=1)
        x0=radius+3;x1=w-radius-3
        if x1>x0:
            for x in range(x0,x1):
                t=(x-x0)/max(1,x1-x0);shine=max(0,1-abs(t-.28)*3)
                rgb=(round(75+100*shine),round(103+100*shine),round(128+95*shine))
                if getattr(self,"palette",None) and self.palette.settings!=appearance.Appearance():
                    rgb=appearance.rgb(appearance.blend(self.color(BORDER),self.color(ACCENT),shine))
                d.point((x,2),fill=rgb)
                d.point((x,h-3),fill=self.color("#283847"))
        self.card=ImageTk.PhotoImage(im)
        self.canvas.delete("card")
        self.canvas.create_image(0,0,image=self.card,anchor="nw",tags="card")
        self.canvas.tag_lower("card")
        inset=self.px(15)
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
        height=max(1,min(height,self.root.winfo_screenheight()))
        self.icon_state(self.history_btn,mode=="history")
        self.icon_state(self.more_btn,mode=="details")
        x=max(0,self.root.winfo_x());y=max(0,min(self.root.winfo_y(),self.root.winfo_screenheight()-height))
        self.place_overlay(x,y,height)
    def place_overlay(self,x,y,height=None):
        root=self.root;sw=max(1,root.winfo_screenwidth());sh=max(1,root.winfo_screenheight())
        self.width=max(1,min(self.px(510),sw))
        self.height=max(1,min(int(height if height is not None else self.height),sh))
        x,y=appearance.clamp_position(x,y,self.width,self.height,sw,sh)
        root.geometry(f"{self.width}x{self.height}+{x}+{y}")
        return x,y
    def check_screen_bounds(self):
        try:
            dimensions=(self.root.winfo_screenwidth(),self.root.winfo_screenheight())
            if dimensions!=self.screen_size:
                self.screen_size=dimensions
                self.compact_height=min(self.px(185),dimensions[1])
                target={"compact":self.compact_height,"history":self.px(495),"details":self.px(735)}[self.mode]
                self.place_overlay(self.root.winfo_x(),self.root.winfo_y(),target)
            self.root.after(1000,self.check_screen_bounds)
        except tk.TclError:pass
    def apply_appearance(self,settings):
        settings=settings.checked()
        self.root.attributes("-alpha",settings.opacity/100)
        old=self.palette;self.appearance=settings;self.palette=appearance.Palette(settings)
        # All app-owned widgets, never other applications. Map each option from
        # the previous palette, including unshown history and details panels.
        options=("background","foreground","activebackground","activeforeground",
                 "highlightbackground","highlightcolor","insertbackground","selectbackground","selectforeground","disabledforeground")
        def visit(widget):
            for option in options:
                try:
                    current=widget.cget(option)
                    if not isinstance(current,str) or not current.startswith("#"):continue
                    roles=getattr(widget,"_appearance_roles",{})
                    role=roles.get(option)
                    if role is None or old.color(role).lower()!=current.lower():
                        role=next((k for k,v in old.mapping.items() if v.lower()==current.lower()),current)
                    roles[option]=role;widget._appearance_roles=roles
                    value=self.palette.color(role)
                    if value!=current:widget.configure(**{option:value})
                except (tk.TclError,TypeError):pass
            if hasattr(widget,"_icon"):
                self.icon_state(widget,getattr(widget,"_active",False))
            for child in widget.winfo_children():
                if isinstance(child,tk.Toplevel):continue
                visit(child)
        visit(self.body)
        if self.root.cget("bg")!=KEY:self.root.configure(bg=self.color(BG))
        if self.hud is not None:visit(self.hud)
        self.app.chat_view.tag_config("user",foreground=self.color(ACCENT))
        self.app.chat_view.tag_config("assistant",foreground=self.color(TEXT))
        self.mark.itemconfigure(self.mark_ring,fill=self.color("#264c68"),outline=self.color("#82d6ff"))
        self.mark.itemconfigure(2,fill=self.color("#e0f5ff"))
        self.draw_size=None
        self.draw()
        self.set_composer_focus(self.composer_focused)
        self.place_overlay(settings.x if settings.x is not None else self.root.winfo_x(),
                           settings.y if settings.y is not None else self.root.winfo_y(),self.height)
        if self.task_snapshot is not None:self.task_update(self.task_snapshot)
        else:self.status.configure(fg=self.color(ACCENT))
    def appearance_settings(self):
        if self._has_active_task():
            self.app.log("请先完成或停止任务、退出语音模式，再调整浮窗设置。");return
        if getattr(self,"settings_window",None) is not None:
            self.settings_window.lift();return
        self.hide_tip()
        self.root.deiconify();self.root.lift();self.user_hidden=False
        self.root.update_idletasks()
        win=tk.Toplevel(self.root);self.settings_window=win
        win.title("ZDesk · 语音与浮窗设置");win.transient(self.root)
        win.resizable(False,False);win.attributes("-topmost",True)
        # Use a neutral, readable settings surface independent of the preview.
        pane=tk.Frame(win,bg="#182331",padx=20,pady=17);pane.pack(fill="both",expand=True)
        def label(text,**kw):
            return tk.Label(pane,text=text,bg="#182331",fg="#edf4fc",font=self.font(10),**kw)
        previous_opacity=self.appearance.opacity
        committed=False
        def close():
            self.settings_window=None
            if not committed:
                try:self.root.attributes("-alpha",previous_opacity/100)
                except tk.TclError:pass
            try:win.grab_release()
            except tk.TclError:pass
            win.destroy()
        def maxcoords():
            return appearance.clamp_position(10**9,10**9,self.width,self.height,
                          self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        maxx,maxy=maxcoords()
        label("浮窗位置（屏幕左上角为 0, 0）").grid(row=0,column=0,columnspan=3,sticky="w",pady=(0,8))
        xvar=tk.StringVar(value=str(max(0,min(maxx,self.root.winfo_x()))))
        yvar=tk.StringVar(value=str(max(0,min(maxy,self.root.winfo_y()))))
        for r,name,var,limit in ((1,"X 坐标",xvar,maxx),(2,"Y 坐标",yvar,maxy)):
            label(name).grid(row=r,column=0,sticky="w",pady=4)
            ttk.Spinbox(pane,from_=0,to=limit,textvariable=var,width=12).grid(row=r,column=1,sticky="ew",padx=8)
            label(f"0 – {limit}").grid(row=r,column=2,sticky="w")
        label("自定义配色").grid(row=3,column=0,columnspan=3,sticky="w",pady=(16,6))
        bg=tk.StringVar(value=self.appearance.background);accent=tk.StringVar(value=self.appearance.accent)
        swatches=[]
        def update_swatch(var,swatch):
            try:appearance.rgb(var.get());swatch.configure(bg=var.get())
            except (ValueError,tk.TclError):pass
        def select(var):
            try:appearance.rgb(var.get());initial=var.get()
            except ValueError:initial="#19222f"
            chosen=colorchooser.askcolor(color=initial,parent=win,title="选择颜色")[1]
            if chosen:var.set(chosen)
        for r,name,var in ((4,"主体背景色",bg),(5,"强调 / 边框色",accent)):
            label(name).grid(row=r,column=0,sticky="w",pady=4)
            row=tk.Frame(pane,bg="#182331");row.grid(row=r,column=1,sticky="ew",padx=8)
            swatch=tk.Label(row,bg=var.get(),width=3,relief="solid",bd=1);swatch.pack(side="left",padx=(0,5))
            ttk.Entry(row,textvariable=var,width=10).pack(side="left")
            var.trace_add("write",lambda *_,v=var,w=swatch:update_swatch(v,w))
            ttk.Button(pane,text="选颜色",command=lambda v=var:select(v)).grid(row=r,column=2,sticky="ew")
        opacity=tk.IntVar(value=self.appearance.opacity)
        label("窗口不透明度").grid(row=6,column=0,sticky="w",pady=(12,2))
        percent=label(f"{opacity.get()}%");percent.grid(row=6,column=2,sticky="e",pady=(12,2))
        slider=tk.Scale(pane,from_=appearance.MIN_OPACITY,to=appearance.MAX_OPACITY,
                        orient="horizontal",resolution=1,showvalue=False,variable=opacity,
                        length=self.px(155),bg="#182331",fg="#edf4fc",troughcolor="#425066",
                        activebackground="#8ad5ff",highlightthickness=0,bd=0)
        slider.grid(row=6,column=1,sticky="ew",padx=8,pady=(12,2))
        label("20% 较透明 · 100% 完全不透明").grid(row=7,column=0,columnspan=3,sticky="w",pady=(0,4))
        message=label("拖动滑块实时预览，应用后保存；取消恢复原透明度。",wraplength=360,justify="left")
        message.grid(row=8,column=0,columnspan=3,sticky="w",pady=(8,8))
        def preview_opacity(*_):
            try:
                value=max(appearance.MIN_OPACITY,min(appearance.MAX_OPACITY,opacity.get()))
                percent.configure(text=f"{value}%")
                self.root.attributes("-alpha",value/100)
            except tk.TclError as exc:message.configure(text="当前窗口不支持透明度预览："+str(exc),fg="#ffb0b5")
        opacity.trace_add("write",preview_opacity)
        def reset():
            mx,my=maxcoords()
            xvar.set(str(mx//2));yvar.set(str(min(my,self.px(34))))
            bg.set(appearance.DEFAULT_BG);accent.set(appearance.DEFAULT_ACCENT);opacity.set(appearance.DEFAULT_OPACITY)
        def apply():
            nonlocal committed
            try:
                # Clamp again at apply time, since monitor resolution or mode
                # may have changed while the settings dialog was open.
                x,y=appearance.clamp_position(int(xvar.get()),int(yvar.get()),self.width,self.height,
                              self.root.winfo_screenwidth(),self.root.winfo_screenheight())
                settings=appearance.Appearance(x,y,bg.get().strip(),accent.get().strip(),opacity.get()).checked()
                saved=appearance.save(settings)
                self.apply_appearance(saved)
            except (ValueError,OSError,tk.TclError) as exc:
                message.configure(text="无法应用："+str(exc),fg="#ffb0b5");return
            committed=True
            close()
            self.app.log(f"外观设置已保存 · 位置 X={x}, Y={y} · 不透明度 {settings.opacity}%")
        def wake():
            close()
            self.app.start_wake_voice()
        ttk.Button(pane,text="开启本次语音唤醒 · Hi，高高",command=wake).grid(row=9,column=0,columnspan=3,sticky="ew",pady=4)
        buttons=tk.Frame(pane,bg="#182331");buttons.grid(row=10,column=0,columnspan=3,sticky="ew",pady=(4,0))
        ttk.Button(buttons,text="恢复默认",command=reset).pack(side="left")
        ttk.Button(buttons,text="应用",command=apply).pack(side="right")
        ttk.Button(buttons,text="取消",command=close).pack(side="right",padx=6)
        win.protocol("WM_DELETE_WINDOW",close);win.bind("<Escape>",lambda e:close())
        win.update_idletasks()
        w,h=win.winfo_reqwidth(),win.winfo_reqheight()
        x,y=appearance.clamp_position(self.root.winfo_x()+20,self.root.winfo_y()+self.height+10,w,h,
                                      self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        win.geometry(f"+{x}+{y}");win.grab_set();win.lift()
    def on_chat(self,text,tag):
        if tag=="user":
            self.reply="";self.reply_text.set("正在处理你的请求…")
        elif tag=="assistant":
            trimmed=text.strip()
            if trimmed in ("桌助：",""):return
            if trimmed.startswith("桌助（任务结果）："):self.reply=""
            self.reply+=text
            value=self.reply.replace("桌助（任务结果）：","").replace("桌助：","").strip()
            self.reply_text.set(value[:65]+("…  对话 ↗" if len(value)>65 else ""))
    def _has_active_task(self):
        state=getattr(self,"task_snapshot",None)
        return self.busy or self.voice_state!="off" or bool(state and state.phase in ("paused","pausing"))
    def _task_request(self,method):
        # Only explicitly implemented executor callbacks can pause or resume.
        # The UI never saves/replays a stale action or calls finish as "pause".
        state=getattr(self,"task_snapshot",None)
        callback=getattr(self.app,method,None)
        allowed=state and (state.can_pause if method=="pause_task" else state.can_resume)
        if allowed and callable(callback):callback()
    def _sync_task_controls(self):
        state=getattr(self,"task_snapshot",None)
        can_pause=bool(state and state.can_pause and callable(getattr(self.app,"pause_task",None)))
        can_resume=bool(state and state.can_resume and callable(getattr(self.app,"resume_task",None)))
        active=self._has_active_task()
        self.app.stop.config(state="normal" if active else "disabled")
        if active:
            self.hint.pack_forget()
            if not self.app.stop.winfo_manager():self.app.stop.pack(side="right",padx=(0,self.px(5)))
        else:
            self.app.stop.pack_forget()
            if not self.hint.winfo_manager():self.hint.pack(side="right")
        for name,show in (("pause_btn",can_pause),("resume_btn",can_resume),
                          ("hud_pause_btn",can_pause),("hud_resume_btn",can_resume)):
            button=getattr(self,name,None)
            if button is not None:
                if show and not button.winfo_manager():button.pack(side="right",padx=(0,self.px(3)))
                elif not show:button.pack_forget()
    def task_update(self,state):
        """Render an explicit executor Snapshot, never a model-generated status."""
        previous=getattr(self,"task_snapshot",None)
        if state is not None:
            if not isinstance(state,task_progress.Snapshot):raise TypeError("Expected task progress Snapshot")
            if previous is not None and state.generation<previous.generation:return
        self.task_snapshot=state
        if state is not None:
            short=state.compact()
            colors={"verified":self.color("#9dd6c4"),"unverified":self.color(MUTED),"failed":self.color(DANGER),"blocked":self.color("#ffc881"),
                    "cancelled":self.color(MUTED),"paused":self.color("#ffc881"),"pausing":self.color("#ffc881")}
            self.status.configure(fg=colors.get(state.phase,self.color(ACCENT)))
            self.state_text.set(short)
            if self.hud_visible:self.hud_text.set(short[:60])
            if hasattr(self,"progress_details"):
                if not self.progress_frame.winfo_manager():self.progress_frame.pack(fill="x",after=self.progress_anchor)
                self.progress_details.configure(state="normal")
                self.progress_details.delete("1.0","end")
                self.progress_details.insert("end",state.details())
                self.progress_details.see("end")
                self.progress_details.configure(state="disabled")
        elif hasattr(self,"progress_frame"):
            self.progress_frame.pack_forget()
        self._sync_task_controls()
    def status_update(self,value):
        first=str(value).splitlines()[0] if value else ""
        state=getattr(self,"task_snapshot",None)
        if state is not None and (state.terminal or self.busy or state.phase=="paused"):
            short=state.compact()
        else:short=task_progress.legacy_status(value,self.busy)
        self.state_text.set(short)
        if state is None:self.status.configure(fg=self.color(DANGER) if short.startswith("!") else self.color(MUTED) if short.startswith("◇") else self.color(ACCENT))
        if self.hud_visible:self.hud_text.set(short[:60] if state is not None and not state.terminal else first[:52])
    def set_voice_state(self,state):
        self.voice_state=state
        active=state!="off"
        self.icon_state(self.app.voice_button,active,self.voice_hint(state))
        labels={"wake_wait":"● 等待唤醒 · Hi，高高","ptt_starting":"● 正在打开麦克风，继续按住","ptt_recording":"● 正在录音 · 实时转写 · 松开结束","ptt_decoding":"● 已松开 · 本地识别中","listening":"● 正在监听 · 实时转写","thinking":"● 正在思考 / 执行","speaking":"● 本地语音播报","review":"◇ 请检查识别文字并发送"}
        task=getattr(self,"task_snapshot",None)
        if task and not task.terminal and (self.busy or task.phase=="paused"):
            self.state_text.set(task.compact())
        elif active:self.state_text.set(labels.get(state,"● 语音模式"))
        elif not self.busy:self.state_text.set("◇ 就绪 · 本地")
        self._sync_task_controls()
    def set_busy(self,busy):
        self.hide_tip()
        old_busy=self.busy
        self.busy=busy
        if busy:
            # A new (not resumed) task gets its own typed generation. Don't
            # display the old terminal status while a new request is starting.
            state=getattr(self,"task_snapshot",None)
            if not old_busy and state is not None and state.terminal:
                self.task_snapshot=None
                if hasattr(self,"progress_frame"):self.progress_frame.pack_forget()
            self.state_text.set("● 正在处理")
        else:
            self.hide_hud()
        self._sync_task_controls()
    def voice_hint(self,state):
        hint="打断播报" if state=="speaking" else "停止语音对话" if state!="off" else "开启连续语音对话"
        return hint+"（窗口内按住 Alt+空格说话，松开结束）"
    def bind_voice_shortcut(self):
        # Private Tk binding before Text/Button class handlers; no global hook.
        tag="ZDeskVoiceShortcut"
        self.root.bind_class(tag,"<Alt-KeyPress-space>",self.voice_hotkey)
        for key in ("space","Alt_L","Alt_R"):
            self.root.bind_class(tag,"<KeyRelease-"+key+">",self.release_voice_hotkey)
        self.root.bind_class(tag,"<FocusOut>",self.voice_focus_out)
        def attach(widget):
            widget.bindtags((tag,)+tuple(t for t in widget.bindtags() if t!=tag))
            for child in widget.winfo_children():
                if child.winfo_toplevel()==self.root:attach(child)
        attach(self.root)
    def voice_window_active(self):
        return (not self.user_hidden and self.root.state()=="normal" and self.settings_window is None
                and USER.GetForegroundWindow()==USER.GetAncestor(self.root.winfo_id(),2))
    def voice_focus_out(self,event=None):
        def check():
            if self._voice_hotkey_down and not self.voice_window_active():
                self._voice_hotkey_down=False
                self.app.cancel_push_to_talk()
        self.root.after_idle(check)
    def release_voice_hotkey(self,event=None):
        if not getattr(self,"_voice_hotkey_down",False):return
        self._voice_hotkey_down=False
        if self.voice_window_active():self.app.end_push_to_talk()
        else:self.app.cancel_push_to_talk()
        return "break"
    def voice_hotkey(self,event):
        if event.widget.winfo_toplevel()!=self.root or not self.voice_window_active():return
        if int(getattr(event,"state",0))&0x5:return  # Ctrl/Shift are not this chord
        if self._voice_hotkey_down:return "break"
        self._voice_hotkey_down=True
        if self.app.begin_push_to_talk():
            self.root.after(40,self.watch_voice_hold)
        return "break"
    def watch_voice_hold(self):
        if not getattr(self,"_voice_hotkey_down",False):return
        if not self.voice_window_active():
            self._voice_hotkey_down=False;self.app.cancel_push_to_talk();return
        if not getattr(self.app,"voice_ptt",False):
            return
        if not (USER.GetAsyncKeyState(0x12)&0x8000 and USER.GetAsyncKeyState(0x20)&0x8000):
            self.release_voice_hotkey();return
        self.root.after(40,self.watch_voice_hold)
    def poll_hotkey(self):
        try:
            while True:
                kind,val=self.hotkey.events.get_nowait()
                if kind=="registered":
                    self.shortcut=val
                    self.hint.config(text="Ctrl+Shift+Space" if val else "托盘恢复")
                elif kind=="toggle":
                    if getattr(self,"settings_window",None) is not None:
                        self.settings_window.lift();continue
                    if self._has_active_task():self.app.finish("已通过快捷键停止。")
                    elif self.user_hidden or self.root.state()=="withdrawn":self.reveal()
                    else:self.hide()
        except queue.Empty:pass
        try:
            while True:
                kind,val=self.tray.events.get_nowait()
                if kind=="tray_ready":
                    self.tray_ready=val
                    if not val and self.user_hidden:self.reveal()
                elif kind=="reveal":
                    if self.busy:self.app.finish("已停止。")
                    self.reveal()
                elif kind=="settings":
                    self.appearance_settings()
                elif kind=="quit":
                    self.close();return
        except queue.Empty:pass
        self.root.after(100,self.poll_hotkey)
    def reveal(self):
        self.user_hidden=False
        self.root.deiconify();self.root.lift()
        self.root.update_idletasks()
        if hasattr(self,"height"):self.place_overlay(self.root.winfo_x(),self.root.winfo_y(),self.height)
        hwnd=USER.GetAncestor(self.root.winfo_id(),2)
        if hwnd:USER.SetForegroundWindow(hwnd)
        self.app.goal.focus_force()
    def hide(self):
        if not self.tray_ready and not self.shortcut:
            self.app.log("系统托盘尚不可用，保留浮窗以便恢复。")
            return
        if self._has_active_task() and not (getattr(self.app,"wake_mode",False) and self.app.voice_state=="wake_wait"):self.app.finish("已停止。")
        self.hide_tip()
        self.user_hidden=True
        disarm=getattr(self.app,"disarm_voice_selfcheck",None)
        if callable(disarm):disarm()
        self.release_voice_hotkey()
        self.set_composer_focus(False)
        self.root.withdraw()
    def escape(self,event=None):
        disarm=getattr(self.app,"disarm_voice_selfcheck",None)
        if callable(disarm):disarm()
        if self._has_active_task():self.app.finish("已通过 Esc 停止。")
        elif self.mode!="compact":self.set_mode("compact")
        else:self.hide()
        return "break"
    def close(self):
        self.app.generation+=1
        self.app.stop_voice(quiet=True)
        self.app.voice_backend.dispose()
        self.hide_tip()
        self.hotkey.close()
        self.tray.close()
        self.hide_hud()
        self.root.destroy()

    def prepare_hud(self):
        if self.hud is not None:return self.hud_ok
        h=tk.Toplevel(self.root);h.withdraw();h.overrideredirect(True);h.attributes("-topmost",True)
        h.configure(bg=self.color(BG),highlightthickness=1,highlightbackground=self.color(BORDER))
        self.hud=h
        self.hud_text=tk.StringVar(value="正在执行任务…")
        self.label(h,"ZDesk  ●",self.color(ACCENT)).pack(side="left",padx=self.px(10))
        self.label(h,fg=self.color(TEXT),textvariable=self.hud_text,anchor="w").pack(side="left",fill="x",expand=True)
        self.button(h,"■ 停止",lambda:self.app.finish("已停止。"),danger=True).pack(side="right",padx=self.px(4),pady=2)
        self.hud_pause_btn=self.button(h,"在安全检查点暂停",lambda:self._task_request("pause_task"),icon="pause")
        self.hud_resume_btn=self.button(h,"重新观察后继续",lambda:self._task_request("resume_task"),icon="resume")
        # No temporary tooltip window over the active target application's HUD.
        for button in (self.hud_pause_btn,self.hud_resume_btn):
            button.unbind("<Enter>");button.unbind("<Leave>");button.unbind("<FocusIn>");button.unbind("<FocusOut>")
        self._sync_task_controls()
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
        self.hide_tip()
        # Never show an activating overlay: preserve foreground safety checks.
        if not self.prepare_hud():return
        before=USER.GetForegroundWindow()
        state=getattr(self,"task_snapshot",None)
        self.hud_text.set(state.compact()[:60] if state is not None and not state.terminal else "本地分析与执行中…")
        self.hud.deiconify();self.hud.update_idletasks()
        if USER.GetForegroundWindow()!=before:
            self.hud.withdraw();return
        self.hud_visible=True
    def hide_hud(self):
        if self.hud_visible and self.hud is not None:
            self.hud.withdraw();self.hud.update_idletasks()
        self.hud_visible=False