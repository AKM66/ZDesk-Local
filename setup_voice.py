"""Explicit opt-in installation of tested local neural speech assets (Windows x64)."""
import hashlib,subprocess,sys,tarfile,time,urllib.request
from pathlib import Path
import voice_local
import file_permissions as permissions
import os

ROOT=Path(__file__).resolve().parent/"voice-runtime"
BASE="https://github.com/k2-fsa/sherpa-onnx/releases/download"
ASSETS=[
 ("tts-models","kokoro-int8-multi-lang-v1_1.tar.bz2","6ea79a9e7384721688b715d0fd4075a057559ca98e82b17760ead993918c777c"),
 ("asr-models","sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2","7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"),
 ("asr-models","silero_vad.onnx","9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
]
PACKAGES=["sherpa-onnx==1.13.8","sherpa-onnx-core==1.13.8","sounddevice==0.5.6","numpy==2.5.5","cffi==2.1.1","pycparser==3.12"]

def digest(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def download(group,name,sha):
    path=ROOT/name
    if path.exists() and digest(path)==sha:return path
    if path.exists():raise RuntimeError(f"Existing archive hash mismatch: {name}; remove or relocate it manually.")
    temp=ROOT/(name+".part")
    permissions.require_internal(path);permissions.require_internal(temp)
    for attempt in range(3):
        try:
            print("Downloading:",name,flush=True)
            req=urllib.request.Request(f"{BASE}/{group}/{name}",headers={"User-Agent":"ZDesk-Local optional voice setup"})
            with urllib.request.urlopen(req,timeout=30) as response,temp.open("wb") as out:
                while block:=response.read(1024*1024):out.write(block)
            if digest(temp)!=sha:raise RuntimeError("SHA-256 mismatch")
            temp.replace(path);return path
        except (OSError,RuntimeError):
            if attempt==2:raise
            time.sleep(2)

def main():
    if sys.platform!="win32" or sys.version_info[:2]!=(3,12) or sys.maxsize<=2**32:
        raise RuntimeError("Use Windows x64 Python 3.12 for optional voice setup.")
    print("Optional offline speech setup: about 350 MB downloads; extra local disk space required.")
    print("The models run locally. No microphone is opened for installation or validation.")
    if input("Install offline voice models? [y/N] ").strip().lower() not in ("y","yes"):
        print("Cancelled. Windows local voice remains available.");return
    permissions.enable_runtime()
    permissions.require_internal(ROOT)
    ROOT.mkdir(parents=True,exist_ok=True)
    py=ROOT/"venv"/"Scripts"/"python.exe"
    if not py.exists():subprocess.run([sys.executable,"-m","venv",str(ROOT/"venv")],check=True)
    subprocess.run([str(py),"-m","pip","install","--isolated","--cache-dir",str(permissions.STATE/"pip-cache"),"--disable-pip-version-check","--only-binary=:all:","--index-url","https://pypi.org/simple",*PACKAGES],check=True)
    for group,name,sha in ASSETS:
        path=download(group,name,sha)
        if name.endswith(".tar.bz2"):
            with tarfile.open(path) as archive:
                archive.extractall(ROOT,filter="data")
    result=voice_local.validate_neural()
    print("Verified local neural speech:",result["text"],"samples:",result["samples"])
    print("Restart ZDesk to use SenseVoice and Kokoro. Windows voice is retained as fallback.")

if __name__=="__main__":
    try:main()
    except Exception as exc:
        print("Voice setup not completed:",exc)
        sys.exit(1)
