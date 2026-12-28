"""Bounded push-to-talk capture using Windows waveIn, exclusively in RAM."""
import array
import ctypes as ct
from ctypes import wintypes as wt
import time

RATE=16000
MAX_SECONDS=16
MAX_BYTES=RATE*2*MAX_SECONDS
SUPPORTED_RATES=(RATE,48000,44100,32000)
WAVE_MAPPER=0xFFFFFFFF
WAVE_FORMAT_QUERY=0x0001

class Format(ct.Structure):
    _fields_=[("tag",wt.WORD),("channels",wt.WORD),("rate",wt.DWORD),
              ("avg",wt.DWORD),("align",wt.WORD),("bits",wt.WORD),("extra",wt.WORD)]

class Header(ct.Structure):
    _fields_=[("data",ct.c_void_p),("length",wt.DWORD),("recorded",wt.DWORD),
              ("user",ct.c_size_t),("flags",wt.DWORD),("loops",wt.DWORD),
              ("next",ct.c_void_p),("reserved",ct.c_size_t)]

class DeviceCaps(ct.Structure):
    _fields_=[("manufacturer",wt.WORD),("product",wt.WORD),("version",wt.DWORD),
              ("name",ct.c_wchar*32),("formats",wt.DWORD),("channels",wt.WORD),("reserved",wt.WORD)]


class MicrophoneError(RuntimeError):
    def __init__(self,stage,code):
        self.stage=str(stage);self.code=int(code)
        details={
            1:"设备或驱动未成功响应，请检查麦克风权限和连接",
            2:"默认录音设备不可用，请在 Windows 声音设置中选择输入设备",
            4:"录音设备可能被其他程序占用，请先关闭占用录音的程序",
            6:"未发现可用录音驱动",
            7:"录音设备内存不足",
            8:"录音设备不支持此操作",
            20:"未找到录音设备",
            32:"默认设备不支持 16/32/44.1/48 kHz 单声道 PCM 格式",
            33:"录音缓冲区仍未释放",
            34:"录音缓冲区未准备好"
        }
        super().__init__(f"本地麦克风{self.stage}失败（错误 {self.code}）："+details.get(self.code,"请检查录音设备及权限"))


def _caps(dll,device):
    caps=DeviceCaps()
    dll.waveInGetDevCapsW.argtypes=(ct.c_size_t,ct.POINTER(DeviceCaps),wt.UINT)
    dll.waveInGetDevCapsW.restype=wt.UINT
    if dll.waveInGetDevCapsW(device,ct.byref(caps),ct.sizeof(caps))!=0:return None
    return {"name":" ".join(caps.name.split())[:64],"channels":int(caps.channels)}


def device_status():
    """Read-only Wave Mapper capability queries, never create a capture handle.

    WAVE_FORMAT_QUERY explicitly queries format support; phwi is NULL and
    WAVE_MAPPER is the default mapping, not a promise of current audio signal.
    """
    dll=ct.WinDLL("winmm")
    dll.waveInGetNumDevs.restype=wt.UINT
    count=int(dll.waveInGetNumDevs())
    result={"device_count":count,"device_test":"not_recorded","default_mapper":"","query_rates":[],"format_errors":{}}
    if not count:return result
    caps=_caps(dll,WAVE_MAPPER)
    if caps:result["default_mapper"]=caps["name"];result["channels"]=caps["channels"]
    dll.waveInOpen.argtypes=(ct.POINTER(ct.c_void_p),wt.UINT,ct.POINTER(Format),ct.c_size_t,ct.c_size_t,wt.DWORD)
    dll.waveInOpen.restype=wt.UINT
    for rate in SUPPORTED_RATES:
        fmt=Format(1,1,rate,rate*2,2,16,0)
        code=int(dll.waveInOpen(None,WAVE_MAPPER,ct.byref(fmt),0,0,WAVE_FORMAT_QUERY))
        if code==0:result["query_rates"].append(rate)
        else:result["format_errors"][str(rate)]=code
    return result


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


def capture_pcm(released,cancelled,ready=lambda:None,metrics=None):
    """Open only while held; close before returning bytes, even on cancellation.

    Optional diagnostic metrics contain device state/times only, never audio.
    """
    start=time.perf_counter()
    def note(**values):
        if metrics is not None:metrics.update(values)
    note(device_opened=False,capture_started=False,device_closed=False,source_rate=None,
         capture_ms=0.0,capture_seconds=0.0)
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
    def check(code,stage):
        if code:
            note(error_stage=stage,error_code=int(code))
            raise MicrophoneError(stage,code)
    # Retry only the explicit unsupported-format error.
    for rate in SUPPORTED_RATES:
        if aborted():return b"", "silence"
        fmt=Format(1,1,rate,rate*2,2,16,0)
        code=dll.waveInOpen(ct.byref(handle),WAVE_MAPPER,ct.byref(fmt),0,0,0)
        if code==0:break
        if code!=32:check(code,"打开")
    else:check(32,"打开")
    note(device_opened=True,source_rate=rate,open_ms=round((time.perf_counter()-start)*1000,1))
    prepared=False
    data=None
    hdr=None
    try:
        if aborted():return b"", "silence"
        limit=rate*2*MAX_SECONDS
        data=ct.create_string_buffer(limit)
        hdr=Header(ct.addressof(data),limit)
        # Only diagnostics reads the actual device returned by the mapper.
        if metrics is not None:
            try:
                device=wt.UINT()
                dll.waveInGetID.argtypes=(ct.c_void_p,ct.POINTER(wt.UINT))
                dll.waveInGetID.restype=wt.UINT
                if dll.waveInGetID(handle,ct.byref(device))==0:
                    caps=_caps(dll,device.value)
                    if caps:note(device_name=caps["name"],device_channels=caps["channels"])
            except (AttributeError,OSError,ValueError,TypeError):pass
        check(dll.waveInPrepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)),"准备");prepared=True
        if aborted():return b"", "silence"
        check(dll.waveInAddBuffer(handle,ct.byref(hdr),ct.sizeof(hdr)),"缓冲")
        if aborted():return b"", "silence"
        check(dll.waveInStart(handle),"开始录音")
        record_start=time.perf_counter()
        note(capture_started=True)
        if not aborted():ready()
        deadline=time.monotonic()+MAX_SECONDS
        while not released.is_set() and not cancelled() and not (hdr.flags&1) and time.monotonic()<deadline:
            released.wait(.01)
        record_end=time.perf_counter()
        note(capture_ms=round((record_end-record_start)*1000,1))
        if released.is_set():note(_release_observed_at=record_end)
        too_long=not released.is_set() or bool(hdr.flags&1) or time.monotonic()>=deadline
        check(dll.waveInStop(handle),"结束录音")
        check(dll.waveInReset(handle),"复位录音")
        count=int(hdr.recorded)
        if 0<=count<=limit:note(capture_seconds=round(count/(rate*2),3))
        if cancelled():return b"", "silence"
        if too_long:return b"", "too_long"
        if count<0 or count>limit or count%2:return b"", "unclear"
        raw=ct.string_at(hdr.data,count)
    finally:
        # Every cleanup stage is attempted, even if the previous one fails.
        # No audio is returned unless the driver confirms closure.
        close_start=time.perf_counter()
        try:
            check(dll.waveInReset(handle),"释放前复位")
        finally:
            try:
                if prepared:check(dll.waveInUnprepareHeader(handle,ct.byref(hdr),ct.sizeof(hdr)),"释放缓冲")
            finally:
                check(dll.waveInClose(handle),"关闭设备")
                note(device_closed=True,close_ms=round((time.perf_counter()-close_start)*1000,1))
                if data is not None:ct.memset(ct.addressof(data),0,ct.sizeof(data))
    pcm=pcm_to_16k(raw,rate)
    return (pcm,"speech") if len(pcm)>=RATE*2//8 else (b"","silence")
