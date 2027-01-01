"""角色属性（给跑团检定用）：存在这个系统自己的角色上，不依赖存档站。"""
import re

from .db import get_conn

MAX_ATTRS = 300          # 只防刷屏式乱录；跑团整张人物卡常常过百项。跑团卡、长期群用的也是这个数
MAX_NAME = 12
TOO_MANY = f"没有记下：属性最多记 {MAX_ATTRS} 项，加上这些就超过了。先删掉几项不用的，再重新加。"
SHOW_NAMES = 40
_PAIR = re.compile(r"([A-Za-z一-鿿_]{1,%d}?)\s*[:：=＝]?\s*(\d{1,3})(?!\d)" % MAX_NAME)
_FULL = str.maketrans("０１２３４５６７８９：＝", "0123456789:=")


def norm(name: str) -> str:
    """属性名统一：理智 = SAN，英文不分大小写。"""
    n = name.strip()
    if n in ("理智", "san", "San"):
        return "SAN"
    return n.upper() if n.isascii() else n


def parse_pairs(text: str) -> list[tuple[str, int]]:
    """「力量60 敏捷 70 SAN:55」→ [("力量",60),("敏捷",70),("SAN",55)]；同名取最后一个。"""
    out: dict[str, int] = {}
    for m in _PAIR.finditer(text.translate(_FULL)):
        out[norm(m.group(1))] = int(m.group(2))
    return list(out.items())


def names_text(names: list[str]) -> str:
    """提示里「现有：…」那一串名字：太多就只列前面的，免得一条消息全是属性名。"""
    more = f"……等 {len(names)} 项" if len(names) > SHOW_NAMES else ""
    return "、".join(names[:SHOW_NAMES]) + more


def set_attrs(role_id: int, pairs: list[tuple[str, int]]) -> tuple[bool, str]:
    with get_conn() as conn:
        have = {r["name"] for r in conn.execute("SELECT name FROM role_attrs WHERE role_id=?", (role_id,))}
        if len(have | {n for n, _ in pairs}) > MAX_ATTRS:
            return False, TOO_MANY
        for name, value in pairs:
            bounds = conn.execute("SELECT min_value,max_value FROM rpg_attr_defs WHERE name=?", (name,)).fetchone()
            if bounds:
                if bounds["min_value"] is not None:
                    value = max(value, bounds["min_value"])
                if bounds["max_value"] is not None:
                    value = min(value, bounds["max_value"])
            conn.execute("INSERT INTO role_attrs(role_id,name,value) VALUES (?,?,?) "
                         "ON CONFLICT(role_id,name) DO UPDATE SET value=excluded.value", (role_id, name, value))
    return True, ""


def get_attr(role_id: int, name: str) -> int | None:
    """先按原名找，找不到再试别名（力量 = STR、理智 = SAN……，和跑团角色卡认的是同一组）。"""
    from .trpg import alias_names          # 放函数里：trpg 反过来要用 dice，免得循环引用
    with get_conn() as conn:
        for n in dict.fromkeys([norm(name), *alias_names(name)]):
            row = conn.execute("SELECT value FROM role_attrs WHERE role_id=? AND name=?", (role_id, n)).fetchone()
            if row:
                return row["value"]
    return None


def list_attrs(role_id: int) -> list[tuple[str, int]]:
    with get_conn() as conn:
        return [(r["name"], r["value"]) for r in conn.execute("SELECT name,value FROM role_attrs WHERE role_id=? ORDER BY rowid", (role_id,))]


def delete_attr(role_id: int, name: str) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM role_attrs WHERE role_id=? AND name=?", (role_id, norm(name))).rowcount > 0


def clear_attrs(role_id: int) -> int:
    with get_conn() as conn:
        return conn.execute("DELETE FROM role_attrs WHERE role_id=?", (role_id,)).rowcount
