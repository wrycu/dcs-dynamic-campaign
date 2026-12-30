# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = ["vosk>=0.3.45", "av>=15", "numpy>=2"]
# ///
"""Speech to text for the campaign's radio, as a program of its own: ``uv run --script campaign/srs/listener.py --model MODEL --dir DIR``.

Its own for the reasons speaker.py is, and for Opus, which Windows doesn't have. The model (a Vosk one, by name:
vosk-model-small-en-us-0.15) is downloaded to DIR when it isn't there.

It reads a line of JSON for each transmission ({"id": 1, "words": [...], "frames": [...]}): the only words it may hear, and 40 ms of
Opus each, base64, as SRS sends them. It answers with one: {"id": 1, "ms": how long it took, "text": "ground ready to taxi"}, a word
that's none of them being "[unk]"; or {"id": 1, "error": "..."}. First {"ready": true}, or {"error": "..."}. It ends with its input.
Nothing it hears is kept.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

RATE = 16_000
MODELS = "https://alphacephei.com/vosk/models"
SILENCE = bytes(2 * RATE * 3 // 10)     # first and last: without it the first word is often lost (Burble)


def pcm_of(frames: list[bytes]) -> bytes:
    """16 kHz mono, 16 bits."""
    import av
    codec = av.CodecContext.create("libopus", "r")
    codec.sample_rate, codec.layout = RATE, "mono"
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    out = []
    for frame in frames:
        try:
            decoded = codec.decode(av.Packet(frame))
        except av.error.FFmpegError:       # a damaged one: the rest may do
            continue
        for d in decoded:
            out += [r.to_ndarray().tobytes() for r in resampler.resample(d)]
    out += [r.to_ndarray().tobytes() for r in resampler.resample(None)]
    return b"".join(out)


def load(name: str, folder: Path):
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)
    path = folder / name
    if not path.is_dir():
        folder.mkdir(parents=True, exist_ok=True)
        print(f"downloading {name}", file=sys.stderr, flush=True)
        archive, unpacked = folder / f"{name}.zip.part", folder / f"{name}.part"
        with urllib.request.urlopen(f"{MODELS}/{name}.zip", timeout=60) as r, archive.open("wb") as f:
            shutil.copyfileobj(r, f)
        with zipfile.ZipFile(archive) as z:
            z.extractall(unpacked)
        (unpacked / name).rename(path)     # whole, or not there
        archive.unlink()
        unpacked.rmdir()
    return Model(str(path))


def hear(model, frames: list[bytes], words: list[str]) -> str:
    from vosk import KaldiRecognizer
    r = KaldiRecognizer(model, RATE, json.dumps([*words, "[unk]"]))
    r.AcceptWaveform(SILENCE + pcm_of(frames) + SILENCE)
    return json.loads(r.FinalResult()).get("text", "")


def main() -> None:
    ap = argparse.ArgumentParser(description="Speech to text for the campaign's radio.")
    ap.add_argument("--model", required=True)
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
        model = load(args.model, args.dir)
        hear(model, [], ["ground"])
    except Exception as e:  # noqa: BLE001 - said, for the campaign's log
        answer({"error": f"{type(e).__name__}: {e}"})
        return
    answer({"ready": True})
    for line in sys.stdin:
        ask = json.loads(line)
        t = time.perf_counter()
        try:
            text = hear(model, [base64.b64decode(f) for f in ask["frames"]], ask["words"])
            answer({"id": ask["id"], "ms": round((time.perf_counter() - t) * 1000), "text": text})
        except Exception as e:  # noqa: BLE001 - this one isn't heard
            answer({"id": ask["id"], "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
