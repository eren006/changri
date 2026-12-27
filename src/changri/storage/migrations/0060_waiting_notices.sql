-- 没发到玩家个人群的重要通知（约会邀请、加入申请、改时间……）先留在这里，等那个群能收了再补送（core/undelivered.py）。
CREATE TABLE IF NOT EXISTS waiting_notices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id    INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    ref        TEXT NOT NULL DEFAULT '',
    text       TEXT NOT NULL,
    md         TEXT NOT NULL DEFAULT '',
    buttons    TEXT NOT NULL DEFAULT '',
    at_role    INTEGER NOT NULL DEFAULT 1,
    created_ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_waiting_notices_role ON waiting_notices(role_id);
