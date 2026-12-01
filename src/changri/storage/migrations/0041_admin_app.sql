-- 后台登录的版本号：改密码、重置密码、「退出所有设备」时加一，旧的登录立刻失效
ALTER TABLE web_users ADD COLUMN session_ver INTEGER NOT NULL DEFAULT 0;
-- 「长日后台」安卓 App 的只读凭证：只能看状态（core/appstatus.py）。只存哈希；ver 跟账号的 session_ver 对不上就作废
CREATE TABLE IF NOT EXISTS app_tokens (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    ver         INTEGER NOT NULL DEFAULT 0,
    token_hash  TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL DEFAULT '',
    created_ts  INTEGER NOT NULL,
    last_ts     INTEGER NOT NULL DEFAULT 0
);
-- 单独给某一场延长结戏限时（小时）
ALTER TABLE rooms ADD COLUMN extend_h INTEGER NOT NULL DEFAULT 0;
