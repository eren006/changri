"""心愿、漂流瓶、点歌、闹钟、抽取池、写信综、晚餐：以前卡片关着，群里的指令也照样能用（plugins/extgate.py 没拦住）。
修好以后关着就真的不能用了，所以这一季已经在用、又从没动过开关的，更新时把卡片打开，免得玩家突然用不了。
管理员自己关过的（库里存着 0）不动。没有进行中的季度时，看最近 30 天。"""
import time

USED = {
    "wishes": "SELECT 1 FROM wishes WHERE created_ts>=? LIMIT 1",
    "bottle": "SELECT 1 FROM drift_msgs WHERE ts>=? LIMIT 1",
    "song": "SELECT 1 FROM song_requests WHERE ts>=? LIMIT 1",
    "alarm": "SELECT 1 FROM alarms WHERE created_ts>=? LIMIT 1",
    "gacha": "SELECT 1 FROM gacha_log WHERE ts>=? LIMIT 1",
    "letters": "SELECT 1 FROM letters WHERE ts>=? LIMIT 1",
    # 晚餐没有自己的表，状态记在 config 里；清空时写成空串，不算在用
    "dinner": "SELECT 1 FROM config WHERE (key IN ('dinner_state','dinner_game','dessert_game','ihave_game','paranoia_game','callnum_game','hunt_scores') "
              "OR key LIKE 'poke_at:%') AND value NOT IN ('','null','{}') AND updated_at>=datetime(?,'unixepoch','localtime') LIMIT 1",
}


def up(conn):
    row = conn.execute("SELECT started_ts FROM seasons WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
    since = int((row[0] if row else 0) or time.time() - 30 * 86400)
    for ext, sql in USED.items():
        if conn.execute("SELECT 1 FROM config WHERE key=?", (f"ext:{ext}",)).fetchone():
            continue
        if conn.execute(sql, (since,)).fetchone():
            conn.execute("INSERT INTO config(key, value) VALUES(?, '1')", (f"ext:{ext}",))
