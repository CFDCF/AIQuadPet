"""Render every scene's narration to promo/build/voice_<id>.wav with the offline Windows voice.

Usage: python promo/make_voice.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from script import SCENES  # noqa: E402

BUILD = HERE / "build"
VOICE = "Microsoft Huihui"
RATE = "1.08"  # a touch faster than default: promo pacing


def ssml(text: str) -> str:
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN">'
        f'<voice name="{VOICE}"><prosody rate="{RATE}">{text}</prosody></voice></speak>'
    )


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    durations = {}
    for sc in SCENES:
        xml = BUILD / f"voice_{sc['id']}.xml"
        wav = BUILD / f"voice_{sc['id']}.wav"
        xml.write_text(ssml(sc["voice"]), encoding="utf-8")
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "tts.ps1"),
             "-SsmlFile", str(xml), "-Out", str(wav)],
            check=True,
        )
        with wave.open(str(wav)) as w:
            durations[sc["id"]] = round(w.getnframes() / w.getframerate(), 3)
        print(sc["id"], durations[sc["id"]], "s")
    (BUILD / "durations.json").write_text(json.dumps(durations, indent=1), encoding="utf-8")
    print("total", round(sum(durations.values()), 2), "s")


if __name__ == "__main__":
    main()
