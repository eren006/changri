-- 亲友只读链接（照老系统 phone_share_links）：玩家自己生成一条链接发给亲友，亲友点开只能看、不能操作；重置后旧链接马上失效。
-- 一个角色一条；角色删掉（收尾）时跟着删。
CREATE TABLE IF NOT EXISTS phone_share_links (
    role_id    INTEGER PRIMARY KEY REFERENCES roles(id) ON DELETE CASCADE,
    token      TEXT NOT NULL UNIQUE,
    created_ts INTEGER NOT NULL
);
