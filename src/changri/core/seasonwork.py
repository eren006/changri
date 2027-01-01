"""共用登录，各季独立运行。季度编号只在长日内部使用。"""
from contextlib import contextmanager, nullcontext
import logging

from . import db


def key():
    return getattr(db, "workspace_key", db.current_bot)()


def extra_keys():
    if not hasattr(db, "workspace_key"):
        return []
    from . import seasonstore
    return seasonstore.list_keys()


def live_keys():
    """新增季度里还没收尾的（预订、进行、结束待收尾）。已经收尾的不再替它发消息、跑扩展的定时任务。"""
    out = []
    for k in extra_keys():
        try:
            with scope(k), db.get_conn() as c:
                if c.execute("SELECT 1 FROM seasons WHERE status IN ('running','booked') UNION ALL "
                             "SELECT 1 FROM config WHERE key='season_wiped' AND value='0' LIMIT 1").fetchone():
                    out.append(k)
        except Exception:
            logging.getLogger(__name__).exception("季度状态没读出来 %s", k)
    return out


def scope(k=""):
    if not hasattr(db, "workspace_key"):
        if k:
            raise ValueError("这个季度暂时无法打开，请先检查季度记录。")
        return nullcontext()
    from . import seasonstore
    return seasonstore.use_store(k) if k else seasonstore.original()


def current_key():
    return key().partition(":")[2]


async def tick(fn, args, kwargs):
    from .extensions import module_allowed
    # 小号各季共用，掉线只能查一次；qqwatch._tick 查完自己再逐季提醒、逐季切小手机
    shared = fn.__module__.endswith(".qqwatch") and fn.__name__ == "_tick"
    for bot in db.list_bot_ids():
        with scope(), db.use_bot(bot):
            for k in [""] + ([] if shared else extra_keys()):
                try:
                    with scope(k):
                        if module_allowed(fn.__module__):
                            await fn(*args, **kwargs)
                except Exception:
                    logging.getLogger(__name__).exception("季度定时任务未完成 %s %s %s", bot, k, fn.__name__)


@contextmanager
def bot_connection():
    """仅供共用的小号连接和发送上限使用，不能用来读取群或角色。"""
    with scope():
        conn = db.get_conn()
    with conn:
        yield conn


def tag():
    """同一目录收尾后可再开季。进行中、待收尾、最近预订依次匹配。"""
    with db.get_conn() as c:
        return tag_in(c)


def tag_in(c):
    row = c.execute("""
            SELECT q.tag FROM quarter_identity q JOIN seasons s ON s.id=q.season_id
             WHERE s.status IN ('running','booked')
                OR (s.status='ended' AND (SELECT value FROM config WHERE key='season_wiped')='0')
             ORDER BY CASE s.status WHEN 'running' THEN 0 WHEN 'ended' THEN 1 ELSE 2 END,
                      s.ended_ts DESC, s.start_date, s.id DESC LIMIT 1
        """).fetchone()
    return row[0] if row else ""
