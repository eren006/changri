-- 双选（季末每人悄悄选人，互相选了才算配成，core/pairpick.py）。收尾（season.wipe）时整个清空。
-- 一轮双选。posted：结果发到后台群没有（0 还没发 / 1 发了 / -1 没发成）；told：管理员点了「告诉玩家」。
CREATE TABLE IF NOT EXISTS pair_rounds (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    picks      INTEGER NOT NULL DEFAULT 1,          -- 每人最多选几个（1～3）
    with_npc   INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL DEFAULT 'open',        -- open / closed
    posted     INTEGER NOT NULL DEFAULT 0,
    told       INTEGER NOT NULL DEFAULT 0,
    started_ts INTEGER NOT NULL,
    closed_ts  INTEGER NOT NULL DEFAULT 0
);
-- 谁参加这一轮（开始时定下来）。todo：等着机器人发给 TA 的那条（invite 请 TA 选 / nag 催一下 / result 结果），空的就是没有。
CREATE TABLE IF NOT EXISTS pair_members (
    round_id INTEGER NOT NULL REFERENCES pair_rounds(id) ON DELETE CASCADE,
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    done     INTEGER NOT NULL DEFAULT 0,            -- 选好了（谁都不选也算）
    redo     INTEGER NOT NULL DEFAULT 0,            -- 点了「重新选」、还没点新的：旧的先留着，点了第一个新的再清掉
    todo     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (round_id, role_id)
);
CREATE TABLE IF NOT EXISTS pair_picks (
    round_id INTEGER NOT NULL REFERENCES pair_rounds(id) ON DELETE CASCADE,
    from_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    to_id    INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    rank     INTEGER NOT NULL,                      -- 第几名，1 最想选
    PRIMARY KEY (round_id, from_id, to_id)
);
