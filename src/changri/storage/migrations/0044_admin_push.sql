-- 管理员 iPhone 的系统通知（网页推送）。ver 跟账号的 session_ver 对不上就不发
CREATE TABLE IF NOT EXISTS app_push (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    ver         INTEGER NOT NULL,
    endpoint    TEXT NOT NULL UNIQUE,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    ring        INTEGER NOT NULL DEFAULT 0,
    seen        TEXT NOT NULL DEFAULT '{}',
    created_ts  INTEGER NOT NULL
);
