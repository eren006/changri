"""QQ 号像不像真的。QQ 号最大到 4294967295（10 位），小号程序遇到更大的数会拒绝整条消息；
以前绑定只查「5 到 12 位数字」，有人把手机号（11 位）绑成 QQ 号，凡是 @ 到他的群提示就整条发不出去。"""
import re

MAX = 4294967295


def problem(qq: str) -> str:
    """绑定时用：能当 QQ 号返回空串，否则是给玩家看的原因和怎么办。"""
    if not re.fullmatch(r"[0-9]{5,12}", qq or ""):
        return "QQ 号要是 5 到 10 位数字，请核对后再试一次。"
    if int(qq) > MAX or qq.startswith("0"):
        return ("这个不是 QQ 号，看着像手机号。" if re.fullmatch(r"1[3-9][0-9]{9}", qq) else "没有这样的 QQ 号，可能多打了数字。") + "请打开 QQ，点左上角自己的头像，看资料里写的 QQ 号，再试一次。"
    return ""


def can_at(qq: str) -> bool:
    """发消息时用：这个号能不能拿去 @。以前绑进来的错号在这里跳过，不挡住整条消息。"""
    return bool(re.fullmatch(r"[0-9]+", str(qq))) and 0 < int(qq) <= MAX
