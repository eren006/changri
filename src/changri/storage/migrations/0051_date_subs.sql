-- 约会的小类（「秘密约会」「公开约会」）：每场约会记住自己发起时的小类。空 / 0 = 默认的约会，老房间都是这样。
-- sub 存发起时的名字：以后小类改名、删掉，这一场照样显示原来的名字。
ALTER TABLE rooms ADD COLUMN sub TEXT NOT NULL DEFAULT '';
ALTER TABLE rooms ADD COLUMN sub_id INTEGER NOT NULL DEFAULT 0;
