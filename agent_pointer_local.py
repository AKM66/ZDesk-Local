"""A visual marker for ZDesk's *verified* mouse target, not a second cursor.

The native popup has its own message thread: no Tk/focus/input operations,
no event simulation and no change to the Windows cursor or its global theme.
All public methods are safe to call from a human-input or execution thread.
"""
import ctypes
from ctypes import wintypes
import os
import threading
import time

SIZE=76
CENTER=15
KINDS=frozenset(("move","click","double_click","right_click","drag","scroll","invoke","uia"))
WS_POPUP=0x80000000
WS_EX_TOPMOST=0x00000008
WS_EX_TRANSPARENT=0x00000020
WS_EX_TOOLWINDOW=0x00000080
WS_EX_LAYERED=0x00080000
WS_EX_NOACTIVATE=0x08000000
REQUIRED_STYLE=WS_EX_TOPMOST|WS_EX_TRANSPARENT|WS_EX_TOOLWINDOW|WS_EX_LAYERED|WS_EX_NOACTIVATE
SWP_NOACTIVATE=0x0010
SWP_SHOWWINDOW=0x0040
WM_UPDATE=0x8000+37
HTTRANSPARENT=-1
MA_NOACTIVATE=3
COLORKEY=0x00FF00FF
CYAN=0x00FFF0A0  # COLORREF (0x00BBGGRR)
TEAL=0x00E7F040
BORDER=0x003C3121


def _position(x,y,bounds=None):
    if type(x) is not int or type(y) is not int or not -(2**30)<x<2**30 or not -(2**30)<y<2**30:
        return None
    if bounds is not None:
        l,t,w,h=bounds
        if not w>0 or not h>0 or not l<=x<l+w or not t<=y<t+h:return None
    # Center remains the exact physical target even at a screen edge;
    # do not silently relocate a ring to a different clickable pixel.
    return x-CENTER,y-CENTER


def _valid_style(style):
    return (style&REQUIRED_STYLE)==REQUIRED_STYLE


class _Paint(ctypes.Structure):
    _fields_=[("hdc",wintypes.HDC),("fErase",wintypes.BOOL),("rcPaint",wintypes.RECT),
              ("fRestore",wintypes.BOOL),("fIncUpdate",wintypes.BOOL),("rgbReserved",ctypes.c_byte*32)]


class _NativeOverlay:
    """Owned hidden Win32 popup; single latest-command slot, not a FIFO of clicks."""
    def __init__(self):
        self.cv=threading.Condition()
        self.thread=None
        self.hwnd=None
        self.user=None
        self.closed=False
        self.failed=False
        self.sequence=0
        self.applied=0
        self.desired=None
        self.visible=False
        self.success=False
        self.kind="move"

    def _start(self):
        if self.thread is None and not self.closed and not self.failed:
            self.thread=threading.Thread(target=self._run,name="ZDesk-pointer-overlay",daemon=True)
            self.thread.start()
    def prepare(self):
        with self.cv:self._start()

    def submit(self,spec):
        with self.cv:
            if self.closed or self.failed:return None
            self.sequence+=1
            ticket=self.sequence
            self.desired=spec
            if spec is not None:self._start()
            if self.thread is None:
                self.applied=ticket;self.success=True;self.visible=False
                self.cv.notify_all()
            elif self.hwnd is not None:
                if not self.user.PostMessageW(self.hwnd,WM_UPDATE,0,0):
                    self.failed=True
                    self.success=False
                    try:self.user.ShowWindowAsync(self.hwnd,0)
                    except (AttributeError,OSError):pass
                    self.cv.notify_all()
            return ticket

    def wait(self,ticket,spec,timeout=.35):
        if ticket is None:return False
        end=time.monotonic()+max(0,min(1,timeout))
        with self.cv:
            while not self.failed and not self.closed and self.applied<ticket:
                left=end-time.monotonic()
                if left<=0:return False
                self.cv.wait(left)
            if self.failed or self.closed:return False
            # Superseded shows never count as visible. A hide only succeeds
            # when the latest command is hidden, not simply when dequeued.
            if spec is None:return self.applied>=ticket and self.desired is None and not self.visible
            return self.applied==ticket and self.desired==spec and self.visible and self.success

    def close(self):
        with self.cv:
            if self.closed:return
            self.closed=True;self.desired=None
            thread=self.thread
            if self.hwnd is not None:
                if not self.user.PostMessageW(self.hwnd,0x0010,0,0):
                    try:self.user.ShowWindowAsync(self.hwnd,0)
                    except (AttributeError,OSError):pass
            self.cv.notify_all()
        if thread and thread is not threading.current_thread():thread.join(.5)

    def _apply(self):
        with self.cv:
            ticket=self.sequence;spec=self.desired
            closed=self.closed or self.failed
        hwnd=self.hwnd;user=self.user
        ok=False;visible=False
        if spec is not None and not closed:
            x,y,self.kind=spec
            bounds=tuple(user.GetSystemMetrics(i) for i in (76,77,78,79))
            pos=_position(x,y,bounds)
            # Never activate the window, raise/focus the observed app, or
            # try to restore foreground if the human changed it.
            before=user.GetForegroundWindow()
            if pos is not None and before and before!=hwnd and _valid_style(user.GetWindowLongW(hwnd,-20)):
                user.InvalidateRect(hwnd,None,False)
                ok=bool(user.SetWindowPos(hwnd,wintypes.HWND(-1),*pos,SIZE,SIZE,SWP_NOACTIVATE|SWP_SHOWWINDOW))
                if ok:
                    user.UpdateWindow(hwnd)
                    visible=bool(user.IsWindowVisible(hwnd)) and user.GetForegroundWindow()==before
        if not visible:
            user.ShowWindow(hwnd,0)  # SW_HIDE, no activation
            visible=bool(user.IsWindowVisible(hwnd))
            ok=not visible and spec is None
        with self.cv:
            self.applied=ticket;self.visible=visible;self.success=ok
            self.cv.notify_all()

    def _paint(self,hwnd):
        # A fully transparent interior keeps the real mouse pointer visible.
        # Tiny cyber-teal ring and an offset ZD badge, no text from user apps.
        user,gdi=self.user,self.gdi
        ps=_Paint();hdc=user.BeginPaint(hwnd,ctypes.byref(ps))
        if not hdc:return
        objects=[]
        def pen(color,width=1):
            value=gdi.CreatePen(0,width,color);objects.append(value);return value
        def brush(color):
            value=gdi.CreateSolidBrush(color);objects.append(value);return value
        oldpen=oldbrush=oldfont=None
        try:
            user.FillRect(hdc,ctypes.byref(wintypes.RECT(0,0,SIZE,SIZE)),brush(COLORKEY))
            oldpen=gdi.SelectObject(hdc,pen(BORDER,4))
            oldbrush=gdi.SelectObject(hdc,gdi.GetStockObject(5)) # NULL_BRUSH
            radius=12 if self.kind in ("click","double_click","right_click","invoke","uia") else 10
            edges=(CENTER-radius,CENTER-radius,CENTER+radius+1,CENTER+radius+1)
            gdi.Ellipse(hdc,*edges)
            gdi.SelectObject(hdc,pen(CYAN,2));gdi.Ellipse(hdc,*edges)
            gdi.SelectObject(hdc,brush(BORDER));gdi.SelectObject(hdc,pen(TEAL,1))
            # Draw a conspicuous dedicated arrow and large offset badge.
            points=(wintypes.POINT*7)(*[wintypes.POINT(x,y) for x,y in (
                (CENTER,CENTER),(CENTER+7,CENTER+33),(CENTER+13,CENTER+23),
                (CENTER+23,CENTER+39),(CENTER+29,CENTER+35),
                (CENTER+19,CENTER+19),(CENTER+30,CENTER+18))])
            gdi.SelectObject(hdc,brush(CYAN));gdi.SelectObject(hdc,pen(BORDER,2))
            gdi.Polygon(hdc,points,len(points))
            gdi.SelectObject(hdc,brush(BORDER));gdi.SelectObject(hdc,pen(TEAL,2))
            gdi.RoundRect(hdc,39,39,74,65,9,9)
            oldfont=gdi.SelectObject(hdc,gdi.GetStockObject(17)) # DEFAULT_GUI_FONT
            gdi.SetBkMode(hdc,1);gdi.SetTextColor(hdc,CYAN)
            gdi.TextOutW(hdc,48,44,"ZD",2)
        finally:
            if oldpen:gdi.SelectObject(hdc,oldpen)
            if oldbrush:gdi.SelectObject(hdc,oldbrush)
            if oldfont:gdi.SelectObject(hdc,oldfont)
            for value in objects:
                if value:gdi.DeleteObject(value)
            user.EndPaint(hwnd,ctypes.byref(ps))

    def _run(self):
        hwnd=None;instance=None;name=None;user=None
        try:
            if os.name!="nt":raise OSError("Windows pointer unavailable")
            user=self.user=ctypes.WinDLL("user32",use_last_error=True)
            gdi=self.gdi=ctypes.WinDLL("gdi32",use_last_error=True)
            kernel=ctypes.WinDLL("kernel32",use_last_error=True)
            hwnd_t=wintypes.HWND;ptr=ctypes.c_void_p;int_=ctypes.c_int;uint=wintypes.UINT
            bool_=wintypes.BOOL;dword=wintypes.DWORD;result=ctypes.c_ssize_t
            wndproc_t=ctypes.WINFUNCTYPE(result,hwnd_t,uint,wintypes.WPARAM,wintypes.LPARAM)
            class WNDCLASS(ctypes.Structure):
                _fields_=[("style",uint),("lpfnWndProc",wndproc_t),("cbClsExtra",int_),("cbWndExtra",int_),
                          ("hInstance",ptr),("hIcon",ptr),("hCursor",ptr),("hbrBackground",ptr),
                          ("lpszMenuName",wintypes.LPCWSTR),("lpszClassName",wintypes.LPCWSTR)]
            def sig(lib,n,types,restype):
                f=getattr(lib,n);f.argtypes=types;f.restype=restype
            for n,types,restype in (
                ("RegisterClassW",[ctypes.POINTER(WNDCLASS)],wintypes.WORD),
                ("UnregisterClassW",[wintypes.LPCWSTR,ptr],bool_),
                ("CreateWindowExW",[dword,wintypes.LPCWSTR,wintypes.LPCWSTR,dword,int_,int_,int_,int_,hwnd_t,ptr,ptr,ptr],hwnd_t),
                ("GetWindowLongW",[hwnd_t,int_],wintypes.LONG),
                ("SetLayeredWindowAttributes",[hwnd_t,dword,wintypes.BYTE,dword],bool_),
                ("SetWindowPos",[hwnd_t,hwnd_t,int_,int_,int_,int_,uint],bool_),
                ("ShowWindow",[hwnd_t,int_],bool_),("ShowWindowAsync",[hwnd_t,int_],bool_),
                ("IsWindowVisible",[hwnd_t],bool_),
                ("GetSystemMetrics",[int_],int_),("GetForegroundWindow",[],hwnd_t),
                ("PostMessageW",[hwnd_t,uint,wintypes.WPARAM,wintypes.LPARAM],bool_),
                ("PostQuitMessage",[int_],None),("DestroyWindow",[hwnd_t],bool_),
                ("DefWindowProcW",[hwnd_t,uint,wintypes.WPARAM,wintypes.LPARAM],result),
                ("GetMessageW",[ctypes.POINTER(wintypes.MSG),hwnd_t,uint,uint],int_),
                ("TranslateMessage",[ctypes.POINTER(wintypes.MSG)],bool_),
                ("DispatchMessageW",[ctypes.POINTER(wintypes.MSG)],result),
                ("InvalidateRect",[hwnd_t,ctypes.POINTER(wintypes.RECT),bool_],bool_),
                ("UpdateWindow",[hwnd_t],bool_),
                ("BeginPaint",[hwnd_t,ctypes.POINTER(_Paint)],wintypes.HDC),
                ("EndPaint",[hwnd_t,ctypes.POINTER(_Paint)],bool_),
                ("FillRect",[wintypes.HDC,ctypes.POINTER(wintypes.RECT),ptr],int_),
            ):sig(user,n,types,restype)
            for n,types,restype in (
                ("CreatePen",[int_,int_,dword],ptr),("CreateSolidBrush",[dword],ptr),
                ("GetStockObject",[int_],ptr),("SelectObject",[wintypes.HDC,ptr],ptr),
                ("DeleteObject",[ptr],bool_),("Ellipse",[wintypes.HDC,int_,int_,int_,int_],bool_),
                ("RoundRect",[wintypes.HDC,int_,int_,int_,int_,int_,int_],bool_),
                ("Polygon",[wintypes.HDC,ctypes.POINTER(wintypes.POINT),int_],bool_),
                ("SetBkMode",[wintypes.HDC,int_],int_),("SetTextColor",[wintypes.HDC,dword],dword),
                ("TextOutW",[wintypes.HDC,int_,int_,wintypes.LPCWSTR,int_],bool_),
            ):sig(gdi,n,types,restype)
            sig(kernel,"GetModuleHandleW",[wintypes.LPCWSTR],ptr)
            @wndproc_t
            def proc(h,msg,w,l):
                try:
                    if msg==0x0084:return HTTRANSPARENT # WM_NCHITTEST
                    if msg==0x0021:return MA_NOACTIVATE # WM_MOUSEACTIVATE
                    if msg==0x0014:return 1 # WM_ERASEBKGND
                    if msg==0x000F:self._paint(h);return 0 # WM_PAINT
                    if msg==WM_UPDATE:self._apply();return 0
                    if msg==0x0010:user.DestroyWindow(h);return 0
                    if msg==0x0002:user.PostQuitMessage(0);return 0
                except BaseException:
                    # A marker failure must never trigger input/focus work.
                    try:user.ShowWindow(h,0)
                    except Exception:pass
                    with self.cv:self.failed=True;self.cv.notify_all()
                    return 0
                return user.DefWindowProcW(h,msg,w,l)
            self.proc=proc # keep native callback alive
            instance=kernel.GetModuleHandleW(None)
            name="ZDeskPointer_%d_%x"%(os.getpid(),id(self))
            klass=WNDCLASS();klass.lpfnWndProc=proc;klass.hInstance=instance;klass.lpszClassName=name
            if not user.RegisterClassW(ctypes.byref(klass)):raise OSError("pointer window registration")
            hwnd=user.CreateWindowExW(REQUIRED_STYLE,name,"ZD pointer",WS_POPUP,0,0,SIZE,SIZE,None,None,instance,None)
            if not hwnd or not _valid_style(user.GetWindowLongW(hwnd,-20)):
                raise OSError("pointer safety styles unavailable")
            if not user.SetLayeredWindowAttributes(hwnd,COLORKEY,255,1):raise OSError("pointer transparency unavailable")
            # Request capture exclusion when supported. The executor still
            # hides synchronously before a fresh recognition frame.
            try:
                sig(user,"SetWindowDisplayAffinity",[hwnd_t,dword],bool_)
                user.SetWindowDisplayAffinity(hwnd,0x11)
            except (AttributeError,OSError):pass
            with self.cv:
                if self.closed:raise OSError("pointer closed")
                self.hwnd=hwnd
            self._apply()
            message=wintypes.MSG()
            while user.GetMessageW(ctypes.byref(message),None,0,0)>0:
                user.TranslateMessage(ctypes.byref(message));user.DispatchMessageW(ctypes.byref(message))
        except Exception:
            with self.cv:self.failed=True
        finally:
            if user is not None and hwnd:
                try:user.ShowWindow(hwnd,0);user.DestroyWindow(hwnd)
                except Exception:pass
            if user is not None and name:
                try:user.UnregisterClassW(name,instance)
                except Exception:pass
            with self.cv:
                self.hwnd=None;self.visible=False
                if not self.closed:self.failed=True
                self.cv.notify_all()


class Pointer:
    """Optional ZDesk marker; no execution authority or cursor ownership.

    show() accepts physical desktop coordinates already validated by the
    caller. suppress() atomically blocks stale shows until explicit enable().
    hide(wait=True) fences recognition if the renderer is responding.
    """
    def __init__(self,root=None,backend=None):
        self._lock=threading.Lock()
        self._backend=backend if backend is not None else _NativeOverlay()
        self._enabled=True
        self._closed=False

    def enable(self):
        with self._lock:
            if self._closed:return False
            self._enabled=True
            self._backend.prepare()
            return True

    def show(self,x,y,kind="click",wait=False):
        if _position(x,y) is None or not isinstance(kind,str) or kind not in KINDS:return False
        spec=(x,y,kind)
        with self._lock:
            if self._closed or not self._enabled:return False
            ticket=self._backend.submit(spec)
        return self._backend.wait(ticket,spec) if wait else ticket is not None

    def hold(self,guard,seconds=.32):
        """Keep an action marker perceptible without delaying human takeover."""
        deadline=time.monotonic()+max(0,min(1,float(seconds)))
        while time.monotonic()<deadline:
            if not guard():
                self.suppress()
                return False
            time.sleep(min(.025,max(0,deadline-time.monotonic())))
        return bool(guard())

    def hide(self,wait=False):
        with self._lock:
            if self._closed:return True
            ticket=self._backend.submit(None)
        return self._backend.wait(ticket,None) if wait else ticket is not None

    def suppress(self,wait=False):
        with self._lock:
            if self._closed:return True
            self._enabled=False
            ticket=self._backend.submit(None)
        return self._backend.wait(ticket,None) if wait else ticket is not None

    def destroy(self):
        with self._lock:
            if self._closed:return
            self._closed=True;self._enabled=False
        self._backend.close()
