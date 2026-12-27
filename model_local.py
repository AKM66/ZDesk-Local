"""Local-only, explicitly tested model profiles. No network downloads on startup."""
import json
from pathlib import Path
import sys
import urllib.request

BASELINE = "qwen2.5vl:3b"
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
    payload={"model":model,"options":dict(options)}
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
    path=Path(path);temp=path.with_suffix(".tmp")
    if cpu_models is None:cpu_models=[m for m in {text,vision} if cpu_required(m,path)]
    temp.write_text(json.dumps({"text_model":text,"vision_model":vision,"cpu_models":[m for m in cpu_models if m in CANDIDATES]},ensure_ascii=False),encoding="utf-8")
    temp.replace(path)
