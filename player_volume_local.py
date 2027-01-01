"""Per-process volume on the Windows default multimedia output endpoint."""
import ctypes as c
import uuid
from contextlib import ExitStack

PTR=c.c_void_p
HRESULT=c.c_long
FLOAT=c.c_float

def guid(value):
    return (c.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le)

def call(obj,index,result,*types):
    table=c.cast(obj,c.POINTER(c.POINTER(PTR))).contents
    return c.WINFUNCTYPE(result,PTR,*types)(table[index])

def checked(hr):
    if hr<0:raise OSError(f"Core Audio 调用失败 (0x{hr & 0xffffffff:08x})")

def volume(pid,amount,relative,guard):
    ole=c.OleDLL("ole32")
    with ExitStack() as stack:
        ole.CoInitialize(None)
        stack.callback(ole.CoUninitialize)
        def acquire(function,*args):
            obj=PTR()
            checked(function(*args,c.byref(obj)))
            stack.callback(call(obj,2,c.c_ulong),obj)
            return obj
        enum=acquire(ole.CoCreateInstance,guid("bcde0395-e52f-467c-8e3d-c4579291692e"),None,1,
                     guid("a95664d2-9614-4f35-a746-de8db63617e6"))
        device=acquire(call(enum,4,HRESULT,c.c_int,c.c_int,c.POINTER(PTR)),enum,0,1)
        mgr=acquire(call(device,3,HRESULT,PTR,c.c_ulong,PTR,c.POINTER(PTR)),device,
                    guid("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f"),23,None)
        sessions=acquire(call(mgr,5,HRESULT,c.POINTER(PTR)),mgr)
        count=c.c_int()
        checked(call(sessions,3,HRESULT,c.POINTER(c.c_int))(sessions,c.byref(count)))
        matches=[]
        for i in range(count.value):
            session=acquire(call(sessions,4,HRESULT,c.c_int,c.POINTER(PTR)),sessions,i)
            qi=call(session,0,HRESULT,PTR,c.POINTER(PTR))
            detail=acquire(qi,session,guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"))
            owner=c.c_ulong()
            checked(call(detail,14,HRESULT,c.POINTER(c.c_ulong))(detail,c.byref(owner)))
            if owner.value==pid:
                matches.append(acquire(qi,session,guid("87ce5498-68d6-44e5-9215-6da47ef883d8")))
        if len(matches)!=1:raise ValueError("未找到唯一的播放器音频会话")
        target=matches[0]
        def read():
            value=FLOAT()
            checked(call(target,4,HRESULT,c.POINTER(FLOAT))(target,c.byref(value)))
            return round(100*value.value)
        old=read()
        wanted=max(0,min(100,old+amount if relative else amount))
        if not guard():raise ValueError("真人接管或播放器窗口发生变化")
        checked(call(target,3,HRESULT,FLOAT,PTR)(target,wanted/100,None))
        if read()!=wanted:raise ValueError("播放器音量尚未回读确认")
        return old,wanted
