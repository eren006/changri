"""QQ 号断线提醒：掉线满 30 分钟还没连回来（「QQ 号掉线时」能改），用卡拉往后台群（没设就公告群）发一条；恢复了再发一条。不发就记日志。
掉线备案（core/outage.py，默认开）：掉线时通知所有玩家暂停 QQ 群回戏、自动打开小手机并发激活码；恢复后关回去、@ 大家回 QQ 群。
同时开着几个季度时，小号是共用的：掉没掉线每轮只查一次，再给每个没收尾的季度各提醒一遍、各自切到小手机。"""
import asyncio
import time

import nonebot
from nonebot import logger

from changri.core import admins, announce, errlog, messaging, outage, qqmanager, roomnames, season, seasonstaff, seasonwork
from changri.core.db import current_bot, get_int, per_bot
from changri.core.qqsend import make_send, send_to_group

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402


LINK_SOURCE = "QQ 号掉线提醒"
# 作者 2026-12-01：QQ 号掉线是登录 QQ 号的那个程序的事，不是长日bot 的问题，要在提醒里说清楚
CLIENT_HINT = "这不是长日bot 的问题：请检查你的 LLBot、NapCat 或 SnowLuma（登录这个 QQ 号的程序），在里面重新扫码登录。"


async def _notify(text: str) -> None:
    ann = announce.get_staff_notice()          # 后台群优先，没设退回公告群
    bot = nonebot.get_bots().get(ann[0]) if ann else None
    # 发不出去的都是装的人自己的设置问题：记成「要你设置」只留在本机后台，不发给作者（作者 2026-12-01 定）
    if not bot:
        logger.info(f"[QQ号监听] {text}（没有设后台群/公告群或机器人不在线，只记日志）")
        errlog.note_setup(LINK_SOURCE, text.lstrip("⚠️✅ ") + "（这条本来要发到后台群提醒管理员，但还没设后台群或公告群，或者机器人这会儿不在线，所以只记在这里。"
                          f"想在群里收到：管理员在要用的群里发「设为后台群{seasonstaff.suffix()}」。）")
        return
    try:
        await send_to_group(bot, ann[1], text)
    except Exception as e:  # noqa: BLE001
        logger.info(f"[QQ号监听] 提醒发送失败：{e}")
        rule = errlog.setup_rule(str(e))
        errlog.note_setup(LINK_SOURCE, "QQ 号掉线 / 恢复的提醒没发到后台群。" + (rule[1] if rule else
                          "常见原因：这个群里机器人没打开「主动发言」，请群主在 群设置 → 群机器人 → 管理 → 点机器人 里打开「机器人主动在群聊内发言」。"),
                          f"{text}\n{e}")


async def _dm_admins(text: str, told: set[str] | None = None) -> int:
    """told 记着已经私聊过的人：同一个人管几个季度时只发一次。用官方机器人私聊这个机器人登记过的每位管理员。官方接口私聊有限制（要对方开过私聊/在白名单），发不出去只记日志。返回送达几个人。"""
    bid = current_bot()
    bot = nonebot.get_bots().get(bid)
    if not bot:
        logger.info(f"[QQ号监听] 机器人 {bid} 不在线，没法私聊管理员")
        errlog.note_setup(LINK_SOURCE, "机器人这会儿不在线，没能私聊管理员告诉他们 QQ 号的情况。机器人连回来以后会照常提醒。", text)
        return 0
    n = 0
    for a in admins.list_admins():
        if a["bot_id"] != bid or (told is not None and a["member_openid"] in told):
            continue
        if told is not None:
            told.add(a["member_openid"])
        try:
            await bot.send_to_c2c(openid=a["member_openid"], message=text)
            n += 1
        except Exception as e:  # noqa: BLE001
            who = a["note"] or "一位管理员"
            logger.info(f"[QQ号监听] 私聊管理员 {a['note'] or a['member_openid'][:8]} 失败：{e}")
            rule = errlog.setup_rule(str(e))
            errlog.note_setup(errlog.DM_SOURCE, f"没能私聊「{who}」告诉 TA QQ 号的情况。" + (rule[1].split("：", 1)[1] if rule else
                              "QQ 没让机器人发这条私聊。"), f"{text}\n{e}")
    return n


async def _notify_cmd(app_id: str, text: str) -> None:
    from changri.core.db import use_bot
    with use_bot(app_id):
        await _notify(text)


if _notify_cmd not in qqmanager._notifiers:
    qqmanager.add_notifier(_notify_cmd)


@scheduler.scheduled_job("interval", seconds=30, id="qqlink_watch", max_instances=1, coalesce=True)
@per_bot
async def _tick():
    """只在原季度跑一次（seasonwork.tick）：小号共用，qqmanager.watch 一次掉线只报一回，逐季各查一遍会只有第一个季度知道。"""
    from changri.core import qqpool
    secs = get_int("qqlink_alert_secs", qqmanager.ALERT_AFTER)
    every, live = ["", *seasonwork.extra_keys()], seasonwork.live_keys()
    # 原季度已经收尾、只剩新季度在开时，不再往原季度的群里发；一个季度都没开时照旧发到原来的群
    notify = ([""] if not live or season.phase() != "none" or season.booked() else []) + live
    for k in every:
        with seasonwork.scope(k):
            for lid in outage.gone_links():                     # 掉线的号被管理员删掉了：不会再「恢复」，直接收尾
                try:
                    await _fallback_off(lid, outage.GONE_TEXT)
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[掉线备案] 删掉的 QQ 号 {lid} 没收好尾，30 秒后再试：{e}")
    for ln in qqpool.links():
        if not ln["enabled"]:
            continue
        res = qqmanager.watch(current_bot(), time.time(), secs, ln["id"])
        if res:
            kind, reason = res
            st = qqmanager.link_status(current_bot(), ln["id"])
            who = f"QQ {st['self_id']}（{ln['name']}）" if st["self_id"] else f"监听用的 QQ 号「{ln['name']}」"
            text = (f"⚠️ {who} 掉线了：{reason}。听群消息、改群名暂时不能用。"
                    f"{CLIENT_HINT}" if kind == "alert" else f"✅ {who} 已恢复连接。")
            told: set[str] = set()
            for k in dict.fromkeys([*notify, ""]):              # 原季度的管理员总要私聊到
                try:
                    with seasonwork.scope(k):
                        if k in notify:
                            await _notify(text)
                        await _dm_admins(text, told)            # 群里有没有发出去，都再私聊每位管理员一份
                except Exception as e:  # noqa: BLE001  一个季度发不出去，不耽误别的季度
                    logger.warning(f"[QQ号监听] 有一个季度没提醒到：{e}")
        # 掉线备案按「现在的状态」做，不只在提醒的那一下做：这一轮没做成（出错、机器人刚好不在线），下一轮（30 秒后）接着做。
        # 做成了 outage 里就记着这个号，不会重复通知。
        for k in every:
            try:
                with seasonwork.scope(k):
                    down = ln["id"] in outage.down_links()
                    if k in notify and not down and qqmanager.alerted(current_bot(), ln["id"]) and outage.enabled():
                        await _fallback_on(ln["id"])
                    elif down and not qqmanager.down_reason(current_bot(), ln["id"]):
                        await _fallback_off(ln["id"])
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[掉线备案] QQ 号 {ln['id']} 这一轮没做成，30 秒后再试：{e}")


@scheduler.scheduled_job("interval", seconds=30, id="qqlink_names", max_instances=1, coalesce=True)
@per_bot
async def _tick_names():
    """掉线时没改成的群名，小号恢复后自动补上。"""
    n = await roomnames.retry_owed(current_bot())
    if n:
        logger.info(f"[房间群] 补改了 {n} 个群名")


async def _tell_players(text_for) -> int:
    """给每个玩家的个人群发一条（@ 本人）。text_for(role_id) -> 文字。返回送达几个人。"""
    send, n = make_send(), 0
    for rid in outage.players():
        try:
            ok, *_ = await messaging.push_to_role_ex(rid, text_for(rid), send, True)
            n += bool(ok)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[掉线备案] 通知角色 {rid} 失败：{e}")
    return n


async def _fallback_on(link_id: int) -> None:
    res = await asyncio.to_thread(outage.start, link_id)      # 里面会启动小手机（要等几秒）：放到线程里，不卡住机器人
    if not res["first"]:
        return                                                          # 已经有号掉线、大家已经切到小手机了
    n = await _tell_players(outage.down_text)
    missing = outage.ready()
    tail = "" if not missing else "\n⚠️ 掉线备案没准备好：" + "；".join(missing) + "。玩家可能打不开小手机。"
    await _notify(("📱 已自动打开小手机，" if res["phone_opened"] else "📱 ") + f"已通知 {n} 位玩家暂停 QQ 群回戏、到小手机上接着写（激活码已发到各自的个人群）。" + tail)


async def _fallback_off(link_id: int, text: str = outage.UP_TEXT) -> None:
    res = await asyncio.to_thread(outage.end, link_id)        # 里面会关小手机（要等它收尾）：同上
    if not res["all_clear"]:
        return
    n = await _tell_players(lambda rid: text)
    await _notify(f"✅ 已通知 {n} 位玩家回 QQ 群接着回戏" + ("，自动打开的小手机已关回去。" if res["phone_closed"] else "。"))
