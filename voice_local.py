"""Local-only Windows Chinese speech. No audio recording files or cloud APIs."""
import base64
import json
import re
import subprocess
import threading
from pathlib import Path
import sys


class VoiceCancelled(RuntimeError):
    pass


def helper_command():
    here=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent))
    path=here/"voice_probe.ps1"
    if not path.is_file():
        raise RuntimeError("缺少本地语音辅助脚本")
    script=path.read_text(encoding="utf-8-sig")
    return ["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]


NEURAL_ASR="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
NEURAL_TTS="kokoro-int8-multi-lang-v1_1"
NEURAL_MARKER="validation.json"
NEURAL_SCHEMA=1


def neural_runtime():
    # A packaged controller still calls the optional local Python 3.12 worker.
    base=Path(sys.executable).resolve().parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent
    return base/"voice-runtime"


def neural_signature(root):
    """Only the pinned local model layout can become available."""
    required=(
        "venv/Scripts/python.exe",NEURAL_ASR+"/model.int8.onnx",NEURAL_ASR+"/tokens.txt",
        "silero_vad.onnx",NEURAL_TTS+"/model.int8.onnx",NEURAL_TTS+"/voices.bin",
        NEURAL_TTS+"/tokens.txt",NEURAL_TTS+"/lexicon-us-en.txt",NEURAL_TTS+"/lexicon-zh.txt",
        NEURAL_TTS+"/date-zh.fst",NEURAL_TTS+"/number-zh.fst",NEURAL_TTS+"/phone-zh.fst",
    )
    try:
        signature={name:(root/name).stat().st_size for name in required}
        if not all(signature.values()) or not (root/NEURAL_TTS/"espeak-ng-data").is_dir():
            return None
        return signature
    except OSError:
        return None


def neural_helper_command(require_validated=True):
    root=neural_runtime()
    here=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent))
    worker=here/"voice_neural_worker.py"
    signature=neural_signature(root)
    if not worker.is_file() or signature is None:
        return None
    if require_validated:
        try:
            marker=json.loads((root/NEURAL_MARKER).read_text(encoding="utf-8"))
            if (marker.get("schema")!=NEURAL_SCHEMA or marker.get("validated") is not True
                    or marker.get("files")!=signature):
                return None
        except (ValueError,OSError,AttributeError,TypeError):
            return None
    return [str(root/"venv"/"Scripts"/"python.exe"),"-I","-B",str(worker),"--runtime-root",str(root)]


def validate_neural():
    """Explicitly validate an installed model pair without microphone or speaker.

    A marker enables the optional backend only after the real memory-only
    TTS/VAD/ASR roundtrip has returned the expected phrase.
    """
    command=neural_helper_command(require_validated=False)
    if not command:
        raise RuntimeError("本地神经语音运行库或模型不完整")
    root=neural_runtime()
    signature=neural_signature(root)
    run=subprocess.run(command,input=b'{"kind":"selftest"}',stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE,timeout=45,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    result=json.loads(run.stdout.decode("utf-8-sig").strip())
    clean=lambda value:re.sub(r"[\s，。！？,.!?]","",str(value))
    if (run.returncode or not result.get("ok") or result.get("confidence") is not None
            or clean(result.get("text",""))!="你好请打开计算器"
            or result.get("speech_segments",0)<1 or result.get("samples",0)<1
            or signature!=neural_signature(root)):
        raise RuntimeError("神经语音回环未通过，保持 Windows 本地语音备用方案")
    marker=root/NEURAL_MARKER
    temporary=marker.with_suffix(".tmp")
    temporary.write_text(json.dumps({"schema":NEURAL_SCHEMA,"validated":True,"files":signature},
                                    ensure_ascii=False),encoding="utf-8")
    temporary.replace(marker)
    return result


class VoiceBackend:
    def __init__(self):
        self._lock=threading.Lock()
        self._serial=threading.Lock()
        self._process=None
        self._generation=0
        self._failed_neural=set()

    def cancel(self):
        with self._lock:
            self._generation+=1
            p=self._process
            if p is not None and p.poll() is None:
                try:p.terminate()
                except OSError:pass

    def _check(self,generation,cancelled):
        if generation!=self._generation or cancelled():
            raise VoiceCancelled()

    def _run(self,command,kind,text,timeout,generation,cancelled):
        with self._lock:
            self._check(generation,cancelled)
            p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self._process=p
        try:
            payload=json.dumps({"kind":kind,"text":text},ensure_ascii=False).encode("utf-8")
            try:
                stdout,_=p.communicate(input=payload,timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill();p.communicate()
                with self._lock:self._check(generation,cancelled)
                raise RuntimeError("本地语音处理超时")
            with self._lock:self._check(generation,cancelled)
            if p.returncode:
                raise RuntimeError("本地语音引擎未正常结束")
            try:result=json.loads(stdout.decode("utf-8-sig").strip())
            except (UnicodeError,ValueError):
                raise RuntimeError("本地语音引擎返回了无效结果")
            if not isinstance(result,dict) or not result.get("ok"):
                raise RuntimeError(str(result.get("error","语音处理失败"))[:250] if isinstance(result,dict)
                                   else "本地语音引擎返回了无效结果")
            return result
        finally:
            with self._lock:
                if self._process is p:self._process=None

    def call(self,kind,text="",cancelled=lambda:False,timeout=30):
        with self._lock:
            generation=self._generation
            self._check(generation,cancelled)
        # A freshly enabled mic may have to wait briefly for the terminated
        # previous turn to release its device. Never start two turns in parallel.
        while not self._serial.acquire(timeout=.10):
            with self._lock:self._check(generation,cancelled)
        try:
            with self._lock:self._check(generation,cancelled)
            command=neural_helper_command() if kind not in self._failed_neural else None
            if command:
                try:
                    # Includes bounded 17 sec endpoint timeout and model loading.
                    neural_timeout=max(timeout,35 if kind=="recognize" else 45)
                    result=self._run(command,kind,text,neural_timeout,generation,cancelled)
                    result["backend"]="neural"
                    if kind=="recognize":
                        # SenseVoice does not expose calibrated transcription confidence.
                        result["confidence"]=None
                        result["grammar"]="neural"
                    return result
                except VoiceCancelled:raise
                except (RuntimeError,OSError,ValueError):
                    with self._lock:self._check(generation,cancelled)
                    self._failed_neural.add(kind)
            result=self._run(helper_command(),kind,text,timeout,generation,cancelled)
            result["backend"]="windows"
            return result
        finally:self._serial.release()

    def recognize(self,cancelled=lambda:False):
        return self.call("recognize",cancelled=cancelled,timeout=25)
    def speak(self,text,cancelled=lambda:False):
        return self.call("speak",speech_text(text),cancelled,timeout=90)
    def probe(self):return self.call("probe")


def speech_text(text):
    """Do not read markdown formatting, lengthy code blocks, or raw links aloud."""
    value=re.sub(r"\x60{3}[\s\S]*?\x60{3}","（代码见文字记录）",str(text))
    value=re.sub(r"https?://[^\s]+","链接见文字记录",value)
    value=re.sub(r"[*_#\x60]+","",value)
    value=re.sub(r"\s+"," ",value).strip()
    return value[:800]+("。完整内容请看对话记录。" if len(value)>800 else "")


def normalize_spoken(text):
    value=str(text).strip().strip("。！!？?")
    value=re.sub(r"^打开(?:迪普西克|迪普赛克|深度求索)(?:网页|网页版)?$","打开DeepSeek网页版",value)
    m=re.fullmatch(r"(打开(?:记事本|notepad)|请打开记事本|帮我打开记事本)[，,]?\s*(?:然后|接着|并|再)\s*输入[：:]?\s*(.{1,300})",value,re.I)
    if m and not re.search(r"[“”\"'‘’「」]|然后|接着|并点击|并发送|并删除",m.group(2)):
        value=m.group(1)+"，并输入“"+m.group(2)+"”"
    return value


def decision(result,route):
    """Uncalibrated neural transcripts never auto-run sensitive operations."""
    text=normalize_spoken(result.get("text",""))
    if not text:return "empty",text
    stop=text in ("停止语音","关闭语音模式","退出语音模式","停止任务")
    if result.get("grammar")=="neural" or result.get("backend")=="neural":
        if stop:return "stop",text
        intent=route(text)
        if intent=="action":
            # Very narrow set of reversible, no-data/no-network actions.
            # Everything else shows the recognized phrase for confirmation.
            low_risk=re.fullmatch(r"(?:请|帮我)?打开(?:计算器|记事本)",text)
            return ("submit" if low_risk else "review"),text
        if re.match(r"^(?:请)?(?:记住|忘记|清除)",text):
            return "review",text
        return "submit",text
    try:conf=float(result.get("confidence",0) or 0)
    except (ValueError,TypeError):conf=0
    if stop:
        return ("stop" if conf>=0.30 else "review"),text
    if route(text)=="action":
        threshold=0.50 if result.get("grammar")=="command" else 0.60
        return ("submit" if conf>=threshold else "review"),text
    return ("submit" if conf>=0.38 else "review"),text


if __name__=="__main__" and sys.argv[1:]==["--validate-neural"]:
    print(json.dumps(validate_neural(),ensure_ascii=False))
