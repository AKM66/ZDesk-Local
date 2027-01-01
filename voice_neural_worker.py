"""Isolated, offline speech worker: newline JSON requests and responses.

Persistent mode caches only model instances, never microphone data or transcripts.
One-shot mode remains for setup validation. The worker exits when its parent dies.

Audio remains in RAM. Recognize opens a microphone only for its bounded turn;
speak has no input stream. The caller can terminate this entire process at once.
The selftest operation uses synthesized speech, never an audio device.
"""
import argparse
import base64
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

ASR_NAME="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
TTS_NAME="kokoro-int8-multi-lang-v1_1"
RATE=16000
WINDOW=512
SPEAKER_ID=3  # Kokoro Chinese female zf_001, not a voice clone.


def asr_model(root):
    import sherpa_onnx as so
    path=root/ASR_NAME
    return so.OfflineRecognizer.from_sense_voice(
        model=str(path/"model.int8.onnx"),tokens=str(path/"tokens.txt"),
        language="auto",use_itn=True,num_threads=2,provider="cpu",debug=False)


def tts_model(root,num_threads=2):
    import sherpa_onnx as so
    path=root/TTS_NAME
    config=so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=str(path/"model.int8.onnx"),voices=str(path/"voices.bin"),
                tokens=str(path/"tokens.txt"),data_dir=str(path/"espeak-ng-data"),
                dict_dir=str(path/"dict"),
                lexicon=",".join(str(path/x) for x in ("lexicon-us-en.txt","lexicon-zh.txt"))),
            num_threads=num_threads,debug=False,provider="cpu"),
        rule_fsts=",".join(str(path/x) for x in ("date-zh.fst","number-zh.fst","phone-zh.fst")),
        max_num_sentences=1)
    if not config.validate():
        raise RuntimeError("Kokoro configuration invalid")
    return so.OfflineTts(config)


def vad_model(root):
    import sherpa_onnx as so
    config=so.VadModelConfig(
        silero_vad=so.SileroVadModelConfig(
            model=str(root/"silero_vad.onnx"),threshold=.5,
            min_silence_duration=.55,min_speech_duration=.16,
            window_size=WINDOW,max_speech_duration=18),
        sample_rate=RATE,num_threads=1,provider="cpu",debug=False)
    return so.VoiceActivityDetector(config,buffer_size_in_seconds=25)


class Runtime:
    """Create each model only on first use; all inference remains serial."""
    def __init__(self,root):
        self.root=root
        self._asr=None
        self._tts=None
        self._vad=None
        self.loads={"asr":0,"tts":0,"vad":0}

    def asr(self):
        if self._asr is None:
            self._asr=asr_model(self.root);self.loads["asr"]+=1
        return self._asr

    def tts(self):
        if self._tts is None:
            self._tts=tts_model(self.root);self.loads["tts"]+=1
        return self._tts

    def vad(self):
        if self._vad is None:
            self._vad=vad_model(self.root);self.loads["vad"]+=1
        self._vad.reset()
        return self._vad

    def reset_audio(self):
        if self._vad is not None:self._vad.reset()


def resample(samples,source_rate,target_rate=RATE,output_count=None):
    import numpy as np
    values=np.asarray(samples,dtype=np.float32).reshape(-1)
    if source_rate==target_rate and (output_count is None or output_count==len(values)):
        return values
    count=output_count if output_count is not None else round(len(values)*target_rate/source_rate)
    if not len(values) or count<=0:
        return np.empty(0,dtype=np.float32)
    return np.interp(np.linspace(0,len(values)-1,count),
                     np.arange(len(values)),values).astype(np.float32)


def transcribe(model,samples):
    import numpy as np
    samples=np.asarray(samples,dtype=np.float32).reshape(-1)
    if len(samples)<RATE*12//100 or not np.all(np.isfinite(samples)):
        return ""
    stream=model.create_stream()
    stream.accept_waveform(RATE,samples)
    model.decode_stream(stream)
    return str(stream.result.text).strip()


# The VAD itself finalizes a segment after .55s silence. Give another
# .42s for a natural intra-sentence pause, without unbounded listening.
# Hard caps fail closed rather than submitting a truncated command.
class TurnEndpoint:
    WAIT_SAMPLES=10*RATE
    TURN_SAMPLES=17*RATE
    SPEECH_SAMPLES=14*RATE
    CONTINUE_SAMPLES=round(.42*RATE)
    def __init__(self):
        self.elapsed=0
        self.last_segment_at=None
        self.speech_samples=0
    def update(self,speech_detected,segment_lengths=()):
        self.elapsed+=WINDOW
        if segment_lengths:
            self.last_segment_at=self.elapsed
            self.speech_samples+=sum(segment_lengths)
        if self.elapsed>=self.TURN_SAMPLES or self.speech_samples>=self.SPEECH_SAMPLES:
            return "too_long" if speech_detected or self.last_segment_at is not None else "silence"
        if (self.last_segment_at is not None and not speech_detected
                and self.elapsed-self.last_segment_at>=self.CONTINUE_SAMPLES):
            return "speech"
        if self.last_segment_at is None and not speech_detected and self.elapsed>=self.WAIT_SAMPLES:
            return "silence"
        return "listening"


def collect_turn(vad,blocks):
    """Same endpoint used for real capture and deterministic memory tests."""
    import numpy as np
    endpoint=TurnEndpoint()
    segments=[]
    status="listening"
    for block in blocks:
        vad.accept_waveform(block)
        lengths=[]
        speech_detected=bool(vad.is_speech_detected())
        while not vad.empty():
            segment=np.asarray(vad.front.samples,dtype=np.float32).copy()
            vad.pop()
            if len(segment):
                lengths.append(len(segment));segments.append(segment)
        status=endpoint.update(speech_detected,lengths)
        if status!="listening":break
    if status!="speech":
        return status if status!="listening" else "too_long",None,len(segments)
    if not segments:return "unclear",None,0
    # Recover a single complete utterance from short VAD segments. Insert a
    # little silence between them so ASR doesn't fuse the words across cuts.
    pieces=[]
    for segment in segments:
        if pieces:pieces.append(np.zeros(RATE//6,dtype=np.float32))
        pieces.append(segment)
    return "speech",np.concatenate(pieces),len(segments)


def select_capture_device(sd):
    import re
    virtual=re.compile(r"todesk|steam streaming|virtual audio|virtual microphone|vb-audio|voicemeeter|remote audio|虚拟|立体声混音|stereo mix",re.I)
    default=int(sd.default.device[0])
    if default<0:raise RuntimeError("未找到默认录音设备")
    current=sd.query_devices(default)
    if not virtual.search(str(current.get("name",""))):return default
    entries=[(i,d) for i,d in enumerate(sd.query_devices()) if d.get("hostapi")==current.get("hostapi")
             and d.get("max_input_channels",0)>0 and not virtual.search(str(d.get("name","")))
             and re.search(r"麦克风|microphone|mic in|headset|阵列|array",str(d.get("name","")),re.I)]
    if len(entries)==1:return entries[0][0]
    arrays=[(i,d) for i,d in entries if re.search(r"阵列|array",str(d.get("name","")),re.I)]
    if len(arrays)==1:return arrays[0][0]
    raise RuntimeError("默认输入为虚拟麦克风，不能唯一定位物理麦克风。")

class CapturePreview:
    def __init__(self,recognizer,emit):
        self.recognizer=recognizer;self.emit=emit;self.cv=threading.Condition();self.pending=None;self.closed=False
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def offer(self,audio):
        with self.cv:
            if self.closed:return
            self.pending=audio;self.cv.notify()
    def run(self):
        last=""
        while True:
            with self.cv:
                while self.pending is None and not self.closed:self.cv.wait()
                if self.closed:return
                audio=self.pending;self.pending=None
            try:text=transcribe(self.recognizer,audio)
            except Exception:continue
            with self.cv:
                if self.closed:return
                if text and text!=last:self.emit(text);last=text
    def close(self):
        with self.cv:self.closed=True;self.pending=None;self.cv.notify_all()
        self.thread.join(8)
        if self.thread.is_alive():raise RuntimeError("实时识别尚未结束")

def capture_once(root,runtime=None,emit=None):
    import sounddevice as sd
    runtime=runtime or Runtime(root)
    vad=runtime.vad()  # Be ready before the microphone starts.
    recognizer=runtime.asr()
    try:
        device=select_capture_device(sd)
        try:
            sd.check_input_settings(device=device,channels=1,dtype="float32",samplerate=RATE)
            device_rate=RATE
        except sd.PortAudioError:
            device_rate=int(sd.query_devices(device)["default_samplerate"])
            sd.check_input_settings(device=device,channels=1,dtype="float32",samplerate=device_rate)
        count=max(1,round(WINDOW*device_rate/RATE))
        preview=CapturePreview(recognizer,emit) if emit else None
        try:
            with sd.InputStream(device=device,samplerate=device_rate,channels=1,dtype="float32",blocksize=count) as stream:
                def blocks():
                    import numpy as np
                    start=time.monotonic();history=[];next_preview=RATE;total=0;heard=False
                    while time.monotonic()-start<18:
                        block,overflow=stream.read(count)
                        if overflow:raise RuntimeError("microphone audio overflow")
                        data=resample(block,device_rate,output_count=WINDOW)
                        if preview:
                            history.append(data.copy());total+=len(data)
                            heard=heard or vad.is_speech_detected()
                            if not heard and len(history)>12:total-=len(history.pop(0))
                            if heard and total>=next_preview and vad.is_speech_detected():
                                preview.offer(np.concatenate(history));next_preview=total+RATE
                        yield data
                status,audio,segments=collect_turn(vad,blocks())
        finally:
            if preview:preview.close()
        # No microphone stays open during decoding or output, even on error.
        text=transcribe(recognizer,audio) if audio is not None else ""
        return {"text":text,"listen_outcome":("unclear" if status=="speech" and not text else status),
                "speech_segments":segments,"speech_seconds":round(len(audio)/RATE,3) if audio is not None else 0.0}
    finally:
        runtime.reset_audio()


def preview_pcm(runtime,encoded):
    """Speculative text from an explicitly held, bounded cumulative buffer."""
    import numpy as np
    if not isinstance(encoded,str) or len(encoded)>690000:raise ValueError("invalid PCM preview")
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)>RATE*2*16 or len(raw)%2:raise ValueError("invalid PCM preview")
    audio=np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768
    return {"text":transcribe(runtime.asr(),audio)}

def transcribe_pcm(runtime,encoded):
    """Decode only explicitly held PCM; VAD never opens a live device."""
    import numpy as np
    if not isinstance(encoded,str) or len(encoded)>690000:raise ValueError("invalid PCM")
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)>RATE*2*16 or len(raw)%2:raise ValueError("invalid PCM length")
    samples=np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768
    if len(samples)<RATE//8:return {"text":"","listen_outcome":"silence","speech_segments":0,"speech_seconds":0.0}
    vad=runtime.vad()
    segments=[]
    try:
        padded=np.concatenate((samples,np.zeros(RATE,np.float32)))
        for i in range(0,len(padded),WINDOW):
            block=padded[i:i+WINDOW]
            if len(block)<WINDOW:block=np.pad(block,(0,WINDOW-len(block)))
            vad.accept_waveform(block)
        vad.flush()
        while not vad.empty():
            front=vad.front
            count=len(front.samples)
            start=getattr(front,"start",None)
            if count:segments.append((start,count))
            vad.pop()
        if not segments:return {"text":"","listen_outcome":"silence","speech_segments":0,"speech_seconds":0.0}
        # Only remove outer quiet, not clause pauses. Bad/old bindings without
        # verified sample timestamps decode the original buffer instead.
        valid=all(type(start) is int and 0<=start<len(samples) and count>0
                  for start,count in segments)
        if valid:
            margin=RATE//5
            left=max(0,min(start for start,count in segments)-margin)
            right=min(len(samples),max(start+count for start,count in segments)+margin)
            audio=samples[left:right] if right>left else samples
        else:audio=samples
        text=transcribe(runtime.asr(),audio)
        duration=sum(count for start,count in segments)/RATE
        return {"text":text,"listen_outcome":"speech" if text else "unclear",
                "speech_segments":len(segments),"speech_seconds":round(duration,3)}
    finally:runtime.reset_audio()


def synthesize(root,text,runtime=None):
    import numpy as np
    if not isinstance(text,str) or not text.strip() or len(text)>850:
        raise ValueError("invalid speech text")
    model=(runtime or Runtime(root)).tts()
    result=model.generate(text,sid=SPEAKER_ID,speed=1.04)
    samples=np.asarray(result.samples,dtype=np.float32)
    if not samples.size or not np.all(np.isfinite(samples)):
        raise RuntimeError("empty/non-finite synthesized audio")
    return samples,int(result.sample_rate)


def speech_chunks(text,max_chars=100):
    """Speak the first natural sentence promptly, bound longer clauses."""
    if not isinstance(text,str) or not text.strip() or len(text)>850:
        raise ValueError("invalid speech text")
    chunks=[]
    # Preserve punctuation and do not split decimal points.
    for sentence in re.split(r"(?<=[。！？!?；;\n])|(?<=\.)\s+",text):
        sentence=sentence.strip()
        while len(sentence)>max_chars:
            boundary=max(sentence.rfind(p,0,max_chars+1) for p in "，,、：: ")
            cut=boundary+1 if boundary>=max_chars//2 else max_chars
            chunks.append(sentence[:cut].strip())
            sentence=sentence[cut:].strip()
        if sentence:chunks.append(sentence)
    return chunks


def speak(root,text,runtime=None):
    import sounddevice as sd
    runtime=runtime or Runtime(root)
    parts=speech_chunks(text)
    samples,source_rate=synthesize(root,parts[0],runtime)
    rate=source_rate
    # Some Windows output devices expose 48/44.1 kHz only; adapt in memory
    # rather than changing the device or the system audio settings.
    try:
        sd.check_output_settings(channels=1,dtype="float32",samplerate=rate)
    except sd.PortAudioError:
        rate=int(sd.query_devices(kind="output")["default_samplerate"])
        sd.check_output_settings(channels=1,dtype="float32",samplerate=rate)
    # Playback can start after the first short sentence, not the full answer.
    # Subsequent synthesis stays serial with one output stream (brief pauses
    # may occur between sentences), and no input/microphone stream is open.
    with sd.OutputStream(samplerate=rate,channels=1,dtype="float32") as stream:
        stream.write(resample(samples,source_rate,rate).reshape(-1,1))
        for part in parts[1:]:
            audio,src=synthesize(root,part,runtime)
            stream.write(resample(audio,src,rate).reshape(-1,1))


def selftest(root,runtime=None):
    """Kokoro -> in-memory VAD -> SenseVoice. No recording or playback."""
    import numpy as np
    runtime=runtime or Runtime(root)
    started=time.perf_counter()
    expected="你好，请打开计算器。"
    samples,sample_rate=synthesize(root,expected,runtime)
    synth_seconds=time.perf_counter()-started
    x=resample(samples,sample_rate)
    vad=runtime.vad()
    # Supply leading and trailing silence so the same VAD processing finalizes.
    padded=np.concatenate((np.zeros(RATE//2,np.float32),x,np.zeros(RATE,np.float32)))
    for i in range(0,len(padded),WINDOW):
        block=padded[i:i+WINDOW]
        if len(block)<WINDOW:
            block=np.pad(block,(0,WINDOW-len(block)))
        vad.accept_waveform(block)
    vad.flush()
    segments=[]
    while not vad.empty():
        segments.append(np.asarray(vad.front.samples,dtype=np.float32).copy())
        vad.pop()
    runtime.reset_audio()
    if not segments:
        raise RuntimeError("VAD failed to identify synthetic speech")
    t=time.perf_counter()
    model=runtime.asr()
    transcript="".join(transcribe(model,audio) for audio in segments)
    return {"expected":expected,"text":transcript,"speech_segments":len(segments),
            "samples":len(samples),"sample_rate":sample_rate,
            "synthesis_seconds":round(synth_seconds,3),
            "asr_seconds":round(time.perf_counter()-t,3),
            "confidence":None}


MAX_REQUEST=720000

def dispatch(runtime,request):
    out={"ok":False,"backend":"neural","worker_pid":os.getpid()}
    try:
        if not isinstance(request,dict):raise ValueError("invalid request")
        if "id" in request:
            request_id=request["id"]
            if type(request_id) is not int or request_id<1:raise ValueError("invalid request id")
            out["id"]=request_id
        kind=request.get("kind")
        if kind not in ("transcribe_pcm","preview_pcm") and len(json.dumps(request,ensure_ascii=False).encode("utf-8"))>16384:raise ValueError("request too large")
        if kind=="recognize":
            out.update(capture_once(runtime.root,runtime),confidence=None,grammar="neural")
        elif kind=="recognize_live":
            if "id" not in request:raise ValueError("live recognition requires a request id")
            def emit(text):
                send({"event":"partial","ok":True,"id":request_id,"worker_pid":os.getpid(),"text":text})
            out.update(capture_once(runtime.root,runtime,emit),confidence=None,grammar="neural")
        elif kind=="transcribe_pcm":
            out.update(transcribe_pcm(runtime,request.get("text")),confidence=None,grammar="neural")
        elif kind=="preview_pcm":
            out.update(preview_pcm(runtime,request.get("text")),confidence=None,grammar="neural")
        elif kind=="speak":
            speak(runtime.root,request.get("text",""),runtime)
        elif kind=="probe":
            import sherpa_onnx
            import sounddevice
            runtime.asr();runtime.vad();runtime.tts()
            out.update(recognizer="SenseVoice",voice="Kokoro zf_001",offline=True)
        elif kind=="selftest":
            out.update(selftest(runtime.root,runtime))
        else:
            raise ValueError("unknown operation")
        out["ok"]=True
    except Exception as exc:
        runtime.reset_audio()
        out["error"]=str(exc)[:300]
    out["model_loads"]=dict(runtime.loads)
    return out


def send(result):
    sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False)+"\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def watch_parent(pid):
    """Install watchdog before accepting any audio request.

    A Windows venv can have an extra redirector process. Watch both the
    actual GUI parent and our immediate process parent, so killing the
    redirector cannot leave a microphone or speaker stream orphaned.
    """
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes as wt
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.OpenProcess.argtypes=(wt.DWORD,wt.BOOL,wt.DWORD)
        kernel.OpenProcess.restype=wt.HANDLE
        kernel.WaitForMultipleObjects.argtypes=(wt.DWORD,ctypes.POINTER(wt.HANDLE),wt.BOOL,wt.DWORD)
        kernel.WaitForMultipleObjects.restype=wt.DWORD
        parents=tuple({pid,os.getppid()})
        opened=[kernel.OpenProcess(0x00100000,False,p) for p in parents]
        if not all(opened):os._exit(1)
        handles=(wt.HANDLE*len(opened))(*opened)
        def wait():
            kernel.WaitForMultipleObjects(len(opened),handles,False,0xFFFFFFFF)
            os._exit(0)
    else:
        def wait():
            while os.getppid()==pid:time.sleep(.2)
            os._exit(0)
    threading.Thread(target=wait,daemon=True).start()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime-root",type=Path,required=True)
    parser.add_argument("--persistent",action="store_true")
    parser.add_argument("--parent-pid",type=int)
    args=parser.parse_args()
    runtime=Runtime(args.runtime_root.resolve())
    if not args.persistent:
        try:
            raw=sys.stdin.buffer.read(MAX_REQUEST+1)
            if len(raw)>MAX_REQUEST:raise ValueError("request too large")
            send(dispatch(runtime,json.loads(raw.decode("utf-8"))))
        except Exception as exc:send({"ok":False,"backend":"neural","error":str(exc)[:300]})
        return
    if not args.parent_pid or args.parent_pid<1:raise ValueError("parent-pid required")
    watch_parent(args.parent_pid)
    send({"event":"ready","ok":True,"worker_pid":os.getpid(),"model_loads":dict(runtime.loads)})
    while True:
        raw=sys.stdin.buffer.readline(MAX_REQUEST+1)
        if not raw:break
        if len(raw)>MAX_REQUEST or not raw.endswith(b"\n"):
            # Cannot safely resynchronize a malformed frame; let GUI restart.
            break
        try:
            request=json.loads(raw.decode("utf-8"))
            if not isinstance(request,dict) or type(request.get("id")) is not int:
                raise ValueError("missing request id")
        except (ValueError,UnicodeError,TypeError):
            break
        send(dispatch(runtime,request))
        del request,raw


if __name__=="__main__":
    main()
