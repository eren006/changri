"""双选。"""

# 功能声明：设置平台「扩展」页的卡片、开关默认值、设置组、左侧菜单、群指令模块。由 features/registry.py 收集。
# 每人选几个、NPC 参不参加，在「双选」页开始之前定，所以没有设置组。
FEATURE = {'id': 'pairpick',
 'name': '双选',
 'module': 'changri.plugins.pairpick',
 'settings_group': '',
 'nav': ['pairpick_page'],
 'links': [('pairpick_page', '打开双选页')],
 'url_prefixes': ['/pairpick'],
 'default_on': False,
 'description': '季末的互选：管理员在「双选」页点开始，机器人往每个人的个人群发消息，请 TA 悄悄选人（选 1 个，或者按顺序选前 2、3 名），也能在小手机里选。'
                '互相选了才算配成，结果发到后台群，谁选了谁只有后台看得到。玩家要等管理员公布才收到自己的结果，也能设成所有人选完自动公布。收尾时结果存进「往季」，只有后台看得到。属于「额外」，默认关闭。',
 'kind': 'official',
 'order': 117}
