"""Bounded push-to-talk capture using Windows waveIn, exclusively in RAM."""
import array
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

def pcm_to_16k(raw,source_rate):
    """Small bounded in-memory mono resampler with anti-alias averaging."""
    if source_rate==RATE:return raw
    if source_rate not in (32000,44100,48000) or len(raw)%2:
        raise ValueError("invalid microphone PCM")
    source=array.array("h",raw)
    # Windows WAVE_FORMAT_PCM and native little-endian short match.
    target=array.array("h")
    if source_rate%RATE==0:
        ratio=source_rate//RATE
        target.extend(round(sum(source[i:i+ratio])/ratio)
                      for i in range(0,len(source)-ratio+1,ratio))
    else:
        # Weighted input interval area, preserving duration without a second
        # dependency on optional neural runtime packages.
        for i in range(len(source)*RATE//source_rate):
            lo,hi=i*source_rate,(i+1)*source_rate
            j=lo//RATE;total=0
            while lo<hi:
                end=min(hi,(j+1)*RATE)
                total+=source[j]*(end-lo)
                lo=end;j+=1
            target.append(round(total/source_rate))
    return target.tobytes()


def capture_pcm(released,cancelled,ready=lambda:None):
    """Open only while held; close before returning bytes, even on cancellation."""
    def aborted():return released.is_set() or cancelled()
    if aborted():return b"", "silence"
    dll=ct.WinDLL("winmm")
    handle=ct.c_void_p()
    dll.waveInOpen.argtypes=(ct.POINTER(ct.c_void_p),wt.UINT,ct.POINTER(Format),ct.c_size_t,ct.c_size_t,wt.DWORD)
    dll.waveInOpen.restype=wt.UINT
    for name in ("waveInPrepareHeader","waveInAddBuffer","waveInUnprepareHeader"):
        fn=getattr(dll,name);fn.argtypes=(ct.c_void_p,ct.POINTER(Header),wt.UINT);fn.restype=wt.UINT
    for name in ("waveInStart","waveInStop","waveInReset","waveInClose"):
        fn=getattr(dll,name);fn.argtypes=(ct.c_void_p,);fn.restype=wt.UINT
    def check(code):
        if code:raise RuntimeError("本地麦克风错误（"+str(code)+"）")
    # Some drivers reject native 16 kHz; retry only the explicit
    # WAVERR_BADFORMAT (32), not unavailable/denied/busy device errors.
    for rate in (RATE,48000,44100,32000):
        if aborted():return b"", "silence"
        fmt=Format(1,1,rate,rate*2,2,16,0)
        code=dll.waveInOpen(ct.byref(handle),0xFFFFFFFF,ct.byref(fmt),0,0,0)
        if code==0:break
        if code!=32:check(code)
    else:check(32)
    prepared=False
    data=None
    hdr=None
    try:
        if aborted():return b"", "silence"
        limit=rate*2*MAX_SECONDS
        data=ct.create_string_buffer(limit)
        hdr=Header(ct.addressof(data),limit)
        check(dll.waveInPrepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)));prepared=True
        if aborted():return b"", "silence"
        check(dll.waveInAddBuffer(handle,ct.byref(hdr),ct.sizeof(hdr)))
        if aborted():return b"", "silence"
        check(dll.waveInStart(handle))
        if not aborted():ready()
        deadline=time.monotonic()+MAX_SECONDS
        while not released.is_set() and not cancelled() and not (hdr.flags&1) and time.monotonic()<deadline:
            released.wait(.01)
        too_long=not released.is_set() or bool(hdr.flags&1) or time.monotonic()>=deadline
        check(dll.waveInStop(handle))
        check(dll.waveInReset(handle))
        if cancelled():return b"", "silence"
        if too_long:return b"", "too_long"
        count=int(hdr.recorded)
        if count<0 or count>limit or count%2:return b"", "unclear"
        raw=ct.string_at(hdr.data,count)
    finally:
        # Try all three teardown operations even if reset/unprepare fails.
        # No audio is submitted if the driver did not confirm closure.
        try:
            check(dll.waveInReset(handle))
        finally:
            try:
                if prepared:check(dll.waveInUnprepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)))
            finally:
                check(dll.waveInClose(handle))
                if data is not None:ct.memset(ct.addressof(data),0,ct.sizeof(data))
    pcm=pcm_to_16k(raw,rate)
    return (pcm,"speech") if len(pcm)>=RATE*2//8 else (b"","silence")
