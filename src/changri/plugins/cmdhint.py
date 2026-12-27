"""玩家发错指令时回一句「你是不是想发……」（core/cmdhint.py），和「找管理员 想说的话」：转到后台群。"""
import time

from nonebot import logger, on_command, on_message
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import matchers
from nonebot.params import CommandArg
from nonebot.rule import CommandRule
from nonebot.typing import T_State

from changri.core import announce, cmdhint, extensions, roles, trpg
from changri.core.buttons import Btn
from changri.core.qqsend import finish_usage, make_send, reply_buttons

_NOT_COMMANDS = {"短信", "送礼", "点歌"}          # 不是用 on_command 做的，注册表里查不到


def _registered() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for ms in matchers.values():
        for m in ms:
            for dep in m.rule.checkers:
                if isinstance(dep.call, CommandRule):
                    mods = [m.module_name or ""] + [getattr(h.call, "__module__", "") or "" for h in m.handlers]
                    for c in dep.call.cmds:
                        out.setdefault("".join(c), mods)
    return out


def _usable():
    reg = _registered()
    song = extensions.is_enabled("song")

    def ok(cmd: str) -> bool:
        if cmd in _NOT_COMMANDS:
            return song if cmd == "点歌" else True
        return cmd in reg and all(extensions.module_allowed(x) for x in reg[cmd])
    return ok


async def answer(matcher, bot: Bot, event: GroupMessageCreateEvent, known: bool = False) -> bool:
    """这条是玩家在自己的个人群里打错的指令就回一句。返回回没回。"""
    got = cmdhint.split(event.get_plaintext())
    if got is None or getattr(event, "_reply_seq", 0) or trpg.get_mode(event.group_openid) != "romance":      # 已经有别的功能（自定义回复、扩展）回过了就不说
        return False
    role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
    if not role or not roles.is_own_group(role["id"], bot.self_id, event.group_openid):
        return False
    usable = _usable()
    if known and not cmdhint.guess(got[0], usable):       # 认得的指令，只是功能关着、或者是别的玩法的：照旧不出声，免得玩家问起已经关掉的功能
        return False
    text, btns, plain = cmdhint.reply(*got, usable)
    await reply_buttons(matcher, text, [Btn(label, cmd, enter=now, style="secondary" if i else "primary") for i, (label, cmd, now) in enumerate(btns)], plain=plain)
    return True


unknown = on_message(priority=99, block=False)       # 排在所有功能后面：认得的指令会拦下消息，走到这里的都是没人认领的


@unknown.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, state: T_State):
    cmd = (state.get("_prefix") or {}).get("command")
    if cmd is not None and not all(x.startswith("changri.") for x in _registered().get("".join(cmd), [""]) if x):
        return                                                         # 用户自己装的扩展的指令：它可能已经办了，不插嘴
    await answer(unknown, bot, event, known=cmd is not None)


# ---------- 找管理员 ----------

ASK_MAX = 300
ASK_GAP = 60
_last_ask: dict[tuple[str, str], float] = {}
find_admin = on_command("找管理员", aliases={"联系管理员"}, priority=10, block=True)


@find_admin.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import qqface
    staff = announce.get_backstage()              # 只发后台群；没设就让玩家自己去找，不退回公告群
    if not staff:
        await find_admin.finish("这里还没法帮你转话给管理员。请直接在 QQ 里找管理员说一声。")
    text = qqface.to_text(args.extract_plain_text()).strip()
    has_image = any(seg.type == "image" for seg in event.get_message())
    if not text:
        head = "图片转不过去，要写几个字。\n" if has_image else ""
        await finish_usage(find_admin, head + "想跟管理员说什么？写在后面一起发，我帮你转过去。\n例：找管理员 我想换个人群", "找管理员 ")
    if len(text) > ASK_MAX:
        await find_admin.finish(f"太长了，最多 {ASK_MAX} 个字，删短一点再发。")
    key, now = (bot.self_id, event.author.member_openid), time.time()
    if (left := int(_last_ask.get(key, 0) + ASK_GAP - now)) > 0:
        await find_admin.finish(f"刚刚帮你转过一条了，{left} 秒后再发。")
    role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
    who, contact = "一位还没建角色的玩家", ""
    if role:
        qqs = roles.qqs_of_role(role["id"])
        who, contact = f"「{role['name']}」", "\nTA 的 QQ：" + "、".join(qqs) if qqs else ""
    try:
        await make_send()(staff[0], staff[1], f"🙋 {who}找管理员：\n{text}{contact}\n机器人没法替你回话，请直接在 QQ 里找 TA。")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[找管理员] 没转到后台群：{e}")
        await find_admin.finish("没能转给管理员。请直接在 QQ 里找管理员说一声。")
    _last_ask[key] = now
    await find_admin.finish("✅ 已经转给管理员了，TA 会在 QQ 里找你。" + ("" if role else "\n管理员看不到你是谁，没写名字的话，过一分钟再发一条说一声。")
                            + ("\n图片转不过去，只转了文字。" if has_image else ""))
