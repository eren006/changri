"""小手机的季度随网址传递，登录状态和表单按季度保存。"""
from contextlib import nullcontext
from http.cookies import SimpleCookie
import re

from . import db


def keys():
    if not hasattr(db, "workspace_key"):
        return []
    from . import seasonstore
    return seasonstore.list_keys()


def scope(k=""):
    if not hasattr(db, "workspace_key"):
        return nullcontext()
    from . import seasonstore
    return seasonstore.use_store(k) if k else seasonstore.original()


def prefix():
    k = getattr(db, "workspace_key", db.current_bot)().partition(":")[2]
    return "/p/q/" + k if k else ""


def select(path, bots, default):
    if path.startswith("/p/q/"):
        match = re.fullmatch(r"/p/q/([0-9a-f]{32})(/p(?:/.*)?)", path)
        if not match:
            return None
        key = match[1]
    elif path.startswith(("/v/", "/p/s/")):
        key = None
    else:
        return default, ""
    found = []
    from . import phoneshare, seasonview
    for bot in bots:
        with db.use_bot(bot):
            available = keys()
            if key:
                if key in available:
                    found.append((bot, key))
                continue
            for k in ["", *available]:
                with scope(k):
                    if path.startswith("/v/"):
                        ok = seasonview.season_for(path.split("/")[2]) is not None
                    else:
                        ok = phoneshare.role_for_token(path[5:].strip("/"))
                    if ok:
                        found.append((bot, k))
    return found[0] if len(found) == 1 else None


def serve(app, env, start):
    root = prefix()
    if not root:
        return list(app(env, start))
    env = env.copy()
    if env["PATH_INFO"].startswith(root + "/"):
        env["PATH_INFO"] = env["PATH_INFO"][len(root):]
    env["SCRIPT_NAME"] = env.get("SCRIPT_NAME", "") + root
    tag = "q_" + root.split("/")[-1] + "_"
    jar = SimpleCookie()
    jar.load(env.get("HTTP_COOKIE", ""))
    env["HTTP_COOKIE"] = "; ".join(name[len(tag):] + "=" + v.coded_value
                                    for name, v in jar.items() if name.startswith(tag))

    def scoped(status, headers, exc_info=None):
        headers = [(name, tag + value if name.lower() == "set-cookie" else value)
                   for name, value in headers]
        return start(status, headers, exc_info) if exc_info else start(status, headers)
    return list(app(env, scoped))


def code_targets(code, bots):
    from . import phonecodes, extensions
    targets = []
    if len(code) != phonecodes.LENGTH:
        return targets
    for bot in bots:
        with scope(), db.use_bot(bot):
            for k in ["", *keys()]:
                with scope(k):
                    if (db.get_config("phone_enabled") == "1" and extensions.is_enabled("phone")
                            and phonecodes.role_for_code(code)):
                        targets.append((bot, k))
    return targets
