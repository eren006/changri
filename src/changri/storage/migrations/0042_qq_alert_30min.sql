-- 小号掉线提醒的默认时间从 2 分钟改成 30 分钟（作者 2026-11-30）。存着旧默认值 120 的一起改，自己填过别的时间的不动
DELETE FROM config WHERE key='qqlink_alert_secs' AND value='120';
