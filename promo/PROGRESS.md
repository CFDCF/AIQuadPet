# 宣传视频进度（AI Quad Pet promo）

状态：DONE（2026-12-16 第四版：大肥鱼配音 + 丰富背景和动画，40.9 秒，已发给用户）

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

## 第三版（2026-12-16，用户反馈：画面歪、晓伊还是太机械）
- [x] 画面改为水平居中（`CX = W / 2`）
- [x] 配音改用 **Breeze Blue 官网**（用户已登录，自有积分）：音色「灵动旅人」，一次生成全部 8 句（消耗 31.2 积分），
      下载到 `promo/build/breeze/full.wav`（31.9 s，24 kHz，校验值与官网一致）
- [x] `python promo/split_breeze.py promo/build/breeze/full.wav`：按停顿和字数切成 8 段 + 估算逐字时间 → `promo/build/short/`
      （晓伊版备份在 `promo/build/short_xiaoyi/`）
- [x] 渲染 `python promo/make_short.py` → `promo/out/AIQuadPet_short.mp4`，抽帧检查，提交 split_breeze.py 等脚本，发给用户

## 第四版（2026-12-16，用户反馈：背景单调、动画不够、配音换成浏览器里的「大肥鱼（迷糊版）」）
- [x] 配音：用户在 Breeze 官网用「大肥鱼（迷糊版）」生成的那次（generation 34dd03ae…），下载为 `promo/build/breeze/dafeiyu.wav`（40.0 s，校验值一致）；
      可能在 40 s 处被截断（结尾无留白），已在 split_breeze.py 里给每段末尾加 40 ms 淡出，已请用户试听确认
- [x] 背景：每个节拍一套配色、旋转光束、透视网格地面、反向滚动的描边大字、视差光斑
- [x] 动画：切镜双色斜条扫屏、桌宠呼吸 + 星星环绕、平台卡片旋转进场、Claude 变红时红光脉冲、立绘快切倾斜回正、结尾爱心上飘 + 箭头指向搜索框
- [x] 渲染 → `promo/out/AIQuadPet_short.mp4`（40.9 s，1080×1920，23.8 MB），已抽 16 帧（含转场中）检查
