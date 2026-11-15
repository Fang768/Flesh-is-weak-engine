"""跑团规则插件：难度表、武器目录、义体目录。

命令：
    /dv               —— 查难度阶梯
    /枪 手枪          —— 查武器（RED 目录）
    /义体 赛博义眼    —— 查赛博组件（RED 目录）
"""

from __future__ import annotations

from nonebot import on_command
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.params import CommandArg

from cyberpunk import DV

_dv = on_command("dv", aliases={"难度"}, priority=5, block=True)
_gun = on_command("枪", aliases={"weapon", "武器"}, priority=5, block=True)
_cyber = on_command("义体", aliases={"cyber", "赛博"}, priority=5, block=True)


@_dv.handle()
async def _(event: MessageEvent):
    table = " / ".join(f"{d.name}={d.value}" for d in DV)
    await _dv.finish(f"难度阶梯：{table}\n判定 ≥ DV 即成功，平局算成功。")


@_gun.handle()
async def _(event: MessageEvent, arg=CommandArg()):
    from cyberpunk import weapon_catalog

    keyword = str(arg).strip()
    if not keyword:
        await _gun.finish("用法：/枪 关键词（比如 /枪 手枪、/枪 马洛里安、/枪 步枪）")
        return
    hits = weapon_catalog.search(keyword, limit=3)
    if not hits:
        await _gun.finish(f"没找到「{keyword}」。试试 /枪 手枪、/枪 步枪、/枪 近战、/枪 异型")
        return
    sep = chr(10) + chr(10)
    await _gun.finish(sep.join(weapon_catalog.format_card(e) for e in hits))


@_cyber.handle()
async def _(event: MessageEvent, arg=CommandArg()):
    from cyberpunk import cyber

    keyword = str(arg).strip()
    if not keyword:
        await _cyber.finish("用法：/义体 关键词（比如 /义体 赛博义眼、/义体 赛博手臂、/义体 神经）")
        return
    hits = cyber.search(keyword, limit=6)
    if not hits:
        await _cyber.finish(f"没找到「{keyword}」。试试 /义体 赛博义眼、/义体 神经、/义体 时尚装置")
        return
    sep = chr(10)
    await _cyber.finish(sep.join(cyber.format_entry(e) for e in hits))
