"""设置平台的登录账号。密码只存哈希；多个管理员各有自己的账号。（和 QQ 里的管理员是两回事）"""
import re
import secrets
import time
import unicodedata

from werkzeug.security import check_password_hash, generate_password_hash

from ..paths import DATA_DIR
from .db import get_global_conn as get_conn

NAME_RE = re.compile(r"[0-9A-Za-z_\-一-鿿]{2,20}")
PASSWORD_MIN = 8
_DUMMY = generate_password_hash("dummy-password-for-timing")
RESET_FLAG = DATA_DIR / ".owner_reset"     # 命令行重设了主账号密码：正在跑的后台看到它就清掉登录锁（锁只在后台进程的内存里）
# 系统随机给的密码只用这些字：去掉了容易看错的 0/o、1/l/i，也去掉了「-」「_」。
# 以前用 token_urlsafe，密码里常带「-」，双击复制时只选中「-」前后的一半，粘贴进去就是「密码不对」。
_PW_CHARS = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def validate(username: str, password: str) -> str:
    """返回错误提示，没问题返回空串。"""
    if not NAME_RE.fullmatch(username):
        return "账号要 2 到 20 个字，只能用汉字、字母、数字、下划线和短横线。"
    if len(_half(password)) < PASSWORD_MIN:
        return f"密码至少 {PASSWORD_MIN} 位。"
    return ""


def _half(password: str) -> str:
    """全角换半角（ａｂｃ１２３！→ abc123!）、去掉前后空格。中文输入法开着打的、从备忘录粘贴的密码常是全角，
    设密码时和登录时一边全角一边半角，就会一直「密码不对」。设密码和登录两边都过一遍这个，就对得上。"""
    return unicodedata.normalize("NFKC", password).strip()


def new_password(n: int = 12) -> str:
    return "".join(secrets.choice(_PW_CHARS) for _ in range(n))


def count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM web_users").fetchone()[0]


def create_user(username: str, password: str, role: str = "admin", note: str = "", *, quarters=None) -> tuple[bool, str]:
    """role='owner' 只在首次安装时用；库里始终只有一个主账号。"""
    err = validate(username, password)
    if err:
        return False, err
    hashed = generate_password_hash(_half(password))      # 算得慢，放在锁外面
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")            # 先占住写锁再查重：两个请求同时来（连点提交）也只有一个能建成
        if conn.execute("SELECT 1 FROM web_users WHERE username=?", (username,)).fetchone():
            return False, "这个账号已经有了。"
        if role == "owner" and conn.execute("SELECT 1 FROM web_users WHERE role='owner'").fetchone():
            return False, "主账号已经存在。"
        conn.execute("INSERT INTO web_users(username, password_hash, role, note, created_ts) VALUES(?,?,?,?,?)",
                     (username, hashed, role, note[:30], int(time.time())))
        if quarters is not None:
            from . import quarter_access
            quarter_access.save(conn, conn.execute("SELECT last_insert_rowid()").fetchone()[0], quarters)
    return True, ""


def generate_admin(note: str = "", *, quarters=None) -> tuple[str, str]:
    """主账号一键生成一个管理员账号：随机账号名和密码，只在生成这一刻能看到密码。"""
    with get_conn() as conn:
        while True:
            username = f"admin{secrets.randbelow(10000):04d}"
            if not conn.execute("SELECT 1 FROM web_users WHERE username=?", (username,)).fetchone():
                break
    password = new_password()
    ok, err = create_user(username, password, "admin", note, quarters=quarters)
    if not ok:
        raise RuntimeError(err)
    return username, password


def reset_password(user_id: int) -> str | None:
    """主账号给别人重置密码，返回新密码。"""
    user = get_user(user_id)
    if not user:
        return None
    password = new_password()
    with get_conn() as conn:
        conn.execute("UPDATE web_users SET password_hash=?, session_ver=session_ver+1 WHERE id=?", (generate_password_hash(password), user_id))
    return password


def sign_out_everywhere(user_id: int) -> int:
    """这个账号在所有设备上的登录都作废，返回新的版本号（当前这台拿它接着用）。"""
    with get_conn() as conn:
        conn.execute("UPDATE web_users SET session_ver=session_ver+1 WHERE id=?", (user_id,))
    return session_ver(user_id)


def session_ver(user_id: int) -> int:
    u = get_user(user_id)
    return u["session_ver"] if u else 0


def reset_owner() -> tuple[str, str] | None:
    """主账号忘了密码：在服务器上运行 `changri reset-owner` 调到这里。随机一个新密码，返回（账号名, 新密码）；
    还没有主账号返回 None（那就该去 /setup）。主账号若被停用（理论上不会）顺手解开。"""
    with get_conn() as conn:
        row = conn.execute("SELECT id, username FROM web_users WHERE role='owner'").fetchone()
        if not row:
            return None
        password = new_password()
        conn.execute("UPDATE web_users SET password_hash=?, disabled=0, session_ver=session_ver+1 WHERE id=?", (generate_password_hash(password), row["id"]))
    try:
        RESET_FLAG.parent.mkdir(parents=True, exist_ok=True)
        RESET_FLAG.touch()
    except OSError:
        pass
    return row["username"], password


def take_reset_flag() -> bool:
    """刚用命令行重设过主账号密码就返回 True（只返回一次）。"""
    try:
        RESET_FLAG.unlink()
        return True
    except OSError:
        return False


def set_disabled(user_id: int, disabled: bool) -> tuple[bool, str]:
    user = get_user(user_id)
    if not user:
        return False, "没有这个账号。"
    if user["role"] == "owner":
        return False, "主账号不能停用。"
    with get_conn() as conn:
        conn.execute("UPDATE web_users SET disabled=? WHERE id=?", (int(disabled), user_id))
    return True, ""


def _matches(hashed: str, password: str) -> bool:
    """先按原样比（这次改之前设的密码，库里存的是原样），不对再按全角换半角、去掉前后空格后比。"""
    if check_password_hash(hashed, password):
        return True
    half = _half(password)
    return half != password and check_password_hash(hashed, half)


def verify(username: str, password: str):
    """账号或密码不对都返回 None；账号不存在时也做一次哈希比较，避免从耗时看出账号是否存在。
    账号名本来就不分大小写（表里是 COLLATE NOCASE），这里再全角换半角、去掉前后空格。"""
    username = unicodedata.normalize("NFKC", username).strip()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM web_users WHERE username=?", (username,)).fetchone()
        ok = _matches(row["password_hash"] if row else _DUMMY, password)
        if not row or not ok:
            return None
        conn.execute("UPDATE web_users SET last_login_ts=? WHERE id=?", (int(time.time()), row["id"]))
        return row


def get_user(user_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM web_users WHERE id=?", (user_id,)).fetchone()


def list_users() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM web_users ORDER BY id").fetchall()


def change_password(user_id: int, old: str, new: str) -> tuple[bool, str]:
    user = get_user(user_id)
    if not user or not _matches(user["password_hash"], old):
        return False, "原密码不对。"
    if len(_half(new)) < PASSWORD_MIN:
        return False, f"新密码至少 {PASSWORD_MIN} 位（前后的空格不算）。"
    with get_conn() as conn:
        conn.execute("UPDATE web_users SET password_hash=?, session_ver=session_ver+1 WHERE id=?", (generate_password_hash(_half(new)), user_id))
    return True, ""


def delete_user(user_id: int, acting_id: int) -> tuple[bool, str]:
    user = get_user(user_id)
    if not user:
        return False, "没有这个账号。"
    if user["role"] == "owner":
        return False, "主账号不能删除。"
    if user_id == acting_id:
        return False, "不能删除自己正在用的账号。"
    with get_conn() as conn:
        conn.execute("DELETE FROM web_users WHERE id=?", (user_id,))
    return True, ""
