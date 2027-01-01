<div align="center">

<img src="docs/images/hero.png" alt="AI Quad Pet：坐在任务栏上的 Q 版桌宠，下方四组双圆环显示四个 AI 平台的剩余额度" width="100%">

# AI Quad Pet · AI 四模额度桌宠

**一只坐在 Windows 任务栏上的 Q 版桌宠，替你盯着 Codex、Claude、Antigravity、DeepSeek 四个平台还剩多少额度。**

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue)
[![Release](https://img.shields.io/github/v/release/CFDCF/AIQuadPet)](https://github.com/CFDCF/AIQuadPet/releases/latest)

[功能](#功能) · [界面](#界面一览) · [安装](#安装与运行) · [各平台怎么读额度](#各平台怎么读额度) · [隐私](#隐私与安全) · [开发](#开发)

</div>

---

同时开着好几个 AI 编程助手，最烦的就是不知道哪个快用完了。AI Quad Pet 把四个平台的额度做成桌宠脚下的 **4 组双圆环**：外环是 5 小时窗口，内环是本周额度，一眼就能看出哪个还够用、哪个该歇歇。鼠标移上去会弹出详情卡片，显示精确的百分比和重置倒计时。

## 功能

- **四个平台一起看**：Codex（OpenAI）、Claude（Anthropic）、Antigravity（Google Gemini 额度池）、DeepSeek（余额 + 日 / 周消费预算）。
- **不用手动登录**：Codex 调用本机已登录的命令行工具读取额度；Antigravity 优先从正在运行的 Antigravity 应用读取，应用没开时用 `agy` 命令行；Claude 直接复用本机 Claude Code 或 Claude 桌面版的登录状态，不需要复制 Cookie。
- **8 种圆环布局 × 28 款立绘动作**：底座、徽章、双翼、星轨、头顶星冠……立绘分 5 组角色，可以定时随机轮换（5 分钟到 2 小时，也能自定义），越久没出现的立绘越容易被抽到。
- **会动的桌宠**：120 fps 的 Q 弹挤压动画，拖到屏幕底部会自动吸附到任务栏上方，全屏看视频时自动隐藏。
- **额度提醒**：额度低于阈值（默认 20% / 5%）或重置恢复时，从系统托盘弹出通知。
- **Codex 侧栏挂件**：Codex 桌面端在前台时，左侧导航栏里会多出一个迷你双环卡片。
- **控制中心**：一个深色玻璃风格的设置窗口，可以实时预览、单独刷新某个平台，所有设置修改后立即生效。
- **稳定不闪烁**：四个平台并发轮询；命令行偶尔超时，会先保留上一次的读数，连续失败两次才显示离线。

## 界面一览

### 圆环布局

外环 = 5 小时额度，内环 = 周额度。DeepSeek 没有时间窗口，所以外环表示今天的消费预算还剩多少，内环表示本周的；气泡里左边是今日消耗，右边是总余额。

<img src="docs/images/layouts.png" alt="8 种圆环布局：白瓷四联底座、暗夜玻璃底座、星环徽章下弧、纯净下弧四环、左右双翼悬浮、四角星轨环绕、头顶星冠拱环、右侧竖排挂件" width="100%">

### 立绘动作

经典合体 12 款，另有 DeepSeek 蓝鲸女仆、Gemini 双子星辰猫娘、Claude 克洛德、GPT 小吉龙娘各 4 款。开启「自动切换表情」后，额度充足时桌宠开心撒花，额度不足时委屈含泪。

<img src="docs/images/poses.png" alt="28 款立绘动作，按 5 组角色分组" width="80%">

### 控制中心

右键桌宠或托盘图标 →「控制中心」。

| 实时概览 | 立绘动作 | 偏好设置 |
|:---:|:---:|:---:|
| <img src="docs/images/control_overview.png" alt="控制中心实时概览：四张平台卡片显示 5h 与周剩余百分比" width="100%"> | <img src="docs/images/control_poses.png" alt="控制中心立绘动作页：按角色筛选 28 款立绘" width="100%"> | <img src="docs/images/control_settings.png" alt="控制中心偏好设置：刷新频率、气泡、窗口大小、DeepSeek 预算" width="100%"> |

> 以上所有图片都由仓库里的脚本用离线演示数据生成，不是真实账号的数据：`python docs/tools/make_showcase.py` 和 `python docs/tools/capture_control_center.py`。

## 安装与运行

> 只支持 **Windows 10 / 11**：透明窗口、任务栏吸附和凭据解密都依赖 Win32 API。

### 直接下载（推荐）

到 [Releases](https://github.com/CFDCF/AIQuadPet/releases/latest) 下载 `AIQuadPet.exe`，双击就能运行，不需要安装 Python。程序会在 exe 所在的文件夹里生成 `config.json` 和日志文件，所以建议把它放进一个单独的文件夹。

exe 没有代码签名，第一次运行时 Windows SmartScreen 可能会拦截，点「更多信息 → 仍要运行」即可。Release 页面上有 SHA-256 校验值，可以用来核对文件。

### 从源码运行

```powershell
git clone https://github.com/CFDCF/AIQuadPet.git
cd AIQuadPet
python -m pip install -r requirements.txt
Copy-Item config.example.json config.json   # 可选：不复制的话，第一次启动会自动生成
pythonw ai_quad_pet.py
```

不想连任何账号，只想看看效果的话，可以用演示模式：

```powershell
pythonw ai_quad_pet.py --demo
```

在命令行里检查四个平台能不能读到数据（不打开界面）：

```powershell
python ai_quad_pet.py --test
```

### 打包成单文件 exe

```powershell
python -m pip install pyinstaller
.\build_exe.bat
```

生成的 `AIQuadPet.exe` 放在项目根目录，双击就能运行。`create_shortcut.ps1` 会在桌面上建一个快捷方式。

## 各平台怎么读额度

用不到的平台可以在「偏好设置」里关掉，关掉后对应的圆环会隐藏。

| 平台 | 需要什么 | 读取方式 | 外环 / 内环 |
|---|---|---|---|
| **Codex** | 安装并登录 [Codex](https://openai.com/codex/) 桌面端或命令行 | 本机 `codex app-server` 的 JSON-RPC 接口（`account/rateLimits/read`） | 5h / 周 |
| **Claude** | 登录过 Claude Code **或** Claude 桌面版 | 依次尝试：Claude Code 的 OAuth 凭据 → 桌面版的加密凭据（DPAPI + AES-GCM 在本机解密）→ 本地缓存 → 桌面版的用量历史文件 | 5h / 周 |
| **Antigravity** | 打开 Antigravity 应用，或安装并登录 `agy` 命令行 | 应用的本机服务（仅 127.0.0.1），没开应用时用 `agy usage --json`；只统计 Gemini 额度池 | 5h / 周 |
| **DeepSeek** | 一个 [DeepSeek API Key](https://platform.deepseek.com/api_keys) | 官方余额接口，再加上本地记录的消费 | 今日预算 / 本周预算 |

DeepSeek 的 API Key 可以在「控制中心 → 偏好设置 → 设置 DeepSeek API Key」里填，也可以直接写进 `config.json` 的 `deepseek_api_key` 字段。每日预算（默认 ¥2）和每周预算（默认 ¥14，每周一重置）也在同一页修改。

找不到 `codex` 或 `agy` 的话，在 `config.json` 里填上 `codex_path` / `antigravity_path`。

## 隐私与安全

- **所有数据都只在本机处理。** 程序只会向两个官方接口发请求：`api.anthropic.com`（查询 Claude 用量）和 `api.deepseek.com`（查询余额），除此之外只连接本机 `127.0.0.1`。没有任何遥测，也没有第三方服务器。
- Claude 的凭据只在内存里解密，不会写进磁盘；本地缓存 `claude_quota_cache.json` 只保存额度数字，用账号 ID 的哈希值区分不同账号。
- `config.json`（里面有 DeepSeek Key）、消费记录、缓存和日志都在 `.gitignore` 里，不会被提交到仓库。
- 解密 Claude 桌面版凭据，用的是 Windows 给**当前登录用户**提供的 DPAPI。换一个 Windows 账号或换一台电脑，都解不开。

## 开发

```powershell
python -m unittest discover -s tests -v   # 20 项单元测试与无界面集成测试
```

| 文件 | 负责什么 |
|---|---|
| `ai_quad_pet.py` | 程序入口：单实例、并发轮询、告警、系统托盘 |
| `providers.py` | 四个平台的数据读取、数据模型、时间格式化 |
| `claude_brimdeck.py` | Claude 额度读取（多级降级、429 退避、磁盘缓存） |
| `renderer.py` | Pillow 超采样合成：圆环、布局、立绘、品牌图标 |
| `pet_window.py` | 透明桌宠窗口、Q 弹动画、详情气泡、右键菜单 |
| `gallery_window.py` | 控制中心（4 个标签页） |
| `styled_menu.py` | 深色玻璃风格的层叠右键菜单 |
| `codex_sidebar_card.py` | 嵌进 Codex 侧栏的 Win32 双环卡片 |
| `config_store.py` / `win_utils.py` | 配置读写、日志、开机自启 / 工作区、全屏检测 |

更详细的架构说明和「改代码时不能破坏的规则」写在 [HANDOFF.md](HANDOFF.md) 里，改代码前建议先读一遍。

## 致谢与声明

- Claude 额度读取和气泡动效移植自 [MoFeng2223/BrimDeck](https://github.com/MoFeng2223/BrimDeck)（Apache-2.0），详见 [NOTICE](NOTICE)。
- 这是一个**非官方**的个人项目，与 OpenAI、Anthropic、Google、DeepSeek 都没有关系，也没有得到它们的认可。Codex、Claude、Gemini、Antigravity、DeepSeek 等名称和图标是各自所有者的商标，这里只用来标识对应的平台。
- 程序读取的接口和本地文件格式不是公开的稳定 API，平台更新后可能失效。

## 许可证

[Apache License 2.0](LICENSE)
