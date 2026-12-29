-- 原库不搬动。每条季度记录取得独立编号，重命名、结束和重启不换号。
CREATE TABLE quarter_identity (
    season_id INTEGER PRIMARY KEY REFERENCES seasons(id) ON DELETE CASCADE,
    tag TEXT UNIQUE NOT NULL
);
INSERT INTO quarter_identity SELECT id, lower(hex(randomblob(16))) FROM seasons;
CREATE TRIGGER assign_quarter_identity AFTER INSERT ON seasons BEGIN
    INSERT INTO quarter_identity VALUES(NEW.id, lower(hex(randomblob(16))));
END;

-- 旧版本只有一份当前设置。只留给在跑或尚未收尾的那季，不推测历史季度的设置。
-- 升级前的完整备份由原更新器保留。这里仅留普通设置的原值，不复制登录凭据。
CREATE TABLE quarter_upgrade_settings (
    tag TEXT NOT NULL REFERENCES quarter_identity(tag) ON DELETE CASCADE,
    key TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY(tag, key)
);
INSERT INTO quarter_upgrade_settings
SELECT q.tag, c.key, c.value FROM quarter_identity q CROSS JOIN config c
WHERE q.season_id = coalesce(
    (SELECT id FROM seasons WHERE status='running' ORDER BY id DESC LIMIT 1),
    (SELECT id FROM seasons WHERE status='ended'
      AND (SELECT value FROM config WHERE key='season_wiped')='0'
      ORDER BY coalesce(ended_ts, 0) DESC, id DESC LIMIT 1)
) AND (c.key LIKE 'ext:%' OR c.key IN (
    'hello_text', 'msgmon_enabled', 'season_share_qq', 'season_report', 'd0_hello', 'collect_open_notice',
    'collect_staff_notice', 'nightly_report', 'nightly_report_hm', 'season_save_reminder',
    'season_poster_skin', 'record_mode', 'record_target', 'record_digest_times', 'announce_frequency',
    'announce_frequency_phone', 'announce_frequency_date', 'announce_frequency_official',
    'announce_frequency_wish', 'announce_frequency_sms', 'announce_frequency_gift',
    'announce_frequency_lovemail', 'announce_frequency_relation', 'announce_frequency_wechat',
    'announce_on_phone', 'announce_on_date', 'announce_on_official', 'announce_on_wish',
    'announce_on_sms', 'announce_on_gift', 'announce_on_lovemail', 'announce_on_relation',
    'announce_on_wechat', 'block_undo_hours', 'brand_name', 'long_as_image', 'image_min_chars',
    'qq_buttons', 'phone_card', 'require_prefix', 'sms_cooldown_sec', 'sms_daily_limit', 'msg_max_len',
    'phone_react', 'sms_image_enabled', 'sms_image_max_mb', 'allow_custom_sign', 'window_sms',
    'letter_public_send', 'letter_public_target', 'letter_public_chance', 'letter_hide_sender',
    'letter_hide_receiver', 'gift_image_enabled', 'gift_cooldown_sec', 'gift_daily_limit',
    'gift_public_send', 'gift_public_target', 'gift_public_chance', 'gift_hide_sender',
    'gift_hide_receiver', 'window_date', 'min_minutes_约会', 'min_minutes_电话', 'room_redo_similarity',
    'arc_max_hours', 'arc_skip_rest', 'overdue_quiet', 'window_forum', 'limit_约会', 'limit_电话',
    'limit_微信', 'phone_open_cap', 'date_open_cap', 'room_expire_enabled', 'room_expire_hours',
    'room_expire_warn_hours', 'room_notify_max', 'bind_nag', 'bind_nag_days', 'bind_nag_hm',
    'pool_auto_free', 'wechat_max_groups', 'wechat_pool_set', 'wechat_review', 'limit_踩点',
    'min_minutes_踩点', 'season_view_sms', 'season_view_gift', 'season_view_precall',
    'season_view_lovemail', 'join_kinds', 'gift_only_preset', 'gift_shop_refresh_hours',
    'gift_shop_bonus_pct', 'gift_steal_enabled', 'gift_steal_cooldown_hours', 'gift_steal_fail_pct',
    'gift_steal_take_pct', 'gift_steal_find_pct', 'gift_steal_min_owned', 'gacha_npc',
    'bottle_daily_limit', 'forum_image_enabled', 'forum_image_total_mb', 'forum_notify',
    'forum_notify_like', 'sighting_chance', 'sighting_daily_limit', 'sighting_overlap_pct',
    'sighting_seen_mode', 'sighting_notify_seen', 'sighting_include_ended', 'overdue_phone_hours',
    'overdue_other_hours', 'precall_max_picks', 'precall_mutual', 'precall_group_mode',
    'precall_anonymous', 'precall_msg_limit', 'song_daily_limit', 'song_card',
    'item_tracker_success_rate', 'item_tracker_show_partner', 'tap_blur', 'wl_daily_limit',
    'wl_cooldown_min', 'wl_reward', 'wl_min_chars', 'wl_wish_cost', 'wl_date_cost', 'chaos_typo',
    'chaos_lose', 'chaos_blackout', 'chaos_reverse', 'chaos_sign', 'chaos_mis', 'chaos_gift_lost',
    'chaos_gift_mis', 'chaos_torn', 'dinner_poke_cooldown_min', 'dinner_dessert_cooldown_sec',
    'dinner_ihave_auto', 'dinner_ihave_wait_min', 'dinner_paranoia_auto', 'dinner_paranoia_wait_min',
    'dinner_callnum_auto', 'dinner_callnum_wait_min', 'window_wish', 'wish_max_concurrent', 'limit_挂心愿',
    'limit_摘心愿', 'wish_stage_send', 'wish_public_send', 'lovemail_enabled', 'lovemail_default_limit',
    'lovemail_day_limits', 'window_lovemail', 'lovemail_delivery_time', 'lovemail_notice10',
    'lovemail_notice5', 'lovemail_max_len', 'lovemail_image_enabled', 'lovemail_expose',
    'lovemail_expose_chance', 'lovemail_expose_target', 'lovemail_hide_sender',
    'lovemail_hide_receiver', 'daily_tip', 'dice_enabled', 'dice_default_rule', 'dice_card',
    'dice_status', 'place_system_enabled', 'allow_private_rooms', 'room_auto_review', 'gongzhi_enabled',
    'erbiao_enabled', 'rel_enabled', 'sheet_nag', 'gongzhi_text_only', 'sheet_nag_hours',
    'rel_confirm_nag', 'rel_alert_hours', 'max_detail_chars', 'max_detail_count', 'max_rel_total_chars',
    'rel_npc_free', 'max_relationships_per_user', 'max_relationships_total', 'qqlink_free_name',
    'qqlink_room_name', 'join_approve', 'phone_theme_config', 'phone_enabled', 'phone_base_url',
    'phone_paused'
));
