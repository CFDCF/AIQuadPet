"""Promo video script: one entry per scene.

`voice` is what the narrator says (tuned for the TTS engine), `sub` is the on-screen
subtitle (may split into lines with \n). Scene visuals live in make_promo.py, keyed by `id`.
"""

SCENES = [
    dict(
        id="hook",
        voice="同时开着 Codex、Claude、Antigravity 和 DeepSeek，<break time='250ms'/>最怕的就是，<break time='200ms'/>写到一半，额度没了。",
        sub="同时开着 Codex、Claude、Antigravity 和 DeepSeek\n最怕的就是：写到一半，额度没了",
    ),
    dict(
        id="intro",
        voice="认识一下 A I Quad Pet。<break time='200ms'/>一只坐在任务栏上的小桌宠，替你同时盯着四家 A I 的额度。",
        sub="认识一下 AI Quad Pet\n一只坐在任务栏上的小桌宠，替你同时盯着四家 AI 的额度",
    ),
    dict(
        id="rings",
        voice="脚下这四组圆环，外圈是五小时额度，内圈是本周额度。<break time='200ms'/>谁还够用，谁该歇歇，一眼就知道。",
        sub="外圈 = 5 小时额度　内圈 = 本周额度\n谁还够用、谁该歇歇，一眼就知道",
    ),
    dict(
        id="card",
        voice="鼠标移上去，精确的剩余百分比和重置倒计时，马上弹出来。",
        sub="鼠标移上去\n精确的剩余百分比和重置倒计时马上弹出来",
    ),
    dict(
        id="layouts",
        voice="八种圆环布局，随你挑。",
        sub="8 种圆环布局，随你挑",
    ),
    dict(
        id="poses",
        voice="二十八款立绘，五组角色，还能每半小时随机换装。<break time='200ms'/>额度充足时开心撒花，快见底时委屈含泪。",
        sub="28 款立绘 · 5 组角色 · 每半小时随机换装\n额度充足时开心撒花，快见底时委屈含泪",
    ),
    dict(
        id="center",
        voice="控制中心里一键刷新，所有设置改完立刻生效。",
        sub="控制中心：一键刷新，设置改完立刻生效",
    ),
    dict(
        id="privacy",
        voice="不用复制 Cookie，没有任何遥测，所有数据只在你的电脑上处理。",
        sub="不用复制 Cookie · 没有遥测\n所有数据只在你的电脑上处理",
    ),
    dict(
        id="cta",
        voice="A I Quad Pet，开源免费。<break time='200ms'/>去 GitHub 搜索 A I Quad Pet，下载后双击就能用。",
        sub="AI Quad Pet · 开源免费\nGitHub 搜索 AIQuadPet，下载后双击就能用",
    ),
]
