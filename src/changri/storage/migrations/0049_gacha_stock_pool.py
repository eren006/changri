"""抽取池：
1. 同一件物品可以在一个池子里放好几份（每份单独算，抽一次只出一份）。gacha_prizes 原来有 UNIQUE(pool_id, item_code)；SQLite 去不掉约束，只能重建这张表。
2. 池子分两种：mode='weight' 权重池（抽不完，按权重），mode='stock' 数量池（按份数放，抽走一份少一份，抽完就没）。数量池的剩余份数记在 gacha_prizes.stock。"""


def up(conn):
    conn.execute("""CREATE TABLE gacha_prizes_v49 (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        pool_id   INTEGER NOT NULL REFERENCES gacha_pools(id) ON DELETE CASCADE,
        item_code TEXT NOT NULL REFERENCES rpg_items(code) ON DELETE CASCADE,
        n         INTEGER NOT NULL DEFAULT 1,
        weight    INTEGER NOT NULL DEFAULT 1,
        rare      INTEGER NOT NULL DEFAULT 0,
        stock     INTEGER NOT NULL DEFAULT 0
    )""")
    conn.execute("INSERT INTO gacha_prizes_v49(id, pool_id, item_code, n, weight, rare) "
                 "SELECT id, pool_id, item_code, n, weight, rare FROM gacha_prizes")
    conn.execute("DROP TABLE gacha_prizes")
    conn.execute("ALTER TABLE gacha_prizes_v49 RENAME TO gacha_prizes")
    conn.execute("CREATE INDEX IF NOT EXISTS gacha_prizes_by_pool ON gacha_prizes(pool_id)")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(gacha_pools)")]
    if "mode" not in cols:
        conn.execute("ALTER TABLE gacha_pools ADD COLUMN mode TEXT NOT NULL DEFAULT 'weight'")
