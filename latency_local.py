"""Local in-memory per-task timings; no prompts, file paths, audio, or screen data."""
import threading,time
from contextlib import contextmanager
_tls=threading.local()

def reset():
    _tls.rows=[]
    _tls.queue_wait=0.0

def record_queue_wait(seconds):
    if type(seconds) in (int,float) and 0<=seconds<86400:
        _tls.queue_wait=getattr(_tls,"queue_wait",0.0)+seconds

class ModelGate:
    """Serialize requests to the single resident local model, with cancellable
    waits and timings. This is not a way to bypass the runtime's model lock."""
    def __init__(self):
        self._lock=threading.Lock()
        self._wait_lock=threading.Lock();self._waiters=0
    def waiting(self):
        """Number of foreground requesters waiting; no user/task data."""
        with self._wait_lock:return self._waiters
    def _mark_wait(self,delta):
        with self._wait_lock:self._waiters+=delta
    def acquire(self,blocking=True,timeout=-1):
        started=time.perf_counter()
        if blocking:self._mark_wait(1)
        try:acquired=self._lock.acquire(blocking,timeout)
        finally:
            if blocking:self._mark_wait(-1)
        if blocking and acquired:record_queue_wait(time.perf_counter()-started)
        return acquired
    def release(self):self._lock.release()
    def locked(self):return self._lock.locked()
    def __enter__(self):self.acquire();return self
    def __exit__(self,*args):self.release()
    @contextmanager
    def request(self,cancelled=lambda:False,poll=.05):
        acquired=False;started=time.perf_counter();marked=True
        self._mark_wait(1)
        try:
            while not cancelled():
                if self._lock.acquire(timeout=max(.01,min(.25,poll))):
                    acquired=True;break
            self._mark_wait(-1);marked=False
            record_queue_wait(time.perf_counter()-started)
            yield acquired and not cancelled()
        finally:
            if marked:self._mark_wait(-1)
            if acquired:self._lock.release()

def record(kind,model,body,started,first=None):
    if not isinstance(body,dict):return
    rows=getattr(_tls,"rows",None)
    if rows is None:rows=[];_tls.rows=rows
    row={"kind":kind,"model":model,"wall":max(0,time.perf_counter()-started)}
    if first is not None:row["first"]=max(0,float(first))
    for field,key in (("load_duration","load"),("prompt_eval_duration","prompt"),("eval_duration","eval")):
        value=body.get(field)
        if type(value) in (int,float) and 0<=value<1e15:row[key]=value/1e9
    for field,key in (("prompt_eval_count","input_tokens"),("eval_count","generated_tokens")):
        value=body.get(field)
        if type(value) is int and 0<=value<10000000:row[key]=value
    rows.append(row)
    if len(rows)>20:del rows[:-20]

def summary():
    rows=getattr(_tls,"rows",[])
    queued=getattr(_tls,"queue_wait",0.0)
    if not rows:return ("模型排队 %.2f 秒"%queued) if queued>=.05 else ""
    total=sum(r["wall"] for r in rows)
    loaded=sum(r.get("load",0) for r in rows)
    prompt=sum(r.get("prompt",0) for r in rows)
    infer=sum(r.get("eval",0) for r in rows)
    first=next((r["first"] for r in rows if "first" in r),None)
    msg="模型 %d 次，耗时 %.2f 秒（加载 %.2f / 输入 %.2f / 推理 %.2f）"%(len(rows),total,loaded,prompt,infer)
    if queued>=.05:msg+="；排队 %.2f 秒（另计）"%queued
    measured=[r for r in rows if r.get("generated_tokens",0)>0 and r.get("eval",0)>0]
    if measured:msg+="；生成 %.1f token/s"%(sum(r["generated_tokens"] for r in measured)/sum(r["eval"] for r in measured))
    if first is not None:msg+="；流式首字 %.2f 秒"%first
    return msg
