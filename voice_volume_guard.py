"""PTT render-volume lease. Never records audio or changes input/mute.
A short-lived helper owns the exact Windows output endpoint and restores
the original scalar on release, EOF (including a parent crash), or timeout.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager,ExitStack
import json,os,queue,subprocess,sys,threading,time
from pathlib import Path

@contextmanager
def endpoint():
    import player_volume_local as a
    ole=c.OleDLL("ole32")
    with ExitStack() as stack:
        ole.CoInitialize(None);stack.callback(ole.CoUninitialize)
        def acquire(fn,*args):
            obj=a.PTR();a.checked(fn(*args,c.byref(obj)));stack.callback(a.call(obj,2,c.c_ulong),obj);return obj
        enum=acquire(ole.CoCreateInstance,a.guid("bcde0395-e52f-467c-8e3d-c4579291692e"),None,1,a.guid("a95664d2-9614-4f35-a746-de8db63617e6"))
        device=acquire(a.call(enum,4,a.HRESULT,c.c_int,c.c_int,c.POINTER(a.PTR)),enum,0,1)
        ep=acquire(a.call(device,3,a.HRESULT,a.PTR,c.c_ulong,a.PTR,c.POINTER(a.PTR)),device,
                   a.guid("5cdf2c82-841e-4546-9722-0cf74078229a"),23,None)
        def read():
            volume=a.FLOAT();mute=w.BOOL()
            a.checked(a.call(ep,9,a.HRESULT,c.POINTER(a.FLOAT))(ep,c.byref(volume)))
            a.checked(a.call(ep,15,a.HRESULT,c.POINTER(w.BOOL))(ep,c.byref(mute)))
            return float(volume.value),bool(mute.value)
        def set_volume(value):
            if not 0<=value<=1:raise ValueError("invalid endpoint scalar")
            a.checked(a.call(ep,7,a.HRESULT,a.FLOAT,a.PTR)(ep,float(value),None))
        yield read,set_volume

@contextmanager
def muted_volume(read,set_volume):
    """Temporarily set default output volume to zero and restore only our value.
    Never writes mute; users changing their audio during recording take precedence.
    """
    old,mute=read();changed=False;receipt={"before":round(old*100),"muted":mute,"changed":False}
    try:
        if old>0.0001:
            # Register the pending mutation before calling the device; a
            # successful write followed by read failure must still restore.
            changed=True;set_volume(0.0)
        after,_=read()
        if after>0.0001:raise RuntimeError("系统音量未读回为 0")
        receipt["changed"]=changed
        yield receipt
    finally:
        if changed:
            error=None
            for attempt in range(3):
                try:
                    current,_=read()
                    if abs(current-old)<=0.0001:
                        receipt["restored"]=True;break
                    if current>0.0001:
                        receipt["restored"]=False;receipt["user_changed"]=True;break
                    set_volume(old)
                    restored,_=read()
                    if abs(restored-old)>0.01:raise RuntimeError("系统原音量未确认恢复")
                    receipt["restored"]=True;break
                except (OSError,RuntimeError,ValueError) as exc:
                    error=exc
                    if attempt==2:raise RuntimeError("系统原音量未确认恢复，请检查音量") from error
                    time.sleep(.08)

def emit(obj):
    sys.stdout.buffer.write((json.dumps(obj,ensure_ascii=False)+"\n").encode("utf-8"));sys.stdout.buffer.flush()

def helper():
    # stdin EOF is a process-owned release signal. No registry or state file.
    stop=threading.Event()
    def reader():
        try:sys.stdin.buffer.readline()
        finally:stop.set()
    threading.Thread(target=reader,daemon=True).start()
    try:
        if stop.is_set():emit({"ok":True,"event":"ready","changed":False});return
        with endpoint() as (read,set_volume):
            with muted_volume(read,set_volume) as receipt:
                emit({"ok":True,"event":"ready",**receipt})
                stop.wait(25)  # bounded even if the GUI becomes unresponsive
            emit({"ok":True,"event":"restored",**receipt})
    except Exception as exc:
        emit({"ok":False,"event":"error","error":str(exc)[:200]})

def helper_command():
    exe=Path(sys.executable)
    if getattr(sys,"frozen",False):
        companion=exe.with_name("ZDeskVoiceVolume.exe")
        return [str(companion),"--helper"] if companion.is_file() else None
    if exe.name.lower()=="pythonw.exe" and exe.with_name("python.exe").is_file():exe=exe.with_name("python.exe")
    source=Path(__file__).resolve()
    return [str(exe),"-B",str(source),"--helper"] if source.is_file() else None

class VolumeLease:
    """GUI-side RAII; helper must be allowed to exit after it restores."""
    def __init__(self,cancelled=lambda:False,deadline=2.5):
        self.cancelled=cancelled;self.deadline=deadline;self.proc=None;self.inbox=queue.Queue(maxsize=4);self.receipt=None;self.ready_receipt=None
    def _reader(self,proc):
        try:
            for line in proc.stdout:
                try:self.inbox.put_nowait(json.loads(line.decode("utf-8")))
                except (ValueError,queue.Full):pass
        finally:
            try:self.inbox.put_nowait(None)
            except queue.Full:pass
    def __enter__(self):
        if self.cancelled():return self
        command=helper_command()
        if not command:return self
        try:
            self.proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            threading.Thread(target=self._reader,args=(self.proc,),daemon=True).start()
            end=time.monotonic()+self.deadline
            while time.monotonic()<end and not self.cancelled():
                try:answer=self.inbox.get(timeout=.06)
                except queue.Empty:continue
                if answer is not None and answer.get("ok") and answer.get("event")=="ready":self.receipt=answer;self.ready_receipt=answer;return self
                break
        except (OSError,RuntimeError,ValueError):pass
        self.close()
        return self
    def close(self):
        p=self.proc;self.proc=None
        if p is None:return
        try:
            # Closing is also a release when capture fails or is canceled.
            if p.stdin:p.stdin.close()
        except OSError:pass
        # Do not kill a helper that may still need to restore the device.
        try:p.wait(timeout=3)
        except subprocess.TimeoutExpired:return
        while True:
            try:answer=self.inbox.get_nowait()
            except queue.Empty:break
            if isinstance(answer,dict) and answer.get("event") in ("restored","error"):
                self.receipt=answer
    def __exit__(self,*args):self.close()

if __name__=="__main__":
    if "--helper" in sys.argv:helper()
    elif "--probe" in sys.argv:
        with endpoint() as (read,_):
            value,muted=read();emit({"ok":True,"volume":round(value*100),"muted":muted})
