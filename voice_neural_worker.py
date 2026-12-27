"""Isolated, offline speech worker: one JSON request, one JSON response.

Audio remains in RAM. Recognize opens a microphone only for its bounded turn;
speak has no input stream. The caller can terminate this entire process at once.
The selftest operation uses synthesized speech, never an audio device.
"""
import argparse
import json
import sys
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


def tts_model(root):
    import sherpa_onnx as so
    path=root/TTS_NAME
    config=so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=str(path/"model.int8.onnx"),voices=str(path/"voices.bin"),
                tokens=str(path/"tokens.txt"),data_dir=str(path/"espeak-ng-data"),
                dict_dir=str(path/"dict"),
                lexicon=",".join(str(path/x) for x in ("lexicon-us-en.txt","lexicon-zh.txt"))),
            num_threads=2,debug=False,provider="cpu"),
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
            min_silence_duration=.55,min_speech_duration=.25,
            window_size=WINDOW,max_speech_duration=12),
        sample_rate=RATE,num_threads=1,provider="cpu",debug=False)
    return so.VoiceActivityDetector(config,buffer_size_in_seconds=25)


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
    if len(samples)<RATE//5 or not np.all(np.isfinite(samples)):
        return ""
    stream=model.create_stream()
    stream.accept_waveform(RATE,samples)
    model.decode_stream(stream)
    return str(stream.result.text).strip()


def capture_once(root):
    import sounddevice as sd
    import numpy as np
    vad=vad_model(root)  # Be ready before the microphone starts.
    recognizer=asr_model(root)
    try:
        sd.check_input_settings(channels=1,dtype="float32",samplerate=RATE)
        device_rate=RATE
    except sd.PortAudioError:
        # Some Windows devices expose only their native shared-mode rate.
        device_rate=int(sd.query_devices(kind="input")["default_samplerate"])
        sd.check_input_settings(channels=1,dtype="float32",samplerate=device_rate)
    count=max(1,round(WINDOW*device_rate/RATE))
    audio=None
    with sd.InputStream(samplerate=device_rate,channels=1,dtype="float32",blocksize=count) as stream:
        start=time.monotonic()
        # Stop on the first VAD speech segment or a bounded timeout.
        while time.monotonic()-start<17:
            block,overflow=stream.read(count)
            # A dropped block is not valid evidence of a complete command.
            if overflow:
                raise RuntimeError("microphone audio overflow")
            vad.accept_waveform(resample(block,device_rate,output_count=WINDOW))
            if not vad.empty():
                audio=np.asarray(vad.front.samples,dtype=np.float32).copy()
                vad.pop()
                break
            if time.monotonic()-start>12 and not vad.is_speech_detected():
                return ""
        # If time ran out mid-utterance, don't return a partial command.
    return "" if audio is None else transcribe(recognizer,audio)


def synthesize(root,text):
    import numpy as np
    if not isinstance(text,str) or not text.strip() or len(text)>850:
        raise ValueError("invalid speech text")
    model=tts_model(root)
    result=model.generate(text,sid=SPEAKER_ID,speed=1.04)
    samples=np.asarray(result.samples,dtype=np.float32)
    if not samples.size or not np.all(np.isfinite(samples)):
        raise RuntimeError("empty/non-finite synthesized audio")
    return samples,int(result.sample_rate)


def speak(root,text):
    import sounddevice as sd
    samples,rate=synthesize(root,text)
    # Some Windows output devices expose 48/44.1 kHz only; adapt in memory
    # rather than changing the device or the system audio settings.
    try:
        sd.check_output_settings(channels=1,dtype="float32",samplerate=rate)
    except sd.PortAudioError:
        native=int(sd.query_devices(kind="output")["default_samplerate"])
        sd.check_output_settings(channels=1,dtype="float32",samplerate=native)
        samples=resample(samples,rate,native)
        rate=native
    # The caller still owns the turn, so no input stream can open while playing.
    sd.play(samples,samplerate=rate,blocking=True)


def selftest(root):
    """Kokoro -> in-memory VAD -> SenseVoice. No recording or playback."""
    import numpy as np
    started=time.perf_counter()
    expected="你好，请打开计算器。"
    samples,sample_rate=synthesize(root,expected)
    synth_seconds=time.perf_counter()-started
    x=resample(samples,sample_rate)
    vad=vad_model(root)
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
    if not segments:
        raise RuntimeError("VAD failed to identify synthetic speech")
    t=time.perf_counter()
    model=asr_model(root)
    transcript="".join(transcribe(model,audio) for audio in segments)
    return {"expected":expected,"text":transcript,"speech_segments":len(segments),
            "samples":len(samples),"sample_rate":sample_rate,
            "synthesis_seconds":round(synth_seconds,3),
            "asr_seconds":round(time.perf_counter()-t,3),
            "confidence":None}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime-root",type=Path,required=True)
    root=parser.parse_args().runtime_root.resolve()
    out={"ok":False,"backend":"neural"}
    try:
        request=json.loads(sys.stdin.buffer.read(16384).decode("utf-8"))
        kind=request.get("kind")
        if kind=="recognize":
            out.update(text=capture_once(root),confidence=None,grammar="neural")
        elif kind=="speak":
            speak(root,request.get("text",""))
        elif kind=="probe":
            import sherpa_onnx
            import sounddevice
            # Verify model loading without opening any audio device.
            a=asr_model(root);v=vad_model(root);t=tts_model(root)
            out.update(recognizer="SenseVoice",voice="Kokoro zf_001",offline=True)
        elif kind=="selftest":
            out.update(selftest(root))
        else:
            raise ValueError("unknown operation")
        out["ok"]=True
    except Exception as exc:
        out["error"]=str(exc)[:300]
    sys.stdout.buffer.write((json.dumps(out,ensure_ascii=False)+"\n").encode("utf-8"))
    sys.stdout.flush()


if __name__=="__main__":
    main()
