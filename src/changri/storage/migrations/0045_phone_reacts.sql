-- 小手机：玩家给短信、点歌、公开播报贴的小表情。kind = msg（messages.id）/ song（song_requests.id）/ pub（public_feed.id）。
-- 一个人对同一条只贴一个，换一个就替换。
CREATE TABLE IF NOT EXISTS phone_reacts (
    kind       TEXT NOT NULL,
    ref_id     INTEGER NOT NULL,
    role_id    INTEGER NOT NULL,
    emoji      TEXT NOT NULL,
    created_ts INTEGER NOT NULL,
    PRIMARY KEY (kind, ref_id, role_id)
);
