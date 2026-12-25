"""定时任务的逻辑（不依赖 QQ/NoneBot，方便测试）：心动信到点派送，以及派送前的两条提醒。"""
import logging
import time

from . import lovemail, messaging
from .announce import get_announce
from .db import get_config, get_conn, set_config

log = logging.getLogger("changri.schedule")


def reminders_due() -> bool:
    """派送前的两条提醒（截止预告、公告群提醒）要不要发：季度真正开始以后（进了 D0，含补戏期）才发。
    没有季度、只是预订了、还在筹备期时都不发：信箱可能还开着，每天催大家投信只会打扰群里。信池里有信照常派送。"""
    from . import season
    return season.phase() == "playing"


def _at(now: time.struct_time, minute: int, days: int = 0) -> float:
    """now 那天（加 days 天）的第 minute 分钟的时间戳。"""
    return time.mktime((now.tm_year, now.tm_mon, now.tm_mday + days, minute // 60, minute % 60, 0, 0, 0, -1))


async def run_lovemail_tick(send: messaging.Send, now: time.struct_time | None = None) -> str:
    """每 30 秒调用一次；返回这一轮做了什么（方便测试）。"""
    if not lovemail.enabled():
        # 心动信关着（比如档期结束自动关了）时，后台「立即派送」照样把信池里剩下的信送出去；
        # 以前这里直接返回，按钮说「30 秒内处理」却什么也没发生，标记一直挂着。
        if get_config("lovemail_deliver_now", "0") != "1":
            return "off"
        set_config("lovemail_deliver_now", "0")
        res = await lovemail.deliver_all(send, get_announce())
        log.info(f"[心动信] 关着时手动派送：{res}")
        return "delivered"
    now = now or time.localtime()
    cur = now.tm_hour * 60 + now.tm_min
    try:
        h, m = (get_config("lovemail_delivery_time", "22:00").replace('"', "").strip() or "22:00").split(":")
        target = int(h) * 60 + int(m)
    except ValueError:
        return "bad-time"
    day = time.strftime("%Y-%m-%d", now)
    announce = get_announce()
    manual = get_config("lovemail_deliver_now", "0") == "1"

    if cur == (target - 10) % 1440 and get_config("lovemail_notice10_day") != day:
        set_config("lovemail_notice10_day", day)
        from . import windows
        if not reminders_due():                              # 没有季度：不催
            return "notice10-skip"
        if get_config("lovemail_notice10", "1") == "0" or lovemail.today_limit() <= 0 or windows.check("lovemail"):  # 后台关了这条提醒，或今天不收信       # 今天不收信（上限 0 / 不在开放时段）就别催大家投
            return "notice10-skip"
        with get_conn() as conn:
            gids = [(r[0], r[1]) for r in conn.execute("SELECT DISTINCT bot_id, group_openid FROM role_groups WHERE kind='main' AND group_openid IS NOT NULL")]
        for bot_id, gid in gids:
            try:
                await send(bot_id, gid, "⌛ 投递截止预告：\n心动信箱将于 10 分钟后截止今天的收稿并开始派送，还没投递的小伙伴要抓紧哦～（之后投的算明天）")
            except Exception as e:  # noqa: BLE001
                log.warning(f"[心动信] 截止预告发送失败：{e}")
        return "notice10"
    if cur == (target - 5) % 1440 and get_config("lovemail_notice5_day") != day:
        set_config("lovemail_notice5_day", day)
        if get_config("lovemail_notice5", "1") == "0" or not reminders_due():   # 后台关了这条提醒，或者没有季度
            return "notice5-skip"
        if announce:
            try:
                await send(*announce, "📬 邮差正在整理信箱，心动信件即将在 5 分钟后开始派送，请注意查收。")
            except Exception as e:  # noqa: BLE001
                log.warning(f"[心动信] 公告群提醒发送失败：{e}")
        return "notice5"
    # 到点派送：目标时间之后 1 小时内没跑过就补跑（机器人刚好重启也不会漏），23 点以后的跨过午夜也补；后台「立即派送」也走这里
    today_passed = cur >= target                                    # 今天的派送时间到了没有
    run_day = day if today_passed else time.strftime("%Y-%m-%d", time.localtime(_at(now, target, -1)))   # 最近一次派送时间是哪天的
    due = (cur - target) % 1440 < 60 and get_config("lovemail_last_run") not in (run_day, day)
    if due and not today_passed:                                    # 过了午夜的补派：只有昨晚派送时间之前投的信还在，才算漏了
        due = any(m["created_ts"] < _at(now, target, -1) for m in lovemail.pool_all())
    if due or manual:
        if due or today_passed:                                     # 派送时间之前点的「立即派送」不占当晚那次
            set_config("lovemail_last_run", run_day)
        if today_passed and not (cur == 1439 and get_config("auto_day_advanced", "") == day):   # 23:59 已经换到新一天了：新一天还没派过
            set_config("lovemail_last_run_key", lovemail.today())   # 这之后投的信算第二天（lovemail.post_key）
        set_config("lovemail_deliver_now", "0")
        res = await lovemail.deliver_all(send, announce)
        tip = get_config("daily_tip", "").strip()
        if tip and announce and tip != "关闭":
            try:
                await send(*announce, tip)
            except Exception as e:  # noqa: BLE001
                log.warning(f"[心动信] 每日提示发送失败：{e}")
        log.info(f"[心动信] 派送：{res}")
        return "delivered"
    return "idle"
