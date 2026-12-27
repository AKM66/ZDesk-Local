# ZDesk local performance checks (Windows laptop, 2026-12-27)

All inputs were synthetic. Qwen3.5:4b-q4_K_M (CPU profile), same machine: Intel i5-12500H, RTX3050 Laptop 4GB, 16GB RAM. No model was force-unloaded; the initial model had already been resident. Timings are point measurements, not guarantees for other workloads.

| Measurement | Before | After |
|---|---:|---:|
| Two small Chinese text files → verified DOCX, round 1 | 15.939 s | 4.423 s |
| Same workflow, round 2 | 13.602 s | 4.031 s |
| Model reload within that workflow | 3.634–6.030 s / request | 0.007–0.011 s / request |
| Short chat warm first delta | 1.366 s | 0.165 s |
| Real GUI workflow with recent context | — | 5.45 s |
| Real GUI chat first delta / total | — | 2.00 / 2.96 s |

Both measured file workflows read back the expected facts (7 sensors and 9 relays); source files unchanged. The largest improvement came from consistent 4096-token context across planning and content generation, not a replacement model. A later cold application start may still need model loading; deliberate unload/full cold setup was not tested.

Synthetic full OCR 0.620–0.699 s; deep OCR 1.177–1.182 s; lazy UIA then full OCR (no region pass) 0.954–0.983 s. All returned the correct control. Actual Edge local test page separately verified native InvokePattern (button changed observed content) and guarded batched input with find field readback.

Voice: actual in-memory persistent worker, three rounds used one load each of TTS, VAD and ASR. Cold 6.071 s (TTS 4.306 s; ASR 1.284 s); warm 3.809 and 8.326 s (TTS 3.358 and 7.935; ASR 0.402 and 0.341). TTS varies with CPU contention; two worker threads were faster than four in a separate sample. In-memory synthesis abort request ~0.76 ms, caller exited ~4.3 ms; Windows process exit and exact transcript after restart verified. These are not physical mic/speaker or real conversational acoustic latency measurements.

Clean-install guard: real owned service on port 11435 validated; synthetic foreign extraction refused, original service continued responding. No clean Windows VM available; no independent first-run multi-GB download or new release claimed.

Reproduce with python -B benchmark_agent_perf.py and python -B benchmark_voice_local.py. The scripts use only disposable synthetic data.
