"""组装并启动：机器人（NoneBot）+ 设置平台 + 小手机。导入本模块就完成组装，run() 开始服务。"""
import os

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter as QQAdapter

from changri.core import qq_compat  # noqa: E402

qq_compat.apply()                           # 适配器兼容：回复合并转发的消息不再被丢掉

from changri.core.botconf import qq_bots_config
from changri.core.db import init_db

from changri.core import repair
from changri.paths import DATA_DIR
repair.arm(DATA_DIR)
init_db()                                   # 先建库（会把旧 .env 里的机器人导入一次），再按库里的机器人启动
from changri import config  # noqa: E402

config.ensure()                             # 第一次启动：建 data/config.toml（有老 .env 就从里面导入）
_cfg = config.load()
config.apply_timezone(str(_cfg["timezone"]))   # 先定时区再起定时任务：换天、心动信派送都按它（默认北京时间）
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")   # QQ 适配器要 HTTP 客户端 + WebSocket
nonebot.init(_env_file=str(DATA_DIR / "nonebot.env"),          # 不读当前目录的 .env；这个文件一般不存在，高级用户可以放 NoneBot 自己的配置
             host=_cfg["host"], port=_cfg["port"], log_level=_cfg["log_level"],
             qq_bots=qq_bots_config(), command_start={"/", ".", "。", ""})     # 斜杠、英文点、中文句号都能当指令前缀

driver = nonebot.get_driver()
driver.register_adapter(QQAdapter)

# 多机器人：每个机器人一套独立数据库。QQ 事件进来时，先把「当前机器人」设成收到消息的那个，后面所有指令里读写的都是它的数据。
from nonebot.adapters.qq import Bot as _QQBot  # noqa: E402

from changri.core.db import use_bot  # noqa: E402

from contextvars import ContextVar  # noqa: E402
_reply_target = ContextVar("qq_reply_target", default=None)
_orig_handle_event = _QQBot.handle_event


@repair.operation
async def _handle_event_in_workspace(self, event):
    from changri.core import official_move
    if official_move.pending(self.self_id):
        from nonebot.adapters.qq import GroupMessageCreateEvent
        if isinstance(event, GroupMessageCreateEvent):
            try:
                text = event.get_plaintext()
                if type(event) is GroupMessageCreateEvent and not official_move.COMMAND.fullmatch(text.strip()):
                    from changri.core import official_check
                    try:
                        official_check.ordinary(self.self_id, event.group_openid)
                    except official_move.Stop:
                        pass
                    return
                reply = official_move.receive(self.self_id,text,event.group_openid,
                                              event.author.member_openid,getattr(event.author,"union_openid","") or "")
            except official_move.Stop as e:
                reply=str(e)
            if reply:
                await _original_group_send(self,event.group_openid,reply,msg_id=event.id)
        return
    with use_bot(self.self_id):
        from changri.core import db
        if hasattr(db, "workspace_key"):
            from nonebot.adapters.qq import GroupMessageCreateEvent
            from changri.core import seasonroute, seasonstore
            from nonebot.adapters.qq.event import C2CMessageCreateEvent
            keys = seasonstore.list_keys()
            if keys and isinstance(event, C2CMessageCreateEvent):
                await self.send(event, "这里无法确认你要操作哪个季度，请到对应季度的个人群里发送。")
                return
            if keys and getattr(event, "group_openid", ""):
                from importlib.util import find_spec
                player = None
                reply = _reply_target.set((self.self_id, event.group_openid, getattr(event, "id", None)))
                if find_spec("changri.core.seasonplayer") and isinstance(event, GroupMessageCreateEvent):
                    from changri.core import seasonplayer
                    player = seasonplayer.identity.set((event.author.member_openid, getattr(event.author, "union_openid", "") or ""))
                try:
                    text = event.get_plaintext() if isinstance(event, GroupMessageCreateEvent) else ""
                    handled = await seasonroute.dispatch_group(event.group_openid, text, keys, lambda: _orig_handle_event(self, event))
                    if not handled and text.strip().lstrip("/。.").startswith(("创建新角色", "结束季度", "设为后台群")):
                        await _original_group_send(self, event.group_openid, "没有执行。请核对季度名字和发指令的群，再试一次。", msg_id=event.id)
                finally:
                    _reply_target.reset(reply)
                    if player is not None:
                        seasonplayer.identity.reset(player)
                return
        await _orig_handle_event(self, event)


_QQBot.handle_event = _handle_event_in_workspace
_original_group_send = _QQBot.send_to_group


async def _checked_group_send(self, group_openid, *args, **kwargs):
    # 也覆盖插件直接发图和分段回复，排队之后每一段都重查。
    from changri.core import db, seasonroute
    if hasattr(db, "workspace_key"):
        source = seasonroute.message_origin()
        with use_bot(self.self_id):
            try:
                seasonroute.check_send(source, self.self_id, group_openid)
            except RuntimeError:
                # 注册被拒绝的新群还没有归属。只能原路回固定提示，不能夹带其他内容。
                from importlib.util import find_spec
                if not find_spec("changri.core.seasonplayer"):
                    raise
                from changri.core import seasonplayer
                msg = kwargs.get("message", args[0] if args else "")
                mid = kwargs.get("msg_id")
                if not mid or _reply_target.get() != (self.self_id, group_openid, mid) or str(msg) != seasonplayer.BUSY:
                    raise
                return await _original_group_send(self, group_openid, seasonplayer.BUSY, msg_id=mid)
    return await _original_group_send(self, group_openid, *args, **kwargs)


_QQBot.send_to_group = _checked_group_send

from changri.core import terms  # noqa: E402

terms.install()                             # 管理员改过的叫法（「密会」）在认指令之前换回默认指令（「约会」）

from changri.core import extensions  # noqa: E402

extension_failures = extensions.load_all()     # 核心 + 开着的官方扩展 + 开着的用户扩展（extensions/ 文件夹）

# 设置平台（Flask）挂在同一个进程、同一个端口上：用户只需要启动这一个程序，在本机浏览器打开它的地址。
from a2wsgi import WSGIMiddleware  # noqa: E402

from changri.admin import create_app  # noqa: E402

admin_app = create_app()
from changri.admin.remote import AdminGate, LocalProxyFix  # noqa: E402

# 「远程访问」开了就只放名单里的 IP，和后台同一个端口；LocalProxyFix 让经 Caddy（HTTPS）转来的请求认出真实来源 IP
ADMIN_WORKERS = 4          # 设置平台同时最多处理几个请求，原因见 core/phoneserver.py 的 PHONE_WORKERS
nonebot.get_app().mount("/", WSGIMiddleware(LocalProxyFix(AdminGate(admin_app)), workers=ADMIN_WORKERS))

# 小手机（玩家用的网页）：另开一个公网端口，和设置平台分开监听；开关和端口在设置平台改完立刻生效（core/phoneserver.py）。
async def _start_phone_server() -> None:
    import asyncio

    from changri.core import phoneserver
    await asyncio.to_thread(phoneserver.start_all)       # 启动要等它真的起来（最多几秒）：放到线程里，不卡住机器人的事件循环


async def _remember_loop() -> None:
    import asyncio

    from changri.core import loopbridge
    loopbridge.set_loop(asyncio.get_running_loop())     # 网页要让机器人主线程发消息时用


async def _start_qq_links() -> None:
    from changri.core import qqmanager
    await qqmanager.start_all()


def _start_errlog() -> None:
    from changri.core import errlog
    errlog.install()                                     # 记报错、查上次是不是崩溃退出；有接收地址就发出去
    from changri.core import runlog
    runlog.install()                                     # 内存里留最近的运行记录，作者要时传过去（core/runlog.py）


driver.on_startup(_start_errlog)


def _open_firewall() -> None:
    from changri.platform import service
    service.open_firewall_async()                        # 按当前端口在本机防火墙放行（改过端口、开过 HTTPS 的也跟上）


driver.on_startup(_open_firewall)


def _mark_clean_exit() -> None:
    # systemctl restart 发的是 SIGTERM，uvicorn 收尾后会用同一个信号再杀自己，atexit 来不及跑，
    # 结果每次重启都被记成「崩溃」。所以在 NoneBot 收尾的这一步就把「正常退出」标记写好。
    from changri.core import errlog
    errlog.mark_clean_exit()


driver.on_shutdown(_mark_clean_exit)
driver.on_startup(_remember_loop)
driver.on_startup(_start_qq_links)
driver.on_startup(_start_phone_server)
repair.install(driver)

def run() -> None:
    # Windows 上设置平台也用 Selector 循环（原因见 core/phoneserver.py 的 LOOP）：默认的 Proactor 碰到连到一半就断的连接，
    # 会把设置平台的监听关掉，后台从此打不开。长日bot 没有用 asyncio 起子进程，Selector 够用。
    from changri.core.phoneserver import LOOP
    if LOOP != "auto":
        nonebot.run(loop=LOOP)
    else:
        nonebot.run()
