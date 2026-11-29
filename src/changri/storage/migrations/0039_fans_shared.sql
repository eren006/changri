-- 同一位玩家的亲友之间，能不能互相看到爱心、玫瑰和评论（1 能，0 各看各的；玩家自己在「我的 → 亲友」里开关）。留话不管开没开都只有本人看得到。
-- 单独一个编号：0.23.2 打过一次包、传了一半就停了，0038 可能已经有人装过，不能再改。
ALTER TABLE phone_share_links ADD COLUMN shared INTEGER NOT NULL DEFAULT 1;
