-- 0064：管理员在后台加的关系线。extra=1 不占两个人的名额；opening 是管理员写的开头（不算谁写的一段，不进段数和字数）。
ALTER TABLE relations ADD COLUMN extra INTEGER NOT NULL DEFAULT 0;
ALTER TABLE relations ADD COLUMN opening TEXT NOT NULL DEFAULT '';
