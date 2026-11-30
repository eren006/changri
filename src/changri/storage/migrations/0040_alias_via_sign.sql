-- 0040：自定义署名（「黑猫短信 乙 …」）也登记成化名，收件人才能按名字回。via_sign=1 的不占小手机「对同一个人最多 3 个化名」的名额。
ALTER TABLE phone_aliases ADD COLUMN via_sign INTEGER NOT NULL DEFAULT 0;
