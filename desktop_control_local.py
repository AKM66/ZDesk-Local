"""Guarded live Windows foreground activation and user-priority screen actions.

No model coordinates, focus-bypass hacks or global cursor changes. Activation
can use a unique native running-app taskbar button when Windows rejects the
normal focus request. Physical user input invalidates the current observation.
"""
from dataclasses import dataclass
import ctypes as c, re, time
from ctypes import wintypes as w
from PIL import ImageChops,ImageStat
import app_actions,input_controls,screen_local as screen
import desktop_navigation
import shell_navigation_local as shell_navigation

U=c.windll.user32
U.GetForegroundWindow.restype=w.HWND
U.GetAncestor.argtypes=[w.HWND,w.UINT];U.GetAncestor.restype=w.HWND
U.WindowFromPoint.argtypes=[w.POINT];U.WindowFromPoint.restype=w.HWND
U.FindWindowW.argtypes=[w.LPCWSTR,w.LPCWSTR];U.FindWindowW.restype=w.HWND
U.SendMessageTimeoutW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM,w.UINT,w.UINT,c.POINTER(c.c_size_t)]
U.SendMessageTimeoutW.restype=w.LPARAM

class ControlBlocked(RuntimeError):pass
class Reobserve(ControlBlocked):pass
class PossiblyDispatched(ControlBlocked):pass

def pid(hwnd):
    value=w.DWORD();U.GetWindowThreadProcessId(hwnd,c.byref(value));return value.value

def owner(hwnd):return int(U.GetAncestor(hwnd,2) or hwnd)

def point_belongs(hwnd,x,y):
    hit=U.WindowFromPoint(w.POINT(x,y))
    return bool(hit and owner(hit)==owner(hwnd))


def caption_at(hwnd,x,y):
    if U.WindowFromPoint(w.POINT(x,y))!=hwnd:return False
    result=c.c_size_t()
    packed=(y&0xffff)<<16 | (x&0xffff)
    # WM_NCHITTEST must return HTCAPTION, excluding client widgets, caption
    # buttons, system menu and resize borders. Do not wait on a hung app.
    return bool(U.SendMessageTimeoutW(hwnd,0x84,0,packed,2,80,c.byref(result)) and result.value==2)


def visible_caption(hwnd):
    rect=w.RECT()
    if not U.GetWindowRect(hwnd,c.byref(rect)):return None
    for dy in (16,24,10,32):
        y=rect.top+dy
        for fraction in (.45,.25,.65,.12,.8):
            x=round(rect.left+(rect.right-rect.left)*fraction)
            if 0<=x<U.GetSystemMetrics(0) and 0<=y<U.GetSystemMetrics(1) and caption_at(hwnd,x,y):
                return x,y
    return None

def main_window(app_names,title_names):
    rows=[]
    for hwnd in app_actions._visible_windows():
        if app_actions.window_executable(hwnd) in app_names and app_actions._title(hwnd) in title_names and owner(hwnd)==hwnd:
            rows.append(hwnd)
    rows=list(dict.fromkeys(rows))
    if len(rows)!=1:raise ControlBlocked("未找到唯一可见的目标主窗口")
    return rows[0]

def taskbar_match(rows,names):
    allowed={str(n).strip().casefold() for n in names if n}
    found=[]
    for t in rows:
        if t.get("role")!="Button" or not t.get("invokable"):continue
        label=str(t.get("text","")).strip()
        # Exact running single-window button. Pinned-only, similar names,
        # multiwindow groups, and notifications are not activation evidence.
        m=re.fullmatch(r"(.+?)\s*[-–]\s*1\s*个运行窗口(?:\s*已固定)?",label,re.I)
        if not m:m=re.fullmatch(r"(.+?)\s*[-–]\s*1\s+running window(?:\s+pinned)?",label,re.I)
        if m and m[1].strip().casefold() in allowed and isinstance(t.get("rect"),(tuple,list)) and len(t["rect"])==4:
            found.append(t)
    return found[0] if len(found)==1 else None

@dataclass(frozen=True)
class Observation:
    frame:object
    box:tuple
    hwnd:int
    version:int
    identity:tuple

class Desktop:
    def __init__(self,monitor,pointer,cancelled,progress,type_text):
        self.monitor=monitor;self.pointer=pointer;self.cancelled=cancelled
        self.progress=progress;self.type_text=type_text
        self.hwnd=None;self.identity=None;self.names=()
    def bind(self,hwnd,names):
        path=app_actions.window_executable_path(hwnd)
        if not hwnd or not path or not pid(hwnd) or not U.IsWindow(hwnd):
            raise ControlBlocked("目标窗口身份无法确认")
        self.hwnd=hwnd;self.identity=(pid(hwnd),owner(hwnd),path.casefold());self.names=tuple(names)
        return self
    def valid(self):
        return bool(self.hwnd and U.IsWindow(self.hwnd) and self.identity==(pid(self.hwnd),owner(self.hwnd),app_actions.window_executable_path(self.hwnd).casefold()))
    def stop(self):return self.cancelled() or self.monitor.snapshot().stop_requested or bool(U.GetAsyncKeyState(0x77)&0x8000)
    def idle(self,timeout=120):
        snap=self.monitor.snapshot()
        if not snap.available:raise ControlBlocked("真人输入监测未就绪，禁止自动派发键鼠")
        if self.stop():raise ControlBlocked("任务已停止")
        if not snap.ready:
            if self.pointer:self.pointer.suppress()
            self.progress("检测到真人操作，暂停等待空闲")
            snap=self.monitor.wait_idle(self.stop,timeout=timeout)
            if snap is None or not snap.ready:raise ControlBlocked("真人操作持续或任务停止，未继续派发")
            self.progress("真人已空闲，重新核验目标窗口")
        if self.pointer:self.pointer.enable()
        return snap
    def lease_guard(self,version,foreground=None):
        return not self.stop() and self.monitor.guard(version) and self.valid() and (foreground is None or U.GetForegroundWindow()==foreground)
    def activate_caption(self,lease):
        point=visible_caption(self.hwnd)
        if point is None:return False
        previous=U.GetForegroundWindow()
        guard=lambda:self.lease_guard(lease.version) and U.GetForegroundWindow() in (previous,self.hwnd)
        if not guard():raise Reobserve("窗口或输入状态改变")
        self.progress("ZD 正在点击目标窗口标题栏以取得焦点")
        try:
            if self.pointer and self.pointer.show(*point,"click",wait=True) and not self.pointer.hold(guard):
                raise Reobserve("真人已接管，取消激活")
            if self.pointer:self.pointer.hide(wait=True)
            input_controls.perform(dict(action="click",x=point[0],y=point[1]),
                                   (U.GetSystemMetrics(0),U.GetSystemMetrics(1)),guard,
                                   lambda x,y:caption_at(self.hwnd,x,y))
        except input_controls.InputStopped:
            # Mouse-up cleanup may precede delivery of the foreground event.
            # Only observe here; do not deliver a second click.
            if not self.lease_guard(lease.version):raise Reobserve("真人操作中断了标题栏激活")
        finally:
            if self.pointer:self.pointer.hide(wait=True)
        restored=False
        for _ in range(12):
            if not self.lease_guard(lease.version):raise Reobserve("激活期间发生人工输入或目标窗口已改变")
            if U.IsIconic(self.hwnd) and not restored:
                U.ShowWindowAsync(self.hwnd,9)
                restored=True
            if not U.IsIconic(self.hwnd) and U.GetForegroundWindow()==self.hwnd:return True
            time.sleep(.05)
        return False

    def activate(self,wait_timeout=120):
        lease=self.idle(timeout=wait_timeout)
        if not self.valid():raise ControlBlocked("原目标窗口身份已变化")
        if U.GetForegroundWindow()==self.hwnd and not U.IsIconic(self.hwnd):return lease
        if not self.lease_guard(lease.version):raise Reobserve("真人输入发生变化")
        if U.IsIconic(self.hwnd):U.ShowWindowAsync(self.hwnd,9)
        U.SetForegroundWindow(self.hwnd);time.sleep(.2)
        if not self.lease_guard(lease.version):raise Reobserve("激活时真人开始操作")
        if U.GetForegroundWindow()==self.hwnd and not U.IsIconic(self.hwnd):return lease
        # Real observed taskbar button is a normal click, not a focus hack.
        if self.activate_caption(lease):return lease
        bar=U.FindWindowW("Shell_TrayWnd",None)
        if not bar or app_actions.window_executable(bar)!="explorer.exe":raise ControlBlocked("Windows未允许激活目标，任务栏不可确认")
        previous=U.GetForegroundWindow()
        # Explorer updates its running-window badge asynchronously on launch.
        # Require two consecutive matching reads within a bounded window.
        a=None
        for attempt in range(4):
            if not self.lease_guard(lease.version):raise Reobserve("任务栏观察期间真人接管")
            if U.GetForegroundWindow()==self.hwnd and not U.IsIconic(self.hwnd):return lease
            b=taskbar_match(screen.probe(bar).get("uia",[]),self.names)
            if a and b and a["rect"]==b["rect"] and a.get("runtime_id")==b.get("runtime_id"):break
            a=b
            if attempt<3:time.sleep(.15)
        else:
            if shell_navigation.task_view(self.hwnd,lambda:self.lease_guard(lease.version),self.progress):
                return lease
            raise ControlBlocked("已查看任务视图，仍未核验目标前台窗口")
        x,y=(a["rect"][0]+a["rect"][2])//2,(a["rect"][1]+a["rect"][3])//2
        guard=lambda:self.lease_guard(lease.version) and U.GetForegroundWindow() in (previous,bar,self.hwnd)
        if not guard() or not point_belongs(bar,x,y):raise Reobserve("任务栏观察已过期")
        if self.pointer:
            shown=self.pointer.show(x,y,"click",wait=True)
            if shown and not self.pointer.hold(guard):raise Reobserve("真人接管，未点击任务栏")
        try:input_controls.perform({"action":"click","x":x,"y":y},(U.GetSystemMetrics(0),U.GetSystemMetrics(1)),guard,lambda a,b:point_belongs(bar,a,b))
        except Exception as exc:
            # Activation itself can change the foreground during an injected
            # click. A verified target lease is a receipt; never click again.
            deadline=time.monotonic()+1.5
            while self.lease_guard(lease.version) and time.monotonic()<deadline:
                if U.GetForegroundWindow()==self.hwnd:break
                time.sleep(.05)
            if not self.lease_guard(lease.version,self.hwnd):
                raise PossiblyDispatched("任务栏切换后的前台窗口未核实，没有派发业务操作") from exc
        finally:
            if self.pointer:
                self.pointer.hold(guard,.28);self.pointer.hide(wait=True)
        time.sleep(.15)
        if not self.lease_guard(lease.version,self.hwnd):raise Reobserve("激活结果未匹配目标窗口")
        return lease
    def observe(self):
        # Each call is a fresh same-window observation, not cached UI data.
        for _ in range(3):
            try:lease=self.activate()
            except Reobserve:continue
            if self.pointer:self.pointer.hide(wait=True)
            if not self.lease_guard(lease.version,self.hwnd):continue
            frame,box=screen.grab_frame(self.hwnd)
            if self.lease_guard(lease.version,self.hwnd):
                return Observation(frame,tuple(box),self.hwnd,lease.version,self.identity)
        raise ControlBlocked("连续无法取得无人工干扰的新窗口观察")
    def guard(self,obs):
        return obs.hwnd==self.hwnd and obs.identity==self.identity and self.lease_guard(obs.version,self.hwnd)

    def open_named_item(self,name):
        """Try a unique, fully named native list entry on two live observations."""
        previous=None
        for _ in range(2):
            obs=self.observe()
            data=screen.probe(obs.hwnd)
            if data.get("errors") or data.get("uia_scan",{}).get("truncated"):
                return False
            item=desktop_navigation.named_item(screen.make_targets(data,obs.box),name)
            if not item or not self.guard(obs):
                return False
            if previous is not None:
                if not screen.same_native_identity(previous,item):
                    return False
                self.click(obs,item["rect"],"唯一同名列表项")
                return True
            previous=item
        return False
    def _fresh_box(self,obs):
        if not self.guard(obs):raise Reobserve("真人接管或前台变化，丢弃旧观察")
        if self.pointer:self.pointer.hide(wait=True)
        frame,box=screen.grab_frame(self.hwnd)
        if tuple(box)!=obs.box or frame.size!=obs.frame.size or not self.guard(obs):raise Reobserve("目标窗口移动或观察变化")
        return frame
    def click(self,obs,rect,note="控件",*,double=False):
        if not isinstance(rect,(list,tuple)) or len(rect)!=4:raise ControlBlocked("无真实控件矩形")
        l,t,r,b=(int(v) for v in rect);x,y=(l+r)//2,(t+b)//2
        if not(obs.box[0]<=l<x<r<=obs.box[2] and obs.box[1]<=t<y<b<=obs.box[3]):raise ControlBlocked("控件超出实际窗口")
        frame=self._fresh_box(obs)
        # Compare actual target pixels before dispatch; tiny caret changes
        # may differ, but a changed widget or displaced region is refused.
        diff=ImageStat.Stat(ImageChops.difference(obs.frame.crop((l,t,r,b)),frame.crop((l,t,r,b)))).mean
        if max(diff)>8 or not point_belongs(self.hwnd,x,y):raise Reobserve("控件像素/窗口归属变化")
        guard=lambda:self.guard(obs)
        if not guard():raise Reobserve("人工输入使点击计划失效")
        if self.pointer:
            shown=self.pointer.show(x,y,"click",wait=True)
            if shown and not self.pointer.hold(guard):raise Reobserve("真人已接管，未点击")
        try:
            if not guard():raise Reobserve("真人已接管，未点击")
            input_controls.perform({"action":"double_click" if double else "click","x":x,"y":y},frame.size,guard,lambda a,b:point_belongs(self.hwnd,a,b))
        except Reobserve:raise
        except Exception as exc:raise PossiblyDispatched(note+"点击结果不明确，不重复派发") from exc
        finally:
            if self.pointer:
                self.pointer.hold(guard,.32);self.pointer.hide(wait=True)
        time.sleep(.12)
    def type(self,obs,text):
        if not isinstance(text,str) or not text or len(text)>1200 or any(ch in text for ch in "\r\n\t"):raise ControlBlocked("只支持普通单行文字")
        self._fresh_box(obs);guard=lambda:self.guard(obs)
        if not guard():raise Reobserve("人工输入使输入计划失效")
        pointer=self.pointer
        at=w.POINT()
        if pointer and U.GetCursorPos(c.byref(at)) and point_belongs(self.hwnd,at.x,at.y):
            if pointer.show(at.x,at.y,"move",wait=True) and not pointer.hold(guard,.2):raise Reobserve("真人接管，未输入")
        try:self.type_text(text,guard)
        except Exception as exc:raise PossiblyDispatched("输入可能已部分派发；不要重发") from exc
        finally:
            if pointer:
                pointer.hold(guard,.3);pointer.hide(wait=True)
        time.sleep(.25)
