"""Bounded push-to-talk capture using Windows waveIn, exclusively in RAM."""
import ctypes as ct
from ctypes import wintypes as wt
import time

RATE=16000
MAX_SECONDS=16
MAX_BYTES=RATE*2*MAX_SECONDS

class Format(ct.Structure):
    _fields_=[("tag",wt.WORD),("channels",wt.WORD),("rate",wt.DWORD),
              ("avg",wt.DWORD),("align",wt.WORD),("bits",wt.WORD),("extra",wt.WORD)]

class Header(ct.Structure):
    _fields_=[("data",ct.c_void_p),("length",wt.DWORD),("recorded",wt.DWORD),
              ("user",ct.c_size_t),("flags",wt.DWORD),("loops",wt.DWORD),
              ("next",ct.c_void_p),("reserved",ct.c_size_t)]

def capture_pcm(released,cancelled,ready=lambda:None):
    """Open only while held; close before returning bytes, even on cancellation."""
    if released.is_set() or cancelled():return b"", "silence"
    dll=ct.WinDLL("winmm")
    handle=ct.c_void_p()
    fmt=Format(1,1,RATE,RATE*2,2,16,0)
    data=ct.create_string_buffer(MAX_BYTES)
    hdr=Header(ct.addressof(data),MAX_BYTES)
    dll.waveInOpen.argtypes=(ct.POINTER(ct.c_void_p),wt.UINT,ct.POINTER(Format),ct.c_size_t,ct.c_size_t,wt.DWORD)
    for name in ("waveInPrepareHeader","waveInAddBuffer","waveInUnprepareHeader"):
        getattr(dll,name).argtypes=(ct.c_void_p,ct.POINTER(Header),wt.UINT)
    for name in ("waveInStart","waveInStop","waveInReset","waveInClose"):
        getattr(dll,name).argtypes=(ct.c_void_p,)
    def check(code):
        if code:raise RuntimeError("本地麦克风错误（"+str(code)+"）")
    check(dll.waveInOpen(ct.byref(handle),0xFFFFFFFF,ct.byref(fmt),0,0,0))
    prepared=False
    try:
        if released.is_set() or cancelled():return b"", "silence"
        check(dll.waveInPrepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)));prepared=True
        check(dll.waveInAddBuffer(handle,ct.byref(hdr),ct.sizeof(hdr)))
        if released.is_set() or cancelled():return b"", "silence"
        check(dll.waveInStart(handle))
        ready()
        deadline=time.monotonic()+MAX_SECONDS
        while not released.is_set() and not cancelled() and not (hdr.flags&1) and time.monotonic()<deadline:
            released.wait(.01)
        too_long=not released.is_set() or bool(hdr.flags&1) or time.monotonic()>=deadline
        check(dll.waveInStop(handle))
        check(dll.waveInReset(handle))
        if cancelled():return b"", "silence"
        if too_long:return b"", "too_long"
        count=min(MAX_BYTES,int(hdr.recorded))&~1
        return data.raw[:count], "speech" if count>=RATE*2//8 else "silence"
    finally:
        # Reset also returns a prepared but not yet started buffer.
        try:
            dll.waveInReset(handle)
            if prepared:check(dll.waveInUnprepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)))
        finally:check(dll.waveInClose(handle))
