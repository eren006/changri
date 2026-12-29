"""接入新官骰前的检查。仅在主账号操作后向已核对的群发送固定测试文字。"""
import time
from . import botconf, official_move as move

TEXT = "这是更换官骰前的发言测试，不用回复。"


def credentials(bid, secret):
    result = botconf.test_credentials(bid, secret)
    if not result.get("ok"):
        reason = {
            "secret": "新官骰的编号或密钥不对。请从同一个新官骰的开发设置里重新复制。",
            "whitelist": "这台机器还不能连接新官骰。请在 QQ 开放平台的白名单里添加这台机器的公网地址，保存后再试。",
        }
        raise move.Stop(reason.get(result.get("step"), "暂时连不上 QQ，请检查网络后再试。"))


def connected(bid):
    import nonebot
    try:
        bot = nonebot.get_bots().get(bid)
        return bot if bot and bot.ready and str(bot.self_id) == bid else None
    except (ValueError, RuntimeError):
        return None


def groups(p):
    seen = set()
    for row in p["rows"]:
        if not row.get("match") or row.get("blocked") or row.get("code"):
            continue
        gid = row["match"][0]
        if gid in seen:
            continue
        seen.add(gid)
        evidence = p.get("checks", {}).get(gid, {})
        yield dict(id=row["id"], name=row["label"], season=row["season"], key=row["key"], group=gid,
                   plain=bool(evidence.get("plain")), push=evidence.get("push"),
                   waiting=evidence.get("until", 0) > time.time())


def warnings(p):
    return [dict(name=g["name"], season=g["season"], key=g["key"], plain=g["plain"], push=g["push"])
            for g in groups(p) if not (g["plain"] and g["push"])]


def ensure(p, accepted):
    move.require(connected(p["new"]), "新官骰还没连上。请稍后刷新，仍未连上时请检查新官骰设置。")
    checks = list(groups(p))
    move.require(not any(g["waiting"] for g in checks), "还在检查群发言，请稍后刷新进度。")
    incomplete = [g for g in checks if not (g["plain"] and g["push"])]
    move.require(not incomplete or accepted, "还有群没测完或未通过。请先检查，或勾选确认后继续。")


def ordinary(bid, gid):
    # 不保存聊天内容。仅记录新官骰在本次核对后收到过普通消息。
    p = move.state()
    if p.get("new") != bid or p.get("review") or p.get("checks", {}).get(gid, {}).get("plain"):
        return
    if not any(g["group"] == gid for g in groups(p)):
        return
    with move.edit(p["ticket"]) as (_, plan):
        if not plan.get("review") and any(g["group"] == gid for g in groups(plan)):
            plan.setdefault("checks", {}).setdefault(gid, {})["plain"] = True


async def test_message(bot, gid):
    from changri.app import _original_group_send
    return await _original_group_send(bot, gid, TEXT)


async def probe(ticket, rid):
    from . import outbound
    with move.edit(ticket) as (_, p):
        move.require(not p.get("review") and all(r.get("match") and not r.get("code") for r in p["rows"]))
        row = next((g for g in groups(p) if g["id"] == rid), None)
        move.require(row and not row["waiting"] and not row["push"], "该群已测试或正在检查，请刷新进度。")
        bid, gid = p["new"], row["group"]
        move.require(connected(bid), "新官骰不在线，请先检查连接。")
        nonce = move.secrets.token_hex(12)
        p.setdefault("checks", {}).setdefault(gid, {}).update(until=time.time() + 90, nonce=nonce, push=False)
    success = False
    try:
        async with outbound.turn("official", bid, bid + ":" + row["key"]):
            with move.edit(ticket) as (_, p):
                evidence = p.get("checks", {}).get(gid, {})
                bot = connected(bid)
                move.require(bot and not p.get("review") and move.pending(bid)
                             and evidence.get("nonce") == nonce and evidence["until"] > time.time()
                             and any(g["id"] == rid and g["group"] == gid for g in groups(p)))
            answer = await test_message(bot, gid)
            success = bool(getattr(answer, "id", None))
    except move.Stop:
        raise
    except Exception:
        raise move.Stop("没能确认发言成功。请先看原群有没有收到消息，再检查群设置。") from None
    finally:
        with move.edit(ticket) as (_, p):
            evidence = p.get("checks", {}).get(gid, {})
            if evidence.get("nonce") == nonce:
                evidence.update(until=0, push=success)
    move.require(success, "没能确认发言成功。请先看原群，再检查群设置。")
