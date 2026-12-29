"""界面尺寸：全站（后台、小手机、复盘网页、官网、安卓 App）共用的一份数字。规矩全文见 docs/界面规矩.md。

页面里直接写数字就行，不用引用这里；tests/test_ui_rules.py 拿这份数字去查，写了别的尺寸会提醒。
要加一档、改一档：先问作者，再改这里和 docs/界面规矩.md。
"""

SPACE = (4, 8, 12, 16, 20, 24, 32, 48, 64)          # 间距。比 64 大的用 4 的倍数；1、2 的细缝可以留
PADDING = {24: 16, 20: 12, 16: 12, 12: 8}           # 里面的留白：左右 → 上下（约三分之二）
FONT = {12: 20, 14: 24, 16: 24, 20: 28, 24: 32, 32: 40}   # 字号 → 行高
RADIUS = {"tag": 4, "ctl": 8, "inner": 12, "bubble": 16, "card": 20, "pop": 20}   # 圆角：标签、按钮和输入框、卡片里的小块、聊天气泡、卡片、弹窗；圆形写 50% 或 999px
TAP = 44                                             # 手机上能点的范围


def ok_space(n: float) -> bool:
    return n <= 2 or n in SPACE or (n > SPACE[-1] and n % 4 == 0)


def ok_font(n: float) -> bool:
    return n in FONT


def ok_radius(n: float) -> bool:
    return n <= 2 or n in RADIUS.values() or n >= 99
