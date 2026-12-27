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


class VoiceBackend:
    def __init__(self):
        self._lock=threading.Lock()
        self._process=None
        self._generation=0

    def cancel(self):
        with self._lock:
            self._generation+=1
            p=self._process
            if p is not None and p.poll() is None:
                try:p.terminate()
                except OSError:pass

    def call(self,kind,text="",cancelled=lambda:False,timeout=30):
        command=helper_command()
        with self._lock:
            if cancelled():raise VoiceCancelled()
            if self._process is not None:
                raise RuntimeError("本地语音设备正忙")
            generation=self._generation
            p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self._process=p
        try:
            payload=json.dumps({"kind":kind,"text":text},ensure_ascii=False).encode("utf-8")
            try:stdout,_=p.communicate(input=payload,timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill();p.communicate()
                raise RuntimeError("本地语音处理超时")
            with self._lock:
                if generation!=self._generation or cancelled():raise VoiceCancelled()
            if p.returncode:
                raise RuntimeError("本地语音引擎未正常结束")
            try:result=json.loads(stdout.decode("utf-8-sig").strip())
            except (UnicodeError,ValueError):raise RuntimeError("本地语音引擎返回了无效结果")
            if not result.get("ok"):raise RuntimeError(str(result.get("error","语音处理失败"))[:250])
            return result
        finally:
            with self._lock:
                if self._process is p:self._process=None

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
    """Low confidence never executes an operation; editable transcript first."""
    text=normalize_spoken(result.get("text",""))
    if not text:return "empty",text
    conf=float(result.get("confidence",0))
    if text in ("停止语音","关闭语音模式","退出语音模式","停止任务"):
        return ("stop" if conf>=0.30 else "review"),text
    if route(text)=="action":
        threshold=0.50 if result.get("grammar")=="command" else 0.60
        return ("submit" if conf>=threshold else "review"),text
    return ("submit" if conf>=0.38 else "review"),text