"""Split one Breeze TTS take into per-beat clips and estimate per-character timings.

Breeze returns a single WAV for the whole script (one generation keeps the voice and
energy consistent). This script:
  1. finds pauses with ffmpeg silencedetect,
  2. cuts at the N-1 longest pauses (N = number of beats, in script order),
  3. estimates when each caption token is spoken by spreading the tokens over the
     voiced parts of the clip (pauses inside a clip get no tokens).
Output matches make_short_voice.py: promo/build/short/voice_<id>.wav + words_<id>.json.

Usage: python promo/split_breeze.py promo/build/breeze/full.wav
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from short_script import BEATS  # noqa: E402

OUT = HERE / "build" / "short"
SR = 48000


def silences(path: Path, noise="-38dB", dur=0.12) -> list[tuple[float, float]]:
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", f"silencedetect=n={noise}:d={dur}",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", err)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def load(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def tokens(text: str) -> list[tuple[str, float]]:
    """Speakable tokens with a rough duration weight (ASCII words count by length)."""
    out = []
    for m in re.finditer(r"[A-Za-z0-9]+|[一-鿿]", text):
        t = m.group()
        out.append((t, 1.0 if not t.isascii() else max(1.0, len(t) * 0.45)))
    return out


def choose_cuts(pauses, total, weights):
    """Pick len(weights)-1 pauses (in order) so each beat's length best matches its text length.

    Dynamic programming over candidate pauses; longer pauses are slightly preferred, since
    the script puts every beat on its own line.
    """
    n = len(weights)
    exp = np.cumsum(weights)[:-1] / sum(weights) * total  # expected boundary times
    mids = [((s + e) / 2, e - s) for s, e in pauses]
    INF = float("inf")
    best = [[INF] * len(mids) for _ in range(n - 1)]
    back = [[-1] * len(mids) for _ in range(n - 1)]
    for j, (t, ln) in enumerate(mids):
        best[0][j] = (t - exp[0]) ** 2 - 1.5 * ln
    for k in range(1, n - 1):
        for j, (t, ln) in enumerate(mids):
            for i in range(j):
                c = best[k - 1][i] + (t - exp[k]) ** 2 - 1.5 * ln
                if c < best[k][j]:
                    best[k][j], back[k][j] = c, i
    j = min(range(len(mids)), key=lambda x: best[n - 2][x])
    picked = []
    for k in range(n - 2, -1, -1):
        picked.append(pauses[j])
        j = back[k][j]
    return sorted(picked)


def main(src: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = Path(src)
    audio = load(path)
    total = len(audio) / SR
    sil = [(s, e if e is not None else total) for s, e in silences(path, dur=0.12)]
    inner = [(s, e) for s, e in sil if s > 0.05 and e < total - 0.05]
    n = len(BEATS)
    cuts = choose_cuts(inner, total, [sum(w for _, w in tokens(b["voice"])) for b in BEATS])
    bounds = [0.0] + [(s + e) / 2 for s, e in cuts] + [total]
    for i, beat in enumerate(BEATS):
        a, b = bounds[i], bounds[i + 1]
        # voiced spans inside this clip
        quiet = [(max(s, a), min(e, b)) for s, e in sil if e > a and s < b]
        voiced, cur = [], a
        for s, e in sorted(quiet):
            if s > cur:
                voiced.append((cur, s))
            cur = max(cur, e)
        if cur < b:
            voiced.append((cur, b))
        voiced = [(s, e) for s, e in voiced if e - s > 0.05] or [(a, b)]
        lead = voiced[0][0] - a
        clip_start = a + max(0.0, lead - 0.06)  # keep 60 ms before the first sound
        clip = audio[int(clip_start * SR): int(b * SR)]
        # spread tokens over voiced time
        toks = tokens(beat["voice"])
        wsum = sum(w for _, w in toks)
        vlen = sum(e - s for s, e in voiced)
        words, acc = [], 0.0
        for text, w in toks:
            pos = acc / wsum * vlen
            for s, e in voiced:
                if pos <= e - s:
                    t = s + pos
                    break
                pos -= e - s
            else:
                t = voiced[-1][1]
            words.append({"text": text, "start": round(t - clip_start, 3), "end": None})
            acc += w
        clip = clip.copy()
        nf = min(len(clip), int(0.04 * SR))
        clip[-nf:] *= np.linspace(1, 0, nf)  # 40 ms fade so a hard stop never clicks
        with wave.open(str(OUT / f"voice_{beat['id']}.wav"), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes((np.clip(clip, -1, 1) * 32767).astype(np.int16).tobytes())
        info = {"duration": round(len(clip) / SR, 3), "words": words, "source": "breeze"}
        (OUT / f"words_{beat['id']}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{beat['id']:8s} {clip_start:6.2f}-{b:6.2f}  {info['duration']:5.2f}s  tokens={len(words)}  voiced={len(voiced)}")


if __name__ == "__main__":
    main(sys.argv[1])
