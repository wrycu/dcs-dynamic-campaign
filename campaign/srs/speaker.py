# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = ["piper-tts>=1.8,<2", "av>=15"]
# ///
"""Text to speech for the campaign's radio, as a program of its own: ``uv run --script campaign/srs/speaker.py --voice VOICE --dir DIR``.

Its own because Piper's onnxruntime has no build for the campaign's Python (3.15) yet, and so that speaking never holds
the war up. uv gets it a Python and its packages the first time. The voice (a Piper one, by name: en_US-joe-medium) is
downloaded to DIR when it isn't there.

It reads a line of JSON for each thing to say ({"id": 1, "text": "..."}, with "speaker": 12 for that one of a voice with many) and answers with one: {"id": 1, "ms": how long it
took, "frames": [...]}, the frames being 40 ms of Opus each (16 kHz, mono, base64), as SRS sends them; or {"id": 1, "error":
"..."}. First, once it can speak, {"ready": true}, or {"error": "..."}. It ends with its input.

The pauses are Burble's (github.com/wrycu/dcs-burble, callouts/voice.py): Piper leaves none between sentences and long
ones at commas.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import sys
import time
from array import array
from pathlib import Path

RATE, FRAME_MS = 16_000, 40
SPEED = 1.1                # Piper's own pace is slow for a radio
NOISE_W_SCALE = 0.4        # less random timing than Piper's 0.8
SENTENCE_PAUSE_S, MAX_PAUSE_S = 0.25, 0.15
QUIET = 400                # 16-bit samples under this are a pause
EDGE_S = 0.03              # kept at both ends of a sentence, for soft consonants
THREADS = 2                # of the CPU: DCS is running on it too


def trimmed(pcm: array, rate: int) -> array:
    loud = [i for i, v in enumerate(pcm) if abs(v) >= QUIET]
    edge = int(rate * EDGE_S)
    return pcm[max(0, loud[0] - edge):loud[-1] + edge] if loud else pcm


def short_pauses(pcm: array, rate: int) -> array:
    """Every quiet stretch longer than MAX_PAUSE_S cut to it."""
    block, keep = int(rate * 0.01), int(rate * MAX_PAUSE_S)
    out, quiet = array("h"), array("h")
    for i in range(0, len(pcm), block):
        part = pcm[i:i + block]
        if max(abs(v) for v in part) < QUIET:
            quiet.extend(part)
            continue
        out.extend(quiet[:keep // 2] + quiet[len(quiet) - (keep - keep // 2):] if len(quiet) > keep else quiet)
        quiet = array("h")
        out.extend(part)
    out.extend(quiet)
    return out


def frames_of(pcm: array, rate: int) -> list[bytes]:
    """Opus as SRS has it."""
    import av
    import numpy as np
    codec = av.CodecContext.create("libopus", "w")
    codec.sample_rate, codec.layout, codec.format, codec.bit_rate = RATE, "mono", "s16", 32_000
    codec.options = {"application": "voip", "frame_duration": str(FRAME_MS)}
    codec.open()
    size = RATE * FRAME_MS // 1000
    data = np.frombuffer(pcm.tobytes(), dtype=np.int16)
    if rate != RATE:
        source = av.AudioFrame.from_ndarray(data.reshape(1, -1), format="s16", layout="mono")
        source.sample_rate = rate
        resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        parts = [f.to_ndarray().reshape(-1) for f in [*resampler.resample(source), *resampler.resample(None)]]
        data = np.concatenate(parts) if parts else data[:0]
    data = np.concatenate([data, np.zeros(-len(data) % size, dtype=np.int16)])
    out = []
    for n, i in enumerate(range(0, len(data), size)):
        frame = av.AudioFrame.from_ndarray(data[i:i + size].reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate, frame.pts = RATE, n * size
        out += [bytes(p) for p in codec.encode(frame)]
    return out + [bytes(p) for p in codec.encode(None)]


def load(name: str, folder: Path):
    from piper import PiperVoice
    from piper.download_voices import download_voice
    path = folder / f"{name}.onnx"
    if not path.exists() or not path.with_name(path.name + ".json").exists():
        folder.mkdir(parents=True, exist_ok=True)
        print(f"downloading the voice {name}", file=sys.stderr, flush=True)
        download_voice(name, folder)
    voice = PiperVoice.load(path)
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.inter_op_num_threads = 1
    voice.session = onnxruntime.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
    return voice


def speak(voice, text: str, speaker: int | None = None) -> list[bytes]:
    from piper import SynthesisConfig
    pcm, rate = array("h"), 22_050
    for chunk in voice.synthesize(text, syn_config=SynthesisConfig(speaker_id=speaker, length_scale=1 / SPEED, noise_w_scale=NOISE_W_SCALE)):
        if pcm:
            pcm.extend([0] * int(chunk.sample_rate * SENTENCE_PAUSE_S))
        rate = chunk.sample_rate
        pcm.extend(short_pauses(trimmed(array("h", chunk.audio_int16_bytes), rate), rate))
    return frames_of(pcm, rate)


def main() -> None:
    ap = argparse.ArgumentParser(description="Text to speech for the campaign's radio.")
    ap.add_argument("--voice", required=True)
    ap.add_argument("--dir", type=Path, required=True)
    args = ap.parse_args()
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")     # nothing else gets in between them
    os.dup2(2, 1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)              # Ctrl-C is for the campaign, which ends this

    def answer(what: dict) -> None:
        print(json.dumps(what), file=answers, flush=True)
    try:
        if hasattr(os, "nice"):
            os.nice(10)
        voice = load(args.voice, args.dir)
        speak(voice, "Ready.")          # the first is slow
    except Exception as e:  # noqa: BLE001 - said, for the campaign's log
        answer({"error": f"{type(e).__name__}: {e}"})
        return
    answer({"ready": True})
    for line in sys.stdin:
        ask = json.loads(line)
        t = time.perf_counter()
        try:
            frames = speak(voice, ask["text"], ask.get("speaker"))
            answer({"id": ask["id"], "ms": round((time.perf_counter() - t) * 1000), "frames": [base64.b64encode(f).decode() for f in frames]})
        except Exception as e:  # noqa: BLE001 - this one isn't said
            answer({"id": ask["id"], "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
