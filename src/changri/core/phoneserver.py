"""小手机的公网监听：所有机器人共用一个端口（默认 5092），网址都是 /p。开关/端口在设置平台改完立刻生效，不用重启。

一个请求属于哪个机器人（按顺序看）：
  1. 网址里带 ?b=<AppID>：设置平台发出的「以 TA 打开」「管理员手机」一次性链接
  2. cookie phone_bot：登录成功时写上（见 phone/app.py 的 after_request）
  3. cookie phone_auth_<AppID 后 6 位>：老版本登录留下的
  4. 在 /p 提交激活码：在所有开着小手机的机器人里找这个码
  5. 都没有：第一个开着小手机的机器人（只开了一个机器人时就是它）
认出来以后，请求交给那个机器人自己的小手机应用，在它的工作区里处理；登录 cookie 仍在各自的工作区里校验，改 cookie 换不了身份。
"""
from __future__ import annotations

import io
import socket
import sys
import threading
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

from . import db as _db, seasonphone
from .db import GLOBAL_CONFIG_PREFIXES, get_config, list_bot_ids, set_config, use_bot

_lock = threading.Lock()
_start_lock = threading.RLock()          # 启停整个过程串行：开机、QQ 号掉线/恢复、后台保存可能同时调 start()，不能各起一个 uvicorn 抢同一个端口
_server: dict = {}                      # {"server", "thread", "port"}
_apps: dict[str, object] = {}           # AppID → 这个机器人的小手机（WSGI）

# Windows 上用 Selector 事件循环，不用默认的 Proactor。
# 起因（作者 2026-12-18 远程排查一台 Windows 装机）：网上乱扫端口的程序连到一半就断，Proactor 接连接时会碰上
# WinError 64「指定的网络名不再可用」，Python 自己的 asyncio（proactor_events._start_serving）就把监听的 socket 关了、再也不接人；
# uvicorn 线程还活着，后台、上报都显示「在运行」，玩家却打不开。Selector 接连接失败只丢这一条，不关监听。
# 这里只有一个网页服务、连接数不多，Selector 在 Windows 上 512 个连接的上限够用。
LOOP = "asyncio:SelectorEventLoop" if sys.platform.startswith("win") else "auto"
DEFAULT_PORT = 5092
PORT_KEY = "phonesrv_port"              # 全局设置（GLOBAL_CONFIG_PREFIXES 里有 phonesrv_）
BOT_COOKIE = "phone_bot"
assert PORT_KEY.startswith(GLOBAL_CONFIG_PREFIXES)


def _admin_port() -> int:
    from .. import config
    return config.admin_port()


# ---------- 端口 ----------

def port() -> int:
    """小手机端口。老版本每个机器人各有 phone_port：第一次读到时取第一个开着小手机的机器人的端口，之后存成全局的。"""
    v = get_config(PORT_KEY, "")
    if v.isdigit():
        return int(v)
    legacy = DEFAULT_PORT
    for bid in phone_bots() or [b for b in list_bot_ids(False) if b]:
        with seasonphone.scope(), use_bot(bid):
            p = get_config("phone_port", "")
        if p.isdigit():
            legacy = int(p)
            break
    set_port(legacy)
    return legacy


def port_of(app_id: str = "") -> int:      # noqa: ARG001  兼容老调用：现在所有机器人同一个端口
    return port()


def retarget(base: str, p: int) -> str:
    import re
    return re.sub(r"^(http://[^/:]+)(:\d+)?(?=/|$)", rf"\g<1>:{p}", base)


def set_port(p: int, *, expected=None) -> None:
    """只修改直连网址。先打开所有目标库，任一写入报错时撤销未提交的修改。"""
    from contextlib import ExitStack
    from . import parallel
    with _start_lock, parallel._lock, ExitStack() as stack:
        shared = stack.enter_context(_db.get_global_conn())
        shared.execute("BEGIN IMMEDIATE")
        old = get_config(PORT_KEY, "")
        if expected is not None and old != expected:
            raise ValueError("小手机的连接设置刚刚变了，请刷新后再试。")
        for bid in list_bot_ids(False):
            if not bid:
                continue
            with seasonphone.scope(), use_bot(bid):
                for key in ["", *seasonphone.keys()]:
                    with seasonphone.scope(key):
                        base = get_config("phone_base_url", "")
                        new = retarget(base, p)
                        if new == base:
                            continue
                        c = shared if _db.LEGACY_SINGLE else stack.enter_context(_db.get_conn())
                        if not c.execute("UPDATE config SET value=? WHERE key='phone_base_url' AND value=?",
                                         (new, base)).rowcount:
                            raise ValueError("玩家网址刚刚变了，请刷新后再试。")
        shared.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (PORT_KEY, str(int(p))))


def _bindable(p: int) -> bool:
    with socket.socket() as s:
        if not sys.platform.startswith("win"):
            # 和 uvicorn 一样开 SO_REUSEADDR：刚关掉的端口（TIME_WAIT）uvicorn 能用，这里也不能误报「被占用」。
            # Windows 上这个选项意思不同（能抢别人正在用的端口），不开。
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", p))
            return True
        except OSError:
            return False


def suggest_port() -> int:
    """从 5092 往后找第一个本机没被别的程序占的端口（正在用的自己的端口也算可用）。"""
    mine = _server.get("port")
    for p in range(DEFAULT_PORT, DEFAULT_PORT + 200):
        if p != _admin_port() and (p == mine or _bindable(p)):
            return p
    return DEFAULT_PORT


def check_port(value: str) -> str:
    """能用返回空串，不能用返回原因。"""
    value = str(value).strip()
    if not (value.isdigit() and 1024 <= int(value) <= 65535):
        return "端口要在 1024–65535 之间"
    p = int(value)
    if p == _admin_port():
        return "不能和设置平台的端口相同"
    if p != _server.get("port") and not _bindable(p):
        return f"{p} 端口被这台机器上别的程序占用了，换一个（建议 {suggest_port()}）"
    return ""


# ---------- 哪些机器人开着小手机 ----------

_bots_cache: tuple[float, list[str]] = (0.0, [])


def phone_bots(fresh: bool = False) -> list[str]:
    global _bots_cache
    now = time.monotonic()
    if not fresh and now - _bots_cache[0] < 3:
        return _bots_cache[1]
    from . import extensions, seasonphone
    out = []
    for bid in list_bot_ids(True):
        if not bid and not _db.LEGACY_SINGLE:          # 单库模式（测试）里机器人 ID 是空串
            continue
        with seasonphone.scope(), use_bot(bid):
            for key in ["", *seasonphone.keys()]:
                with seasonphone.scope(key):
                    if get_config("phone_enabled", "0") == "1" and extensions.is_enabled("phone"):
                        out.append(bid)
                        break
    _bots_cache = (now, out)
    return out


# ---------- 分发 ----------

def _bot_app(app_id: str):
    from .seasonphone import prefix
    key = app_id + prefix()
    app = _apps.get(key)
    if app is None:
        from changri.admin import _secret_key
        from changri.phone.app import create_phone_app
        secret = _secret_key()
        if prefix():
            import hmac
            secret = hmac.new(str(secret).encode(), key.encode(), "sha256").hexdigest()
        app = _apps[key] = create_phone_app(secret)
    return app


def _bot_for_code(code: str, bots: list[str]) -> str:
    from . import phonecodes, phoneshare
    code = code.strip().upper()
    if not code:
        return ""
    for bid in bots:
        with use_bot(bid):
            if phonecodes.role_for_code(code) or phoneshare.token_for_code(code):
                return bid
    return ""


def pick_bot(environ: dict, bots: list[str]) -> str | None:
    """返回机器人 AppID；没有机器人开着小手机返回 None。"""
    if not bots:
        return None
    b = (parse_qs(environ.get("QUERY_STRING", "")).get("b") or [""])[0]
    if b in bots:
        return b
    jar = SimpleCookie()
    try:
        jar.load(environ.get("HTTP_COOKIE", ""))
    except Exception:  # noqa: BLE001  坏 cookie 当没有
        jar = SimpleCookie()
    path = environ.get("PATH_INFO", "")
    if path.startswith("/p/s/"):                        # 亲友链接：按令牌找是哪个机器人的（链接里不带机器人编号）
        from . import phoneshare
        tok = path[len("/p/s/"):].strip("/")
        for bid in bots:
            with use_bot(bid):
                if phoneshare.role_for_token(tok):
                    return bid
    if BOT_COOKIE in jar and jar[BOT_COOKIE].value in bots:
        return jar[BOT_COOKIE].value
    for bid in bots:
        if f"phone_auth_{bid[-6:]}" in jar:
            return bid
    if environ.get("REQUEST_METHOD") == "POST" and environ.get("PATH_INFO", "") in ("/p", "/p/"):
        try:
            n = min(int(environ.get("CONTENT_LENGTH") or 0), 64 * 1024)
        except ValueError:
            n = 0
        body = environ["wsgi.input"].read(n) if n else b""
        environ["wsgi.input"] = io.BytesIO(body)          # 读过的内容放回去，后面 Flask 还要读
        code = (parse_qs(body.decode("utf-8", "replace")).get("code") or [""])[0]
        if found := _bot_for_code(code, bots):
            return found
    return bots[0]


def dispatch(environ, start_response):
    from .db import enter_bot, leave_bot
    bots = phone_bots()
    bid = pick_bot(environ, bots)
    from . import seasonphone
    key = ""
    path = environ.get("PATH_INFO", "")
    if path.startswith("/p/q/") or (path.startswith(("/v/", "/p/s/")) and hasattr(_db, "workspace_key")):
        bid, key = seasonphone.select(path, bots, bid) or (None, "")
    if path in ("/p", "/p/", "/p/me", "/p/me/poll") and bid and not key:
        # 旧应用只认收件箱固定网址。只有唯一季度登录且没有原季登录时才沿用它。
        with use_bot(bid):
            keys = seasonphone.keys()
            if keys:
                jar = SimpleCookie()
                try:
                    jar.load(environ.get("HTTP_COOKIE", ""))
                except Exception:
                    jar = SimpleCookie()
                if ("ChangriTeamApp/" in environ.get("HTTP_USER_AGENT", "")
                        and environ.get("REQUEST_METHOD") == "GET"
                        and not environ.get("QUERY_STRING")):
                    active = [k for k in keys if f"q_{k}_phone_auth_{bid[-6:]}" in jar]
                    if active and f"phone_auth_{bid[-6:]}" not in jar:
                        if len(active) != 1:
                            start_response("409 Conflict", [("Content-Type", "text/plain; charset=utf-8")])
                            return ["有多个季度的登录记录，请从本季的专属链接进入。".encode()]
                        key = active[0]
                        if path != "/p/me/poll":
                            start_response("302 Found", [("Location", "/p/q/" + key + path)])
                            return [b""]
                if not key and get_config("phone_enabled", "0") != "1":
                    if path not in ("/p", "/p/"):
                        start_response("302 Found", [("Location", "/p?choose=1")])
                        return [b""]
                    environ["changri.quarter_login"] = True
    if bid is None:
        start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
        return ["小手机还没开启".encode()]
    tok = enter_bot(bid)
    try:
        with seasonphone.scope(key):
            return seasonphone.serve(_bot_app(bid), environ, start_response)
    finally:
        leave_bot(tok)


# 网页同时最多处理几个请求（a2wsgi 默认 10 个线程）。作者 2026-12-19 定：很多人同时打开时，每个在处理的请求都要占一块内存，
# 用完 Linux 上也不还给系统（实测 16 个并发后从 110MB 涨到 250MB 不回落）；限一下，高峰时有人多等零点几秒，内存不会一下子冲上去。
# 小手机是玩家一起用的，给 8 个；设置平台只有管理员用，给 4 个（app.py 的 ADMIN_WORKERS）。
PHONE_WORKERS = 8


def _build_asgi():
    from a2wsgi import WSGIMiddleware

    from changri.admin.remote import LocalProxyFix
    return WSGIMiddleware(LocalProxyFix(dispatch), workers=PHONE_WORKERS)     # 经 Caddy（HTTPS）转来的请求认出真实来源 IP


# ---------- 启停 ----------

def stop(app_id: str = "") -> None:
    """某个机器人被移除/删除：丢掉它的小手机应用；没有机器人开着小手机了就关掉监听。"""
    _apps.pop(app_id, None)
    if app_id:
        start()
        return
    with _start_lock:
        _stop_server()


def _stop_server() -> None:
    with _lock:
        st = dict(_server)
        _server.clear()
    if st:
        st["server"].should_exit = True
        st["thread"].join(timeout=5)


def start(app_id: str = "") -> str:  # noqa: ARG001  兼容老调用
    """按当前设置启动/重启/关闭监听。返回给界面看的一句话。"""
    with _start_lock:
        return _start()


def _serve(server, p: int) -> None:
    """uvicorn 绑不上端口会 sys.exit(3)：在这里接住，记一条看得懂的话，不让「SystemExit: 3」刷屏。"""
    try:
        server.run()
    except SystemExit:
        from . import errlog
        errlog.record("error", "线程 phone-web", f"小手机没能在 {p} 端口启动：端口被占用（可能是上一个进程还没退干净，或别的程序占着）", "")


def _start() -> str:
    import uvicorn

    if not phone_bots(fresh=True):
        _stop_server()
        return "小手机已关闭"
    p = port()
    with _lock:
        if _server and _server["port"] == p and _server["thread"].is_alive() and _listening(_server["server"]):
            return f"小手机在 {p} 端口运行"
    _stop_server()
    if not _bindable(p):                                     # 端口被别的程序占着：不起 uvicorn（起了也只会 SystemExit: 3）
        return f"没能在 {p} 端口启动（被别的程序占用了），换一个端口试试"
    server = uvicorn.Server(uvicorn.Config(_build_asgi(), host="0.0.0.0", port=p, log_level="warning",
                                           loop=LOOP))
    server.install_signal_handlers = lambda: None          # 只有主线程能装信号处理
    thread = threading.Thread(target=_serve, args=(server, p), name="phone-web", daemon=True)
    thread.start()
    for _ in range(30):                                      # 最多等 3 秒，看有没有真的起来（端口被占会很快退出）
        time.sleep(0.1)
        if server.started or not thread.is_alive():
            break
    if not thread.is_alive():
        return f"没能在 {p} 端口启动（可能被别的程序占用了），换一个端口试试"
    if not server.started:                                   # 3 秒还没起来但线程还活着：照样记下来，下次 start() 能先把它关掉，不会再起一个抢端口
        with _lock:
            _server.update(server=server, thread=thread, port=p)
        return f"小手机正在 {p} 端口启动，稍等几秒刷新看看"
    with _lock:
        _server.update(server=server, thread=thread, port=p)
    return f"小手机已在 {p} 端口运行"


def player_url() -> str:
    """玩家打开小手机的网址（…/p）。还没填网址时（0.22.4 起默认打开，没人去后台点过「开启」）按这台机器的公网 IP 和端口补上，存下来以后不再查。"""
    base = get_config("phone_base_url", "").rstrip("/")
    if not base:
        from . import netcheck
        base = netcheck.default_base_url().rstrip("/")
        if base:
            set_config("phone_base_url", base)
    from . import seasonphone
    return f"{base}{seasonphone.prefix()}/p" if base else ""


def _listening(server) -> bool:
    """监听的 socket 还开着没有。uvicorn 还没起来（started 之前）算开着，等它起；
    起来以后所有监听 socket 都被关了（见上面 LOOP 的说明）就是 False，ensure() 会重开。"""
    if not getattr(server, "started", False):
        return True
    try:
        socks = [s for srv in getattr(server, "servers", None) or [] for s in (srv.sockets or ())]
    except Exception:  # noqa: BLE001  读不了就当开着，别因为查不了反复重启
        return True
    return bool(socks) and any(s.fileno() != -1 for s in socks)


def running() -> bool:
    """小手机的网页现在是不是由这个进程在跑、而且真的在接人（不看端口上是谁：别的程序占着 5092 时这里是 False）。"""
    with _lock:
        if not (bool(_server) and _server["thread"].is_alive() and _server["port"] == port()):
            return False
        srv = _server["server"]
    return _listening(srv)


def _door_closed() -> bool:
    """线程还活着、端口也对，但监听已经被关了（Windows 上碰到半截断开的连接）。"""
    with _lock:
        if not (_server and _server["thread"].is_alive() and _server["port"] == port()):
            return False
        srv = _server["server"]
    return not _listening(srv)


def start_all() -> None:
    start()


def ensure() -> None:
    """该开没开、该关没关时，按设置启停一次（机器人同步每 5 秒调一次）。
    起因：新装时开机那一刻还没有机器人，start() 判「小手机已关闭」；之后在向导里加了机器人，机器人几秒内自动连上，
    小手机却一直没监听，后台还显示开着，要重启长日bot 才好。增删、停用机器人，端口被别的程序占着后又放开，都靠这里跟上。"""
    want = bool(phone_bots(fresh=True))
    if want and _door_closed():
        from . import errlog
        errlog.record("error", "线程 phone-web", f"小手机的 {port()} 端口突然不接人了（程序还在跑），已经自动重新打开", "")
    if want != running():
        start()
