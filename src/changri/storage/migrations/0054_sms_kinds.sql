-- 短信的种类（「小纸条」）：每条短信记住自己是哪一种。空 / 0 = 默认的短信，老短信都是这样。
-- sub 存发的时候的名字：以后这一种改名、删掉，这条照样显示原来的名字。
ALTER TABLE messages ADD COLUMN sub TEXT NOT NULL DEFAULT '';
ALTER TABLE messages ADD COLUMN sub_id INTEGER NOT NULL DEFAULT 0;
