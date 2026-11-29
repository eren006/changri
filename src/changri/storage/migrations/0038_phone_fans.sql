-- 亲友码：在登录框里输这 8 位码就只读进来，跟亲友链接同一份，一起重置、一起关。
ALTER TABLE phone_share_links ADD COLUMN code TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS phone_share_links_code ON phone_share_links(code);
-- 亲友给对白、戏录点的爱心和玫瑰：只有手机的主人看得到。fan 是那位亲友浏览器里的随机编号，name 是 TA 自己填的称呼（可空）。
CREATE TABLE IF NOT EXISTS phone_cheers (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL CHECK (kind IN ('msg', 'line')),
    ref_id   INTEGER NOT NULL,
    fan      TEXT NOT NULL,
    name     TEXT NOT NULL DEFAULT '',
    heart    INTEGER NOT NULL DEFAULT 0,
    rose     INTEGER NOT NULL DEFAULT 0,
    ts       INTEGER NOT NULL,
    UNIQUE (role_id, kind, ref_id, fan)
);
-- 每位亲友每天送了几朵玫瑰（按天限量）
CREATE TABLE IF NOT EXISTS phone_cheer_day (
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    fan      TEXT NOT NULL,
    day      TEXT NOT NULL,
    rose     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (role_id, fan, day)
);
-- 亲友写的评论（kind=talk 是在「亲友」会话里留的话，ref_id 为 0）：同样只有手机的主人看得到（平时折起来），亲友自己只看得到自己写的。
CREATE TABLE IF NOT EXISTS phone_cheer_notes (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL CHECK (kind IN ('msg', 'line', 'talk')),
    ref_id   INTEGER NOT NULL,
    fan      TEXT NOT NULL,
    name     TEXT NOT NULL DEFAULT '',
    text     TEXT NOT NULL,
    ts       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS phone_cheer_notes_role ON phone_cheer_notes(role_id, kind, ref_id);
-- 亲友：第一次输亲友码时写称呼，得到自己的专属码（亲友码 + 3 位 suffix），换手机也能认出是同一位。fan 只存在亲友的浏览器里和这张表里。
CREATE TABLE IF NOT EXISTS phone_fans (
    fan      TEXT PRIMARY KEY,
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    suffix   TEXT NOT NULL,
    ts       INTEGER NOT NULL,
    last_ts  INTEGER NOT NULL,
    UNIQUE (role_id, suffix)
);
