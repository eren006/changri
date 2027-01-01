"""设置平台公用的东西：设置项定义、登录锁、机器人卡片等。各页面从这里 import。"""
import json
import logging
import os
import re
import secrets
import time
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, abort, flash, g, jsonify, make_response, redirect, render_template, request, session, url_for
from markupsafe import Markup

from changri.core import admins as admins_core, lovemail as lovemail_core, relations as relations_core, roles as roles_core, webusers
from changri.core.announce import get_announce
from changri.core import forum as forum_core, sheets as sheets_core, rewards as rewards_core, godmode as god_core, msgimages as msgimages_core, npc as npc_core, alarm as alarm_core, roomnotify as roomnotify_core, arclen as arclen_core, imagemgr as imagemgr_core, gifts as gifts_core
from changri.core.lockstore import FailStore
from changri.core import autoreply as autoreply_core, botconf, qqmanager as qqmanager_core, qqpool as qqpool_core, loopbridge, netcheck, setupcode, phonecodes, extensions as ext_core, sighting as sighting_core, pool as pool_core, rooms as rooms_core, rpg as rpg_core, season as season_core, seasonstaff, trpg as trpg_core, trpglog as trpglog_core, trpgrender as trpgrender_core, trpgexport as trpgexport_core, trpgimport as trpgimport_core, updater
from changri.core.botconf import configured_bot_ids
from changri.core import collect as collect_core
from changri.core import precall as precall_core
from changri.core import gacha as gacha_core
from changri.core import moments as moments_core
from changri.core import masquerade as masq_core
from changri.core.db import DB_PATH, current_bot, enter_bot, get_config, get_conn, init_db, leave_bot, list_bot_ids, set_config, use_bot

from changri import config as _config  # noqa: E402
from changri.paths import LEGACY_ENV  # noqa: E402

load_dotenv(LEGACY_ENV)          # 老版本 .env 里的 ADMIN_PASSWORD（只在第一次建账号时导入）

# 设置平台管的项：分组 -> {key: (显示名, 默认值)}。开关类填 1（开）/ 0（关）
SECTIONS = [
    ("基础", {
        "hello_text": ("/ping 的回复（一行一句，可以写好几句，每次随机回一句；空着就回「收到。」）", "收到。"),
        "msgmon_enabled": ("消息监听（1 开 / 0 关；后台「消息监听」页实时看机器人收到的群消息：官方机器人所在的群，加上 QQ 小号在群号组里听到的。只放在内存里，每个机器人最近 500 条，重启就清空，不存数据库）", "1"),
        "error_report_url": ("报错接收地址（http/https 网址；留空 = 报错只存在本机。程序崩溃或出错、恢复后会自动把报错文字发到这里，不含聊天内容和群号。默认发到主站 system.changri.work）", "https://system.changri.work/api/errors"),
        "contact_qq": ("联系 QQ（选填。填了以后，这台机器的报错发给作者时会带上这个 QQ 号，作者在后台看到报错、需要的话可以加你帮你看；不填就不带，报错照常发）", ""),
        "usage_report": ("匿名使用情况上报（1 开 / 0 关；启动后和之后每小时发一次：随机生成的实例编号、版本、系统、几个机器人连着、处理了多少次指令和每个指令各几次——只记指令名，不含后面写的内容——、开着哪些官方扩展、小手机在不在运行和端口号、服务器总共多少内存还剩多少和长日bot 自己占多少；结束季度时再带一份这一季的概况：季名、档期、每个玩家的角色名、写了多少字、演了几场、平均多久回一次戏。不带群号和聊天内容；玩家绑定的 QQ 号由下面那项管。作者用来看装了的人有没有在用、跑完的季怎么样）", "1"),
        "season_share_qq": ("季度概况带上玩家 QQ 号（1 开 / 0 关；开着时，结束季度时交给作者的那份概况里，每个玩家后面会带上他绑定的 QQ 号，作者用来把同一个人在不同季的数据归到一起。只有作者自己能看到；没绑 QQ 的玩家不带。「匿名使用情况上报」关着时什么都不发）", "1"),
        "runlog_share": ("允许作者调取运行记录（1 开 / 0 关；作者帮你排查问题时，可以在他的后台要一份这台机器最近的运行记录，就是黑窗口里打印的那些。传之前在你这台机器上先处理好：不带聊天内容和玩家写的戏，QQ 号、群号只留后 4 位，密钥、激活码抹掉。只在作者要的时候、或者你在总览「报错日志」里点「马上发给作者」时才传；关掉「匿名使用情况上报」也就收不到作者的要求）", "1"),
        "season_report": ("季末报告（1 开 / 0 关；开了以后，结束季度时会给每位有互动的玩家的个人群先发一句话、再单独发一张本季结算海报：约会场次、短信礼物心动信、互动最多的人、最常互动的时间、最精彩的一场戏。海报画不出来就改发文字小结。机器人要还在个人群里才发得出去。「季度与出场」页的「季末报告」里也能开关、看样式缩略图、下载每个人的海报）", "0"),
        "d0_hello": ("正式开始那天在个人群说一声（1 开 / 0 关；进入 D0 那天早上 9 点以后，在每个玩家的个人群 @ TA，告诉 TA 今天开始了，下面有约人、发短信的按钮）", "1"),
        "collect_open_notice": ("收集开始时在个人群说一声（1 开 / 0 关；后台「收集」里新建的，一开始收就在每个玩家的个人群 @ TA，下面有「去交」按钮。每个收集只说一次）", "1"),
        "collect_staff_notice": ("有人交了收集，告诉后台群（1 开 / 0 关；只写谁交了、还差谁，不写内容。几个人前后脚交的会合成一条；改了重交的不再说。没设后台群就不发）", "1"),
        "nightly_report": ("每晚小结（1 开 / 0 关；每天晚上到点，在后台群发一条：今天全员一共用了多少约会、短信、礼物这些，再加上现在哪些功能停着、开着、时间和次数。季度进行中才发，筹备期也发。没设后台群就不发）", "1"),
        "nightly_report_hm": ("每晚小结几点发（写法 23:00）", "23:00"),
        "season_save_reminder": ("收尾前存档提醒（1 开 / 0 关；开了以后，结束季度时提醒每位玩家趁收尾前用「复盘 R12」存喜欢的戏、看「时间线」，收尾后角色、时间线、小手机都会清空。开着季末报告时这段话并进报告里，不另发）", "1"),
        "season_poster_skin": ("季末海报的样式（第一次用某款时从主站下载花边素材，下载不了就用素色纸）", "antique"),
        "record_mode": ("数量公告：什么时候发（每满 N 次发一句「【第 N 次××记录】」；或到固定时刻把全服今天的数量汇总成一条）", "each"),
        "record_target": ("数量公告：发到哪个群（选的群没设就不发，不会退到别的群）", "announce"),
        "record_digest_times": ("数量公告：定时汇总的时刻（选了「定时汇总」才用；可以填好几个，用逗号隔开，例如 12:00,18:00,23:00；季度进行中才发）", "22:00"),
        "announce_frequency": ("数量公告：「第 N 次记录」的频率（选了「每满 N 次」才用）。电话、约会、官约、心愿、短信、礼物、心动信、拉线、微信各自计数，每满这么多次发一句「【第 N 次××记录】」，每天换天从头数（0 = 不发；想让每一类不一样，展开下面的「高级」单独填）", "2"),
        # 「高级」里每一类单独的频率（key 跟 core/milestone.py 的 KIND_KEYS 对应），留空 = 跟上面的总频率
        "announce_frequency_phone": ("电话（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_date": ("约会（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_official": ("官约（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_wish": ("心愿（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_sms": ("短信（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_gift": ("礼物（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_lovemail": ("心动信派送（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_relation": ("关系线（留空 = 跟总频率，0 = 这一类不发）", ""),
        "announce_frequency_wechat": ("微信（留空 = 跟总频率，0 = 这一类不发）", ""),
        # 每一类播报开关（key 跟 core/milestone.py 的 KIND_KEYS 对应）：设置框里合成一格一格的开关（combine_sentences），开季只开关系线，进 D0 全开
        "announce_on_phone": ("数量公告播报：电话（1 开 / 0 关）", "1"),
        "announce_on_date": ("数量公告播报：约会（1 开 / 0 关）", "1"),
        "announce_on_official": ("数量公告播报：官约（1 开 / 0 关）", "1"),
        "announce_on_wish": ("数量公告播报：心愿（1 开 / 0 关）", "1"),
        "announce_on_sms": ("数量公告播报：短信（1 开 / 0 关）", "1"),
        "announce_on_gift": ("数量公告播报：礼物（1 开 / 0 关）", "1"),
        "announce_on_lovemail": ("数量公告播报：心动信（1 开 / 0 关）", "1"),
        "announce_on_relation": ("数量公告播报：关系线（1 开 / 0 关）", "1"),
        "announce_on_wechat": ("数量公告播报：微信（1 开 / 0 关）", "1"),
        "block_undo_hours": ("拉黑满几小时才能解除", "2"),
        "brand_name": ("系统名称（画在长图左上角，留空用默认）", ""),
        "long_as_image": ("长内容发图片（1 开 / 0 关；开着时，一条消息发不完、要拆成好几条的才画成图，一条发得完的照样发文字；关了就全拆成文字）", "1"),
        "image_min_chars": ("至少多少字才发图片（另外还要一条发不完才发图）", "200"),
        "qq_buttons": ("列表下面挂按钮（1 开 / 0 关；「格式」菜单、查看关系线、查看公知、加入请求、看心愿、查看帖子、商城等列表下面出按钮，点一下就发对应指令。要机器人有群 Markdown 和按钮权限，没有的话自动改发纯文字；连续被拒会暂停 10 分钟再试）", "1"),
        "phone_card": ("发「手机码」时另发一张图文卡片，点开直接登录（1 开 / 0 关，默认关；小手机开了 HTTPS 才发得了，没开的照旧只发文字）", "0"),
        "require_prefix": ("指令必须带前缀（1 开 / 0 关；打开后所有指令都要以 / . 。 开头，不带的不响应；关闭时带不带都行）", "0"),
    }),
    ("短信", {
        "sms_cooldown_sec": ("短信冷却（秒，0 = 不限）", "60"),
        "sms_daily_limit": ("每人每天最多发几条短信（0 = 不限，按游戏天数算）", "0"),
        "msg_max_len": ("短信/留言最大字数", "200"),
        "phone_react": ("小手机里可以贴小表情（1 开 / 0 关；玩家长按一条短信、点歌或公开播报，选 ❤️ 👍 🥰 😭 😮 🌹 贴在下面。短信上的只有聊天的两个人看得到；点歌和公开播报大家都看得到。不往 QQ 群里发）", "1"),
        "sms_image_enabled": ("短信/礼物可以带图片（1 开 / 0 关；玩家在 QQ 里发带图片的消息，或在小手机里选图，对方的群和小手机里都能看到。图片存在服务器上，在「图片管理」页管理）", "1"),
        "sms_image_max_mb": ("单张图片最大几 MB", "5"),
        "allow_custom_sign": ("允许自定义署名，如「神秘人短信 张三 你好」（1 开 / 0 关，关了署名只能是自己的角色名，已经在用的匿名还能接着回）", "0"),
        "window_sms": ("短信与礼物开放时段（写成 10-23 或 20:00-02:00，留空 = 全天开放；礼物也按这个）", ""),
        "letter_public_send": ("短信公开掉落（1 开 / 0 关，默认关；打开后每条送到的短信都可能按下面的概率公开到群里，连内容一起，跟出没出岔子无关。出了岔子的掉出去的是改过的那版）", "0"),
        "letter_public_target": ("掉落的短信发到哪个群（选的群没设时自动发另一个）", "stage"),
        "letter_public_chance": ("公开掉落的概率（%）", "50"),
        "letter_hide_sender": ("掉落时寄信人实名还是匿名（匿名时只写「有人 发给…」）", "0"),
        "letter_hide_receiver": ("掉落时收信人实名还是匿名（匿名时只写「发给 某人」）", "0"),
    }),
    ("礼物", {
        "gift_image_enabled": ("照片礼物（1 开 / 0 关；送礼时附一张图，图就是礼物：不用礼品店编号，礼物名随便写或不写，不算进礼物热度。礼品店的礼物不能附图。要「短信」组的图片总开关也开着）", "1"),
        "gift_cooldown_sec": ("送礼冷却（秒，0 = 不限）", "60"),
        "gift_daily_limit": ("每人每天最多送几次礼（0 = 不限）", "0"),
        "gift_public_send": ("礼物公开播报：送达后按概率把「谁送了什么给谁」播报出来（1 开 / 0 关）", "0"),
        "gift_public_target": ("礼物公开播报发到哪个群（选的群没设时自动发另一个）", "stage"),
        "gift_public_chance": ("礼物公开概率（%）", "50"),
        "gift_hide_sender": ("播报时送礼人实名还是匿名（匿名时只写「有人 送出了…」）", "0"),
        "gift_hide_receiver": ("播报时收礼人实名还是匿名（匿名时只写「给 某人」）", "0"),
    }),
    ("约会房间", {
        "window_date": ("约会/电话/微信开放时段（写成 10-23 或 20:00-02:00，留空 = 全天开放）", ""),
        "min_minutes_约会": ("约会最短时长（分钟，约的时间段比这短就约不成；挂心愿也按这个；0 = 不限）", "59"),
        "min_minutes_电话": ("电话最短时长（分钟，0 = 不限）", "29"),
        "room_redo_similarity": ("复盘里同一个人 10 分钟内发的、和自己上一条相似度达到多少 % 的发言，算撤回重发：只留后一条，字数按后一条算（8 字以上才算；0 = 不处理）", "60"),
        "arc_max_hours": ("最长弧长（小时）：房间里谁回得比这更慢，或正在等的回复已经超过它，「弧长与复盘」页顶上标红；0 = 不标", "12"),
        "arc_skip_rest": ("睡觉时间不算弧长（1 开 / 0 关；开着时，半夜收到、早上才回，中间睡觉的那段不算。后台、群里、小手机看到的「等了多久」都按这个算）", "1"),
        "overdue_quiet": ("睡觉时间（几点到几点，写法 0000-0800，跨过半夜写 2300-0700 也行；留空 = 不设。打开了「超时提醒」的话，这段时间也不提醒，起床以后再说）", "0000-0800"),
        "window_forum": ("论坛开放时段（写成 10-23 或 20:00-02:00，留空 = 全天开放）", ""),
        "limit_约会": ("每人每天最多发起几次约会（0 = 不限）", "0"),
        "limit_电话": ("每人每天最多发起几次电话（0 = 不限）", "0"),
        "limit_微信": ("每人每天最多发起几次微信（0 = 不限）", "0"),
        "phone_open_cap": ("每人最多同时有几个没结束的电话（0 = 不限）", "5"),
        "date_open_cap": ("每人最多同时有几个没结束的私约和心愿（加起来算；自己挂着没人摘的心愿也算。到了上限就不能发私约、被别人约私约、挂心愿、摘心愿、申请加入私约 / 心愿；官约不限。0 = 不限）", "0"),
        "room_expire_enabled": ("到时间强制结群（1 开 / 0 关；开了以后，房间开满下面的「结戏限时」会自动结束，群放回备用群池）", "0"),
        "room_expire_hours": ("结戏限时（小时，从房间开始算；要打开上面的「到时间强制结群」才生效）", "24"),
        "room_expire_warn_hours": ("结戏前提醒（小时，到时间前这么久在房间群里 @ 所有参与者，告诉大家可以收尾了；同时到点的房间太多时改到个人群提醒；0 = 不提醒）", "4"),
        "room_notify_max": ("一键通知和结戏前提醒：半小时内最多让 QQ 号往几个房间群发话（两样加起来算；超过了 QQ 号就不发，改由机器人在玩家的个人群提醒，一人一条，免得 QQ 号被当成刷屏；0 = 一律改到个人群）", "5"),
        "bind_nag": ("催没绑 QQ 的玩家（1 开 / 0 关；只在连了 QQ 小号时生效：没绑的人在个人群里用机器人时，回复后面补一句提醒，每人每天最多一次；每天到点在个人群 @ 一次，催满下面的天数就不再 @。提醒里写明不绑的话房间群里说话不算到场、复盘记不到）", "1"),
        "bind_nag_days": ("没绑 QQ 的人每天定时 @ 最多催几天（0 = 不定时 @，只在回复后面提醒）", "3"),
        "bind_nag_hm": ("每天几点定时 @ 没绑 QQ 的人（写法 20:00）", "20:00"),
        "pool_auto_free": ("QQ 小号的群：房间结束后自动放回池（1 是 / 0 否，否 = 要管理员确认群里的人清空了才放回；开着时，下次分配前小号会查一遍群里有没有玩家。官方机器人的群查不了成员，不看这一项，结束后一律等管理员确认）", "1"),
    }),
    ("微信", {
        "wechat_max_groups": ("微信最多同时占几个 QQ 群（0 = 不限；到了上限再开微信会提示开满了，私约、电话不受影响）", "0"),
        "wechat_pool_set": ("微信专用群组（填备用群池里的分组名，比如「微信组」：这一组的群只给微信用、微信也只用这一组，不跟私约抢；留空 = 跟私约共用整个群池）", ""),
        "wechat_review": ("微信也复盘（1 开 / 0 关，默认关：开着时微信结束后跟私约、电话一样发统计回执和复盘，也能用「复盘」翻看；字数、弧长、结戏奖励照旧不算。只对走 QQ 群的微信有效）", "0"),
    }),
    ("踩点", {
        "limit_踩点": ("每人每天最多发起几次踩点（0 = 不限）", "0"),
        "min_minutes_踩点": ("踩点最短时长（分钟，0 = 不限）", "59"),
    }),
    ("复盘网页", {
        "season_view_sms": ("复盘网页里放短信（1 开 / 0 关）", "1"),
        "season_view_gift": ("复盘网页里放礼物（1 开 / 0 关）", "1"),
        "season_view_precall": ("复盘网页里放前置电话的聊天（1 开 / 0 关；写的是真名，拿到链接的人都能看）", "1"),
        "season_view_lovemail": ("复盘网页里放心动信（1 开 / 0 关；只显示署名，不显示真实寄信人）", "1"),
    }),
    ("申请加入", {
        "join_kinds": ("哪些房间可以被申请加入（用逗号隔开，可填：约会、心愿；官约由管理员排人，电话、微信、踩点也不能加入，填了都不算）", "约会,心愿"),
    }),
    ("礼品店", {
        "gift_only_preset": ("只能送礼品店里的东西（1 是 / 0 否；开了送礼只能写礼品店的编号，不能自定义）", "0"),
        "gift_shop_refresh_hours": ("逛礼品店的冷却（小时）：每人货架上的礼物隔多久换一件新的（0 = 每次逛都换）", "24"),
        "gift_shop_bonus_pct": ("逛到新礼物时，顺手再捡到一件的概率（%）", "50"),
        "gift_steal_enabled": ("偷取礼物（1 开 / 0 关；开了以后玩家能从别人的图鉴里偷一件自己没有的：群里发「偷礼物 对方名」，或在小手机礼品店里偷）", "0"),
        "gift_steal_cooldown_hours": ("偷礼物的冷却（小时，0 = 不冷却）", "0"),
        "gift_steal_fail_pct": ("偷礼物失手的概率（%，失手就什么也拿不到）", "0"),
        "gift_steal_take_pct": ("得手时把对方那件带走的概率（%，没带走就只是抄了一份，对方的还在）", "0"),
        "gift_steal_find_pct": ("被发现的概率（%；被偷的人每次都会收到提醒，被发现才知道是谁）", "0"),
        "gift_steal_min_owned": ("对方图鉴里至少有几件才能偷", "1"),
    }),
    ("抽取池", {
        "gacha_npc": ("NPC 也能参加抽取（1 开 / 0 关；开了以后 NPC 也能用抽取次数抽奖，「发放抽取 全体」和后台「发给所有人」也会发给 NPC；关了 NPC 不能抽，发给所有人时跳过 NPC）", "0"),
    }),
    ("漂流瓶", {
        "bottle_daily_limit": ("每人每天最多扔瓶/回信几次（0 = 不限）", "3"),
    }),
    ("论坛", {
        "forum_image_enabled": ("主帖可以带图（1 开 / 0 关；平时关着。打开以后，玩家发新帖可以配图，最多 3 张；回帖不能带图。群里先发文字，再单独发图。关掉以后，已经发出来的图还在，只是新帖不能再带图）", "0"),
        "forum_image_total_mb": ("论坛的图一共最多占多少 MB（满了就不能再发图，到「图片管理 → 论坛」清理旧图就能腾出来）", "300"),
        "forum_notify": ("被 @、被回复时提醒本人（1 开 / 0 关；论坛里有人 @ 了玩家、回了玩家的帖子或引用了玩家的楼层，就在玩家自己的个人群提醒一声。@ 写对方的角色名或简称，比如「@波菲里奥」；自己回自己不提醒；提醒里只写对方的署名，不写真名）", "1"),
        "forum_notify_like": ("被点赞时提醒本人（1 开 / 0 关；帖子或楼层被赞了，在本人的个人群提醒一声。5 分钟内收到的赞合成一条发，不刷屏；不说是谁点的，点踩不提醒）", "1"),
    }),
    ("目击", {
        "sighting_chance": ("看见的概率（0–100，每个人对每个重叠的约会各掷一次）", "50"),
        "sighting_daily_limit": ("每人每天最多看见几次（0 = 不限）", "5"),
        "sighting_overlap_pct": ("时间重叠到较短那场的百分之几才算撞见（0–100）", "30"),
        "sighting_seen_mode": ("被看见的人收到的提示：匿名 / 点名 / 随机（填这三个字之一；随机 = 每条各一半）", "随机"),
        "sighting_notify_seen": ("要不要通知被看见的人（1 要 / 0 不要，不要就只有看见的人收到）", "1"),
        "sighting_include_ended": ("已经结束的约会也算（1 算 / 0 不算）", "0"),
    }),
    ("超时提醒", {
        "overdue_phone_hours": ("电话（含前置电话）轮到某人回、多久没回就提醒他（小时，可以写小数；0 = 电话不提醒）", "1"),
        "overdue_other_hours": ("约会、官约、心愿、微信等其他房间，多久没回就提醒（小时，可以写小数；0 = 不提醒。半夜几点到几点不提醒，在「约会」设置里的「睡觉时间」改，跟弧长共用）", "3"),
    }),
    ("前置电话", {
        "precall_max_picks": ("每人每轮最多选几个人", "3"),
        "precall_mutual": ("互相选了才接通（1 开 / 0 关；关着时你选了 TA 就开一个电话）", "0"),
        "precall_group_mode": ("翻谁的资料卡", "opposite"),
        "precall_anonymous": ("选人时匿名（1 开 / 0 关；开着时只显示「匿名 #编号」，电话接通后互相公开名字）", "1"),
        "precall_msg_limit": ("电话里每人最多说几句（0 = 不限）", "0"),
    }),
    ("点歌", {
        "song_daily_limit": ("每人每天最多点几首歌（0 = 不限；没发出去的不算）", "3"),
        "song_card": ("发图文卡片（1 开 / 0 关；关了只发带链接的文字）", "1"),
    }),
    ("特殊道具", {
        "item_tracker_success_rate": ("追踪器的成功率（%，失败也算用掉）", "70"),
        "item_tracker_show_partner": ("追踪器显示对方和谁在一起（1 开 / 0 关）", "1"),
        "tap_blur": ("抄到的内容被干扰的概率（%，被干扰的有三成字看不清）", "30"),
    }),
    ("写信综", {
        "wl_daily_limit": ("每人每天最多寄几封信（0 = 不限）", "5"),
        "wl_cooldown_min": ("两封信之间的冷却（分钟，0 = 不冷却）", "0"),
        "wl_reward": ("每封信给几个写信币（0 = 不发）", "0"),
        "wl_min_chars": ("拿写信币至少要写多少字（0 = 不限）", "0"),
        "wl_wish_cost": ("挂心愿要花几个写信币（0 = 不收）", "0"),
        "wl_date_cost": ("发起约会要花几个写信币（0 = 不收；电话、微信不收）", "0"),
    }),
    ("混乱短信", {
        "chaos_typo": ("错字概率（%，0–100，下面几项一样）", "10"),
        "chaos_lose": ("丢失后半截概率（%）", "5"),
        "chaos_blackout": ("涂黑概率（%）", "10"),
        "chaos_reverse": ("句子乱序概率（%）", "5"),
        "chaos_sign": ("落款写错概率（%）", "5"),
        "chaos_mis": ("误投给别人的概率（%）", "5"),
        "chaos_gift_lost": ("礼物在路上丢失的概率（%；丢了谁也收不到，送的人不知道）", "0"),
        "chaos_gift_mis": ("礼物送错人的概率（%，随机送到另一位嘉宾手里）", "0"),
        "chaos_torn": ("短信被撕成两半的概率（%，后半截飘到第三个人手里）", "5"),
    }),
    ("晚餐", {
        "dinner_poke_cooldown_min": ("「戳你一下」冷却（分钟，0 = 不冷却）", "5"),
        "dinner_dessert_cooldown_sec": ("「送甜点」冷却（秒，0 = 不冷却；格式写错、找不到人不算）", "180"),
        "dinner_ihave_auto": ("「我有你没有」自动结算、自动进下一轮（1 开 / 0 关，关了就等管理员或出题的人「下一轮」；群里要打开「机器人主动在群聊内发言」）", "1"),
        "dinner_ihave_wait_min": ("「我有你没有」每轮等几分钟（到点没选的记成未选择，可以「补折 轮次 折/不折」）", "3"),
        "dinner_paranoia_auto": ("「偏执狂」到点自动跳到下一位（1 开 / 0 关，关了就等管理员「偏执狂下一位」；群里要打开「机器人主动在群聊内发言」）", "1"),
        "dinner_paranoia_wait_min": ("「偏执狂」提问、回答各等几分钟", "4"),
        "dinner_callnum_auto": ("「叫号」到点自动叫下一位（1 开 / 0 关，关了就等本人「下一位」或管理员「跳过」；群里要打开「机器人主动在群聊内发言」）", "1"),
        "dinner_callnum_wait_min": ("「叫号」每人几分钟（1～60；开局时写了「5分钟」「不限时」的，那一局以写的为准）", "3"),
    }),
    ("心愿", {
        "window_wish": ("心愿开放时段（写成 10-23 或 20:00-02:00，留空 = 全天开放）", ""),
        "wish_max_concurrent": ("每人同时最多挂几条没被摘走的心愿（0 = 不限）", "3"),
        "limit_挂心愿": ("每人每天最多挂几条心愿（0 = 不限）", "0"),
        "limit_摘心愿": ("每人每天最多摘几条心愿（0 = 不限）", "0"),
        "wish_stage_send": ("挂心愿时发到戏群，让大家都知道（1 开 / 0 关；只显示性别和昵称，不显示真名；戏群在要用的群里发「设为戏群」）", "1"),
        "wish_public_send": ("挂心愿时同步发到公告群（1 开 / 0 关）", "0"),
    }),
    ("心动信", {
        "lovemail_enabled": ("心动信开关（1 开 / 0 关）", "1"),
        "lovemail_default_limit": ("每人每天投稿上限（<=0 关闭投稿）", "3"),
        "lovemail_day_limits": ("按天特殊上限（写成 D0:3 D1:5，没写到的天用上面的默认上限；D 后面是游戏天数，0 = 当天不能投）", ""),
        "window_lovemail": ("心动信投稿开放时段（写成 10-23 或 20:00-02:00，留空 = 全天开放）", ""),
        "lovemail_delivery_time": ("每天派送时间（HH:MM）", "22:00"),
        "lovemail_notice10": ("派送前 10 分钟提醒各个人群「快截止了」（1 开 / 0 关）", "1"),
        "lovemail_notice5": ("派送前 5 分钟在公告群提醒「邮差正在整理信箱」（1 开 / 0 关）", "1"),
        "lovemail_max_len": ("单封信最大字数", "500"),
        "lovemail_image_enabled": ("心动信可以附一张图（1 开 / 0 关；只附图不写字也行。派送时图跟在信件包后面发；曝光只公开文字，不公开图。存图前会去掉照片里的拍摄地点等信息。单张大小跟「短信」组的上限）", "0"),
        "lovemail_expose": ("掉落（曝光）开关：派送时按概率把信公开到群里，玩家说的「掉落」就是这个（1 开 / 0 关，默认关；设了戏群也要打开这里才会掉落）", "0"),
        "lovemail_expose_chance": ("曝光概率（%）", "10"),
        "lovemail_expose_target": ("曝光（掉落）的信发到哪个群（选的群没设时自动发另一个）", "stage"),
        "lovemail_hide_sender": ("曝光时落款实名还是匿名（匿名时写「来自「某人」」，不露信上的落款）", "0"),
        "lovemail_hide_receiver": ("曝光时收信人实名还是匿名（匿名时写「寄给「某人」的心动信」）", "0"),
        "daily_tip": ("每日指令提示（派送后发公告群，留空或填「关闭」= 不发）", ""),
    }),
    ("跑团骰子", {
        "dice_enabled": ("跑团骰子开关（1 开 / 0 关）", "1"),
        "dice_status": ("骰子卡片最上面显示角色状态（1 开 / 0 关；跑团群里掷骰，卡片第一行写着角色名和血量、理智这些数值，比如「林晚 | HP 8/11 | SAN 52/99」。只显示角色卡上录过的，用 /st 改数值后也会显示一行。要同时开着下面的「小卡片」。不会改 QQ 群名片）", "0"),
        "dice_status_color": ("角色状态用彩色字（默认加粗。打开后如果群里出现奇怪的符号，请关掉这个开关）", "0"),
        "dice_default_rule": ("群里默认规则（coc、dnd 或 dg＝绿色三角洲，群里可以用「切换规则」单独改）", "coc"),
        "dice_card": ("检定结果发 Markdown 小卡片（1 开 / 0 关；QQ 没开 Markdown 权限时会自动退回文字，一小时后再试）", "1"),
    }),
    ("地点", {
        "place_system_enabled": ("只能使用预设地点约会（1 开 / 0 关；开了之后，约会、官约等的地点必须是「地点」页里建好的，需要钥匙的还要持有钥匙；关了随便填地点）", "0"),
        "allow_private_rooms": ("允许使用「某某的房间」（1 开 / 0 关）", "1"),
    }),
    ("房间复盘", {
        "room_auto_review": ("房间结束时自动把本场戏文（复盘）发给每个参与者（1 开 / 0 关，默认关）", "0"),
    }),
    ("关系线", {
        "gongzhi_enabled": ("公知开关（1 开 / 0 关；关了玩家不能交、不能改公知，也不催交；已经交的照样能看）", "1"),
        "erbiao_enabled": ("二表开关（1 开 / 0 关；关了玩家不能交、不能改二表，也不催交；已经交的照样能看）", "1"),
        "rel_enabled": ("关系线开关（1 开 / 0 关；关了玩家不能拉新线，也不能接着写、改、撤回或确认，已有的照样能看）", "1"),
        "sheet_nag": ("截止前催交公知、二表（1 开 / 0 关；设了截止时间才会催，在个人群 @ 还没交的人，只发给本人）", "1"),
        "gongzhi_text_only": ("公知只收文字（1 开 / 0 关；开了以后交公知时带的图片不收、不存到服务器，只留文字部分）", "0"),
        "sheet_nag_hours": ("截止前几小时催（可以写几个，用逗号隔开，比如 12,1）", "12,1"),
        "rel_confirm_nag": ("开始前提醒确认关系线（1 开 / 0 关；正式开始前一天的中午，在个人群 @ 还有关系线没确认的玩家，下面一人一个「确认」按钮。设了关系线截止时间的，改在截止前一天提醒）", "1"),
        "rel_alert_hours": ("关系线多少小时没人回复就在后台提醒（0 = 不提醒）", "24"),
        "max_detail_chars": ("单条拉线字数上限", "500"),
        "max_detail_count": ("单条关系线段数上限", "20"),
        "max_rel_total_chars": ("单条关系线总字数上限", "3000"),
        "rel_npc_free": ("和 NPC 的关系线不占名额（1 开 / 0 关；开着时谁发起都不算进下面两个上限，NPC 可以跟每个人都拉一条）", "1"),
        "max_relationships_per_user": ("每人发起关系线上限", "20"),
        "max_relationships_total": ("每人关系线总数上限（发起+收到，0 = 不限）", "0"),
    }),
]
# 外层的功能卡片已经有开关了，设置里不再重复显示（跑团骰子就是外层的开关；心动信的「信箱开放」挪到心动信管理页）。
# 公知、二表、关系线三个各有自己的开关（作者 2026-12-14 要的），卡片上那个是三个一起的总开关
HIDDEN_FIELDS = {"dice_enabled", "lovemail_enabled"}
SETTINGS = {k: v for _, group in SECTIONS for k, v in group.items()}
# 卡片自己的 settings_group 只能写一组；这几组没有自己的卡片，挂到最相关的卡片的「进入设置」里，接在它自己那组后面
EXTRA_GROUPS = {"play": ["房间复盘"], "season": ["复盘网页"], "rpg": ["特殊道具"]}


def card_groups(card: dict) -> list[str]:
    """这张功能卡片「进入设置」里有哪几组设置（第一组是它自己的 settings_group）。"""
    return ([card["settings_group"]] if card.get("settings_group") else []) + EXTRA_GROUPS.get(card["id"], [])


def group_card(group: str) -> dict | None:
    """这组设置在哪张功能卡片里（没有就是 None）。"""
    return next((c for c in ext_core.CORE_CARDS + ext_core.OFFICIAL if group in card_groups(c)), None)


log = logging.getLogger("changri.admin")

LOCK_AFTER = 5          # 连续输错几次就锁
LOCK_SECONDS = 300      # 锁多久
_fails = FailStore("admin")      # 存数据库，重启不清零
ONLINE_WITHIN = 90      # 机器人心跳多少秒内算在线
DOWN_ALERT = 30 * 60     # 掉线满这么久才在总览上提醒（短暂断开会自己连回来）


def _secret_key() -> str:
    """优先用 .env 里的 FLASK_SECRET_KEY，没有就在 data/ 下生成一个存起来，别人装好不用自己编。"""
    key = os.getenv("FLASK_SECRET_KEY", "")
    if key:
        return key
    path = DB_PATH.parent / ".secret_key"
    if path.exists():
        return path.read_text().strip()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    path.write_text(key)
    path.chmod(0o600)
    return key


def _csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def _bot_status() -> list[dict]:
    now = time.time()
    out = []
    for bot_id in configured_bot_ids():
        try:
            beat = float(get_config(f"heartbeat:{bot_id}", "0"))
        except ValueError:
            beat = 0
        from contextlib import nullcontext
        from changri.core import db
        scope = nullcontext
        if hasattr(db, "workspace_key") and db.current_bot() != bot_id:
            from changri.core.seasonstore import original as scope
        with scope(), use_bot(bot_id), get_conn() as conn:
            groups = conn.execute("SELECT COUNT(*) FROM role_groups WHERE bot_id=? AND group_openid IS NOT NULL", (bot_id,)).fetchone()[0]
            admins_n = conn.execute("SELECT COUNT(*) FROM admins WHERE bot_id=?", (bot_id,)).fetchone()[0]
        out.append({"id": bot_id, "online": now - beat <= ONLINE_WITHIN, "seen": int(beat) if beat else 0, "groups": groups, "admins": admins_n})
    return out


def _fmt_ts(v) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(v)) if v else "—"


_ip_cache = {"ts": 0.0, "ip": ""}


def _public_ip_cached() -> str:
    """这台服务器的公网 IP（问外面的服务，慢，所以 10 分钟内只问一次；问不到返回空串）。"""
    if time.time() - _ip_cache["ts"] > 600:
        from changri.core import botconf
        try:
            _ip_cache["ip"] = botconf.public_ip()
        except Exception:  # noqa: BLE001
            _ip_cache["ip"] = ""
        _ip_cache["ts"] = time.time()
    return _ip_cache["ip"]


def _phone_todo() -> list[tuple]:
    """小手机开着却没跑起来 / 还没确认玩家能打开时，总览上提醒一条。关着不提醒（那是管理员自己关的）。"""
    from changri.core import extensions as _ext, phoneserver as _ps
    if get_config("phone_enabled", "0") != "1" or not _ext.is_enabled("phone"):
        return []
    p = _ps.port()
    if not _ps.running():
        from changri.platform import portcheck
        busy = not portcheck.can_bind("0.0.0.0", p)
        who = portcheck.who_listens(p) if busy else ""
        why = f"{p} 端口被 {who} 占着" if who else (f"{p} 端口被别的程序占着" if busy else "没有在运行（可能刚改过设置）")
        return [("bad", "小手机开着，但没能启动", url_for("phone_page"),
                 f"{why}。到「小手机」页换一个端口保存，或者关掉占着它的程序后重启长日bot；也可以运行一次修复工具")]
    try:
        last = json.loads(get_config("phone_net_last", "") or "null")
    except ValueError:
        last = None
    if not last or last.get("state") != "ok":
        return [("warn", "还没确认玩家能打开小手机", url_for("phone_page"),
                 f"到云服务商控制台的安全组放行 TCP {p}，再到「小手机」页点「检查玩家能不能打开」")]
    return []


def _season_todo(lovemail_on: bool) -> list[tuple]:
    """按一季的进度提醒该开的开关，带一个一键按钮（第 5 项：(快捷开关 key, 改成开还是关, 按钮文字)）。
    按钮改的就是原页面上那个开关（admin/quick.py）。"""
    from changri.core import deadlines, extensions as _ext, godmode as god_core, sheets
    out = []
    if get_config("msg_paused", "0") == "1":        # 小手机关着、没开季也要提醒
        out.append(("warn", "短信、礼物和论坛暂停着", url_for("dashboard") + "#quick",
                    "群里和小手机都发不出去，约会、电话照常。点「恢复」马上能发", ("msg_paused", False, "恢复")))
    if get_config("phone_paused", "0") == "1" and get_config("phone_enabled", "0") == "1" and _ext.is_enabled("phone"):
        out.append(("warn", "小手机暂停着", url_for("phone_page"), "玩家在小手机上能看不能发，群里照常", ("phone_paused", False, "恢复小手机")))
    running = season_core.running()
    if running and not lovemail_on and _ext.is_enabled("lovemail"):   # 季度结束后心动信本来就该关，不算待处理
        out.append(("warn", "心动信信箱是关的", url_for("lovemail_page"), "季度在进行，玩家现在不能投信，也不派送",
                    ("lovemail", True, "打开信箱")))
    if _ext.is_enabled("relations") and not sheets.public() and not deadlines.label("gongzhi"):
        with get_conn() as c:
            n_players = c.execute("SELECT COUNT(*) FROM roles WHERE is_npc=0").fetchone()[0]
        n_in = sum(1 for x in sheets.all_of("gongzhi") if not x.get("is_npc"))
        if n_players and n_in >= n_players:            # 玩家都交齐了，还没给大家看
            out.append(("warn", f"公知都交齐了（{n_in}/{n_players}），玩家还看不到别人的", url_for("relations_page", view="sheets"),
                        "打开「展示公知」后玩家就能互相看；也可以到公知页设截止时间，到点自动展示",
                        ("gongzhi", True, "现在展示")))
    if running:
        off = [label for k, label in god_core.shown_features().items() if god_core.global_off(k)]
        if off:
            out.append(("warn", "全体关掉了：" + "、".join(off), url_for("god_page", role="all"),
                        "所有人现在都用不了；临时关的记得打开。可以在下面「快捷开关」里逐个打开"))
    return out


def _unbound_todo(url_for) -> list[tuple]:
    """总览「需要处理」：还有几个玩家没绑 QQ。连了 QQ 小号才列（没用小号时绑不绑影响不大）；关了「催没绑 QQ 的玩家」也照样列给管理员看。"""
    from changri.core import bindnag
    from changri.core.formats import qq_needed
    if not qq_needed():
        return []
    nb = bindnag.unbound()
    if not nb:
        return []
    return [("warn", f"有 {len(nb)} 个玩家还没绑 QQ", binds_url(url_for),
             bindnag.admin_hint(nb))]


def binds_url(url_for) -> str:
    """「去绑 QQ」去哪：几个季度并行时去这一季自己的绑定页，「QQ 小号与群号组」那页各季共用、只有主账号能开。"""
    return url_for("season_bindings") if getattr(g, "multi", False) else url_for("qqlink_page", view="settings") + "#binds"


def _dashboard() -> dict:
    """总览页要的数据：今日通告 + 需要处理的事 + 概况。"""
    now = time.localtime()
    cur = now.tm_hour * 60 + now.tm_min
    try:
        h, m = (get_config("lovemail_delivery_time", "22:00").replace('"', "").strip() or "22:00").split(":")
        target = int(h) * 60 + int(m)
    except ValueError:
        target = 22 * 60
    fmt = lambda mins: f"{(mins % 1440) // 60:02d}:{(mins % 1440) % 60:02d}"
    pool = lovemail_core.pool_all()
    announce = get_announce()
    with get_conn() as conn:
        n_main = conn.execute("SELECT COUNT(*) FROM role_groups WHERE kind='main' AND group_openid IS NOT NULL").fetchone()[0]
        n_roles = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
        n_rel = conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
        n_admins = conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
        day0 = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
        n_msg_today = conn.execute("SELECT COUNT(*) FROM messages WHERE created_ts>=?", (day0,)).fetchone()[0]
        n_undelivered = conn.execute("SELECT COUNT(*) FROM messages WHERE created_ts>=? AND status!='sent' AND error NOT LIKE '被拉黑%' AND error NOT LIKE '礼物丢失%' AND error!='已撤回'", (int(time.time()) - 86400,)).fetchone()[0]
    enabled = get_config("lovemail_enabled", "1") != "0"
    from changri.core import schedule as _sched
    remind = _sched.reminders_due()                     # 没有季度时两条提醒不发，今日通告里也不列
    steps = [
        (target - 10, "截止预告", f"提醒 {n_main} 个个人群：10 分钟后截止收稿") if remind and get_config("lovemail_notice10", "1") != "0" else None,
        (target - 5, "公告群提醒", "公告群：邮差正在整理信箱" if announce else "还没设公告群，这条不会发出") if remind and get_config("lovemail_notice5", "1") != "0" else None,
        (target, "心动信派送", f"信池里 {len(pool)} 封，发给 {len({m['to_role_id'] for m in pool})} 位收信人" if pool else "信池现在是空的"),
    ]
    sheet, found_next = [], False
    for mins, name, desc in ([x for x in steps if x] if enabled else []):     # 心动信关着（比如季度结束了）就不排今天的提醒和派送
        mins %= 1440
        state = "done" if mins < cur else ("next" if not found_next else "later")
        found_next = found_next or state != "done"
        sheet.append({"time": fmt(mins), "name": name, "desc": desc, "state": state})
    todo = []
    offline = [{**b, "seen_txt": _fmt_ts(b["seen"]) if b["seen"] else "从没连上过", "mine": b["id"] == current_bot()}
               for b in _bot_status() if not b["online"] and time.time() - (b["seen"] or 0) >= DOWN_ALERT]
    offline.sort(key=lambda b: not b["mine"])           # 当前这个机器人排最前；其他机器人掉线也一起提醒
    from changri.core import errlog
    wl = errlog.whitelist_issue()
    if wl:                                              # 机器人回不了话：排在最前面
        ip = _public_ip_cached()
        todo.append(("bad", "IP 白名单没加对，机器人现在回不了话", url_for("bots_page") + "#ip-whitelist",
                     f"{_fmt_ts(wl['ts'])} QQ 拒绝了机器人发消息。要到 QQ 开放平台把这台服务器的公网 IP"
                     + (f"（{ip}）" if ip else "") + "加进机器人的白名单，点进来看一步步怎么加；加好以后机器人一发出消息，这条提醒就消失"))
    au = errlog.auth_issue()
    if au:                                              # 连不上 QQ：和白名单一样排在最前面
        todo.insert(0, ("bad", "AppID / AppSecret 不对，机器人连不上 QQ", url_for("bots_page"),
                        f"{_fmt_ts(au['ts'])} QQ 拒绝了机器人登录。多半是 AppSecret 填错了，或者在 QQ 开放平台重置过；"
                        "到 QQ 开放平台核对后，在「机器人接入」页把 AppSecret 改成新的。改好以后机器人一连上，这条提醒就消失"))
    from changri.core import diskwatch
    disk = diskwatch.state()
    if disk:                                            # 没有后台页面能处理，要做的全写在这里，不带链接
        todo.insert(0, ("bad" if disk == "full" else "warn", diskwatch.title(disk), "",
                        "\n".join([diskwatch.status_text() + diskwatch.what(disk), *(f"{i}. {x}" for i, x in enumerate(diskwatch.steps(), 1)), "腾够了这条提醒就消失"])))
    from changri.core import httpsproxy
    if httpsproxy.active() and not httpsproxy.cert_ok(httpsproxy.subject(), timeout=2):
        todo.append(("bad", "HTTPS 证书失效了", url_for("https_page"), "玩家的小手机网址是 https，现在打不开；多半是 80 端口被关了，证书续不上"))
    todo += _phone_todo()
    todo += _season_todo(enabled)
    todo += _unbound_todo(url_for)
    if not announce:
        todo.append(("warn", "还没设置公告群", url_for("admins_page"), f"管理员在目标群里发「设为公告群{seasonstaff.suffix()}」"))
    if not n_admins:
        todo.append(("warn", "还没有 QQ 管理员", url_for("admins_page"), "没有人能在群里用管理指令"))
    if n_undelivered:
        todo.append(("warn", f"最近 24 小时有 {n_undelivered} 条消息没送达", url_for("reviews_page", tab="sms"), "收件人的群可能没授权机器人发言"))
    late = relations_core.overdue() if ext_core.is_enabled("relations") else []      # 功能关着：玩家回不了、页面也打不开，不提醒
    if late:
        top = late[0]
        todo.append(("warn", f"有 {len(late)} 条关系线超过 {relations_core.alert_hours():g} 小时没人回复", url_for("relations_page", view="relations"),
                     f"最久的：{top['a_name']} ⇄ {top['b_name']}，{top['waiting_on']} 已经 {top['hours']:.0f} 小时没回"))
    latest = updater.update_badge()                       # 点过「这次先不更新」的版本不再提醒
    if latest:
        todo.append(("warn", f"有新版本 {latest} 可以更新", url_for("update_page"), "到「更新」页点一下就行，会备份并自动重启"))
    # 房间群：池子里空着、而且所属 QQ 号连着的，才是现在能马上分给新房间的
    pool_in = pool_core.usable_groups()
    free = [g for g in pool_in if g["state"] == "free"]
    n_free = sum(1 for g in free if pool_core.link_ready(g))
    notes = [f"{len(free) - n_free} 个的 QQ 号没连上" if len(free) > n_free else "",
             f"{sum(1 for g in pool_in if g['state'] == 'cleaning')} 个等人退群" if any(g["state"] == "cleaning" for g in pool_in) else ""]
    notes = "，".join(n for n in notes if n)
    facts = [("角色", n_roles), ("空闲的房间群" + (f"（{notes}）" if notes else ""), n_free), ("今天的短信和礼物", n_msg_today),
             ("待派送的心动信", len(pool)), ("关系线", n_rel)]
    return {"sheet": sheet, "todo": todo, "facts": facts, "offline": offline, "now": time.strftime("%H:%M"), "date": time.strftime("%Y年%m月%d日")}


# 不属于任何一个机器人的页面（账号、更新、远程访问、机器人清单、登录）；其余页面都在 /b/<AppID>/ 下
GLOBAL_ENDPOINTS = {"replace_official", "theme_set", "theme_own_css", "wizard", "bots_erase", "login", "logout", "setup", "static", "bots_page", "bots_add", "bots_test", "bots_secret", "bots_toggle", "bots_delete",
                    "accounts_page", "accounts_access", "accounts_generate", "accounts_reset", "accounts_disable", "accounts_password", "accounts_delete", "app_manifest", "ios_page", "ios_status", "app_page", "app_pair", "app_push_del", "admin_sw", "app_revoke", "app_signout", "app_status",
                    "runtime_page", "update_page", "update_check", "update_skip", "update_apply", "update_auto_seen", "autostart_install", "remote_page", "remote_save", "dashboard",
                    "https_page", "https_status", "https_enable", "https_disable",
                    "setbackup_page", "setbackup_start", "setbackup_seen", "setbackup_code", "setbackup_now", "setbackup_rotate", "setbackup_secrets", "setbackup_stop", "setbackup_file", "setbackup_upload",
                    "setbackup_find", "setbackup_restore", "setbackup_apply", "setbackup_undo"}


def _poster_skins() -> list[tuple[str, str]]:
    from changri.core.render.season_poster import skin_choices
    return skin_choices()


# 下拉选择的设置项：key -> (取选项的函数, 预览按钮的路由名或 "")
def _precall_modes():
    return list(precall_core.MODES.items())


def _record_modes():
    from changri.core.milestone import MODES
    return list(MODES)


def _name_modes():
    return [("0", "实名"), ("1", "匿名")]


def _broadcast_targets():
    from changri.core.announce import TARGET_CHOICES
    return list(TARGET_CHOICES)


FIELD_CHOICES = {"season_poster_skin": (_poster_skins, "season_poster_preview"), "precall_group_mode": (_precall_modes, ""),
                 "gift_public_target": (_broadcast_targets, ""),
                 "letter_public_target": (_broadcast_targets, ""), "lovemail_expose_target": (_broadcast_targets, ""),
                 **{f"{k}_hide_{w}": (_name_modes, "") for k in ("gift", "letter", "lovemail") for w in ("sender", "receiver")}, "record_mode": (_record_modes, ""), "record_target": (_broadcast_targets, "")}


LINES_FIELDS = {"hello_text"}          # 这些设置是多行文本框（一行一句）
# 这些设置收在前一项下面的「高级」折叠里：数字框，可以留空（留空 = 跟总设置）
ADVANCED_FIELDS = {k: "高级：每一类单独设置频率" for k in SETTINGS if k.startswith("announce_frequency_")}


# 「一句话」组合设置：一个总开关带着几项，排成一句话，句子里的数字、选项直接点着改（作者 2026-12-13 要的：播报相关的几项散着不好找）。
# 总开关键 → (标题, 句子)；句子里 {设置项} 的地方换成那一项的输入框 / 下拉框，那几项不再单独一行。总开关加☆就是整句加进快速开关。
SENTENCES = {
    "gift_public_send": ("礼物公开播报", "礼物送到后，有 {gift_public_chance} 的概率播报到 {gift_public_target}，送礼人 {gift_hide_sender}，收礼人 {gift_hide_receiver}"),
    "letter_public_send": ("短信公开掉落", "短信送到后，有 {letter_public_chance} 的概率连内容掉到 {letter_public_target}，寄信人 {letter_hide_sender}，收信人 {letter_hide_receiver}"),
    "lovemail_expose": ("心动信曝光", "心动信派送时，每封有 {lovemail_expose_chance} 的概率曝光到 {lovemail_expose_target}，落款 {lovemail_hide_sender}，收信人 {lovemail_hide_receiver}"),
}


def sentence_parts(master: str, view) -> list:
    """把 SENTENCES 里的句子拆成 [文字, 设置项的 field_view, 文字, …]；view(key) 给出那一项的 field_view（拿不到就是 None，留原文）。"""
    import re
    out = []
    for i, piece in enumerate(re.split(r"\{(\w+)\}", SENTENCES[master][1])):
        if i % 2 == 0:
            if piece:
                out.append(piece)
        else:
            f = view(piece)
            out.append(f if f else piece)
    return out


def sentence_keys(master: str) -> list[str]:
    import re
    return re.findall(r"\{(\w+)\}", SENTENCES[master][1])


def sentence_text(master: str) -> str:
    """句子的纯文字版（快速开关「常用开关」里的说明用）：数字、选项都换成现在的值。"""
    parts = sentence_parts(master, lambda k: field_view(k, SETTINGS[k][0], SETTINGS[k][1], get_config(k, SETTINGS[k][1])) if k in SETTINGS else None)
    def show(p):
        if isinstance(p, str):
            return p
        if p["kind"] == "choice":
            return dict(p["options"]).get(p["value"], p["value"])
        return f"{p['value']}{p.get('unit') or ''}"
    return "".join(show(p) for p in parts)


def announce_grid(items: list[dict]) -> dict:
    """数量公告每一类的播报开关合成一格：标题、说明、现在的状态，加上每一类一个小开关（作者 2026-12-18 要的）。"""
    from changri.core import milestone, season
    from changri.core.terms import tr
    names = {f"announce_on_{v}": k for k, v in milestone.KIND_KEYS.items()}
    emoji = {k: e for k, (e, _) in milestone.LABELS.items()}
    from changri.core import datekinds
    boxes = []
    for f in items:
        boxes.append({**f, "label": f"{emoji.get(names[f['key']], '')} {f['label'].split('：', 1)[-1]}"})
        boxes += [{"key": key, "label": f"{emoji[k]} {x['name']}", "checked": bool(x["on"])} for key, k, x in datekinds.switches() if k == names[f["key"]]]
    more = "小类的开关不会自动变，你关了就一直关着。" if len(boxes) > len(items) else ""
    p = season.phase()
    prep = "、".join(tr("关系线" if k == "拉线" else k) for k in milestone.PREP_ON)
    if p == "prep":
        s = season.running()
        state = f"⏳ 现在是筹备期：开季时只打开了{prep}，{s['start_date'][5:]} 进入 D0 时会自动全部打开"
    elif p in ("playing", "over"):
        state = "▶ 已经正式开始，现在按你点的来"
    else:
        state = f"还没有进行中的季度：开季时会先只开{prep}，到 D0 自动全部打开"
    return {"key": items[0]["key"], "kind": "grid", "label": "数量公告：哪些要播报", "state": state,
            "hint": "每一类单独开关。关着的那类照样计数，只是不往群里发「【第 N 次××记录】」，定时汇总里也不写它。"
                    f"新季度开始时只开{prep}，到了 D0 正式开始那天自动全部打开；中间随时可以自己点。" + more,
            "boxes": boxes}


def combine_sentences(fields: list[dict]) -> list[dict]:
    """设置框里：总开关那一项变成「一句话」（kind=sentence，parts 里是句子），句子里用到的那几项不再单独列。
    数量公告每一类的播报开关（announce_on_*）合成一格（kind=grid）。"""
    by_key = {f["key"]: f for f in fields}
    used = {k for m in SENTENCES if m in by_key for k in sentence_keys(m) if k in by_key}
    grid = [f for f in fields if f["key"].startswith("announce_on_")]
    out = []
    for f in fields:
        if f["key"] in used:
            continue
        if grid and f["key"].startswith("announce_on_"):
            if f is grid[0]:
                out.append(announce_grid(grid))
            continue
        if f["key"] in SENTENCES and f["kind"] == "bool":
            f = {**f, "kind": "sentence", "label": SENTENCES[f["key"]][0], "parts": sentence_parts(f["key"], by_key.get)}
        out.append(f)
    return out


# 设置框里项目太多的卡片按用途分组：第一组打开，其余收着，标题下面写着里面有什么。
# 卡片 id → [(组名, 这一组的设置项)]；没写进来的（以后新加的）排在第一组，不会被藏起来。
FIELD_GROUPS = {
    "base": [
        ("名称和常用", ("brand_name", "hello_text", "msgmon_enabled", "block_undo_hours", "require_prefix")),
        ("自动发的提醒和小结", ("d0_hello", "collect_open_notice", "collect_staff_notice", "nightly_report", "nightly_report_hm", "season_report",
                       "season_save_reminder", "season_poster_skin")),
        ("数量公告", ("record_mode", "record_target", "record_digest_times", "announce_")),
        ("消息的样子", ("long_as_image", "image_min_chars", "qq_buttons", "phone_card")),
        ("联系作者", ("contact_qq", "error_report_url", "runlog_share", "usage_report", "season_share_qq")),
    ],
    "play": [
        ("开放时间和次数", ("window_date", "min_minutes_", "limit_", "phone_open_cap", "date_open_cap")),
        ("到时间怎么结束", ("room_expire_", "room_notify_max", "pool_auto_free")),
        ("弧长和睡觉时间", ("arc_", "overdue_")),
        ("催没绑 QQ 的玩家", ("bind_nag",)),
        ("复盘", ("room_redo_similarity", "room_auto_review")),
        ("论坛", ("window_forum",)),
    ],
    "relations": [
        ("开关", ("gongzhi_enabled", "erbiao_enabled", "rel_enabled")),
        ("截止和提醒", ("sheet_nag", "rel_confirm_nag", "rel_alert_hours")),
        ("能写多少字、什么内容", ("gongzhi_text_only", "max_detail_", "max_rel_total_chars")),
        ("每人能有几条线", ("rel_npc_free", "max_relationships_")),
    ],
}


def group_fields(card_id: str, fields: list[dict]) -> list[dict]:
    """按 FIELD_GROUPS 重新排，每组第一项带 grp（组名）和 grp_has（里面有哪几项，收着的时候也看得到）。"""
    plan = FIELD_GROUPS.get(card_id)
    if not plan or not fields:
        return fields
    rows = [[] for _ in plan]
    for f in fields:
        rows[next((i for i, (_, keys) in enumerate(plan) if f["key"].startswith(keys)), 0)].append({**f, "sub": ""})         # 有了组名，挂进来那一组的小标题就不用了
    out = []
    for (name, _), fs in zip(plan, rows):
        if fs:
            names = [f["label"].split("：")[-1] if f["label"].startswith("数量公告：") else re.split("[，：（]", f["label"])[0] for f in fs if not f.get("advanced")]
            out += [{**fs[0], "grp": name, "grp_has": "、".join(names)}] + fs[1:]
    return out


def field_view(key: str, label: str, default: str, value: str) -> dict:
    """把「标签（说明）」形式的设置项变成界面要的样子：1/0 的变开关，数字的变数字框（带单位），其余是文本框。"""
    import re
    main, inner = label, ""
    if label.endswith("）") and "（" in label:
        i = label.rindex("（")
        main, inner = label[:i], label[i + 1:-1]
    f = {"key": key, "label": main.strip(), "hint": inner, "value": value, "kind": "text", "unit": ""}
    if key in ADVANCED_FIELDS:                    # 「高级」折叠里的数字框，留空 = 跟总设置
        f.update(kind="number", advanced=ADVANCED_FIELDS[key], placeholder="跟总频率")
        return f
    if key in LINES_FIELDS:                       # 多行：一行一句，随机挑
        f.update(kind="lines", rows=max(3, value.count("\n") + 2))
        return f
    if key in FIELD_CHOICES:
        options, preview = FIELD_CHOICES[key]
        opts = options()
        f.update(kind="choice", options=opts, preview=preview, value=value if value in dict(opts) else default)
        return f
    m = re.match(r"^1\s*(?:开|是|要|算)\s*/\s*0\s*(?:关|否|不要|不算)\s*[，,；;]?\s*(.*)$", inner)      # 「1 开 / 0 关」这类都做成开关
    if m:
        f.update(kind="bool", hint=m.group(1), checked=value.strip() not in ("", "0"))
    elif re.fullmatch(r"-?\d+", str(default).strip()) and re.fullmatch(r"-?\d*", value.strip()):
        unit = "秒" if inner.startswith("秒") else "小时" if inner.startswith("小时") else "%" if "%" in inner else ""
        hint = re.sub(r"^(秒|小时|%)\s*[，,]?\s*", "", inner) if unit else inner
        f.update(kind="number", unit=unit, hint=hint)
    return f


def _bot_label(a: dict) -> str:
    return a.get("note") or f"机器人 {a['app_id'][-4:]}"


def _bot_cards() -> list[dict]:
    """选机器人页：每个机器人一张卡片。"""
    from changri.core import season as _s
    status = {b["id"]: b for b in _bot_status()}
    cards = []
    for a in botconf.list_accounts():
        from changri.core import parallel, seasonwork
        from flask import has_request_context
        with use_bot(a["app_id"]), get_conn() as conn:
            if has_request_context() and session.get("uid") and seasonwork.extra_keys():
                allowed = [k for k in ["", *seasonwork.extra_keys()]
                           if parallel.allowed(k, session["uid"], session.get("owner"))]
                if allowed:
                    st = status.get(a["app_id"], {})
                    cards.append(dict(id=a["app_id"], label=_bot_label(a), enabled=bool(a["enabled"]),
                                      online=st.get("online", False), quarter_count=len(allowed)))
                continue
            if has_request_context() and session.get("uid") and not parallel.allowed("", session["uid"], session.get("owner")):
                continue
            n_roles = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
            running = _s.running()
            phone_on = get_config("phone_enabled", "0") == "1"
            from changri.core.phoneserver import port as _phone_port
            port = str(_phone_port())
        st = status.get(a["app_id"], {})
        cards.append({"id": a["app_id"], "label": _bot_label(a), "enabled": bool(a["enabled"]), "online": st.get("online", False),
                      "roles": n_roles, "season": running["name"] if running else "", "phone_on": phone_on, "phone_port": port})
    return cards
