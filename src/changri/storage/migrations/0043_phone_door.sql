-- 扫码认手机：kind = alert 看状态的凭证 / door 门禁（「远程访问」开着时，这台手机不看 IP 也放行）。两种都只存哈希、能单独收回
ALTER TABLE app_tokens ADD COLUMN kind TEXT NOT NULL DEFAULT 'alert';
-- 一次性的码：只存哈希，用掉就删
CREATE TABLE IF NOT EXISTS app_door_codes (
    code_hash   TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    ver         INTEGER NOT NULL,
    expires_ts  INTEGER NOT NULL
);
