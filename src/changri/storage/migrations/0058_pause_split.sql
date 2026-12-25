-- 「暂停通讯」分成两个开关：phone_paused 只停小手机，msg_paused 停短信、礼物和论坛（群里和小手机一起）。
-- 以前 phone_paused 开着时，小手机全停、群里的短信礼物论坛也停：更新后两个都开着，玩家那边不变，总览会提醒管理员、能一键恢复。
INSERT OR IGNORE INTO config(key, value) SELECT 'msg_paused', '1' FROM config WHERE key='phone_paused' AND value='1';
