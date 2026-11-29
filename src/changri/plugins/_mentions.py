"""消息里 @ 了哪些真人（下划线开头，不是插件）。机器人自己和 @全体 不算，按出现顺序去重。"""


def mentioned(event) -> list[str]:
    out = []
    for m in getattr(event, "mentions", None) or []:
        if getattr(m, "scope", None) == "single" and not getattr(m, "bot", False) and not getattr(m, "is_you", False):
            openid = getattr(m, "member_openid", "")
            if openid and openid not in out:
                out.append(openid)
    return out
