"""Bounded and fail-closed GUI task recovery for a previously verified target.

No input is sent here. NativeWindows observes only process/window identity and
never reads content. A recovery result is not authorization to replay input:
the caller must obtain a fresh observation and independently verify each action.
"""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import ntpath
import time

import input_controls


def normalized_path(value):
    if not isinstance(value,str) or not value or not ntpath.isabs(value) or not ntpath.splitdrive(value)[0]:
        return ""
    return ntpath.normcase(ntpath.normpath(value))


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    root: int
    root_pid: int
    executable: str
    process_birth: int
    window_class: str
    title: str
    visible: bool = True

    def valid(self):
        return bool(self.hwnd and self.pid and self.root and self.pid==self.root_pid
                    and normalized_path(self.executable) and self.process_birth
                    and self.window_class)

    def process_key(self):
        return self.pid,self.process_birth,normalized_path(self.executable)

    def same_handle(self,other):
        return bool(other and other.valid() and self.valid()
                    and (other.hwnd,other.root,other.root_pid,other.window_class)==
                        (self.hwnd,self.root,self.root_pid,self.window_class)
                    and other.process_key()==self.process_key())

    def same_rebuild_fingerprint(self,other):
        # A positive process identity alone is not enough to replace a window.
        return bool(other and other.valid() and other.visible and self.valid()
                    and self.title.strip() and other.title==self.title
                    and other.window_class==self.window_class
                    and other.process_key()==self.process_key())


@dataclass(frozen=True)
class RecoveryResult:
    status: str
    hwnd: int|None
    reason: str
    requires_observation: bool = False
    rebound: bool = False


class RecoveryBlocked(RuntimeError):
    pass


class NativeWindows:
    """Small native identity adapter. Creates no files and does not automate input."""
    def __init__(self):
        self.u=ctypes.WinDLL("user32",use_last_error=True)
        self.k=ctypes.WinDLL("kernel32",use_last_error=True)
        W=wintypes
        self.u.GetForegroundWindow.restype=W.HWND
        self.u.IsWindow.argtypes=[W.HWND];self.u.IsWindow.restype=W.BOOL
        self.u.IsWindowVisible.argtypes=[W.HWND];self.u.IsWindowVisible.restype=W.BOOL
        self.u.IsIconic.argtypes=[W.HWND];self.u.IsIconic.restype=W.BOOL
        self.u.GetAncestor.argtypes=[W.HWND,W.UINT];self.u.GetAncestor.restype=W.HWND
        self.u.GetWindowThreadProcessId.argtypes=[W.HWND,ctypes.POINTER(W.DWORD)]
        self.u.GetWindowThreadProcessId.restype=W.DWORD
        self.u.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,ctypes.c_int];self.u.GetClassNameW.restype=ctypes.c_int
        self.u.GetWindowTextLengthW.argtypes=[W.HWND];self.u.GetWindowTextLengthW.restype=ctypes.c_int
        self.u.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,ctypes.c_int];self.u.GetWindowTextW.restype=ctypes.c_int
        self.u.SetForegroundWindow.argtypes=[W.HWND];self.u.SetForegroundWindow.restype=W.BOOL
        self.k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];self.k.OpenProcess.restype=W.HANDLE
        self.k.CloseHandle.argtypes=[W.HANDLE];self.k.CloseHandle.restype=W.BOOL
        self.k.GetProcessTimes.argtypes=[W.HANDLE,*([ctypes.POINTER(W.FILETIME)]*4)]
        self.k.GetProcessTimes.restype=W.BOOL
        self.k.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
        self.k.QueryFullProcessImageNameW.restype=W.BOOL
        self.callback_type=ctypes.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
        self.u.EnumWindows.argtypes=[self.callback_type,W.LPARAM];self.u.EnumWindows.restype=W.BOOL

    def foreground(self):
        return self.u.GetForegroundWindow() or 0

    def exists(self,hwnd):
        return bool(hwnd and self.u.IsWindow(hwnd))

    def request(self,hwnd):
        return bool(self.u.SetForegroundWindow(hwnd))

    def pid(self,hwnd):
        pid=wintypes.DWORD()
        if hwnd:self.u.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        return pid.value

    def _process(self,pid):
        if not pid:return "",0
        handle=self.k.OpenProcess(0x1000,False,pid)
        if not handle:return "",0
        try:
            times=[wintypes.FILETIME() for _ in range(4)]
            if not self.k.GetProcessTimes(handle,*[ctypes.byref(v) for v in times]):
                return "",0
            birth=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
            path=ctypes.create_unicode_buffer(32768)
            length=wintypes.DWORD(len(path))
            if not self.k.QueryFullProcessImageNameW(handle,0,path,ctypes.byref(length)):
                return "",0
            return normalized_path(path.value),birth
        finally:self.k.CloseHandle(handle)

    def snapshot(self,hwnd):
        if not self.exists(hwnd):return None
        pid=self.pid(hwnd)
        root=self.u.GetAncestor(hwnd,3) or 0 # GA_ROOTOWNER, not just process
        root_pid=self.pid(root)
        if not pid or pid!=root_pid:return None
        executable,birth=self._process(pid)
        name=ctypes.create_unicode_buffer(256)
        if not self.u.GetClassNameW(hwnd,name,len(name)):return None
        title=""
        length=self.u.GetWindowTextLengthW(hwnd)
        # Never match a truncated or empty title during a rebuild.
        if 0<length<=1024:
            buf=ctypes.create_unicode_buffer(length+2)
            copied=self.u.GetWindowTextW(hwnd,buf,len(buf))
            if copied==length:title=buf.value
        if not self.exists(hwnd) or self.pid(hwnd)!=pid or (self.u.GetAncestor(hwnd,3) or 0)!=root:
            return None
        result=WindowIdentity(int(hwnd),pid,int(root),root_pid,executable,birth,
                              name.value,title,
                              bool(self.u.IsWindowVisible(hwnd) and not self.u.IsIconic(hwnd)))
        return result if result.valid() else None

    def sibling_windows(self,pid):
        """Only inspect metadata of the requested PID; never read other apps' titles."""
        result=[]
        @self.callback_type
        def visit(hwnd,_):
            if self.pid(hwnd)==pid:
                snap=self.snapshot(hwnd)
                if snap:result.append(snap)
            return True
        if not self.u.EnumWindows(visit,0):raise RecoveryBlocked("cannot enumerate verified target windows")
        return tuple(result)


class TargetRecovery:
    """Task-local recovery budget, explicit pause latch, and no-replay journal."""
    def __init__(self,backend,identity,known,*,allow_root_rebuild=False,
                 wait_seconds=10.0,max_rebuilds=2,max_attempts=60,clock=time.monotonic):
        if not identity.valid() or not identity.visible:
            raise RecoveryBlocked("target identity is incomplete")
        if not 0<wait_seconds<=30 or not 0<=max_rebuilds<=3 or not 1<=max_attempts<=100:
            raise ValueError("invalid recovery budget")
        self.backend=backend
        self.identity=identity
        self._known={identity.hwnd,*known}
        self.allow_root_rebuild=bool(allow_root_rebuild)
        self.wait_seconds=wait_seconds
        self.max_rebuilds=max_rebuilds
        self.max_attempts=max_attempts
        self.clock=clock
        self._deadline=None
        self._terminal=None
        self._paused=False
        self._needs_observation=True
        self._focus_requested=False
        self._attempted=set()
        self._state_key=None
        self.rebuilds=0

    @classmethod
    def bind(cls,backend,hwnd,**kwargs):
        """Capture only when this exact target is actually the foreground."""
        snap=backend.snapshot(hwnd)
        if not snap or not snap.valid() or not snap.visible or backend.foreground()!=hwnd:
            raise RecoveryBlocked("target has no verified foreground identity")
        known={v.hwnd for v in backend.sibling_windows(snap.pid)}
        again=backend.snapshot(hwnd)
        if not snap.same_handle(again) or backend.foreground()!=hwnd:
            raise RecoveryBlocked("target changed while its identity was captured")
        return cls(backend,again,known,**kwargs)

    def _result(self,status,reason,*,rebound=False):
        return RecoveryResult(status,self.identity.hwnd,reason,
                              self._needs_observation,status=="observe" and rebound)

    def _block(self,reason):
        self._terminal=reason
        self._needs_observation=True
        return self._result("blocked",reason)

    def _pause(self,reason):
        self._paused=True
        self._needs_observation=True
        self._deadline=None
        return self._result("paused",reason)

    def _wait(self,reason):
        self._needs_observation=True
        if self._deadline is None:self._deadline=self.clock()+self.wait_seconds
        if self.clock()>=self._deadline:
            return self._block("bounded recovery wait expired; no input dispatched")
        return self._result("wait",reason)

    def _still_same(self):
        return self.identity.same_handle(self.backend.snapshot(self.identity.hwnd))

    def poll(self,*,own_hwnd=None,loading=False,stopped=lambda:False):
        """Read-only. Never focus or select an unrelated or merely same-PID window."""
        if self._terminal:return self._result("blocked",self._terminal)
        if stopped():return self._block("cancelled")
        if self._paused:return self._result("paused","explicit resume required after foreground switch")
        old=self.identity
        try:
            fg=self.backend.foreground()
            if self.backend.exists(old.hwnd):
                current=self.backend.snapshot(old.hwnd)
                if not old.same_handle(current):
                    return self._block("old HWND still exists with a different or unverifiable identity")
                if fg!=old.hwnd:
                    if fg in (None,0,own_hwnd):return self._wait("target is not yet foreground")
                    return self._pause("user or another window changed foreground; wait for explicit resume")
                if not current.visible or loading:
                    return self._wait("target is still loading or not visible")
                self._deadline=None
                if self._needs_observation:return self._result("observe","fresh observation required")
                return self._result("ready","foreground identity verified")
            # Original handle disappeared. Do not infer that just any new
            # window in the same process replaced it (e.g. another document).
            candidates=[]
            root_alive=self.backend.exists(old.root)
            for item in self.backend.sibling_windows(old.pid):
                if not old.same_rebuild_fingerprint(item):continue
                if root_alive:
                    if item.root!=old.root:continue
                    root_view=self.backend.snapshot(old.root)
                    if not root_view or root_view.process_key()!=old.process_key():continue
                else:
                    if not self.allow_root_rebuild or old.root!=old.hwnd or item.root!=item.hwnd:
                        continue
                if self.backend.exists(item.hwnd):candidates.append(item)
            # Deduplicate legitimate enumeration duplicates by HWND, not title.
            unique={v.hwnd:v for v in candidates}
            if len(unique)>1:return self._block("ambiguous rebuilt windows; explicitly reselect target")
            if unique and next(iter(unique)) in self._known:
                return self._block("a pre-existing matching sibling is not a rebuilt target")
            if fg not in (None,0,own_hwnd) and fg not in unique:
                return self._pause("foreground is not an independently matched rebuilt target")
            if not unique or fg not in unique:
                return self._wait("waiting for a uniquely matched rebuilt target to become foreground")
            if self.rebuilds>=self.max_rebuilds:return self._block("window rebuild budget exhausted")
            candidate=unique[fg]
            again=self.backend.snapshot(candidate.hwnd)
            if (root_alive!=self.backend.exists(old.root) or self.backend.exists(old.hwnd)
                    or not candidate.same_handle(again) or not old.same_rebuild_fingerprint(again)
                    or self.backend.foreground()!=candidate.hwnd):
                return self._wait("rebuilt candidate changed during identity recheck")
            self.identity=again
            self.rebuilds+=1
            self._known.update(unique)
            self._needs_observation=True
            self._state_key=None
            self._deadline=None
            self._focus_requested=False
            return self._result("observe","uniquely rebuilt target; discard all old screen/evidence",rebound=True)
        except (OSError,RecoveryBlocked,ValueError):
            return self._block("cannot independently verify target identity")

    def resume(self):
        """Call ONLY on an explicit user resume. This never requests focus."""
        if self._terminal:return self._result("blocked",self._terminal)
        self._paused=False
        self._deadline=None
        self._focus_requested=False
        self._needs_observation=True
        self._state_key=None
        return self._result("observe","explicit resume; recheck actual foreground and observe")

    def request_focus(self,own_hwnd,*,stopped=lambda:False):
        """One normal focus request while foreground is ours or absent."""
        if self._terminal:return self._result("blocked",self._terminal)
        if self._paused:return self._result("paused","explicit resume required")
        if self._focus_requested:return self._wait("one normal focus request was already used")
        if not self._still_same():return self.poll(own_hwnd=own_hwnd,stopped=stopped)
        if self.backend.foreground()==self.identity.hwnd:
            return self.poll(own_hwnd=own_hwnd,stopped=stopped)
        if self.backend.foreground() not in (0,None,own_hwnd):
            return self._pause("unrelated foreground window; do not request focus")
        self._focus_requested=True
        self._needs_observation=True
        try:
            input_controls.request_foreground(
                self.identity.hwnd,is_same_target=self._still_same,
                get_foreground=self.backend.foreground,request=self.backend.request,
                allowed_previous={own_hwnd},stopped=stopped)
        except input_controls.InputStopped:
            # A failed one-shot request must not be retried blindly.
            return self.poll(own_hwnd=own_hwnd,stopped=stopped)
        return self.poll(own_hwnd=own_hwnd,stopped=stopped)

    def record_observation(self,hwnd,state_key):
        """A fresh caller-verified capture is the only way to release the fence.

        state_key should be a bounded stable screen-state fingerprint, not just
        a new timestamp. A caller must NOT pass cached UI/text/screenshot evidence.
        """
        if not isinstance(state_key,str) or not state_key or len(state_key)>256:
            raise ValueError("invalid observation fingerprint")
        result=self.poll()
        if result.status not in ("observe","ready") or hwnd!=self.identity.hwnd:
            raise RecoveryBlocked("fresh observation belongs to an unverified target")
        current=self.backend.snapshot(hwnd)
        if not self.identity.same_handle(current) or self.backend.foreground()!=hwnd:
            raise RecoveryBlocked("target changed during observation fence")
        try:self._known.update(v.hwnd for v in self.backend.sibling_windows(current.pid))
        except (OSError,RecoveryBlocked,ValueError):raise RecoveryBlocked("cannot refresh known window identities")
        if self.backend.foreground()!=hwnd or not current.same_handle(self.backend.snapshot(hwnd)):
            raise RecoveryBlocked("target changed before observation commit")
        # Update title only on a confirmed observation of the same HWND. It is
        # a fingerprint for a possible future rebuild, not a selector by itself.
        self.identity=current
        self._state_key=state_key
        self._needs_observation=False
        self._focus_requested=False
        self._deadline=None

    def mark_attempt(self,signature):
        """Call before an action may dispatch. Fail or partial dispatch counts."""
        if not isinstance(signature,str) or not signature or len(signature)>512:
            raise ValueError("invalid action fingerprint")
        state=(self._state_key,signature)
        if state in self._attempted:
            raise RecoveryBlocked("same observed action was already attempted; never replay it")
        if len(self._attempted)>=self.max_attempts:
            raise RecoveryBlocked("action recovery budget exhausted")
        if self._needs_observation or self.poll().status!="ready":
            raise RecoveryBlocked("fresh observation and exact foreground are required before dispatch")
        self._attempted.add(state)
        self._needs_observation=True
        self._state_key=None
