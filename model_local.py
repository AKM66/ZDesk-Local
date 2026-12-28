"""Local-only, explicitly tested model profiles. No network downloads on startup."""
import file_permissions as permissions
import json
from pathlib import Path
import sys
import urllib.request
import ctypes
import re

BASELINE = "qwen2.5vl:3b"
# A stable context size keeps Ollama from re-loading when tasks switch from planning to generation.
CONTEXT_SIZE = 4096
KEEP_ALIVE = "20m"
CANDIDATES = {"qwen3.5:4b-q4_K_M", "qwen3.5:9b-q4_K_M", "qwen3:4b-instruct", "nemotron-3.5-bolt:e4b-q4_K_M", BASELINE}
VISION_MODELS = {"qwen3.5:4b-q4_K_M", "qwen3.5:9b-q4_K_M", "nemotron-3.5-bolt:e4b-q4_K_M", BASELINE}
ROOT = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
PROFILE = ROOT / "model-profile.json"

def load_profile(path=PROFILE):
    try:
        data=json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data,dict):raise ValueError("profile is not an object")
        text=data.get("text_model",BASELINE)
        vision=data.get("vision_model",BASELINE)
        if text not in CANDIDATES or vision not in VISION_MODELS:raise ValueError("unapproved local tag")
        return text,vision
    except (OSError,ValueError,TypeError):
        return BASELINE,BASELINE

def cpu_required(model,path=PROFILE):
    try:
        data=json.loads(Path(path).read_text(encoding="utf-8"))
        return model in data.get("cpu_models",[]) and model in CANDIDATES
    except (OSError,ValueError,TypeError,AttributeError):return False

def choose_model(image=None):
    text,vision=load_profile()
    return vision if image is not None else text

def options_for(model, options):
    payload={"model":model,"options":{**options,"num_ctx":CONTEXT_SIZE}}
    if model.startswith(("qwen3.5:","nemotron-3.5-bolt:")):payload["think"]=False
    return payload

def bare_social_turn(text):
    """Only a complete standalone social/identity utterance, never a prefix."""
    return re.fullmatch(r"(?:你好呀?|您好|嗨|哈喽|早上好|晚上好|晚安|谢谢(?:你)?|多谢|你是谁|你叫什么(?:名字)?|在吗|hello|hi|thanks)[！!。？?\s]*",str(text or "").strip(),re.I) is not None

def chat_profile(model,question,screen_context=False):
    """Budget only ordinary chat. Do not use for structured plans or file generation.

    The runtime context remains identical across call types. A lower generation
    cap is used only for explicitly concise requests or bare social turns, not
    arbitrary short technical questions. Explicit detailed/reasoning requests
    retain a larger budget instead of silently clipping their answer.
    """
    text=str(question or "").strip()
    detailed=any(x in text for x in ("详细","完整","深入","原理","举例","代码","步骤","方案","推导","逐步","讲解","长文"))
    explicit_short=(
        not any(x in text for x in ("不要简短","不要简洁","不要只","不必简短","不必简洁","无需简短","无需简洁","不要一句话"))
        and any(x in text for x in ("简短回答","简洁回答","一句话回答","一句话告诉","只说结论","简单回答","简单说","简单介绍"))
    )
    social=bare_social_turn(text)
    deep=(model.startswith("qwen3.5:") and not screen_context and
          (any(x in text for x in ("深度思考","仔细推理","认真分析","详细推理","深度分析"))
           or (len(text)>100 and any(x in text for x in ("复杂推理","详细方案","逐步分析","完整论证")))))
    if deep:return {"num_predict":2048,"think":True,"instruction":""}
    if detailed:
        return {"num_predict":512 if screen_context else 1024,"think":False,"instruction":""}
    if explicit_short or (social and not screen_context):
        return {"num_predict":192 if screen_context else (96 if social else 192),"think":False,
                "instruction":"本轮仅需简短自然地回答，直接给结论。"}
    return {"num_predict":256 if screen_context else 768,"think":False,"instruction":""}

def estimated_tokens(text):
    """Conservative local estimate (not a model tokenizer, no network)."""
    text=str(text)
    ascii_count=sum(ord(x)<128 for x in text)
    return (ascii_count+1)//2+2*(len(text)-ascii_count)

def compact_chat_messages(messages,num_predict,*,social_fast=True):
    """Keep system and latest user verbatim; discard only oldest prior turns.

    The estimate is intentionally conservative because Ollama can otherwise
    silently truncate older dialogue. Do not crop the user's current request or
    images; a single oversized current request remains for the caller to handle.
    Only a bare social/identity utterance uses one recent complete dialogue turn;
    its system instructions, saved preferences and latest question stay intact.
    The optional legacy switch is for like-for-like local benchmarking.
    """
    messages=list(messages)
    if len(messages)<=2:return messages
    # Prefix system instructions and current question may never be dropped.
    first=messages[0] if messages[0].get("role")=="system" else None
    last=messages[-1]
    start=1 if first else 0
    def cost(item):return 12+estimated_tokens(item.get("content",""))
    available=max(256,CONTEXT_SIZE-int(num_predict)-128)
    remaining=available-cost(last)-(cost(first) if first else 0)
    groups=[]
    for message in messages[start:-1]:
        if not groups or message.get("role")=="user":groups.append([message])
        else:groups[-1].append(message)
    # chat_profile allocates 96 tokens specifically to standalone social
    # turns. Re-check the entire latest user message and absence of images;
    # explicit short technical queries or screen messages never take this path.
    if (social_fast and num_predict==96 and last.get("role")=="user"
        and not last.get("images") and bare_social_turn(last.get("content",""))):
        groups=groups[-1:]
    chosen=[]
    for group in reversed(groups):
        needed=sum(cost(message) for message in group)
        if needed>remaining:break
        chosen[:0]=group
        remaining-=needed
    return ([first] if first else [])+chosen+[last]

def installed_models():
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:11435/api/tags",timeout=3) as r:
        result=json.load(r)
    return {x["name"] for x in result.get("models",[]) if isinstance(x,dict) and x.get("name") in CANDIDATES}

def save_profile(text,vision,path=PROFILE,installed=None,cpu_models=None):
    available=installed_models() if installed is None else set(installed)
    if text not in CANDIDATES or vision not in VISION_MODELS or text not in available or vision not in available:
        raise ValueError("请先安装受支持的本地模型")
    path=Path(path);temp=path.with_suffix(".tmp");permissions.require_internal(path);permissions.require_internal(temp)
    if cpu_models is None:cpu_models=[m for m in {text,vision} if cpu_required(m,path)]
    temp.write_text(json.dumps({"text_model":text,"vision_model":vision,"cpu_models":[m for m in cpu_models if m in CANDIDATES]},ensure_ascii=False),encoding="utf-8")
    temp.replace(path)

def available_memory_bytes():
    class Memory(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)]+[(name,ctypes.c_uint64) for name in ("total","available","page_total","page_available","virtual_total","virtual_available","virtual_extended")]
    try:
        m=Memory();m.length=ctypes.sizeof(m)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):return int(m.available)
    except (OSError,AttributeError):pass
    return 0

def prewarm_if_idle(opener=None,memory_available=None):
    """Local empty generate request; skip when another model is resident or RAM is tight."""
    opener=opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    model=choose_model()
    base="http://127.0.0.1:11435"
    with opener.open(base+"/api/ps",timeout=3) as r:resident=json.load(r).get("models",[])
    if resident:
        return False  # Avoid reloading/evicting an already-used model.
    with opener.open(base+"/api/tags",timeout=3) as r:tags=json.load(r).get("models",[])
    selected=next((x for x in tags if x.get("name")==model),None)
    if not selected:return False
    available=available_memory_bytes() if memory_available is None else int(memory_available)
    size=selected.get("size",0)
    if not isinstance(size,int) or size<1 or available<size+768*1024*1024:return False
    options={"num_ctx":CONTEXT_SIZE}
    if cpu_required(model):options["num_gpu"]=0
    payload={**options_for(model,options),"prompt":"","stream":False,"keep_alive":KEEP_ALIVE}
    req=urllib.request.Request(base+"/api/generate",data=json.dumps(payload).encode("utf-8"),headers={"Content-Type":"application/json"})
    with opener.open(req,timeout=60) as r:result=json.load(r)
    return bool(result.get("done")) and not result.get("error")
