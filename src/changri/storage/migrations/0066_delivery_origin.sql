-- 不重写旧短信或通知。只有并行季度的新消息才存来源，原消息清掉时一起清掉。
CREATE TABLE IF NOT EXISTS delivery_origin (
    message_id INTEGER UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
    notice_id INTEGER UNIQUE REFERENCES waiting_notices(id) ON DELETE CASCADE,
    bot_id TEXT NOT NULL,
    workspace TEXT NOT NULL,
    season_id INTEGER,
    CHECK ((message_id IS NULL) != (notice_id IS NULL))
);
