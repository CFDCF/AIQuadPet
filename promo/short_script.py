"""Vertical short-video (TikTok) script for AI Quad Pet.

Short-video rules applied:
- Hook in the first 2 s: the pain point, said and shown at once.
- One idea per beat, a cut every 2-3 s, something always moving.
- Spoken-style copy, second person, no jargon.
- Big centred captions, word-by-word highlight (most viewers watch muted).
- End with a CTA plus a question that invites comments.

`voice` is the narration: generated on breezeblue.ai (voice 灵动旅人) and split with
split_breeze.py, or with zh-CN-XiaoyiNeural via make_short_voice.py as an offline-free fallback; `sub` is the caption (defaults to the spoken text).
`emph` lists words drawn in the accent colour inside the caption.
"""

VOICE = "zh-CN-XiaoyiNeural"
RATE = "+12%"
PITCH = "+2Hz"

BEATS = [
    dict(id="hook", voice="代码写到一半，AI 额度没了？", emph=["额度没了"]),
    dict(id="pet", voice="我做了一只桌宠，专门帮你盯额度！", emph=["桌宠"]),
    dict(id="brands", voice="Codex、Claude、Gemini、DeepSeek，四家额度一眼看完。",
         emph=["一眼看完"]),
    dict(id="rings", voice="外圈是五小时，内圈是一周，快用完了就变红。", emph=["变红"]),
    dict(id="card", voice="鼠标放上去，还剩多少、几点重置，全告诉你。", emph=["几点重置"]),
    dict(id="montage", voice="八种布局，二十八套立绘，还会自己换装！", emph=["二十八套"]),
    dict(id="mood", voice="额度多了她就开心，快没了她就委屈。", emph=["开心", "委屈"]),
    dict(id="cta", voice="开源免费！GitHub 搜 AI Quad Pet。你最常用哪个 AI？评论区告诉我！",
         sub="开源免费！GitHub 搜 AIQuadPet\n你最常用哪个 AI？评论区告诉我！", emph=["开源免费", "评论区"]),
]
