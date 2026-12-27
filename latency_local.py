"""Local in-memory per-task timings; no prompts, file paths, audio, or screen data."""
import threading,time
_tls=threading.local()

def reset():
    _tls.rows=[]

def record(kind,model,body,started,first=None):
    if not isinstance(body,dict):return
    rows=getattr(_tls,"rows",None)
    if rows is None:rows=[];_tls.rows=rows
    row={"kind":kind,"model":model,"wall":max(0,time.perf_counter()-started)}
    if first is not None:row["first"]=max(0,float(first))
    for field,key in (("load_duration","load"),("prompt_eval_duration","prompt"),("eval_duration","eval")):
        value=body.get(field)
        if type(value) in (int,float) and 0<=value<1e15:row[key]=value/1e9
    rows.append(row)
    if len(rows)>20:del rows[:-20]

def summary():
    rows=getattr(_tls,"rows",[])
    if not rows:return ""
    total=sum(r["wall"] for r in rows)
    loaded=sum(r.get("load",0) for r in rows)
    prompt=sum(r.get("prompt",0) for r in rows)
    infer=sum(r.get("eval",0) for r in rows)
    first=next((r["first"] for r in rows if "first" in r),None)
    msg="模型 %d 次，耗时 %.2f 秒（加载 %.2f / 输入 %.2f / 推理 %.2f）"%(len(rows),total,loaded,prompt,infer)
    if first is not None:msg+="；流式首字 %.2f 秒"%first
    return msg
