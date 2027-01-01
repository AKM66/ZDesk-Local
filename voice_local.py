"""Local-only Windows Chinese speech. No audio recording files or cloud APIs."""
import file_permissions as permissions
import ptt_local
import array
import base64
import json
import os
import queue
import re
import subprocess
import threading
import time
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
    permissions.require_internal(marker);permissions.require_internal(temporary)
    temporary.write_text(json.dumps({"schema":NEURAL_SCHEMA,"validated":True,"files":signature},
                                    ensure_ascii=False),encoding="utf-8")
    temporary.replace(marker)
    return result


def _worker_handle(pid):
    """Pin the real Windows child identity, not a reusable PID."""
    if os.name!="nt":return None
    import ctypes
    from ctypes import wintypes as wt
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=(wt.DWORD,wt.BOOL,wt.DWORD)
    k.OpenProcess.restype=wt.HANDLE
    handle=k.OpenProcess(0x00100001,False,pid) # SYNCHRONIZE | PROCESS_TERMINATE
    if not handle:raise OSError("无法确认本地语音工作进程")
    return handle


def _terminate_worker_handle(handle):
    if handle is None:return
    import ctypes
    from ctypes import wintypes as wt
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.TerminateProcess.argtypes=(wt.HANDLE,wt.UINT)
    k.TerminateProcess.restype=wt.BOOL
    k.TerminateProcess(handle,1)


def _close_worker_handle(handle):
    if handle is None:return True
    import ctypes
    from ctypes import wintypes as wt
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.WaitForSingleObject.argtypes=(wt.HANDLE,wt.DWORD)
    k.WaitForSingleObject.restype=wt.DWORD
    k.CloseHandle.argtypes=(wt.HANDLE,)
    k.CloseHandle.restype=wt.BOOL
    try:return k.WaitForSingleObject(handle,3000)==0
    finally:k.CloseHandle(handle)


class LatestPreview:
    """One pending snapshot maximum; UI receives only the current turn's text."""
    def __init__(self,decode,deliver,cancelled):
        self.decode=decode;self.deliver=deliver;self.cancelled=cancelled
        self.closed=threading.Event();self.abort=threading.Event();self.condition=threading.Condition()
        self.pending=None
        self.thread=threading.Thread(target=self._run,daemon=True,name="ZD-live-asr")
        self.thread.start()
    def offer(self,raw,rate):
        with self.condition:
            if self.closed.is_set() or self.cancelled():return
            self.pending=(raw,rate);self.condition.notify()
    def _run(self):
        last=""
        while True:
            with self.condition:
                while self.pending is None and not self.closed.is_set() and not self.cancelled():self.condition.wait(.1)
                if self.closed.is_set() or self.cancelled():return
                item=self.pending;self.pending=None
            try:
                text=self.decode(*item,lambda:self.abort.is_set() or self.cancelled())
                if text and text!=last and not self.closed.is_set() and not self.cancelled():
                    self.deliver(text);last=text
            except (OSError,RuntimeError,ValueError):pass
    def close(self):
        self.closed.set()
        with self.condition:self.pending=None;self.condition.notify_all()
        # A nearly finished preview may keep the warm model; otherwise cancel
        # it before final decoding so no stale partial can reach the next turn.
        self.thread.join(.6)
        if self.thread.is_alive():
            self.abort.set();self.thread.join(3)
        return not self.thread.is_alive()


class VoiceBackend:
    """Serial, killable half-duplex voice and an optional warm neural worker."""
    def __init__(self,idle_seconds=120,*,prefer_physical=False,zero_volume_ptt=False):
        self._prefer_physical=bool(prefer_physical)
        self._zero_volume_ptt=bool(zero_volume_ptt)
        # PTT preview cancellation checks can reenter the state lock from
        # _check while a neural request owns it. Keep _serial non-reentrant.
        self._lock=threading.RLock()
        self._serial=threading.Lock()
        self._process=None  # currently active native or neural child
        self._generation=0
        self._failed_neural=set()
        self._disposed=False
        self._neural=None
        self._inbox=None
        self._reader=None
        self._neural_kind=None
        self._worker_pid=None
        self._worker_handle=None
        self._idle_seconds=max(.05,float(idle_seconds))
        self._idle_timer=None
        self._request_id=0
        self._retired=[]
        self._retirement_failed=False
        self._listen_after=0.0
        self._audio_tail_seconds=.45

    @property
    def neural_pid(self):
        with self._lock:
            return self._worker_pid if self._neural is not None and self._neural.poll() is None else None

    @staticmethod
    def _read_lines(p,inbox):
        try:
            while True:
                line=p.stdout.readline(32769)
                if not isinstance(line,bytes) or not line or len(line)>32768 or not line.endswith(b"\n"):break
                # Only one request may be in flight; unexpected floods fail closed.
                try:inbox.put_nowait(line)
                except queue.Full:break
        except (OSError,ValueError,AttributeError):
            pass
        finally:
            try:inbox.put_nowait(None)
            except queue.Full:pass

    @staticmethod
    def _reap(p,reader,handle,ticket):
        exited=False
        try:
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:p.kill();p.wait(timeout=2)
                except (OSError,subprocess.TimeoutExpired):pass
            exited=p.poll() is not None
            if reader is not None:reader.join(timeout=1)
        except (OSError,AttributeError,RuntimeError):
            pass
        finally:
            if handle is not None:
                try:exited=_close_worker_handle(handle) and exited
                except OSError:exited=False
            # Only report completion after both the launcher and actual
            # interpreter are dead. This prevents capture while output is
            # still active in a Windows venv redirector's child.
            ticket["exited"]=exited
            ticket["done"].set()
            for pipe in (p.stdin,p.stdout,p.stderr):
                if pipe is not None:
                    try:pipe.close()
                    except (OSError,ValueError):pass

    def _wait_audio_release(self,kind,generation,cancelled,released=None):
        deadline=time.monotonic()+7
        while True:
            with self._lock:
                self._check(generation,cancelled)
                if released is not None and released.is_set():return False
                while self._retired and self._retired[0]["done"].is_set():
                    ticket=self._retired.pop(0)
                    if not ticket.get("exited"):self._retirement_failed=True
                    # The output tail may persist after the process is gone.
                    if ticket.get("audio"):
                        self._listen_after=max(self._listen_after,time.monotonic()+self._audio_tail_seconds)
                if self._retirement_failed:
                    raise RuntimeError("上次语音工作进程未确认退出，已停止重新打开音频设备")
                pending=bool(self._retired)
                tail=max(0,self._listen_after-time.monotonic()) if kind=="recognize" else 0
            if not pending and tail<=0:return True
            if time.monotonic()>=deadline:
                raise RuntimeError("等待上次语音释放设备超时，未重新打开音频")
            time.sleep(min(.04,tail) if not pending and tail else .04)

    def _clear_idle_locked(self):
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer=None

    def _drop_neural_locked(self,expected=None):
        p=self._neural
        if p is None or (expected is not None and p is not expected):return
        self._clear_idle_locked()
        reader,handle=self._reader,self._worker_handle
        had_playback=self._neural_kind=="speak"
        self._neural_kind=None
        self._neural=self._inbox=self._reader=None
        self._worker_pid=self._worker_handle=None
        if self._process is p:self._process=None
        # The child may be a Windows venv redirector. Terminate the pinned
        # interpreter too; an early-start watchdog also watches redirector death.
        if handle is not None:
            try:_terminate_worker_handle(handle)
            except OSError:pass
        if p.poll() is None:
            try:p.kill()
            except OSError:pass
        # Only a potentially playing worker needs the extra acoustic tail.
        ticket={"done":threading.Event(),"audio":had_playback,"exited":False}
        self._retired.append(ticket)
        threading.Thread(target=self._reap,args=(p,reader,handle,ticket),daemon=True).start()

    def _schedule_idle_locked(self,p):
        self._clear_idle_locked()
        def expire():
            with self._lock:
                if self._idle_timer is timer and self._process is None and self._neural is p:
                    if self._serial.locked():self._schedule_idle_locked(p)
                    else:self._drop_neural_locked(p)
        timer=threading.Timer(self._idle_seconds,expire)
        self._idle_timer=timer
        timer.daemon=True
        timer.start()

    def _cancel_locked(self):
        self._generation+=1
        p=self._process
        if p is not None and p is not self._neural and p.poll() is None:
            try:p.terminate()
            except OSError:pass
        self._drop_neural_locked()

    def cancel(self):
        """Interrupt current turn, discard warm worker, reusable afterwards."""
        with self._lock:self._cancel_locked()

    def stop(self):
        """End the voice session, including any cached process; can re-enable."""
        with self._lock:
            self._cancel_locked()
            self._failed_neural.clear()

    def finish_turn(self):
        """A successfully completed PTT turn may retain only idle models.

        No microphone/stream is owned by an idle worker. If capture, decode
        or playback is still in progress, fail closed exactly like stop().
        """
        with self._lock:
            if self._disposed or self._retirement_failed or self._process is not None or self._serial.locked():
                self._cancel_locked()
            else:
                self._generation+=1
                if self._neural is not None and self._neural.poll() is None:
                    self._schedule_idle_locked(self._neural)
            self._failed_neural.clear()

    def dispose(self):
        """Permanent shutdown, blocks any late UI callbacks from opening audio."""
        with self._lock:
            self._disposed=True
            self._cancel_locked()
            self._failed_neural.clear()

    def _check(self,generation,cancelled):
        if self._disposed or generation!=self._generation or cancelled():
            raise VoiceCancelled()

    def _run(self,command,kind,text,timeout,generation,cancelled):
        # Existing Windows System.Speech one-shot fallback.
        with self._lock:
            self._check(generation,cancelled)
            p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self._process=p
        try:
            payload=json.dumps({"kind":kind,"text":text},ensure_ascii=False).encode("utf-8")
            try:stdout,_=p.communicate(input=payload,timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill();p.communicate()
                with self._lock:self._check(generation,cancelled)
                raise RuntimeError("本地语音处理超时")
            with self._lock:self._check(generation,cancelled)
            if p.returncode:raise RuntimeError("本地语音引擎未正常结束")
            try:result=json.loads(stdout.decode("utf-8-sig").strip())
            except (UnicodeError,ValueError):raise RuntimeError("本地语音引擎返回了无效结果")
            if not isinstance(result,dict) or not result.get("ok"):
                raise RuntimeError(str(result.get("error","语音处理失败"))[:250] if isinstance(result,dict)
                                   else "本地语音引擎返回了无效结果")
            return result
        finally:
            with self._lock:
                if self._process is p:self._process=None

    def _start_locked(self,command):
        self._drop_neural_locked()
        args=[*command,"--persistent","--parent-pid",str(os.getpid())]
        p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        inbox=queue.Queue(maxsize=8)
        reader=threading.Thread(target=self._read_lines,args=(p,inbox),daemon=True)
        self._neural=p;self._inbox=inbox;self._reader=reader
        reader.start()
        return p,inbox

    def _next_message(self,p,inbox,deadline,generation,cancelled):
        while True:
            with self._lock:self._check(generation,cancelled)
            remaining=deadline-time.monotonic()
            if remaining<=0:raise RuntimeError("本地神经语音处理超时")
            try:line=inbox.get(timeout=min(.08,remaining))
            except queue.Empty:
                if p.poll() is not None:raise RuntimeError("本地神经语音工作进程已退出")
                continue
            with self._lock:self._check(generation,cancelled)
            if line is None:raise RuntimeError("本地神经语音工作进程已退出")
            try:obj=json.loads(line.decode("utf-8"))
            except (UnicodeError,ValueError):raise RuntimeError("本地神经语音协议无效")
            if not isinstance(obj,dict):raise RuntimeError("本地神经语音协议无效")
            return obj

    def _run_neural(self,command,kind,text,timeout,generation,cancelled,partial=None):
        with self._lock:
            self._check(generation,cancelled)
            self._clear_idle_locked()
            fresh=self._neural is None or self._neural.poll() is not None
            if fresh:p,inbox=self._start_locked(command)
            else:p,inbox=self._neural,self._inbox
            self._process=p
            self._neural_kind=kind
            self._request_id+=1
            request_id=self._request_id
        succeeded=False
        try:
            deadline=time.monotonic()+timeout
            if fresh:
                ready=self._next_message(p,inbox,min(deadline,time.monotonic()+8),generation,cancelled)
                pid=ready.get("worker_pid")
                if ready.get("event")!="ready" or ready.get("ok") is not True or type(pid) is not int or pid<=0:
                    raise RuntimeError("本地神经语音工作进程没有正确就绪")
                with self._lock:
                    self._check(generation,cancelled)
                    self._worker_pid=pid
                    if pid!=p.pid:self._worker_handle=_worker_handle(pid)
            payload=(json.dumps({"id":request_id,"kind":kind,"text":text},ensure_ascii=False)+"\n").encode("utf-8")
            if len(payload)>(720000 if kind in ("transcribe_pcm","preview_pcm") else 16384):raise RuntimeError("语音请求过长")
            # One bounded write and one response. All cancellations retire the
            # process; a late result from a previous process cannot be reused.
            p.stdin.write(payload);p.stdin.flush()
            while True:
                result=self._next_message(p,inbox,deadline,generation,cancelled)
                if result.get("id")!=request_id or result.get("worker_pid")!=self._worker_pid:
                    raise RuntimeError("本地神经语音请求编号不匹配")
                if result.get("event")!="partial":break
                preview=result.get("text")
                if partial and isinstance(preview,str) and preview.strip() and len(preview)<=1000:
                    partial(preview)

            if not result.get("ok"):raise RuntimeError(str(result.get("error","本地神经语音失败"))[:250])
            with self._lock:self._check(generation,cancelled)
            succeeded=True
            return result
        except (BrokenPipeError,OSError,ValueError):
            with self._lock:self._check(generation,cancelled)
            raise RuntimeError("本地神经语音连接已中断")
        finally:
            with self._lock:
                if self._process is p:self._process=None
                if self._neural is p:
                    if succeeded and generation==self._generation and not self._disposed:
                        self._neural_kind=None
                        self._schedule_idle_locked(p)
                    else:self._drop_neural_locked(p)

    def _input_selection(self):
        if not self._prefer_physical:return ptt_local.WAVE_MAPPER,"",""
        return ptt_local.selected_device()

    def _native_selected_input(self,kind,device,generation,cancelled,timeout):
        # Native SAPI's default-device method would reopen ToDesk/Steam.
        # Capture the explicitly selected physical microphone into RAM, then
        # feed the ordinary or wake grammar a bounded PCM buffer.
        released=threading.Event()
        timer=threading.Timer(5,released.set);timer.daemon=True
        def aborted():
            with self._lock:return self._disposed or generation!=self._generation or cancelled()
        try:pcm,status=ptt_local.capture_pcm(released,aborted,timer.start,device_id=device)
        finally:timer.cancel()
        with self._lock:self._check(generation,cancelled)
        if status!="speech" or not pcm or not has_pcm_activity(array.array("h",pcm)):
            return {"ok":True,"text":"","confidence":0,"grammar":"","listen_outcome":"silence"}
        data=base64.b64encode(pcm).decode("ascii")
        operation="transcribe_wake_pcm" if kind=="wake" else "transcribe_pcm"
        return self._run(helper_command(),operation,data,timeout,generation,cancelled)

    def call(self,kind,text="",cancelled=lambda:False,timeout=30,expected_generation=None,partial=None):
        with self._lock:
            generation=self._generation if expected_generation is None else expected_generation
            self._check(generation,cancelled)
        # A newly enabled mic may need to wait for the terminated prior turn.
        while not self._serial.acquire(timeout=.08):
            with self._lock:self._check(generation,cancelled)
        try:
            with self._lock:self._check(generation,cancelled)
            self._wait_audio_release(kind,generation,cancelled)
            device,name,default=self._input_selection() if kind in ("wake","recognize") else (ptt_local.WAVE_MAPPER,"","")
            # For the virtual-default case use the already validated neural
            # mic route for wake too. The App still requires the literal wake
            # prefix; arbitrary ambient speech never becomes a command.
            neural_kind="recognize" if kind=="wake" and device!=ptt_local.WAVE_MAPPER else kind
            command=neural_helper_command() if neural_kind!="wake" and kind not in self._failed_neural else None
            if command:
                try:
                    # Includes bounded endpoint timeout and cold model loading.
                    neural_timeout=max(timeout,35 if kind in ("recognize","transcribe_pcm") else 45)
                    if kind=="recognize" and partial:
                        result=self._run_neural(command,"recognize_live",text,neural_timeout,generation,cancelled,partial)
                    else:result=self._run_neural(command,neural_kind,text,neural_timeout,generation,cancelled)
                    result["backend"]="neural"
                    if neural_kind in ("recognize","transcribe_pcm"):
                        result["confidence"]=None
                        result["grammar"]="neural"
                    return result
                except VoiceCancelled:raise
                except (RuntimeError,OSError,ValueError):
                    with self._lock:
                        self._check(generation,cancelled)
                        self._failed_neural.add(kind)
                    if kind in ("selftest","speak"):
                        # Playback may already have started. Never replay a
                        # partial sentence automatically on another engine.
                        raise
                    self._wait_audio_release(kind,generation,cancelled)
            if kind=="selftest":raise RuntimeError("已验证的神经语音未就绪")
            if kind in ("recognize","wake") and device!=ptt_local.WAVE_MAPPER:
                result=self._native_selected_input(kind,device,generation,cancelled,timeout)
            else:result=self._run(helper_command(),kind,text,timeout,generation,cancelled)
            result["backend"]="windows"
            return result
        finally:
            if kind=="speak":
                with self._lock:
                    self._listen_after=max(self._listen_after,time.monotonic()+self._audio_tail_seconds)
            self._serial.release()

    def push_to_talk(self,released,cancelled=lambda:False,ready=lambda:None,diagnostic_metrics=None,partial=None):
        """Capture in RAM until release, then decode without reopening the mic."""
        with self._lock:
            generation=self._generation
            self._check(generation,cancelled)
        while not self._serial.acquire(timeout=.04):
            with self._lock:self._check(generation,cancelled)
            if released.is_set():return {"text":"","listen_outcome":"silence"}
        try:
            if not self._wait_audio_release("recognize",generation,cancelled,released):
                return {"text":"","listen_outcome":"silence","ptt":True}
            def aborted():
                with self._lock:return self._disposed or generation!=self._generation or cancelled()
            device,_,_=self._input_selection()
            selected={} if device==ptt_local.WAVE_MAPPER else {"device_id":device}
            from contextlib import nullcontext
            from voice_volume_guard import VolumeLease
            scope=VolumeLease(lambda:released.is_set() or aborted()) if self._zero_volume_ptt else nullcontext()
            stream=None
            try:
                with scope as lease:
                    if diagnostic_metrics is not None and lease is not None:
                        receipt=lease.receipt or {}
                        diagnostic_metrics["volume_zero_verified"]=bool(receipt.get("ok") and receipt.get("event")=="ready")
                    if diagnostic_metrics is None and partial:
                        command=neural_helper_command()
                        def decode(raw,rate,stop):
                            if not command or stop():return ""
                            pcm=ptt_local.pcm_to_16k(raw,rate)
                            if not has_pcm_activity(array.array("h",pcm)):return ""
                            encoded=base64.b64encode(pcm).decode("ascii")
                            result=self._run_neural(command,"preview_pcm",encoded,12,generation,stop)
                            return str(result.get("text","")).strip()
                        if command:
                            stream=LatestPreview(decode,partial,aborted)
                            pcm,status=ptt_local.capture_pcm_live(released,aborted,ready,device_id=device,snapshot=stream.offer)
                        else:pcm,status=ptt_local.capture_pcm(released,aborted,ready,**selected)
                    elif diagnostic_metrics is None:
                        pcm,status=ptt_local.capture_pcm(released,aborted,ready,**selected)
                    else:
                        pcm,status=ptt_local.capture_pcm(released,aborted,ready,diagnostic_metrics,**selected)
            finally:
                if diagnostic_metrics is not None and isinstance(scope,VolumeLease):
                    receipt=scope.receipt or {}
                    diagnostic_metrics["volume_restore_status"]="已恢复" if receipt.get("restored") else "未改变" if receipt.get("event")=="restored" and not receipt.get("changed") else "尊重真人调整" if receipt.get("user_changed") else "未核验"
                if stream is not None and not stream.close():self.cancel();raise RuntimeError("实时转写超时，已停止本次语音，请重试。")
                initial=getattr(scope,"ready_receipt",None)
                if isinstance(initial,dict) and initial.get("changed"):
                    last=getattr(scope,"receipt",None) or {}
                    if last.get("event")!="restored" or not (last.get("restored") or last.get("user_changed")):
                        raise RuntimeError("录音结束，但系统音量恢复未核验，请检查 Windows 音量。")
            with self._lock:self._check(generation,cancelled)
        finally:self._serial.release()
        if status!="speech" or not pcm:return {"text":"","listen_outcome":status}
        if not isinstance(pcm,bytes) or len(pcm)>ptt_local.MAX_BYTES or len(pcm)%2:
            return {"text":"","listen_outcome":"unclear","ptt":True}
        samples=array.array("h",pcm)
        if diagnostic_metrics is not None and samples:
            # Numeric level only: no samples/transcript are saved in logs.
            diagnostic_metrics["signal_peak_percent"]=round(100*max(abs(x) for x in samples)/32768,2)
            diagnostic_metrics["signal_rms_percent"]=round(100*(sum(x*x for x in samples)/len(samples))**.5/32768,2)
        if not has_pcm_activity(samples):
            return {"text":"","listen_outcome":"silence","ptt":True}
        encoded=base64.b64encode(pcm).decode("ascii")
        # The generation belongs to the captured buffer; a cancel between
        # releasing the device and obtaining the decode lock must discard it.
        decode_started=time.perf_counter()
        try:result=self.call("transcribe_pcm",encoded,cancelled,timeout=35,expected_generation=generation)
        finally:
            if diagnostic_metrics is not None:
                diagnostic_metrics["decode_ms"]=round((time.perf_counter()-decode_started)*1000,1)
        with self._lock:self._check(generation,cancelled)
        result["captured_seconds"]=len(samples)/ptt_local.RATE
        result.setdefault("speech_seconds",result["captured_seconds"])
        result["ptt"]=True
        if not result.get("text") and not result.get("listen_outcome"):
            result["listen_outcome"]="unclear"
        return result
    def ptt_selfcheck(self,released,cancelled=lambda:False,ready=lambda:None):
        """Explicitly armed PTT diagnostic: return transcription + evidence only.

        Does not call the command router, speak, upload, or store audio.
        The caller must exclusively arm this for an explicit user selfcheck.
        """
        with self._lock:
            generation=self._generation
            self._check(generation,cancelled)
        started=time.perf_counter()
        metrics={"device_opened":False,"capture_started":False,"device_closed":False}
        try:
            result=self.push_to_talk(released,cancelled,ready,diagnostic_metrics=metrics)
            with self._lock:self._check(generation,cancelled)
        except VoiceCancelled:raise
        except (RuntimeError,OSError,ValueError) as exc:
            with self._lock:self._check(generation,cancelled)
            # A failed diagnostic must never leave an active/warm voice worker.
            self.stop()
            result={"text":"","listen_outcome":"error","error":str(exc)[:240]}
        ended=time.perf_counter()
        released_at=metrics.pop("_release_observed_at",None)
        if released_at is not None:metrics["release_to_result_ms"]=round((ended-released_at)*1000,1)
        metrics["total_ms"]=round((ended-started)*1000,1)
        result.update(metrics)
        result["selfcheck"]=True
        result["text"]=str(result.get("text",""))[:2000]
        return result

    def recognize(self,cancelled=lambda:False,partial=None):
        return self.call("recognize",cancelled=cancelled,timeout=25,partial=partial)
    def speak(self,text,cancelled=lambda:False):
        return self.call("speak",speech_text(text),cancelled,timeout=90)
    def probe(self):return self.call("probe")
    def neural_selftest(self,cancelled=lambda:False):
        """Memory-only real engine roundtrip, never native microphone/playback."""
        return self.call("selftest",cancelled=cancelled,timeout=45)


def is_selfcheck_request(text):
    """Only an explicit standalone diagnostic request arms one PTT check."""
    return isinstance(text,str) and bool(re.fullmatch(r"语音自检[。！.!]?",text.strip()))


def voice_device_status():
    """Read-only device capability report; no microphone stream is opened."""
    try:return ptt_local.device_status()
    except (OSError,RuntimeError,ValueError,AttributeError) as exc:
        return {"device_test":"not_recorded","error":str(exc)[:200]}


def format_device_status(result):
    if result.get("error"):
        return "语音设备能力查询失败："+str(result["error"])+"。未打开麦克风。"
    count=result.get("device_count")
    rates=result.get("query_rates") or []
    text=("录音设备数量："+str(count) if type(count) is int else "录音设备数量未知")
    if result.get("default_endpoint"):text+="；Windows 默认："+str(result["default_endpoint"])
    elif result.get("default_mapper"):text+="；默认映射器："+str(result["default_mapper"])
    if result.get("selected_device"):text+="；ZD 实际选择："+str(result["selected_device"])
    if result.get("selection_error"):text+="；选设备："+str(result["selection_error"])
    text+="；格式能力："+(" / ".join(str(x) for x in rates)+" Hz" if rates else "未确认支持目标格式")
    return text+"。仅能力查询，未打开录音流，不能证明有声音。"


def format_selfcheck(result):
    """Human-readable evidence, deliberately not a command or chat prompt."""
    outcome=result.get("listen_outcome","unclear")
    status={"speech":"已转写","silence":"未检测到有效语音","unclear":"未听清",
            "too_long":"录音过长，未提交识别","error":"自检失败"}.get(outcome,"未完成")
    lines=["语音自检："+status+"（仅展示结果，不执行命令）"]
    if result.get("text"):lines.append("转写："+str(result["text"])[:2000])
    if not result.get("device_opened"):
        lines.append("设备：未成功打开；如提前松开则属正常。")
    else:
        state="已开始录音" if result.get("capture_started") else "未开始录音"
        state+="，已确认关闭" if result.get("device_closed") else "，未确认关闭"
        if result.get("device_name"):state+="；"+str(result["device_name"])[:64]
        if result.get("source_rate"):state+="；"+str(result["source_rate"])+" Hz"
        lines.append("设备："+state)
    def measurement(key,label,divisor,unit):
        value=result.get(key)
        if type(value) in (int,float) and 0<=value<10**9:
            lines.append(f"{label}：{value/divisor:.3f} {unit}")
    measurement("capture_seconds","实际采样时长",1,"秒")
    measurement("signal_peak_percent","麦克风峰值电平",1,"%")
    measurement("signal_rms_percent","麦克风平均电平",1,"%")
    measurement("speech_seconds","识别器估计语音长度" if result.get("backend")=="neural" else "提交识别的音频长度",1,"秒")
    measurement("open_ms","设备打开耗时",1000,"秒")
    measurement("decode_ms","识别耗时（含本地模型启动）",1000,"秒")
    measurement("release_to_result_ms","松开至返回耗时",1000,"秒")
    measurement("total_ms","按住至返回总耗时",1000,"秒")
    backend=result.get("backend")
    if backend:lines.append("识别引擎："+("SenseVoice 本地" if backend=="neural" else "Windows 本地备用识别" if backend=="windows" else str(backend)[:40]))
    if "volume_zero_verified" in result:lines.append("录音期间系统音量归零："+("已核验" if result["volume_zero_verified"] else "未核验"))
    if result.get("volume_restore_status"):lines.append("系统音量："+str(result["volume_restore_status"]))
    if result.get("error"):lines.append("错误："+str(result["error"])[:240])
    lines.append("音频仅内存处理，未保存录音或上传。")
    return "\n".join(lines)


def has_pcm_activity(samples):
    """Reject silence/impulses without losing a short phrase in a long hold."""
    if len(samples)<ptt_local.RATE//8:return False
    active=0
    window=ptt_local.RATE//50
    for i in range(0,len(samples)-window+1,window):
        chunk=samples[i:i+window]
        if sum(x*x for x in chunk)>=window*65*65:
            active+=1
            if active>=3:return True
    return False


def speech_text(text):
    """Do not read markdown formatting, lengthy code blocks, or raw links aloud."""
    value=re.sub(r"\x60{3}[\s\S]*?\x60{3}","（代码见文字记录）",str(text))
    value=re.sub(r"https?://[^\s]+","链接见文字记录",value)
    value=re.sub(r"[*_#\x60]+","",value)
    value=re.sub(r"\s+"," ",value).strip()
    return value[:800]+("。完整内容请看对话记录。" if len(value)>800 else "")


def wake_tail(text):
    """None means no wake phrase. An empty tail arms one follow-up utterance."""
    match=re.match(r"^\s*(?:hi|hey|嗨|嘿|嗨呀|海)[\s,，。！!、：:]*高[\s,，]*高[\s,，。！!、：:？?]*(.*)$",
                   str(text or ""),re.I|re.S)
    return match[1].strip() if match else None


def normalize_spoken(text):
    value=str(text).strip().strip("。！!？?")
    value=re.sub(r"^打开(?:迪普西克|迪普赛克|深度求索)(?:网页|网页版)?$","打开DeepSeek网页版",value)
    m=re.fullmatch(r"(打开(?:记事本|notepad)|请打开记事本|帮我打开记事本)[，,]?\s*(?:然后|接着|并|再)\s*输入[：:]?\s*(.{1,300})",value,re.I)
    if m and not re.search(r"[“”\"'‘’「」]|然后|接着|并点击|并发送|并删除",m.group(2)):
        value=m.group(1)+"，并输入“"+m.group(2)+"”"
    return value


def ptt_safe_action(text):
    """Deliberately held voice can submit typed, reversible local operations.
    Reuse the same parsers as the text router; never grant a general tool bypass.
    """
    import task_local as tasks
    import system_basics_local as basics
    import general_local as general
    cmd=tasks.command_text(text)
    if not cmd or tasks.needs_review(cmd) or tasks.read_only_question(cmd):return False
    if basics.status_request(cmd) or basics.settings_request(cmd) or tasks.safe_window_request(cmd):
        # A setting page may be opened, not modified.
        return True
    setting=basics.setting_request(cmd)
    if setting:
        category,kind,*args=setting
        if kind=="read":return True
        if category=="audio":
            amount=args[0]
            return kind=="mute" or (kind=="delta" and abs(amount)<=20) or (kind=="set" and 0<=amount<=70)
        if category=="brightness":
            amount=args[0]
            return (kind=="delta" and abs(amount)<=20) or (kind=="set" and 5<=amount<=100)
        # Explicit, bounded normal timer changes only; disabling or extremely
        # short idle timers may require review rather than unintended sleep.
        if category=="power":return kind=="set" and 60<=args[-1]<=86400
        return False
    media=general.compile_goal(cmd)
    if media and media.kind=="media_control":
        detail=media.detail
        # Only pause and limited volume adjustment: no autoplay, search or
        # skip here. A large absolute volume requires a deliberate text review.
        if detail=="pause" or detail in ("delta:10","delta:-10"):return True
        if detail.startswith("volume:"):
            value=detail.partition(":")[2]
            return value.isdecimal() and 0<=int(value)<=70
        return False
    direct=tasks.direct_request(cmd)
    if not direct:return False
    if direct["kind"] in ("open_builtin","open_known_folder","open_folder","open_browser"):
        return True
    if direct["kind"]=="open_installed":
        # Known aliases only. Unknown app names still get normal text review.
        name=tasks.normalize_app(direct.get("name",""))
        aliases={tasks.normalize_app(x) for x in tasks.APP_ALIASES}
        aliases.update(tasks.normalize_app(x) for names in tasks.APP_ALIASES.values() for x in names)
        return name in aliases
    return False


def decision(result,route):
    """Uncalibrated neural transcripts never auto-run sensitive operations."""
    if result.get("selfcheck") or result.get("listen_outcome") in ("too_long","silence","unclear","error"):
        return "empty",""
    text=normalize_spoken(result.get("text",""))
    if not text:return "empty",text
    stop=text in ("停止语音","关闭语音模式","退出语音模式","停止任务")
    if result.get("grammar")=="neural" or result.get("backend")=="neural":
        if stop:return "stop",text
        # A single syllable can be assigned the wrong language by the
        # multilingual ASR. Keep natural Chinese interjections, but don't
        # feed an ambiguous isolated glyph/Latin token into chat unnoticed.
        try:seconds=float(result.get("speech_seconds",0.0))
        except (ValueError,TypeError):seconds=0
        if 0<seconds<1 and (re.fullmatch(r"[a-zA-Z]+",text) or (
                len(text)==1 and text not in "好嗯行对是喂不否哦")):
            return "review",text
        intent=route(text)
        if intent=="action":
            # Very narrow set of reversible, no-data/no-network actions.
            # Everything else shows the recognized phrase for confirmation.
            low_risk=re.fullmatch(r"(?:请|帮我)?打开(?:计算器|记事本)",text)
            return ("submit" if low_risk or (result.get("ptt") is True and ptt_safe_action(text)) else "review"),text
        if re.match(r"^(?:请)?(?:记住|忘记|清除)",text):
            return "review",text
        return "submit",text
    try:conf=float(result.get("confidence",0) or 0)
    except (ValueError,TypeError):conf=0
    if stop:
        return ("stop" if conf>=0.30 else "review"),text
    if result.get("ptt"):
        return "review",text
    if route(text)=="action":
        threshold=0.50 if result.get("grammar")=="command" else 0.60
        return ("submit" if conf>=threshold else "review"),text
    return ("submit" if conf>=0.38 else "review"),text


if __name__=="__main__" and sys.argv[1:]==["--validate-neural"]:
    print(json.dumps(validate_neural(),ensure_ascii=False))
