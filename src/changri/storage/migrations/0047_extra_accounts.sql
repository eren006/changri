-- 额外账号（小号）：同一个玩家用另一个 QQ 号玩，挂到自己角色名下，小号发的指令都算这个角色。
-- 官方机器人看不到 QQ 号、每个机器人各有一套编号，所以按「机器人 + 编号」记；qq 是玩家挂的时候自己报的真实 QQ 号。
CREATE TABLE IF NOT EXISTS role_extra_accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id       INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    bot_id        TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    qq            TEXT NOT NULL DEFAULT '',
    created_ts    INTEGER NOT NULL,
    UNIQUE (bot_id, member_openid)
);
CREATE INDEX IF NOT EXISTS idx_role_extra_accounts_role ON role_extra_accounts(role_id);
