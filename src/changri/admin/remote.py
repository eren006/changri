"""从公网打开设置平台：默认关。开了也有三道防护——
1) 只认「允许的 IP」名单里的来源，和扫码认过的手机（core/phonedoor.py），名单为空就一个人都不放进来（其他人看到的是 404，连登录页都看不到）；
2) 危险操作（机器人密钥、账号、更新、装/删/开关扩展、重启、这个页面本身）公网一律拒绝，只能在服务器本机或隧道里做；
3) 登录仍有按 IP 的失败锁定。
注意：这里是 http 明文，名单只是缩小暴露面，想完全放心请配 HTTPS 域名。"""
import ipaddress
import re

from changri.core import phonedoor
from changri.core.db import get_config

_P = r"^(?:/b/\d+)?"          # 可以带「/b/机器人AppID」前缀
BLOCKED = [re.compile(_P + p) for p in (
    r"/bots(/|$)", r"/accounts(/|$)", r"/update(/|$)", r"/remote(/|$)",
    r"/extensions/(upload|toggle|restart)$", r"/extensions/[^/]+/delete$", r"/https(/|$)", r"/setbackup(/|$)",
)]
LOCAL = {"127.0.0.1", "::1"}


def parse_allow(text: str) -> list:
    """「1.2.3.4, 5.6.7.0/24」→ 网段列表；写错的忽略。"""
    out = []
    for part in re.split(r"[\s,，;；]+", text or ""):
        if not part:
            continue
        try:
            out.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            pass
    return out


def allowed(ip: str, nets: list) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in nets)


def is_blocked_path(path: str) -> bool:
    return any(r.search(path) for r in BLOCKED)


class RemoteGuard:
    """套在设置平台外面、给公网监听用的 WSGI 中间件。"""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        ip = environ.get("REMOTE_ADDR", "")
        if not allowed(ip, parse_allow(get_config("remote_admin_ips", ""))) and not phonedoor.passes(environ.get("HTTP_COOKIE", "")):
            start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"Not Found"]
        if is_blocked_path(environ.get("PATH_INFO", "")):
            start_response("403 Forbidden", [("Content-Type", "text/plain; charset=utf-8")])
            return ["这个操作为了安全，只能在服务器本机或通过隧道里做。".encode()]
        environ["changri.remote"] = True           # 从公网来的：不靠网址区分操作的接口（/m/do）自己再拦一道
        return self.app(environ, start_response)


class LocalProxyFix:
    """Caddy（一键 HTTPS）从本机转过来的请求，REMOTE_ADDR 都是 127.0.0.1：不处理的话，IP 名单、首次设置验证码、登录锁定全会失效。
    只在请求来自本机时才信 X-Forwarded-For / X-Forwarded-Proto（取最后一个，那是 Caddy 自己看到的来源）；
    外面直接连过来的请求自带这两个头也不信。"""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        if environ.get("REMOTE_ADDR", "") in LOCAL:
            fwd = environ.get("HTTP_X_FORWARDED_FOR", "")
            if fwd:
                real = fwd.split(",")[-1].strip()
                try:
                    ipaddress.ip_address(real)
                    environ["REMOTE_ADDR"] = real
                except ValueError:
                    pass
            proto = environ.get("HTTP_X_FORWARDED_PROTO", "").split(",")[-1].strip().lower()
            if proto in ("http", "https"):
                environ["wsgi.url_scheme"] = proto
        return self.app(environ, start_response)


_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>认这台手机</title>
<style>body{margin:0;background:#f7f1e1;color:#2b2412;font:17px/1.6 system-ui,sans-serif}main{max-width:460px;margin:0 auto;padding:64px 22px}h1{font-size:28px;margin:0 0 8px}button{width:100%%;margin-top:28px;padding:16px;border:0;border-radius:16px;background:#85600f;color:#fffdf6;font:600 17px system-ui}p{margin:0;color:#6f6346}
@media(prefers-color-scheme:dark){body{background:#15120b;color:#f1e9d4}p{color:#b5a98c}button{background:#e3b95a;color:#1b1508}}</style>
<main><h1>%s</h1><p>%s</p>%s</main>"""


def door(environ, start_response):
    """扫码认手机的门口，挂在 IP 名单外面。码无效一律跟名单外一样回 404，不露出这里有后台。
    GET = 用浏览器扫的（iPhone）：给一个按钮，防止聊天软件预览链接把码用掉；POST = 用掉码，发门禁。App 带 X-Changri-App，回 JSON。"""
    from urllib.parse import parse_qs
    head = [("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff")]

    def gone():
        start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
        return [b"Not Found"]
    method = environ.get("REQUEST_METHOD")
    html = [("Content-Type", "text/html; charset=utf-8"), *head]
    if method == "GET":
        code = parse_qs(environ.get("QUERY_STRING", "")[:400]).get("c", [""])[0]
        if not phonedoor.code_ok(code):
            return gone()
        import re
        if environ.get("wsgi.url_scheme") != "https" and re.search(r"iPhone|iPad|iPod", environ.get("HTTP_USER_AGENT", "")):
            start_response("200 OK", html)               # iPhone 一律要 HTTPS：先不认，码也不用掉
            return [(_PAGE % ("iPhone 要先开 HTTPS", "在服务器里打开后台，点左边「HTTPS」，照着开好（没有域名也行，免费）。开好以后刷新「扫码」那一页，再扫一次。", "")).encode()]
        start_response("200 OK", html)                   # 码只有字母、数字、- 和 _（code_ok 查过库里有），放进网页是安全的
        return [(_PAGE % ("认下这台手机？", "以后换什么网络都能打开后台。还是要用账号密码登录。",
                          f'<form method="post" action="/app/door"><input type="hidden" name="c" value="{code}"><button>认下这台手机</button></form>')).encode()]
    if method != "POST":
        return gone()
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        n = 0
    if not 0 < n <= 2048:
        return gone()
    f = parse_qs(environ["wsgi.input"].read(n).decode("utf-8", "replace"))
    key = phonedoor.redeem(f.get("c", [""])[0], f.get("name", ["iPhone 或浏览器"])[0], environ.get("HTTP_COOKIE", ""))
    if not key:
        return gone()
    if environ.get("HTTP_X_CHANGRI_APP"):
        import json
        start_response("200 OK", [("Content-Type", "application/json"), *head])
        return [json.dumps({"door": key}).encode()]
    secure = environ.get("wsgi.url_scheme") == "https"
    start_response("303 See Other", [("Location", "/m"), ("Set-Cookie", f"{phonedoor.COOKIE}{environ.get('SERVER_PORT', '0')}={key}; Max-Age={phonedoor.KEEP_DAYS * 86400}; Path=/; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")), *html])
    return [b""]


class AdminGate:
    """挂在后台端口（5091）外面：没开「远程访问」时和以前一样（想让谁连由防火墙/安全组决定）；
    开了以后，从服务器本机以外来的请求只放名单里的 IP，并拒绝危险操作。不再单独占一个端口。"""

    def __init__(self, app):
        self.app = app
        self.guard = RemoteGuard(app)

    def __call__(self, environ, start_response):
        if environ.get("PATH_INFO", "") == "/app/door":
            return door(environ, start_response)
        if get_config("remote_admin_enabled", "0") == "1" and environ.get("REMOTE_ADDR", "") not in LOCAL:
            return self.guard(environ, start_response)
        return self.app(environ, start_response)
