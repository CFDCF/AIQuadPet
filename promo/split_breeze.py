"""Split one Breeze TTS take into per-beat clips and estimate per-character timings.

Breeze returns a single WAV for the whole script (one generation keeps the voice and
energy consistent). This script:
  1. transcribes the take with faster-whisper (word timestamps, cached as <take>.asr.json),
  2. aligns the script's caption tokens to the recognised characters (difflib), so even
     misheard words get the right time,
  3. cuts each beat in the gap between its last word and the next beat's first word.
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


def asr_words(path: Path) -> list[dict]:
    """Word timings from faster-whisper (cached next to the take as <name>.asr.json)."""
    cache = path.with_suffix(".asr.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    from faster_whisper import WhisperModel
    audio16 = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                                           capture_output=True, check=True).stdout, np.int16).astype(np.float32) / 32768
    model = WhisperModel("small", device="cpu", compute_type="int8")
    prompt = "".join(b["voice"] for b in BEATS)
    segs, _ = model.transcribe(audio16, language="zh", word_timestamps=True, initial_prompt=prompt)
    out = [{"w": w.word, "s": round(w.start, 3), "e": round(w.end, 3)} for s in segs for w in s.words]
    cache.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    return out


def asr_chars(words: list[dict]) -> list[tuple[str, float, float]]:
    """Explode ASR words into (char, start, end). Whisper tends to start a word at the end of the
    previous one, swallowing the pause, so the onset is pulled towards the word's end."""
    out = []
    for w in words:
        chars = [c for c in w["w"].lower() if not c.isspace()]
        if not chars:
            continue
        units = sum(1 if not c.isascii() else 0.3 for c in chars)
        s = max(w["s"], w["e"] - 0.3 * max(1.0, units))
        step = (w["e"] - s) / len(chars)
        out += [(c, s + i * step, s + (i + 1) * step) for i, c in enumerate(chars)]
    return out


def align(beats_tokens, chars):
    """Give every script token a (start, end) from the ASR chars, via difflib on characters."""
    import difflib
    script = [(bi, ti, c) for bi, toks in enumerate(beats_tokens) for ti, (t, _) in enumerate(toks) for c in t.lower()]
    sm = difflib.SequenceMatcher(None, [c for *_, c in script], [c for c, *_ in chars], autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(script)
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op == "equal":
            for k in range(a1 - a0):
                times[a0 + k] = chars[b0 + k][1:]
        elif op == "replace":  # misheard (代码 -> 带妈): spread the script chars over the heard ones
            for k in range(a1 - a0):
                times[a0 + k] = chars[b0 + (k * (b1 - b0)) // (a1 - a0)][1:]
    # fill gaps (misrecognised characters) by interpolating between matched neighbours
    known = [i for i, t in enumerate(times) if t]
    for i, t in enumerate(times):
        if t is None:
            lo = max((k for k in known if k < i), default=None)
            hi = min((k for k in known if k > i), default=None)
            if lo is None:
                times[i] = times[hi]
            elif hi is None:
                times[i] = times[lo]
            else:
                f = (i - lo) / (hi - lo)
                s = times[lo][1] + f * (times[hi][0] - times[lo][1])
                times[i] = (s, s + 0.15)
    res = [[None] * len(t) for t in beats_tokens]
    for (bi, ti, _), (s, e) in zip(script, times):
        cur = res[bi][ti]
        res[bi][ti] = (s, e) if cur is None else (cur[0], e)
    return res


def write_clip(beat, clip, words):
    clip = clip.copy()
    nf = min(len(clip), int(0.04 * SR))
    clip[-nf:] *= np.linspace(1, 0, nf)  # 40 ms fade so a hard stop never clicks
    with wave.open(str(OUT / f"voice_{beat['id']}.wav"), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(clip, -1, 1) * 32767).astype(np.int16).tobytes())
    info = {"duration": round(len(clip) / SR, 3), "words": words, "source": "breeze+whisper"}
    (OUT / f"words_{beat['id']}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


def main(src: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = Path(src)
    audio = load(path)
    total = len(audio) / SR
    toks = [tokens(b["voice"]) for b in BEATS]
    timing = align(toks, asr_chars(asr_words(path)))
    # cut halfway through the gap between one beat's last token and the next beat's first
    cuts = [0.0]
    for k in range(1, len(BEATS)):
        prev_end, nxt = timing[k - 1][-1][1], timing[k][0][0]
        cuts.append(min(nxt - 0.03, max(prev_end + 0.02, (prev_end + nxt) / 2)))
    cuts.append(total)
    for i, beat in enumerate(BEATS):
        a, b = cuts[i], cuts[i + 1]
        clip_start = max(a, timing[i][0][0] - 0.06) if i else 0.0
        words = [{"text": t, "start": round(max(0.0, s - clip_start), 3), "end": round(e - clip_start, 3)}
                 for (t, _), (s, e) in zip(toks[i], timing[i])]
        info = write_clip(beat, audio[int(clip_start * SR): int(b * SR)], words)
        print(f"{beat['id']:8s} {clip_start:6.2f}-{b:6.2f}  {info['duration']:5.2f}s  "
              + " ".join(f"{w['text']}@{w['start']:.2f}" for w in words[:4]) + " ...")


if __name__ == "__main__":
    main(sys.argv[1])
