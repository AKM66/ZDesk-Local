"""Opt-in genuine offline voice benchmark. Never accesses an audio device."""
import argparse
import json
import os
import threading
import time
import voice_local as voice

PHRASE="你好，请打开计算器。"

def verify(result):
    if (result.get("text","").replace(" ","")!=PHRASE
            or result.get("confidence") is not None
            or result.get("model_loads")!={"asr":1,"tts":1,"vad":1}):
        raise RuntimeError("Offline synthetic roundtrip or reuse verification failed")

def process_handle(pid):
    if os.name!="nt":return None,None
    import ctypes
    from ctypes import wintypes as wt
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=(wt.DWORD,wt.BOOL,wt.DWORD)
    k.OpenProcess.restype=wt.HANDLE
    k.WaitForSingleObject.argtypes=(wt.HANDLE,wt.DWORD)
    k.WaitForSingleObject.restype=wt.DWORD
    k.CloseHandle.argtypes=(wt.HANDLE,)
    k.CloseHandle.restype=wt.BOOL
    h=k.OpenProcess(0x00100000,False,pid)
    if not h:raise RuntimeError("Benchmark worker already exited")
    return k,h

def interrupt_and_resume(backend):
    errors=[]
    results=[]
    def test():
        try:results.append(backend.neural_selftest())
        except Exception as exc:errors.append(exc)
    backend.stop()
    thread=threading.Thread(target=test,daemon=True)
    thread.start()
    deadline=time.monotonic()+8
    while backend.neural_pid is None and time.monotonic()<deadline:
        time.sleep(.015)
    pid=backend.neural_pid
    if pid is None:raise RuntimeError("Benchmark worker failed to start")
    kernel,handle=process_handle(pid)
    try:
        # Give the real CPU synthesis time to begin. Still no capture/playback.
        time.sleep(.20)
        t=time.perf_counter()
        backend.cancel()
        cancel_ms=(time.perf_counter()-t)*1000
        thread.join(timeout=4)
        thread_ms=(time.perf_counter()-t)*1000
        if thread.is_alive() or results or len(errors)!=1 or not isinstance(errors[0],voice.VoiceCancelled):
            raise RuntimeError("Synthetic cancellation did not discard the turn")
        exited=None
        if handle is not None:
            exited=kernel.WaitForSingleObject(handle,3000)==0
            if not exited:raise RuntimeError("Cancelled real worker did not terminate")
    finally:
        if handle is not None:kernel.CloseHandle(handle)
    resumed=backend.neural_selftest()
    verify(resumed)
    if resumed["worker_pid"]==pid:raise RuntimeError("Cancelled worker reused")
    print(json.dumps({"interrupted_pid":pid,"cancel_call_ms":round(cancel_ms,2),
                      "cancelled_thread_ms":round(thread_ms,2),"worker_exit_verified":exited,
                      "new_worker_pid":resumed["worker_pid"],"resumed_transcript":resumed["text"]},
                     ensure_ascii=False),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--skip-interrupt",action="store_true")
    args=parser.parse_args()
    if not 0<=args.rounds<=8:parser.error("rounds must be 0..8")
    backend=voice.VoiceBackend()
    try:
        pid=None
        for i in range(args.rounds):
            t=time.perf_counter()
            result=backend.neural_selftest()
            verify(result)
            if pid is not None and pid!=result["worker_pid"]:raise RuntimeError("Worker was not reused")
            pid=result["worker_pid"]
            print(json.dumps({"phase":"cold" if i==0 else "warm","wall_seconds":round(time.perf_counter()-t,3),
                              **result},ensure_ascii=False),flush=True)
        if not args.skip_interrupt:interrupt_and_resume(backend)
    finally:backend.dispose()

if __name__=="__main__":main()
