"""备份设置（存到长日官网这一半）：恢复码、加密、上传、找回、每天自动存。存什么、怎么恢复在 core/setbackup.py。

怎么保密（作者 2026-12-24 定要连密钥一起存）：
- 恢复码只在这台机器上生成（一台机器一个，管着所有机器人）。从它算出两样东西：一个「门牌」（token），官网只存门牌的哈希，用来认是谁的；
  一把钥匙，在这台机器上把机器人密钥、QQ 小号的连接锁好再传。钥匙和恢复码本身从不传出去，所以官网那边打不开那一份。
- 普通设置只压缩、不锁：码丢了、作者帮忙补一个新码以后，还能找回来。锁着的那一份补不回来，补码时官网直接删掉。
- 作者补的码官网见过，所以只用来找回这一次：找回以后马上换成这台机器自己生成的新码。
- 密钥、口令、恢复码不进运行记录、不进报错、不进「存到自己电脑」的文件。这个文件里写日志只写出错的种类，不写内容。

什么时候存：每天夜里最多一次，跟上次一样就不传；换季收尾清空之前先在本机放一份、后台慢慢传（传不上去不影响收尾）；管理员点「现在存一份」一天最多 10 次。
状态放在 data/settings_backup/state.json（只有这个程序能读），里面有恢复码：后台要能再看一遍。
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import os
import re
import secrets as _secrets
import threading
import time
import urllib.error
import urllib.request
import zlib

from ..paths import DATA_DIR
from . import setbackup

log = logging.getLogger(__name__)
DEFAULT_URL = "https://system.changri.work/api/setbackup"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 没有 I O 0 1，抄的时候不会认错
CODE_LEN = 16
MANUAL_PER_DAY = 10
NIGHT = (2, 6)                       # 夜里几点到几点之间存（每台机器在里面错开，不会一起涌过来）
LATE = 26 * 3600                     # 夜里不开机的：离上次看过这么久了，白天也存
RETRY = 3600                         # 没存上，隔多久再试
OUTBOX_MAX = 3
MAX_UP = 1024 * 1024                 # 压缩以后最大多少
_lock = threading.RLock()
_sending = threading.Lock()


class CloudError(Exception):
    """没办成；文字直接给管理员看。kind：net 连不上 / nocode 没有这个码 / 其他。"""

    def __init__(self, text: str, kind: str = ""):
        super().__init__(text)
        self.kind = kind


NET = "现在连不上长日官网。检查一下这台服务器能不能上网，过一会儿再试。"
WHY = {"nocode": "没有找到这个恢复码对应的备份。检查一下有没有抄错或少抄；如果是换过恢复码，要用最新的那个。",
       "limit": "试得太多了，先歇一个小时再来。", "full": "长日官网现在存不下了，请到交流群告诉作者。可以先用「存到自己电脑」。",
       "big": "这台机器的设置太多，长日官网存不下。请用「存到自己电脑」。"}


# ---------- 本机的状态 ----------

def _dir():
    d = DATA_DIR / "settings_backup"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write(p, data: bytes) -> None:
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, p)


def state() -> dict:
    try:
        d = json.loads((_dir() / "state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _update(**kw) -> dict:
    with _lock:
        st = {**state(), **kw}
        _write(_dir() / "state.json", json.dumps(st, ensure_ascii=False).encode())
        return st


def on() -> bool:
    return bool(state().get("code"))


# ---------- 恢复码 ----------

def new_code() -> str:
    return "".join(_secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def show(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def norm(text: str) -> str:
    """管理员填的恢复码：大小写、空格、横线都不计较。不像恢复码返回空串。"""
    import unicodedata
    s = re.sub(r"[\s\-–—_－]+", "", unicodedata.normalize("NFKC", str(text or ""))).upper()
    return s if len(s) == CODE_LEN and all(c in ALPHABET for c in s) else ""


def derive(code: str) -> tuple[str, bytes]:
    """恢复码 → (门牌, 钥匙)。官网补码时用同一个算法（tools/console/setbackup.py），两边要一样。"""
    k = hashlib.pbkdf2_hmac("sha256", code.encode(), b"changri-settings-backup-v1", 200_000, 64)
    return k[:32].hex(), k[32:]


# ---------- 锁起来的那一份：机器人密钥、QQ 小号 ----------

def _get_private() -> dict:
    from . import botconf, pool, qqpool
    from .db import list_bot_ids, use_bot
    small = {}
    for b in list_bot_ids(False):
        if not b:
            continue
        with use_bot(b):
            qqpool.ensure_links()
            names = {ln["id"]: ln["name"] for ln in qqpool.links()}
            sets = {g["real_gid"]: g["set_name"] for g in pool.all_groups() if g["bot_id"] == b and pool.is_qq_only(g)}
            d = {"links": [{k: ln[k] for k in ("name", "url", "token", "enabled")} for ln in qqpool.links()],
                 "groups": [{"gid": g["gid"], "link": names.get(g["link_id"], ""), "kind": g["kind"], "note": g["note"], "set": sets.get(g["gid"], "")} for g in qqpool.list_groups()],
                 "auth": sorted(qqpool.auth_qqs())}
        if d["links"] or d["groups"]:
            small[b] = d
    return {"bots": [{k: a[k] for k in ("app_id", "secret", "note", "enabled")} for a in botconf.list_accounts()], "small": small}


def lock(key: bytes, d: dict) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    n = os.urandom(12)
    return n + AESGCM(key).encrypt(n, gzip.compress(setbackup.dump(d), mtime=0), b"changri-setbackup")


def unlock(key: bytes, raw: bytes) -> dict | None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        d = json.loads(gunzip(AESGCM(key).decrypt(raw[:12], raw[12:], b"changri-setbackup")))
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001  打不开就是打不开，不写日志
        return None


def gunzip(raw: bytes) -> bytes:
    """解压，超过上限就停（别人给的文件可能是故意做大的）。"""
    z = zlib.decompressobj(31)
    out = z.decompress(raw, setbackup.MAX_BYTES + 1)
    if len(out) > setbackup.MAX_BYTES or not z.eof:
        raise ValueError("too big or broken")
    return out


# ---------- 跟官网说话 ----------

def _url() -> str:
    return os.environ.get("CHANGRI_SETBACKUP_URL") or DEFAULT_URL


def _call(what: str, body: dict) -> dict:
    from . import updater
    if updater.offline() and not updater._local(_url()):
        raise CloudError(NET, "net")
    raw = b""
    try:
        req = urllib.request.Request(f"{_url()}/{what}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": "changri-bot"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:      # noqa: S310
                raw = r.read(4 * MAX_UP)
        except urllib.error.HTTPError as e:
            raw = e.read(4096)
        d = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log.info("[备份设置] 连不上官网（%s）", type(e).__name__)
        raise CloudError(NET, "net") from None
    if not isinstance(d, dict) or not d.get("ok"):
        why = str(d.get("why") or "") if isinstance(d, dict) else ""
        raise CloudError(WHY.get(why, NET), why or "net")
    return d


def _build(kind: str, now: float | None = None) -> tuple[dict, str]:
    """现在的设置打成要传的样子：(请求内容（不带门牌）, 内容的哈希)。"""
    from . import botconf, usage
    st = state()
    _token, key = derive(st["code"])
    p = setbackup.pack(now=now)
    data, locked, priv = gzip.compress(setbackup.dump(p), 9, mtime=0), b"", b""
    if st.get("secrets"):
        with setbackup.original_scope():
            d = _get_private()
        priv, locked = setbackup.dump(d), lock(key, d)
    if len(data) + len(locked) > MAX_UP:
        raise CloudError(WHY["big"], "big")
    b64 = lambda x: base64.b64encode(x).decode()
    names = "、".join(a["note"] or a["app_id"][-4:] for a in botconf.list_accounts())[:80]
    return ({"kind": kind, "ts": p["made"], "data": b64(data), "locked": b64(locked), "version": p["version"], "install": usage.install_id(), "names": names},
            setbackup.content_hash(p, priv))


def _send(body: dict, code: str) -> None:
    try:
        _call("save", {**body, "token": derive(code)[0]})
    except CloudError as e:
        if e.kind == "nocode":
            raise CloudError("长日官网上已经没有这台机器的备份了，可能是在别的机器上停掉了，或者恢复码换过。点「停止」，再重新打开一次就好。", "nocode") from None
        raise


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


# ---------- 开、关、存 ----------

def start(with_secrets: bool, now: float | None = None) -> str:
    """同意以后开始存，马上存第一份。返回恢复码；存不上就当没开，抛 CloudError。"""
    with _sending:
        if on():
            return state()["code"]
        code, now = new_code(), now or time.time()
        _write(_dir() / "state.json", json.dumps({"code": code, "secrets": bool(with_secrets)}).encode())
        try:
            body, h = _build("first", now)
            _send(body, code)
        except BaseException:
            (_dir() / "state.json").unlink(missing_ok=True)
            raise
        _update(ok=int(now), hash=h, looked=int(now), err="", seen=0)
        return code


def save_now(now: float | None = None) -> str:
    """「现在存一份」。返回给管理员看的结果。"""
    now = now or time.time()
    with _sending:
        st = state()
        if not st.get("code"):
            raise CloudError("还没有打开备份。先点「同意，开始存」。")
        _settle_code()
        st = state()
        used = st.get("manual", {}).get("n", 0) if st.get("manual", {}).get("day") == _today(now) else 0
        body, h = _build("manual", now)
        if h == st.get("hash"):
            _update(looked=int(now))
            return "跟上次存的一样，不用再存一份。"
        if used >= MANUAL_PER_DAY:
            raise CloudError(f"今天已经手动存了 {used} 次，明天再点。改过的设置今天夜里也会自动存。")
        _send(body, st["code"])
        _update(ok=int(now), hash=h, looked=int(now), err="", manual={"day": _today(now), "n": used + 1})
        return "存好了。"


def set_secrets(want: bool) -> str:
    """「密钥和小号也一起存」的开关。关掉时把官网上已经存的那几份锁着的也删掉。"""
    with _sending:
        st = state()
        if not st.get("code"):
            return "还没有打开备份。"
        if not want:
            _call("droplocked", {"token": derive(st["code"])[0]})
            _update(secrets=False, hash="")
            for p in _outbox():                             # 还没传上去的那几份也去掉
                d = json.loads(p.read_text(encoding="utf-8"))
                _write(p, json.dumps({**d, "locked": ""}).encode())
            return "关掉了。官网上存过的密钥和小号连接已经删掉，别的设置照常存。"
        _update(secrets=True, hash="")
    try:
        save_now()
    except CloudError as e:
        return f"打开了。这次还没存上：{e}夜里会自动再试。"
    return "打开了，已经一起存好。"


def rotate() -> str:
    """换一个恢复码：旧的马上不能用。以前那几份锁着的用旧码锁的，一起删掉，马上用新码存一份。"""
    with _sending:
        _settle_code()
        old = state().get("code")
        if not old:
            raise CloudError("还没有打开备份。")
        return _rotate(old)


def _rotate(old: str) -> str:
    code = new_code()
    _update(next=code)                                      # 先记下来：官网换好了、这边却断电的话，下次还找得回来
    _call("rotate", {"token": derive(old)[0], "new": derive(code)[0]})
    for p in _outbox():
        p.unlink(missing_ok=True)
    _update(code=code, next="", hash="", seen=0)
    try:
        body, h = _build("auto")
        _send(body, code)
        _update(ok=int(time.time()), hash=h, looked=int(time.time()), err="")
    except CloudError as e:                                 # 码已经换好了，只是新的一份没存上：夜里再存
        _update(err=str(e), tried=int(time.time()))
    return code


def _settle_code() -> None:
    """上次换码换到一半（网断了、停电了）：两个码都问一下官网，留下认得的那个。"""
    st = state()
    nxt = st.get("next")
    if not nxt:
        return
    try:
        _call("list", {"token": derive(nxt)[0]})
        _update(code=nxt, next="", hash="", seen=0)
    except CloudError as e:
        if e.kind == "nocode":
            _update(next="")


def stop() -> None:
    """停止，并删掉官网上存的全部。官网没删成就不算停，抛 CloudError。"""
    with _sending:
        st = state()
        if not st.get("code"):
            return
        _settle_code()
        st = state()
        try:
            _call("stop", {"token": derive(st["code"])[0]})
        except CloudError as e:
            if e.kind != "nocode":
                raise
        for p in _outbox():
            p.unlink(missing_ok=True)
        (_dir() / "state.json").unlink(missing_ok=True)


# ---------- 自动存 ----------

def _slot() -> int:
    """这台机器在夜里的第几分钟存：按实例编号错开。"""
    from .usage import install_id
    return int(hashlib.sha256(install_id().encode()).hexdigest(), 16) % ((NIGHT[1] - NIGHT[0]) * 60 - 30)


def due(now: float) -> bool:
    st = state()
    if not st.get("code") or now - st.get("tried", 0) < RETRY:
        return False
    looked = st.get("looked", 0)
    if now - looked >= LATE or looked > now + 86400:
        return True
    t = time.localtime(now)
    m = t.tm_hour * 60 + t.tm_min - NIGHT[0] * 60
    return _slot() <= m < (NIGHT[1] - NIGHT[0]) * 60 and _today(looked) != _today(now)


def tick(now: float | None = None) -> str:
    """定时来看一次（plugins/botsync）：先把收尾前那几份传上去，再看今天要不要存。返回做了什么。"""
    now = now or time.time()
    if not on() or not _sending.acquire(blocking=False):
        return ""
    try:
        _settle_code()
        st = state()
        if _outbox() and now - st.get("tried", 0) >= RETRY:
            _flush(now)
        if not due(now):
            return ""
        try:
            body, h = _build("auto", now)
            if h == st.get("hash"):
                _update(looked=int(now), err="")
                return "same"
            _send(body, st["code"])
        except CloudError as e:
            _update(tried=int(now), err=str(e), **({"looked": int(now)} if e.kind == "big" else {}))
            return "failed"
        _update(ok=int(now), hash=h, looked=int(now), err="")
        return "saved"
    finally:
        _sending.release()


def _outbox() -> list:
    return sorted(_dir().glob("wipe-*.json"))


def _flush(now: float) -> None:
    code = state().get("code")
    for p in _outbox():
        try:
            _send(json.loads(p.read_text(encoding="utf-8")), code)
        except CloudError as e:
            if e.kind in ("big", "bad"):
                p.unlink(missing_ok=True)
                continue
            _update(tried=int(now), err=str(e))
            return
        except (OSError, ValueError):
            pass
        p.unlink(missing_ok=True)
        _update(ok=int(now), err="")


def before_wipe() -> None:
    """换季收尾要清空叫法、小类、短信种类了：先留一份。只写本机文件，上传放到后台线程；出什么错都不能拦住收尾。"""
    try:
        if not on():
            return
        now = time.time()
        body, _h = _build("wipe", now)
        _write(_dir() / f"wipe-{int(now)}.json", json.dumps(body).encode())       # 密钥那一份是锁好的，不会明着落在硬盘上
        for p in _outbox()[:-OUTBOX_MAX]:
            p.unlink(missing_ok=True)

        def run():
            try:
                with _sending:
                    _flush(time.time())
            except Exception as e:  # noqa: BLE001
                log.warning("[备份设置] 收尾前的那一份还没传上去（%s），过一小时再试", type(e).__name__)
        threading.Thread(target=run, daemon=True, name="setbackup-wipe").start()
    except Exception as e:  # noqa: BLE001
        log.warning("[备份设置] 收尾前没留成备份（%s）", type(e).__name__)


# ---------- 找回 ----------

def find(text: str, copy: int = 0) -> dict:
    """用恢复码找。返回 {code, copies: [{id, ts, kind, locked}], copy, pack, private, reissued}，默认打开最新的一份。"""
    code = norm(text)
    if not code:
        raise CloudError(f"恢复码是 {CODE_LEN} 个字母和数字，像 {'-'.join(['ABCD'] * 4)} 这样。检查一下有没有少抄、多抄。")
    token, key = derive(code)
    got = _call("list", {"token": token})
    copies = got.get("copies") or []
    if not copies:
        raise CloudError(WHY["nocode"], "nocode")
    copy = copy if any(c["id"] == copy for c in copies) else copies[0]["id"]
    one = _call("get", {"token": token, "id": copy})
    try:
        pack = setbackup.load(gunzip(base64.b64decode(one["data"])))
        locked = base64.b64decode(one.get("locked") or "")
    except (KeyError, ValueError, zlib.error):
        raise CloudError("这一份备份坏了，打不开。换一份日期早一点的试试。") from None
    return {"code": code, "copies": copies, "copy": copy, "pack": pack, "private": unlock(key, locked) if locked else None, "reissued": bool(got.get("reissued"))}


def add_accounts(priv: dict | None) -> list[str]:
    """把备份里的机器人接回来。这台机器上已经有的不动（密钥可能是后来换过的）。返回接回来的名字。"""
    from . import botconf
    out = []
    for a in (priv or {}).get("bots") or []:
        if not isinstance(a, dict) or botconf.get_account(str(a.get("app_id"))):
            continue
        ok, _why = botconf.add_account(str(a.get("app_id") or ""), str(a.get("secret") or ""), str(a.get("note") or ""))
        if ok:
            if not a.get("enabled", 1):
                botconf.set_enabled(str(a["app_id"]), False)
            out.append(str(a.get("note") or "") or f"机器人 {str(a['app_id'])[-4:]}")
    return out


def add_small(bot_id: str, priv: dict | None) -> tuple[int, int, list[str]]:
    """把 QQ 小号的连接、群号组接回来：只加没有的。返回 (加了几个连接, 几个群, 没加成的)。"""
    from . import pool, qqpool
    from .db import use_bot
    d = ((priv or {}).get("small") or {}).get(bot_id)
    if not isinstance(d, dict):
        return 0, 0, []
    n_link = n_group = 0
    bad = []
    with use_bot(bot_id):
        ids = {ln["name"]: ln["id"] for ln in qqpool.links()}
        for ln in d.get("links") or []:
            name = str(ln.get("name") or "")[:20]
            if name in ids or any(x["url"] == ln.get("url") for x in qqpool.links()):
                continue
            lid, why = qqpool.add_link(name, str(ln.get("url") or ""), str(ln.get("token") or ""), bool(ln.get("enabled")))
            if lid:
                ids[name], n_link = lid, n_link + 1
            else:
                bad.append(f"QQ 小号「{name}」没有接回来：{why}")
        have = {g["gid"] for g in qqpool.list_groups()}
        for g in (d.get("groups") or [])[:500]:
            gid, lid = str(g.get("gid") or ""), ids.get(str(g.get("link") or ""), 0)
            if gid in have:
                continue
            why = qqpool.join_set(bot_id, gid, str(g["set"]), lid) if g.get("set") else qqpool.add_group(gid, "", str(g.get("kind") or "listen"), lid)
            if why:
                bad.append(f"QQ 群 {gid} 没有加回来：{why}")
                continue
            n_group += 1
            if g.get("note"):
                qqpool.update_group(gid, str(g["note"]), str(g.get("kind") or "listen"))
        if d.get("auth"):
            bad += qqpool.save_auth("\n".join(sorted({*qqpool.auth_qqs(), *map(str, d["auth"])})))
    return n_link, n_group, bad


def adopt(code: str, reissued: bool, with_secrets: bool) -> str:
    """找回以后，这台机器接着用这个码每天存。作者补的码官网见过，马上换成自己生成的。返回换出来的新码（没换是空串）。"""
    with _sending:
        if on():
            return ""
        _write(_dir() / "state.json", json.dumps({"code": code, "secrets": bool(with_secrets), "seen": 1, "looked": int(time.time())}).encode())
        if not reissued:
            return ""
        try:
            return _rotate(code)
        except BaseException:
            (_dir() / "state.json").unlink(missing_ok=True)
            raise


# ---------- 恢复之前先留一份，能退回 ----------

def keep_undo(what: dict[str, list[str]]) -> None:
    _write(_dir() / "undo.json", setbackup.dump(setbackup.pack(what)))


def undo_info() -> dict | None:
    try:
        return setbackup.load((_dir() / "undo.json").read_bytes())
    except (OSError, setbackup.BadPack):
        return None


def undo() -> list[str]:
    p = undo_info()
    if not p:
        return ["没有可以退回的了。"]
    notes = []
    available = {item["id"] for item in setbackup.targets()}
    if any(b["id"] not in available and ":" in b["id"] for b in p["bots"]):
        return ["找不到原来的季度。请先恢复对应季度，再退回设置。"]
    for b in p["bots"]:
        if b["id"] in available:
            notes += setbackup.apply(b["id"], b, list(b["s"]), p["machine"])
    (_dir() / "undo.json").unlink(missing_ok=True)
    return notes
