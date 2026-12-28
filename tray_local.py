"""Native Windows notification-area icon and single-instance restore.
No third-party packages, background input capture, or network access.
"""
import ctypes as c
from ctypes import wintypes as w
import queue, threading, time
from PIL import Image,ImageDraw

U=c.WinDLL("user32",use_last_error=True)
K=c.WinDLL("kernel32",use_last_error=True)
S=c.WinDLL("shell32",use_last_error=True)
PTR=c.c_void_p
LRESULT=c.c_ssize_t
WNDPROC=c.WINFUNCTYPE(LRESULT,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
CLASS="ZDeskLocalNotificationWindow_v1"
MUTEX=r"Local\ZDeskLocalOverlayInstance_v1"
WM_TRAY=0x8001
WM_REVEAL=0x8002
WM_CLOSE=0x10
WM_DESTROY=2
WM_NULL=0
WM_LBUTTONUP=0x202
WM_LBUTTONDBLCLK=0x203
WM_RBUTTONUP=0x205
NIM_ADD=0
NIM_DELETE=2

class WNDCLASS(c.Structure):
    _fields_=[("style",w.UINT),("lpfnWndProc",WNDPROC),("cbClsExtra",c.c_int),("cbWndExtra",c.c_int),
        ("hInstance",w.HINSTANCE),("hIcon",w.HICON),("hCursor",w.HANDLE),("hbrBackground",w.HBRUSH),
        ("lpszMenuName",w.LPCWSTR),("lpszClassName",w.LPCWSTR)]
class GUID(c.Structure):
    _fields_=[("Data1",w.DWORD),("Data2",w.WORD),("Data3",w.WORD),("Data4",c.c_ubyte*8)]
class NOTIFYICONDATA(c.Structure):
    _fields_=[("cbSize",w.DWORD),("hWnd",w.HWND),("uID",w.UINT),("uFlags",w.UINT),
        ("uCallbackMessage",w.UINT),("hIcon",w.HICON),("szTip",w.WCHAR*128),
        ("dwState",w.DWORD),("dwStateMask",w.DWORD),("szInfo",w.WCHAR*256),
        ("uVersion",w.UINT),("szInfoTitle",w.WCHAR*64),("dwInfoFlags",w.DWORD),
        ("guidItem",GUID),("hBalloonIcon",w.HICON)]

def sig(lib,name,args,restype):
    f=getattr(lib,name);f.argtypes=args;f.restype=restype
    return f

CreateMutex=sig(K,"CreateMutexW",[PTR,w.BOOL,w.LPCWSTR],w.HANDLE)
CloseHandle=sig(K,"CloseHandle",[w.HANDLE],w.BOOL)
GetModuleHandle=sig(K,"GetModuleHandleW",[w.LPCWSTR],w.HMODULE)
FindWindow=sig(U,"FindWindowW",[w.LPCWSTR,w.LPCWSTR],w.HWND)
PostMessage=sig(U,"PostMessageW",[w.HWND,w.UINT,w.WPARAM,w.LPARAM],w.BOOL)
RegisterClass=sig(U,"RegisterClassW",[c.POINTER(WNDCLASS)],w.ATOM)
UnregisterClass=sig(U,"UnregisterClassW",[w.LPCWSTR,w.HINSTANCE],w.BOOL)
CreateWindow=sig(U,"CreateWindowExW",[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,PTR],w.HWND)
DestroyWindow=sig(U,"DestroyWindow",[w.HWND],w.BOOL)
DefWindowProc=sig(U,"DefWindowProcW",[w.HWND,w.UINT,w.WPARAM,w.LPARAM],LRESULT)
GetMessage=sig(U,"GetMessageW",[c.POINTER(w.MSG),w.HWND,w.UINT,w.UINT],c.c_int)
TranslateMessage=sig(U,"TranslateMessage",[c.POINTER(w.MSG)],w.BOOL)
DispatchMessage=sig(U,"DispatchMessageW",[c.POINTER(w.MSG)],LRESULT)
PostQuitMessage=sig(U,"PostQuitMessage",[c.c_int],None)
RegisterWindowMessage=sig(U,"RegisterWindowMessageW",[w.LPCWSTR],w.UINT)
LoadIcon=sig(U,"LoadIconW",[w.HINSTANCE,PTR],w.HICON)
CreateIcon=sig(U,"CreateIcon",[w.HINSTANCE,c.c_int,c.c_int,c.c_ubyte,c.c_ubyte,PTR,PTR],w.HICON)
DestroyIcon=sig(U,"DestroyIcon",[w.HICON],w.BOOL)
CreatePopupMenu=sig(U,"CreatePopupMenu",[],w.HMENU)
AppendMenu=sig(U,"AppendMenuW",[w.HMENU,w.UINT,c.c_size_t,w.LPCWSTR],w.BOOL)
DestroyMenu=sig(U,"DestroyMenu",[w.HMENU],w.BOOL)
TrackPopupMenu=sig(U,"TrackPopupMenu",[w.HMENU,w.UINT,c.c_int,c.c_int,c.c_int,w.HWND,PTR],c.c_uint)
GetCursorPos=sig(U,"GetCursorPos",[c.POINTER(w.POINT)],w.BOOL)
SetForegroundWindow=sig(U,"SetForegroundWindow",[w.HWND],w.BOOL)
ShellNotify=sig(S,"Shell_NotifyIconW",[w.DWORD,c.POINTER(NOTIFYICONDATA)],w.BOOL)

def acquire_instance():
    """Return an owned handle for the first process; restore it on repeated launch."""
    c.set_last_error(0)
    handle=CreateMutex(None,False,MUTEX)
    if not handle:raise OSError(c.get_last_error(),"CreateMutexW")
    duplicate=c.get_last_error()==183
    if not duplicate:return handle
    try:
        for _ in range(30):
            hwnd=FindWindow(CLASS,None)
            if hwnd and PostMessage(hwnd,WM_REVEAL,0,0):break
            time.sleep(.1)
    finally:CloseHandle(handle)
    return None

def release_instance(handle):
    if handle:CloseHandle(handle)

class TrayIcon:
    """A hidden native message window owns the Shell icon; Tk only receives queue events."""
    def __init__(self, class_name=CLASS):
        self.events=queue.SimpleQueue()
        self.class_name=class_name
        self.hwnd=None
        self.added=False
        self.closed=threading.Event()
        self.ready=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True,name="ZDesk-tray")
        self.thread.start()

    def _make_icon(self,instance):
        # Reuse the overlay's geometric Z mark as an actual 32px tray icon.
        im=Image.new("RGBA",(32,32),(0,0,0,0))
        d=ImageDraw.Draw(im)
        d.ellipse((1,1,30,30),fill="#264c68",outline="#82d6ff",width=2)
        d.line([(9,10),(23,10),(9,22),(23,22)],fill="#e0f5ff",width=3,joint="curve")
        # CreateIcon expects bottom-up BGRA XOR bitmap and a 1-bit AND mask.
        color=im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes("raw","BGRA")
        mask=bytearray(32*4)
        for y in range(32):
            for x in range(32):
                if im.getpixel((x,31-y))[3]==0:mask[y*4+x//8]|=0x80>>(x%8)
        self.color_bits=c.create_string_buffer(color)
        self.mask_bits=c.create_string_buffer(bytes(mask))
        icon=CreateIcon(instance,32,32,1,32,self.mask_bits,self.color_bits)
        self.owned_icon=bool(icon)
        return icon or LoadIcon(None,c.c_void_p(32512))

    def _notify(self,action):
        if not self.hwnd:return False
        data=NOTIFYICONDATA()
        data.cbSize=c.sizeof(data);data.hWnd=self.hwnd;data.uID=1
        data.uFlags=1|2|4;data.uCallbackMessage=WM_TRAY
        data.hIcon=self.icon;data.szTip="ZDesk - 点击恢复桌助"
        return bool(ShellNotify(action,c.byref(data)))

    def _add(self):
        self.added=self._notify(NIM_ADD)
        self.events.put(("tray_ready",self.added))
        self.ready.set()

    def _menu(self,hwnd):
        menu=CreatePopupMenu()
        if not menu:
            self.events.put(("reveal",True));return
        try:
            AppendMenu(menu,0,1,"打开 ZDesk")
            AppendMenu(menu,0,3,"设置…")
            AppendMenu(menu,0x800,0,None)
            AppendMenu(menu,0,2,"退出 ZDesk")
            pos=w.POINT()
            if not GetCursorPos(c.byref(pos)):return
            SetForegroundWindow(hwnd)
            choice=TrackPopupMenu(menu,0x100|0x2,pos.x,pos.y,0,hwnd,None)
            PostMessage(hwnd,WM_NULL,0,0)
            if choice==1:self.events.put(("reveal",True))
            elif choice==2:self.events.put(("quit",True))
            elif choice==3:self.events.put(("settings",True))
        finally:DestroyMenu(menu)

    def run(self):
        instance=GetModuleHandle(None)
        registered=False
        self.icon=None;self.owned_icon=False
        taskbar=RegisterWindowMessage("TaskbarCreated")
        @WNDPROC
        def wndproc(hwnd,msg,wp,lp):
            if msg==WM_TRAY:
                event=int(lp)&0xffff
                if event in (WM_LBUTTONUP,WM_LBUTTONDBLCLK):self.events.put(("reveal",True))
                elif event==WM_RBUTTONUP:self._menu(hwnd)
                return 0
            if msg==WM_REVEAL:
                self.events.put(("reveal",True));return 0
            if taskbar and msg==taskbar:
                self._add();return 0
            if msg==WM_CLOSE:
                if self.added:self._notify(NIM_DELETE)
                self.added=False
                DestroyWindow(hwnd);return 0
            if msg==WM_DESTROY:
                PostQuitMessage(0);return 0
            return DefWindowProc(hwnd,msg,wp,lp)
        self.wndproc=wndproc
        try:
            wc=WNDCLASS();wc.lpfnWndProc=wndproc;wc.hInstance=instance;wc.lpszClassName=self.class_name
            if not RegisterClass(c.byref(wc)):raise OSError(c.get_last_error(),"RegisterClassW")
            registered=True
            # Hidden top-level native window receives Explorer TaskbarCreated broadcasts.
            self.hwnd=CreateWindow(0,self.class_name,"ZDesk tray",0,0,0,0,0,None,None,instance,None)
            if not self.hwnd:raise OSError(c.get_last_error(),"CreateWindowExW")
            self.icon=self._make_icon(instance)
            if not self.closed.is_set():
                self._add()
                msg=w.MSG()
                while GetMessage(c.byref(msg),None,0,0)>0:
                    TranslateMessage(c.byref(msg));DispatchMessage(c.byref(msg))
        except Exception as exc:
            self.events.put(("tray_ready",False));self.events.put(("tray_error",str(exc)));self.ready.set()
        finally:
            if self.hwnd:
                if self.added:self._notify(NIM_DELETE)
                self.added=False
                # Destroy is harmless if WM_CLOSE already destroyed the window.
                DestroyWindow(self.hwnd);self.hwnd=None
            if self.owned_icon and self.icon:DestroyIcon(self.icon)
            if registered:UnregisterClass(self.class_name,instance)
            self.ready.set()

    def close(self):
        self.closed.set()
        hwnd=self.hwnd
        if hwnd:PostMessage(hwnd,WM_CLOSE,0,0)
        if threading.current_thread()!=self.thread:self.thread.join(timeout=1)
