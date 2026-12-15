# 宣传视频进度（AI Quad Pet promo）

状态：DONE（2026-12-16 完成，成片 76.6 秒，10 MB）

## 目标
为 E:\AIQuadPet（AI Quad Pet，Windows 任务栏桌宠，显示 Codex / Claude / Antigravity / DeepSeek 四个平台剩余额度）
做一条约 70 秒的中文宣传视频：文案、画面、配音都由 Claude 完成。
成片：`E:\AIQuadPet\promo\out\AIQuadPet_promo.mp4`（1920×1080，30fps，H.264 + AAC，烧录中文字幕）。

## 已完成
- [x] 文案：`promo/script.py`（9 个分镜：hook, intro, rings, card, layouts, poses, center, privacy, cta；`voice` 是配音文本，`sub` 是字幕）
- [x] 配音：`python promo/make_voice.py` → `promo/build/voice_<id>.wav`（Windows 离线 OneCore 语音 “Microsoft Huihui”，语速 1.08，16kHz 单声道）
      时长写在 `promo/build/durations.json`，共约 67.7 秒；已检查过有声音、停顿正常
- [x] `promo/tts.ps1`：WinRT 语音合成脚本（离线，不把文案发给任何在线服务）

## 待完成
- [x] `promo/make_promo.py`（已完成，9 个分镜静帧已逐一检查并修正遮挡；`--stills` 可只出静帧）：用 PIL 逐帧画面 → 管道给 ffmpeg 编码。每个分镜时长 = 配音时长 + 约 0.6 秒留白
      视觉风格和 README 一致：深色渐变背景 (24,28,44)→(12,14,24)，强调色 #4D6BFE，字体 msyhbd.ttc / msyh.ttc
      素材全部用仓库现有的：
      - `renderer.load_cutouts(ASSETS_DIR)`、`renderer.render_pet_composite(...)`（可以改 quotas 的 outer_pct/inner_pct 做圆环填充动画）、
        `renderer.squash_composite_for_tk` 或自己做缩放实现 Q 弹落地
      - `providers.make_demo_quotas()` 演示数据（不要用真实账号数据）
      - `docs/images/*.png`（hero、layouts、poses、control_overview/poses/settings）
      分镜画面设想：
      1 hook：四个平台标签依次弹出，出现“额度没了？”的红色警告感
      2 intro：桌面 + 任务栏，桌宠从上方落下 Q 弹落地，标题 AI Quad Pet
      3 rings：放大到圆环，圆环从 0 填充到演示数值，标注外圈 5h / 内圈 周
      4 card：桌宠旁弹出详情卡片（可用 docs/images/control_overview.png 局部，或用 Tk 截一张真实气泡卡片）
      5 layouts：8 种布局快速切换（render_pet_composite 的 layout_style）
      6 poses：立绘快速轮换 + 最后切到 happy / worried 两个对比
      7 center：控制中心三张截图平移/切换
      8 privacy：锁/盾牌图形 + “本机处理”文字
      9 cta：结尾卡片，github.com/CFDCF/AIQuadPet + 下载 exe 提示
      字幕：每个分镜底部烧录 `sub` 文本（白字 + 半透明深色底条）
- [x] 背景音乐（已写在 make_promo.py 的 synth_bgm / build_audio 里）：用 numpy 合成一段柔和的循环和弦/琶音（无版权问题），音量约 -24 dB，配音时自动压低（ducking），结尾淡出
- [x] 合成：配音按分镜顺序拼接对齐画面 + BGM 混音 → mp4
- [x] 检查：ffprobe 时长/编码；抽 5–6 帧截图逐一看画面和字幕没有错位、截断；确认音画同步
- [x] 交付：把 PROGRESS.md 状态改成 DONE；`promo/build/`、`promo/out/` 已加入 .gitignore（mp4 不进仓库）；
      脚本（script.py, make_voice.py, make_promo.py, tts.ps1）可以提交到 main 并 push（git 身份已配置为 CFDCF，push 用凭据管理器里的 CFDCF）
      用 SendUserFile 把 mp4 发给用户并简短说明

## 约束
- 不要改动桌宠程序代码；不要结束 ChatGPT.exe / codex.exe
- 提交信息末尾加：Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- 用中文和用户交流
