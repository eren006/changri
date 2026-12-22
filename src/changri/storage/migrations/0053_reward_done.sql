-- 结戏奖励：一条规则里有几样发成了、几样没发成时，记下已经处理过的（JSON，见 core/rewards._grant），补发只发没发成的。
ALTER TABLE reward_log ADD COLUMN done TEXT NOT NULL DEFAULT '';
