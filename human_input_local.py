"""Local user-priority monitoring for guarded desktop automation.

Windows WH_KEYBOARD_LL / WH_MOUSE_LL are used only to detect aggregate physical
activity. We never store or publish a key code, button, coordinate, text, hook
event, screenshot, or history. A physical F8 key-down latches a stop bit.
Injected events (including our SendInput mouse moves) do not change the idle
clock/version. Only the caller may reacquire an exact previously verified
foreground target, refresh its observation, and dispatch a new action.

The monitor fails closed if it cannot install BOTH hooks or its message loop
stops responding. Windows can silently remove a low-level hook (e.g. timeout
inside the OS); a timer heartbeat checks our own loop, not that OS condition.
The caller must also retain independent target, pointer, pressed-input and
stop guards, and never bypass Windows foreground restrictions.
"""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import math
import os
import threading
import time

LLKHF_INJECTED=0x10
LLKHF_LOWER_IL_INJECTED=0x02
LLMHF_INJECTED=0x01
LLMHF_LOWER_IL_INJECTED=0x02
VK_F8=0x77
WM_KEYDOWN=0x0100
WM_SYSKEYDOWN=0x0104
WM_QUIT=0x0012
WM_TIMER=0x0113
WH_KEYBOARD_LL=13
WH_MOUSE_LL=14


@dataclass(frozen=True)
class InputSnapshot:
    available:bool
    version:int
    idle_seconds:float
    busy:bool
    stop_requested:bool
    reason:str
    physical_events:int

    @property
    def ready(self):
        return self.available and not self.busy and not self.stop_requested


class _InputState:
    def __init__(self,threshold,clock):
        self.threshold=threshold;self.clock=clock
        self.condition=threading.Condition()
        self.available=False;self.version=0
        self.last=clock();self.stop_requested=False
        self.reason="physical input monitor not started";self.physical_events=0

    def begin(self):
        with self.condition:
            self.version+=1;self.last=self.clock()
            self.available=False;self.stop_requested=False
            self.reason="installing physical input monitor"
            self.condition.notify_all()

    def activate(self):
        with self.condition:
            self.available=True;self.reason=""
            # Require a short quiet window after installation: input before
            # hook installation cannot be measured.
            self.last=self.clock()
            self.version+=1
            self.condition.notify_all()

    def disable(self,reason):
        with self.condition:
            if self.available or self.reason!=reason:
                self.available=False;self.reason=str(reason)[:160];self.version+=1
                self.condition.notify_all()

    def event(self,kind,flags,key_is_f8=False):
        if kind not in ("keyboard","mouse") or type(flags) is not int or flags<0:
            raise ValueError("invalid aggregate input event")
        mask=(LLKHF_INJECTED|LLKHF_LOWER_IL_INJECTED) if kind=="keyboard" else (
               LLMHF_INJECTED|LLMHF_LOWER_IL_INJECTED)
        if flags&mask:return False
        with self.condition:
            self.version+=1
            self.last=self.clock()
            self.physical_events+=1
            if kind=="keyboard" and key_is_f8:self.stop_requested=True
            self.condition.notify_all()
        return True

    def reset_stop(self):
        with self.condition:
            # Explicit new task only. Never clear a stop during an in-flight
            # task; an old observation lease is invalidated even if idle.
            self.stop_requested=False;self.version+=1;self.last=self.clock()
            self.condition.notify_all()

    def snapshot(self):
        with self.condition:
            idle=max(0.0,self.clock()-self.last)
            return InputSnapshot(self.available,self.version,idle,
                                 idle<self.threshold,self.stop_requested,
                                 self.reason,self.physical_events)


class _KeyboardLL(ctypes.Structure):
    _fields_=[("vkCode",wintypes.DWORD),("scanCode",wintypes.DWORD),
              ("flags",wintypes.DWORD),("time",wintypes.DWORD),
              ("dwExtraInfo",ctypes.c_size_t)]


class _MouseLL(ctypes.Structure):
    _fields_=[("pt",wintypes.POINT),("mouseData",wintypes.DWORD),
              ("flags",wintypes.DWORD),("time",wintypes.DWORD),
              ("dwExtraInfo",ctypes.c_size_t)]


class _NativeHooks:
    """Owns a dedicated Windows message-loop thread; nothing writes to disk."""
    def __init__(self,on_event,on_fault,clock):
        self.on_event=on_event;self.on_fault=on_fault;self.clock=clock
        self.thread=None;self.thread_id=0
        self.ready=threading.Event();self.stopping=threading.Event()
        self.installed=False;self.faulted=False;self.reason="Windows hooks not installed"
        self.heartbeat=0.0;self.user=None

    def start(self,timeout):
        self.thread=threading.Thread(target=self._run,name="ZDesk-physical-input",daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout):
            self.stop(timeout)
            return False,"physical input monitor installation timed out"
        if not self.installed:
            self.stop(timeout)
        return bool(self.installed),self.reason

    def alive(self):
        return self.thread is not None and self.thread.is_alive()

    def healthy(self):
        return bool(self.installed and not self.faulted and self.alive() and not self.stopping.is_set()
                    and 0<=self.clock()-self.heartbeat<=2.0)

    def stop(self,timeout=2.0):
        self.stopping.set()
        if self.thread_id and self.user is not None:
            try:self.user.PostThreadMessageW(self.thread_id,WM_QUIT,0,0)
            except Exception:pass
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout)
        return not self.alive()

    def _run(self):
        keyboard=mouse=timer=0
        try:
            if os.name!="nt":raise OSError("Windows physical input hooks unavailable")
            user=self.user=ctypes.WinDLL("user32",use_last_error=True)
            kernel=ctypes.WinDLL("kernel32",use_last_error=True)
            # LL callbacks run in the installing thread's own message pump.
            # LRESULT/LPARAM/WPARAM must be pointer-sized (including Win64).
            hookproc=ctypes.WINFUNCTYPE(ctypes.c_ssize_t,ctypes.c_int,
                                      wintypes.WPARAM,wintypes.LPARAM)
            user.SetWindowsHookExW.argtypes=[ctypes.c_int,hookproc,wintypes.HINSTANCE,wintypes.DWORD]
            user.SetWindowsHookExW.restype=wintypes.HANDLE
            user.UnhookWindowsHookEx.argtypes=[wintypes.HANDLE]
            user.UnhookWindowsHookEx.restype=wintypes.BOOL
            user.CallNextHookEx.argtypes=[wintypes.HANDLE,ctypes.c_int,wintypes.WPARAM,wintypes.LPARAM]
            user.CallNextHookEx.restype=ctypes.c_ssize_t
            user.PeekMessageW.argtypes=[ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT,wintypes.UINT]
            user.PeekMessageW.restype=wintypes.BOOL
            user.GetMessageW.argtypes=[ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT]
            user.GetMessageW.restype=ctypes.c_int
            user.PostThreadMessageW.argtypes=[wintypes.DWORD,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
            user.PostThreadMessageW.restype=wintypes.BOOL
            user.SetTimer.argtypes=[wintypes.HWND,ctypes.c_size_t,wintypes.UINT,ctypes.c_void_p]
            user.SetTimer.restype=ctypes.c_size_t
            user.KillTimer.argtypes=[wintypes.HWND,ctypes.c_size_t]
            user.KillTimer.restype=wintypes.BOOL
            kernel.GetCurrentThreadId.argtypes=[]
            kernel.GetCurrentThreadId.restype=wintypes.DWORD
            kernel.GetModuleHandleW.argtypes=[wintypes.LPCWSTR]
            kernel.GetModuleHandleW.restype=wintypes.HMODULE
            msg=wintypes.MSG()
            user.PeekMessageW(ctypes.byref(msg),None,0,0,0) # create this thread's queue
            self.thread_id=int(kernel.GetCurrentThreadId())
            if self.stopping.is_set():return
            module=kernel.GetModuleHandleW(None)
            if not module:raise OSError("could not resolve the hook host module")

            @hookproc
            def keyboard_cb(code,wparam,lparam):
                if code>=0 and lparam:
                    try:
                        event=ctypes.cast(lparam,ctypes.POINTER(_KeyboardLL)).contents
                        flags=int(event.flags)
                        # Never retain/read general key identities: inspect
                        # only whether THIS physical key-down is F8.
                        stop=(not flags&(LLKHF_INJECTED|LLKHF_LOWER_IL_INJECTED)
                              and wparam in (WM_KEYDOWN,WM_SYSKEYDOWN)
                              and event.vkCode==VK_F8)
                        self.on_event("keyboard",flags,stop)
                    except Exception:
                        self.faulted=True;self.reason="physical keyboard callback fault"
                        self.on_fault(self.reason)
                return user.CallNextHookEx(None,code,wparam,lparam)

            @hookproc
            def mouse_cb(code,wparam,lparam):
                if code>=0 and lparam:
                    try:
                        # In particular do NOT read, log or retain event.pt.
                        flags=int(ctypes.cast(lparam,ctypes.POINTER(_MouseLL)).contents.flags)
                        self.on_event("mouse",flags,False)
                    except Exception:
                        self.faulted=True;self.reason="physical mouse callback fault"
                        self.on_fault(self.reason)
                return user.CallNextHookEx(None,code,wparam,lparam)

            keyboard=user.SetWindowsHookExW(WH_KEYBOARD_LL,keyboard_cb,module,0)
            if not keyboard:raise OSError("Windows rejected physical keyboard monitor")
            mouse=user.SetWindowsHookExW(WH_MOUSE_LL,mouse_cb,module,0)
            if not mouse:raise OSError("Windows rejected physical mouse monitor")
            timer=user.SetTimer(None,0,250,None)
            if not timer:raise OSError("could not monitor hook message-loop liveness")
            if self.stopping.is_set():return
            # Keep both callback objects alive in this stack until unhook.
            self.heartbeat=self.clock();self.installed=True;self.reason=""
            self.ready.set()
            while not self.stopping.is_set():
                status=user.GetMessageW(ctypes.byref(msg),None,0,0)
                if status<=0:
                    if status<0:self.reason="physical input message loop failed"
                    break
                # WH_*_LL callbacks are dispatched by Windows during pumping.
                # A periodic thread timer permits monitoring even with no input.
                self.heartbeat=self.clock()
        except Exception as exc:
            self.reason=str(exc)[:160]
        finally:
            self.installed=False
            if self.user is not None:
                try:
                    if timer:self.user.KillTimer(None,timer)
                except Exception:pass
                for handle in (mouse,keyboard):
                    try:
                        if handle:self.user.UnhookWindowsHookEx(handle)
                    except Exception:pass
            self.ready.set()
            self.on_fault(self.reason or "physical input monitor stopped")


class HumanInputMonitor:
    """Versioned user-priority guard, independent of any target window.

    start() installs both hooks once. Every actual physical input advances
    the monotonically increasing version. An action authorized by observation
    version N must never continue/replay from N after input advances it.
    wait_idle() returns only a NEW observation boundary, not permission to
    resume an existing action; remember/version and revalidate target yourself.
    """

    def __init__(self,idle_seconds=2.5,*,clock=time.monotonic,backend_factory=_NativeHooks):
        if (type(idle_seconds) not in (float,int) or not math.isfinite(idle_seconds)
                or not 0.1<=idle_seconds<=10):
            raise ValueError("idle threshold must be between 0.1 and 10 seconds")
        self.idle_threshold=float(idle_seconds);self.clock=clock
        self._state=_InputState(self.idle_threshold,clock)
        self._backend_factory=backend_factory;self._backend=None
        self._life=threading.Lock()

    def start(self,timeout=2.0):
        timeout=max(.1,min(float(timeout),5.0))
        with self._life:
            if self._backend is not None:
                if self.snapshot().available:return True
                if not self._backend.stop(timeout):
                    self._state.disable("previous physical input monitor did not stop")
                    return False
            self._state.begin()
            try:
                backend=self._backend_factory(self.record_event,self._state.disable,self.clock)
                self._backend=backend
                installed,reason=backend.start(timeout)
                if not installed or not backend.healthy():
                    self._state.disable(reason or "physical input monitor unhealthy")
                    backend.stop(timeout)
                    return False
                self._state.activate()
                # Invalidate immediately if native thread died in the race.
                return self.snapshot().available
            except Exception:
                self._state.disable("physical input monitor installation failed")
                backend=self._backend
                if backend is not None:
                    try:backend.stop(timeout)
                    except Exception:pass
                return False

    def stop(self,timeout=2.0):
        timeout=max(.1,min(float(timeout),5.0))
        with self._life:
            self._state.disable("physical input monitor stopped")
            if self._backend is None:return True
            try:return self._backend.stop(timeout)
            except Exception:return False

    def snapshot(self):
        snap=self._state.snapshot()
        if snap.available:
            try:healthy=self._backend is not None and self._backend.healthy()
            except Exception:healthy=False
            if not healthy:
                # Latched not-available. A late timer must never revive a
                # guard/version issued before the health fault.
                self._state.disable("physical input hook message loop unavailable; restart monitor")
                snap=self._state.snapshot()
        return snap

    def guard(self,version):
        snap=self.snapshot()
        return type(version) is int and snap.ready and snap.version==version

    def record_event(self,kind,flags,key_is_f8=False):
        """Native callback entry; also permits isolated synthetic tests.

        Only classification flags, event kind, and one F8 boolean are read.
        No key/button/coordinate/event objects are stored or emitted.
        """
        return self._state.event(kind,flags,key_is_f8)

    def clear_stop(self):
        """Call for a deliberate NEW task, not to revive a stopped task lease."""
        self._state.reset_stop()

    def wait_idle(self,cancelled=lambda:False,timeout=60.0):
        """Bounded blocking wait suitable for workers, never for Tk's UI thread."""
        timeout=max(0.0,min(float(timeout),120.0))
        deadline=time.monotonic()+timeout
        while True:
            if cancelled():return None
            snap=self.snapshot()
            if not snap.available or snap.stop_requested:return None
            if snap.ready:return snap
            remaining=deadline-time.monotonic()
            if remaining<=0:return None
            with self._state.condition:
                # Periodic bounded wake checks external cancellation and
                # hook health even in the absence of physical events.
                self._state.condition.wait(min(.05,remaining))
