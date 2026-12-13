-- 论坛提醒的发件箱：有人在帖子里 @ 了你、回了你的帖、引用了你的楼、赞了你，先记在这里，定时任务发到本人的个人群。
-- kind = at / reply / quote / like。ref 是被赞的目标（p贴号 / r回复id），voter_id 是点赞的人（只用来去重，不告诉被赞的人）。
-- status = pending / sent / failed / dropped（帖子或楼层删了、放太久了，就不发了）。
CREATE TABLE IF NOT EXISTS forum_notices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    post_id    INTEGER NOT NULL,
    floor      INTEGER NOT NULL DEFAULT 1,
    from_floor INTEGER NOT NULL DEFAULT 1,
    sign       TEXT NOT NULL DEFAULT '',
    snippet    TEXT NOT NULL DEFAULT '',
    ref        TEXT NOT NULL DEFAULT '',
    voter_id   INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL DEFAULT 'pending',
    created_ts INTEGER NOT NULL,
    sent_ts    INTEGER NOT NULL DEFAULT 0,
    error      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_forum_notices_pending ON forum_notices(status, role_id);
