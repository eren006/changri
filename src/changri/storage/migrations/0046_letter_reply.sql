-- 0046：写信综「回信」。每封信一个随机暗号 reply_code（只有收信人能用它回信，看不出是谁写的）；
-- reply_to = 这封是回哪一封的（0 = 不是回信）；to_label = 给别人看的收件人叫法（回匿名信时是原信的署名，空 = 收件人本名）。
ALTER TABLE letters ADD COLUMN reply_code TEXT NOT NULL DEFAULT '';
ALTER TABLE letters ADD COLUMN reply_to INTEGER NOT NULL DEFAULT 0;
ALTER TABLE letters ADD COLUMN to_label TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS letters_reply_code ON letters(reply_code);
