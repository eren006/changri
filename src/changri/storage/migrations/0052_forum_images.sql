-- 论坛主帖带的图（回帖不带图）。大图和缩略图都是处理过的 JPEG，规则在 core/forumimages.py。
CREATE TABLE IF NOT EXISTS forum_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    data BLOB NOT NULL,
    thumb BLOB NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    created_ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_forum_images_post ON forum_images(post_id);
