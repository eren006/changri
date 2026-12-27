-- 收集：交的内容大家都能看（新建时选，平时关着）。
ALTER TABLE collections ADD COLUMN shared INTEGER NOT NULL DEFAULT 0;
