-- 双选（core/pairpick.py）。auto_tell：所有人选完就自动截止、公布；关着时等管理员来公布。
-- ready：都选完了，提醒过后台群没有（0 还没 / 1 提醒了 / -1 没发成），一轮只提醒一次。
ALTER TABLE pair_rounds ADD COLUMN auto_tell INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pair_rounds ADD COLUMN ready INTEGER NOT NULL DEFAULT 0;
