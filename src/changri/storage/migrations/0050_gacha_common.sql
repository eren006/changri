-- 抽取池「通用次数」：每人一份，哪个池子都能用（先用池子自己的次数，不够再用通用的）
CREATE TABLE IF NOT EXISTS gacha_common (
    role_id INTEGER PRIMARY KEY REFERENCES roles(id) ON DELETE CASCADE,
    tickets INTEGER NOT NULL DEFAULT 0
);
