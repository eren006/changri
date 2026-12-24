-- 万能 NPC：这个 NPC 不用被邀请，在哪个房间群里说话都进复盘。
ALTER TABLE roles ADD COLUMN universal INTEGER NOT NULL DEFAULT 0;
-- 万能 NPC 说的那几句：名字是临时起的（或「旁白」），不挂在任何角色名下。
ALTER TABLE room_lines ADD COLUMN free INTEGER NOT NULL DEFAULT 0;
