"""帮忙选：「选择reid还是Arthur」，随机挑一个。只认「选择…还是…」这一种写法（作者 2026-12-07 定）。
所有模式的群（恋综、跑团、长期群）和私聊都能用，也不看骰子开没开（作者 2026-12-07 定）。规则在 core/dicefun.choose。"""
from nonebot import on_command
from nonebot.params import CommandArg
from nonebot.rule import Rule
from nonebot.typing import T_State

from changri.core import dicefun


async def _looks_like_ask(state: T_State) -> bool:
    """房间群里机器人收得到全部发言，戏文里也会写「选择留下还是离开」。
    所以只有拆得出两个以上选项才接，接了就不进复盘；拆不出的（「选择困难症」）照常往下走，记复盘、自定义回复。
    什么都没写（只发「选择」）也接，回一句怎么用。"""
    pf = state.get("_prefix") or {}
    arg = str(pf.get("command_arg") or "")
    return not arg.strip() or dicefun.choose_looks_like_ask(arg, loose=not pf.get("command_start"))


choose_cmd = on_command("选择", rule=Rule(_looks_like_ask), priority=20, block=True)


@choose_cmd.handle()
async def _(args=CommandArg()):
    await choose_cmd.finish(dicefun.choose(args.extract_plain_text()))
