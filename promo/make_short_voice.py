"""Narration for the vertical short with Microsoft's neural voice (edge-tts).

Writes promo/build/short/voice_<id>.mp3 and words_<id>.json (per-word timings used for
the word-by-word captions). Needs network access; the text goes to Microsoft's TTS service.

Usage: python promo/make_short_voice.py
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import edge_tts

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from short_script import BEATS, PITCH, RATE, VOICE  # noqa: E402

OUT = HERE / "build" / "short"


async def one(beat: dict) -> dict:
    comm = edge_tts.Communicate(beat["voice"], VOICE, rate=RATE, pitch=PITCH, boundary="WordBoundary")
    audio = bytearray()
    words = []
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            words.append({
                "text": chunk["text"],
                "start": chunk["offset"] / 1e7,
                "end": (chunk["offset"] + chunk["duration"]) / 1e7,
            })
    mp3 = OUT / f"voice_{beat['id']}.mp3"
    mp3.write_bytes(bytes(audio))
    wav = OUT / f"voice_{beat['id']}.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", "48000", "-ac", "1", str(wav)], check=True)
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)],
        capture_output=True, text=True, check=True).stdout)
    info = {"duration": round(dur, 3), "words": words}
    (OUT / f"words_{beat['id']}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0.0
    for beat in BEATS:
        info = await one(beat)
        total += info["duration"]
        print(f"{beat['id']:8s} {info['duration']:5.2f}s  words={len(info['words'])}")
    print("total", round(total, 2), "s")


if __name__ == "__main__":
    asyncio.run(main())
