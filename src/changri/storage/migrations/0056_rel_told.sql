-- 0056：关系线的一段发到对方群里的是哪条消息，撤回这一段时把群里那条也撤掉（QQ 只让撤 2 分钟内的）。
ALTER TABLE rel_details ADD COLUMN told_bot TEXT NOT NULL DEFAULT '';
ALTER TABLE rel_details ADD COLUMN told_group TEXT NOT NULL DEFAULT '';
ALTER TABLE rel_details ADD COLUMN told_msg_id TEXT NOT NULL DEFAULT '';
