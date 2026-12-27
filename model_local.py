"""Local-only, explicitly tested model profiles. No network downloads on startup."""
import file_permissions as permissions
import json
from pathlib import Path
import sys
import urllib.request
import ctypes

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
