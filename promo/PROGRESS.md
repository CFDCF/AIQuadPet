# 宣传视频进度（AI Quad Pet promo）

状态：DONE（2026-12-16 竖版短视频完成：38.6 秒，1080×1920，7.9 MB，已发给用户）

## 用户最新要求（2026-12-16，取代旧的横版视频）
用户不满意横版视频的配音（Windows 慧慧太机械），要求：
- 配音换成自然的声音：用户选了 **微软晓伊神经语音**（edge-tts，`zh-CN-XiaoyiNeural`）。
  （用户原本想要 Breeze Blue 的 Breeze TTS 2，但它需要 12GB 显存和 Linux，开源权重只许非商用，所以没用。）
- **竖版 9:16**，要发 TikTok，**动画要多**，要符合短视频要点：前 2 秒抛痛点、每 2–3 秒切镜、画面一直在动、
  大字逐字高亮字幕、切镜音效、结尾 CTA + 引导评论；避开 TikTok 界面遮挡区（上 180px、下 380px、右 150px）。

交付物：`E:\AIQuadPet\promo\out\AIQuadPet_short.mp4`（1080×1920，30fps）。
（旧的横版 `AIQuadPet_promo.mp4` 已完成，保留但不再是交付物。）

## 竖版短视频：已完成
- [x] 文案：`promo/short_script.py`（8 个节拍：hook, pet, brands, rings, card, montage, mood, cta）
- [x] 配音：`python promo/make_short_voice.py` → `promo/build/short/voice_<id>.wav` + `words_<id>.json`（逐词时间戳），共约 36 秒
- [x] 画面：`promo/make_short.py`（逐句大字幕、缩放冲击切镜、粒子爆发、圆环变红、蒙太奇快切、开心/委屈对比、搜索框打字动画；
      原创 124bpm 背景音乐 + 合成音效，人声出现时自动压低音乐）。`--stills` 出每个节拍静帧，已逐一检查并修正遮挡。

## 竖版短视频：待完成
- [x] 渲染：`python promo/make_short.py` → `promo/out/AIQuadPet_short.mp4`
- [x] 检查：ffprobe（1080×1920、时长约 37 秒、有音轨）；从成片抽 8–10 帧检查画面和字幕；确认音画同步
- [x] 提交 promo/ 下的新脚本（short_script.py, make_short_voice.py, make_short.py, PROGRESS.md）到 main 并 push
      （git 身份已是 CFDCF；提交信息末尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`）
- [x] 用 SendUserFile 把 **AIQuadPet_short.mp4**（不是旧的横版）发给用户，说明时长、结构、配音是晓伊；然后把本文件状态改为 DONE

## 约束
- 不要改动桌宠程序代码；不要结束 ChatGPT.exe / codex.exe
- 用中文和用户交流
