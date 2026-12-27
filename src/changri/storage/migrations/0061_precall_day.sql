-- 前置电话接通的那天（跟房间的 dkey 一样：「S3D5.0」或日期），复盘按天整理时用。以前接通的是空串，按接通的日期算。
ALTER TABLE precall_sessions ADD COLUMN dkey TEXT NOT NULL DEFAULT '';
