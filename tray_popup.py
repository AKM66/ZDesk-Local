"""One transient, borderless right-click menu. No main window reveal or secondary dialogs."""
import ctypes
import tkinter as tk
from tkinter import ttk
from ctypes import wintypes
import appearance_local as appearance

BG="#f6f7f9"
FG="#202124"
SUB="#5c6470"
BORDER="#d5dae2"
ACCENT="#2764c5"
HOVER="#e5edf9"

def menu_position(x,y,w,h,sw,sh):
    # Place above notification-area pointer when possible, below near top.
    return appearance.clamp_position(x-w+12,y-h-6 if y>=h+6 else y+10,w,h,sw,sh)

class TrayPopup:
    """Context menu anchored to the tray click; only one window, editable in place."""
    def __init__(self,overlay,position):
        self.overlay=overlay;self.root=overlay.root;self.closed=False;self.focus_seen=False
        overlay.tray_popup=self
        self.win=tk.Toplevel(self.root);win=self.win
        win.withdraw();win.overrideredirect(True);win.attributes("-topmost",True)
        win.title("ZDesk 托盘菜单")
        pane=tk.Frame(win,bg=BG,highlightbackground=BORDER,highlightthickness=1,padx=12,pady=8)
        pane.pack(fill="both",expand=True);pane.grid_columnconfigure(1,weight=1)
        self.pane=pane
        font=("Microsoft YaHei UI",10)
        def label(text,fg=FG,**kw):return tk.Label(pane,text=text,bg=BG,fg=fg,font=font,**kw)
        def action(text,command,row,fg=FG):
            button=tk.Button(pane,text=text,anchor="w",fg=fg,bg=BG,activebackground=HOVER,
                      activeforeground=fg,font=font,relief="flat",bd=0,padx=7,pady=5,command=command,cursor="hand2")
            button.grid(row=row,column=0,columnspan=3,sticky="ew")
            return button
        action("打开 ZDesk",self.open_zdesk,0)
        tk.Frame(pane,bg=BORDER,height=1).grid(row=1,column=0,columnspan=3,sticky="ew",pady=5)
        label("设置",ACCENT).grid(row=2,column=0,columnspan=3,sticky="w",padx=7,pady=(0,5))
        self.fields=[]
        mx,my=self.maximum()
        x,y=appearance.clamp_position(self.root.winfo_x(),self.root.winfo_y(),overlay.width,overlay.height,
                                     self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        if self.root.state()=="withdrawn":
            x,y=appearance.clamp_position(overlay.appearance.x if overlay.appearance.x is not None else x,
                                         overlay.appearance.y if overlay.appearance.y is not None else y,
                                         overlay.width,overlay.height,self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        self.x=tk.StringVar(win,value=str(x));self.y=tk.StringVar(win,value=str(y))
        for row,name,var,limit in ((3,"X 坐标",self.x,mx),(4,"Y 坐标",self.y,my)):
            label(name,SUB).grid(row=row,column=0,sticky="w",padx=7,pady=3)
            control=ttk.Spinbox(pane,from_=0,to=limit,textvariable=var,width=11)
            control.grid(row=row,column=1,sticky="ew",padx=(4,7),pady=3);self.fields.append(control)
            label(f"0–{limit}",SUB).grid(row=row,column=2,sticky="w")
        self.bg=tk.StringVar(win,value=overlay.appearance.background)
        self.accent=tk.StringVar(win,value=overlay.appearance.accent)
        palettes=(("#19222f","#142b23","#34223a","#46252b","#e8edf5"),
                  ("#8ad5ff","#9dd6c4","#c5a3ff","#fa77be","#ffc881"))
        for i,(row,name,var) in enumerate(((5,"背景色",self.bg),(7,"强调色",self.accent))):
            label(name,SUB).grid(row=row,column=0,sticky="w",padx=7,pady=(5,2))
            line=tk.Frame(pane,bg=BG);line.grid(row=row,column=1,columnspan=2,sticky="ew",padx=(4,0))
            swatch=tk.Label(line,bg=var.get(),width=3,relief="solid",bd=1);swatch.pack(side="left",padx=(0,6))
            entry=ttk.Entry(line,textvariable=var,width=11);entry.pack(side="left");self.fields.append(entry)
            def refresh(*_,v=var,w=swatch):
                try:appearance.rgb(v.get());w.configure(bg=v.get())
                except (ValueError,tk.TclError):pass
            var.trace_add("write",refresh)
            rowbox=tk.Frame(pane,bg=BG);rowbox.grid(row=row+1,column=1,columnspan=2,sticky="w",padx=(4,0))
            for color in palettes[i]:
                button=tk.Button(rowbox,text=" ",width=3,bg=color,activebackground=color,
                   relief="flat",bd=1,cursor="hand2",command=lambda v=var,c=color:v.set(c))
                button.pack(side="left",padx=(0,4),pady=2);self.fields.append(button)
        self.message=label("超出屏幕自动限制 · 自定义 #RRGGBB",SUB,wraplength=290,justify="left")
        self.message.grid(row=9,column=0,columnspan=3,sticky="w",padx=7,pady=(7,3))
        buttons=tk.Frame(pane,bg=BG);buttons.grid(row=10,column=0,columnspan=3,sticky="ew",padx=6)
        self.reset_button=ttk.Button(buttons,text="恢复默认",command=self.reset);self.reset_button.pack(side="left")
        self.apply_button=ttk.Button(buttons,text="应用",command=self.apply);self.apply_button.pack(side="right")
        ttk.Button(buttons,text="取消",command=self.close).pack(side="right",padx=5)
        self.fields.extend((self.reset_button,self.apply_button))
        tk.Frame(pane,bg=BORDER,height=1).grid(row=11,column=0,columnspan=3,sticky="ew",pady=(8,3))
        action("退出 ZDesk",self.quit_zdesk,12,fg="#a12932")
        if overlay._has_active_task():
            for field in self.fields:field.configure(state="disabled")
            self.message.configure(text="任务或语音进行中，请先停止后调整设置。",fg="#a12932")
        win.bind("<Escape>",lambda e:self.close())
        win.bind("<FocusIn>",self._focus_in)
        win.bind("<FocusOut>",self._focus_out)
        win.protocol("WM_DELETE_WINDOW",self.close)
        win.update_idletasks()
        w,h=win.winfo_reqwidth(),win.winfo_reqheight()
        x,y=menu_position(position[0],position[1],w,h,self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        win.geometry(f"+{x}+{y}")
        win.deiconify();win.lift();win.update_idletasks()
        # A trusted native tray right-click is the user initiating this menu.
        # No global input hook, grab, taskbar entry, or alternate dialog.
        try:
            user=ctypes.windll.user32
            hwnd=user.GetAncestor(win.winfo_id(),2)
            if hwnd:
                user.GetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int]
                user.SetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_long]
                style=user.GetWindowLongW(hwnd,-20)
                user.SetWindowLongW(hwnd,-20,(style|0x80)&~0x40000)
                user.SetForegroundWindow(hwnd)
            win.focus_force()
        except (OSError,tk.TclError):pass

    def maximum(self):
        o=self.overlay
        return appearance.clamp_position(10**9,10**9,o.width,o.height,self.root.winfo_screenwidth(),self.root.winfo_screenheight())
    def reset(self):
        if self.overlay._has_active_task():return
        x,y=self.maximum()
        self.x.set(str(x//2));self.y.set(str(min(y,self.overlay.px(34))))
        self.bg.set(appearance.DEFAULT_BG);self.accent.set(appearance.DEFAULT_ACCENT)
    def apply(self):
        if self.overlay._has_active_task():
            self.message.configure(text="任务运行中，未修改设置。",fg="#a12932");return
        try:
            o=self.overlay
            x,y=appearance.clamp_position(int(self.x.get()),int(self.y.get()),o.width,o.height,
                                           self.root.winfo_screenwidth(),self.root.winfo_screenheight())
            saved=appearance.save(appearance.Appearance(x,y,self.bg.get().strip(),self.accent.get().strip()))
            o.apply_appearance(saved)
        except (OSError,ValueError,tk.TclError) as exc:
            self.message.configure(text="无法应用："+str(exc),fg="#a12932");return
        # apply_appearance only moves and recolors the existing window. It
        # never calls deiconify; a hidden assistant remains hidden.
        self.close()
        o.app.log(f"外观设置已保存 · X={x}, Y={y}")
    def open_zdesk(self):
        self.close()
        if self.overlay.busy:self.overlay.app.finish("已停止。")
        self.overlay.reveal()
    def quit_zdesk(self):
        self.close();self.overlay.close()
    def _focus_in(self,event=None):
        self.focus_seen=True
    def _focus_out(self,event=None):
        if self.focus_seen and not self.closed:
            try:self.win.after(100,self._check_focus)
            except tk.TclError:pass
    def _check_focus(self):
        if self.closed:return
        try:
            widget=self.win.focus_get()
            if widget is None or widget.winfo_toplevel()!=self.win:self.close()
        except tk.TclError:self.close()
    def close(self):
        if self.closed:return
        self.closed=True
        if self.overlay.tray_popup is self:self.overlay.tray_popup=None
        try:self.win.destroy()
        except tk.TclError:pass
