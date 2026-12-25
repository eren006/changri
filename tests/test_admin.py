import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
_tmp = Path(tempfile.mkdtemp())
os.environ["CHANGRI_DB_PATH"] = str(_tmp / "a.db")
os.environ["QQ_BOTS"] = "[]"          # 不读开发机 .env 里的真实机器人（单独跑这个文件时会被导入测试库）
import changri.admin as admin_mod  # noqa: E402   导入时会读本机 .env，所以环境变量要在导入之后再清

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import lovemail, roles, webusers  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


def token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', html).group(1)


class AdminTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("seasons", "entrance", "lovemails", "rel_details", "relations", "messages", "bind_codes", "role_groups", "roles", "admins", "web_users", "config"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        self.app = create_app()
        self.c = self.app.test_client()

    def login(self, name="boss", pw="longenough1"):
        if webusers.count() == 0:
            webusers.create_user(name, pw, "owner")     # 第一个账号就是主账号
        return self.c.post("/login", data={"username": name, "password": pw, "_csrf": token(self.c)})

    def post(self, path, **data):
        return self.c.post(path, data={**data, "_csrf": token(self.c, "/accounts")}, follow_redirects=True)

    def test_contact_qq_prompt(self):
        """没填联系 QQ：主账号打开总览弹一次；保存或「不用了」以后不再弹；QQ 号不对不保存、还会再问。"""
        from changri.core import errlog
        from changri.core.db import get_global_conn
        with get_global_conn() as c:
            c.execute("DELETE FROM config WHERE key='update_contact_prompt_done'")
        self.login()
        self.assertIn('id="cq"', self.c.get("/").get_data(as_text=True))
        tok = token(self.c, "/accounts")
        html = self.c.post("/contact-prompt", data={"action": "save", "qq": "12ab", "_csrf": tok}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("5 到 12 位数字", html)
        self.assertIn('id="cq"', html)                                              # 没保存：还在问
        html = self.c.post("/contact-prompt", data={"action": "save", "qq": "123456789", "_csrf": tok}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("已保存联系 QQ 123456789", html)
        self.assertNotIn('id="cq"', html)
        self.assertEqual(errlog.contact_qq(), "123456789")

    def test_terms_page(self):
        """「叫法」页：七个词一起存；有一个不行就都不存，填的留在页面上；能一键换回默认。「恢复默认设置」也会换回。"""
        from changri.core import terms
        terms.forget()
        self.addCleanup(terms.forget)
        self.login()
        html = self.c.get("/terms").get_data(as_text=True)
        for w in terms.WORDS:
            self.assertIn(f'name="{w}"', html)
        self.post("/terms", 约会="密会", 电话="传音")
        self.assertEqual(terms.custom(), {"约会": "密会", "电话": "传音"})
        html = self.post("/terms", 约会="幽会", 电话="幽会").get_data(as_text=True)
        self.assertIn("没有保存", html)
        self.assertIn('value="幽会"', html)
        self.assertEqual(terms.custom(), {"约会": "密会", "电话": "传音"})
        self.post("/terms", 约会="电话粥", 电话="")                         # 一起改：空的换回默认
        self.assertEqual(terms.custom(), {"约会": "电话粥"})
        self.post("/terms/reset")
        self.assertEqual(terms.custom(), {})

    def test_notice_group_card(self):
        """总览最下面有长日bot 通知群：群号 + 二维码图片能打开。"""
        self.login()
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn('id="notice"', html)
        self.assertIn("120287262", html)
        src = re.search(r'src="([^"]*notice-group-qr\.png)"', html).group(1)
        r = self.c.get(src)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/png")
        r.close()

    def test_contact_qq_prompt_dismiss_and_skip(self):
        """「不用了」：不再弹，也不填。报错不往外发、非主账号：都不弹。"""
        from changri.core.db import get_global_conn, set_config
        with get_global_conn() as c:
            c.execute("DELETE FROM config WHERE key='update_contact_prompt_done'")
        self.login()
        set_config("error_report_url", "")
        self.assertNotIn('id="cq"', self.c.get("/").get_data(as_text=True))       # 报错只存本机：问了也没用
        set_config("error_report_url", "https://example.test/in")
        self.assertIn('id="cq"', self.c.get("/").get_data(as_text=True))
        html = self.c.post("/contact-prompt", data={"action": "no", "_csrf": token(self.c, "/accounts")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("好的，不填", html)
        self.assertNotIn('id="cq"', html)
        webusers.create_user("helper", "longenough2", "admin")
        self.c.post("/logout", data={"_csrf": token(self.c, "/accounts")})
        with get_global_conn() as c:
            c.execute("DELETE FROM config WHERE key='update_contact_prompt_done'")
        self.login("helper", "longenough2")
        self.assertNotIn('id="cq"', self.c.get("/").get_data(as_text=True))       # 不是主账号：不弹
        self.assertEqual(self.c.post("/contact-prompt", data={"action": "no", "_csrf": token(self.c, "/accounts")}).status_code, 403)

    def test_theme_switch(self):
        """后台外观：睡莲 / 芭蕾 / 圣诞 / 樱花 / 新春 / 默认，记在 cookie 里，回到刚才的页面；圣诞会飘雪。"""
        self.login()
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('aria-label="睡莲"', html)
        self.assertIn('<html lang="zh-CN">', html)                              # 默认：<html> 上没有主题
        tok = token(self.c, "/season")
        r = self.c.post("/theme", data={"theme": "xmas", "_csrf": tok}, headers={"Referer": "http://localhost/season?x=1"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/season?x=1"))
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="xmas"', html)
        self.assertIn('id="snow"', html)
        self.assertIn('aria-label="圣诞" aria-pressed="true"', html)
        r = self.c.post("/theme", data={"theme": "lily", "_csrf": tok}, headers={"Referer": "http://evil.example/x"})
        self.assertEqual(r.headers["Location"].rsplit("localhost", 1)[-1], "/")       # 别的网站来的：回首页，不跳出去
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="lily"', html)
        self.assertNotIn('id="snow"', html)
        self.assertIn('id="pond-wave"', html)                                        # 睡莲：池水晃动、涟漪、阳光、跟着钟点变的光
        self.assertNotIn('id="flow"', html)                                           # 不要流动的笔触（作者）
        self.c.post("/theme", data={"theme": "sakura", "_csrf": tok})                  # 樱花：飘花瓣，不飘雪；深浅色两套
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="sakura"', html)
        self.assertIn('aria-label="樱花" aria-pressed="true"', html)
        self.assertIn('id="petals"', html)
        self.assertNotIn('id="snow"', html)
        self.assertIn('@media (prefers-color-scheme: dark){\n  :root[data-theme="sakura"]', html)
        self.c.post("/theme", data={"theme": "newyear", "_csrf": tok})                 # 新春：飘元宝金钱红包，不飘雪、不飘花瓣
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="newyear"', html)
        self.assertIn('aria-label="新春" aria-pressed="true"', html)
        self.assertIn('id="fortune"', html)
        self.assertNotIn('id="snow"', html)
        self.assertNotIn('id="petals"', html)
        self.c.post("/theme", data={"theme": "catdiary", "_csrf": tok})                # 猫咪日记：两只猫、猫爪开关；深浅色两套，不飘东西
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="catdiary"', html)
        self.assertIn('aria-label="猫咪日记" aria-pressed="true"', html)
        self.assertIn('catdiary/cats.svg', html)
        self.assertIn('catdiary/paw.svg', html)
        cats = re.search(r'\[data-theme="catdiary"\] main::after\{[^}]*', html).group(0)      # 两只猫垫在内容后面，不挡右上角的按钮
        self.assertIn("z-index:-1", cats)
        for sel in (".rolehead", ">.mod-help", ".godhead"):                                    # 右上角有按钮的页面，猫往左挪
            self.assertRegex(html, r'\[data-theme="catdiary"\] main:has\(' + re.escape(sel) + r'\)\{--cat-shift:[1-9]')
        self.assertIn('@media (prefers-color-scheme: dark){\n  :root[data-theme="catdiary"]', html)
        for fx in ('id="snow"', 'id="petals"', 'id="fortune"'):
            self.assertNotIn(fx, html)
        for f in ("cats.svg", "paw.svg", "pawline.svg", "hero.svg", "doodles.svg", "rail.svg"):
            self.assertEqual(self.c.get(f"/static/catdiary/{f}").status_code, 200, f)
        self.c.post("/theme", data={"theme": "poirot", "_csrf": tok})                  # 波洛侦探：深浅色两套，不飘东西；素材都在
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="poirot"', html)
        self.assertIn('aria-label="波洛侦探" aria-pressed="true"', html)
        self.assertIn("svg.id = 'clues'", html)                                       # 线索板：图钉和红线
        self.assertIn('@media (prefers-color-scheme: dark){\n  :root[data-theme="poirot"]', html)
        for f in ("desk.webp", "bits.webp", "street.webp", "paper.webp", "blinds.svg", "knob.svg", "login.webp"):
            self.assertIn(f"poirot/{f}", html)
            self.assertEqual(self.c.get(f"/static/poirot/{f}").status_code, 200, f)
        self.c.post("/theme", data={"theme": "starry", "_csrf": tok})                  # 星夜：页面上闪星星，别的都不飘
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('data-theme="starry"', html)
        self.assertIn('aria-label="星夜" aria-pressed="true"', html)
        self.assertIn('id="flow"', html)                                              # 侧栏夜空流动（页面上不再闪星星）
        self.assertNotIn('id="stars"', html)
        self.assertNotIn('id="snow"', html)
        self.assertNotIn('id="fortune"', html)
        self.assertIn('<details class="themes">', html)                               # 平时折起来
        self.assertIn('<span class="now">星夜</span>', html)                          # 折起来那一行写着现在的主题
        self.c.post("/theme", data={"theme": "", "_csrf": tok})                        # 切回原来的样子
        html = self.c.get("/season").get_data(as_text=True)
        self.assertIn('<html lang="zh-CN">', html)
        self.assertNotIn('id="petals"', html)
        self.c.post("/theme", data={"theme": "<script>", "_csrf": tok})                # 不认识的值 = 恢复默认
        self.assertIn('<html lang="zh-CN">', self.c.get("/season").get_data(as_text=True))
        self.c.set_cookie("admin_theme", "ballet")
        self.assertIn('data-theme="ballet"', self.c.get("/login").get_data(as_text=True))   # 登录页也跟着变

    def test_phone_stuck_box_and_reopen(self):
        # 开着却没在接人：小手机页最上面出红框 + 「重新打开小手机」；点了只重开小手机（作者 2026-12-18）
        from unittest import mock
        from changri.core import phoneserver
        self.login()
        with mock.patch.object(phoneserver, "phone_bots", return_value=["x"]), \
             mock.patch.object(phoneserver, "running", return_value=False):
            from changri.core.db import set_config
            set_config("phone_enabled", "1")
            html = self.c.get("/phone").get_data(as_text=True)
            self.assertIn("玩家现在打不开", html)
            self.assertIn("重新打开小手机", html)
        with mock.patch.object(phoneserver, "phone_bots", return_value=["x"]), \
             mock.patch.object(phoneserver, "running", return_value=True):
            self.assertNotIn("玩家现在打不开", self.c.get("/phone").get_data(as_text=True))
        with mock.patch.object(phoneserver, "_stop_server") as stop, \
             mock.patch.object(phoneserver, "start", return_value="小手机已在 5092 端口运行") as start:
            r = self.c.post("/phone/reopen", data={"_csrf": token(self.c, "/phone")}, follow_redirects=True)
        stop.assert_called_once()
        start.assert_called_once()
        self.assertIn("小手机重新打开了", r.get_data(as_text=True))

    def test_phone_admin_page(self):
        from unittest import mock
        from changri.core import phonecodes
        from changri.core.db import get_config
        roles.create_role("甲", "B1", "P0", "M0")
        self.login()
        from changri.core import extensions
        self.assertEqual(self.c.get("/phone").status_code, 200)           # 0.22.4 起小手机默认开
        extensions.set_enabled("phone", False)
        self.assertEqual(self.c.get("/phone").status_code, 404)           # 扩展卡片关了，管理页也进不去
        extensions.set_enabled("phone", True)
        html = self.c.get("/phone").get_data(as_text=True)
        self.assertIn("开启小手机", html)                                # 没开过：先走初始化
        self.assertNotIn("网络体检", html)
        r = self.post("/phone/enable", phone_port="80")
        self.assertIn("1024", r.get_data(as_text=True))
        import socket
        with socket.socket() as k:
            k.bind(("127.0.0.1", 0))
            free = k.getsockname()[1]
        from changri.core import netcheck
        netcheck._ip_cache.update(ip="", ts=0)                  # 别吃到前面缓存的真实公网 IP
        with mock.patch("changri.core.netcheck.public_ip", return_value="9.9.9.9"):
            r = self.post("/phone/enable", phone_port=str(free))
        from changri.core import phoneserver
        phoneserver.stop()
        self.assertIn("放行", r.get_data(as_text=True))
        self.assertEqual(get_config("phone_enabled"), "1")
        self.assertEqual(get_config("phone_base_url"), f"http://9.9.9.9:{free}")
        html = self.c.get("/phone").get_data(as_text=True)
        self.assertIn("网络体检", html)
        self.assertIn("机器人连上了吗", html)
        self.assertIn("转到小手机网页聊天室", html)                     # 打开聊天室前弹确认：约会不再走 QQ 群
        r = self.post("/phone/settings", phone_port="80", phone_base_url="x")
        self.assertIn("1024", r.get_data(as_text=True))
        # 用刚才挑的空闲端口，不写死 5092：开发机上的 changri-bot-dev 或并行跑的别的测试占着 5092 时，这里会因为「端口被占用」不保存（以前偶发失败的原因）
        r = self.post("/phone/settings", phone_port=str(free), phone_base_url=f"http://1.2.3.4:{free}/", phone_enabled="1", visual="classic", copy="classic")
        phoneserver.stop()
        self.assertEqual(get_config("phone_base_url"), f"http://1.2.3.4:{free}")
        self.assertEqual(get_config("phone_https"), "0")
        self.post("/phone/codes/generate")
        rid = roles.get_role_by_name("甲")["id"]
        old = phonecodes.code_for_role(rid)
        self.post(f"/phone/codes/{rid}/reset")
        self.assertNotEqual(phonecodes.code_for_role(rid), old)
        with mock.patch("changri.core.netcheck._http", return_value=(200, '{"state": "timeout"}')):
            r = self.post("/phone/check")
        self.assertIn("安全组", r.get_data(as_text=True))

    def test_setup_needs_code_when_remote(self):
        from changri.core import setupcode
        setupcode.clear()
        t = token(self.c, "/setup")
        data = {"username": "站长01", "password": "longenough1", "again": "longenough1", "_csrf": t}
        env = {"REMOTE_ADDR": "8.8.8.8"}
        r = self.c.post("/setup", data=data, environ_overrides=env, follow_redirects=True)
        self.assertIn("验证码不对", r.get_data(as_text=True))
        self.assertEqual(webusers.count(), 0)                                   # 没验证码，建不出账号
        self.assertIn("验证码", self.c.get("/setup", environ_overrides=env).get_data(as_text=True))
        r = self.c.post("/setup", data={**data, "setup_code": setupcode.code()}, environ_overrides=env, follow_redirects=True)
        self.assertEqual(webusers.count(), 1)
        self.assertFalse(setupcode._path().exists())                            # 建好后验证码作废

    def test_login_progressive_lock(self):
        webusers.create_user("boss", "longenough1", "owner")
        t = token(self.c)
        for i in range(5):
            self.c.post("/login", data={"username": f"u{i}", "password": "bad", "_csrf": t})
        # 换用户名乱猜也一样被这个 IP 的总账锁住，连正确密码都进不去
        r = self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": t})
        self.assertEqual(r.status_code, 429)
        self.assertIn("输错太多次", r.get_data(as_text=True))
        self.assertEqual(admin_mod._fails["127.0.0.1|*"][0], 5)

    def test_login_lock_survives_restart(self):
        from changri.core.lockstore import FailStore
        webusers.create_user("boss", "longenough1", "owner")
        t = token(self.c)
        for i in range(5):
            self.c.post("/login", data={"username": f"u{i}", "password": "bad", "_csrf": t})
        fresh = FailStore("admin")                                   # 模拟进程重启：一个全新的对象，只能从数据库里读
        n, until = fresh["127.0.0.1|*"]
        self.assertEqual(n, 5)
        self.assertGreater(until, time.time())
        self.assertIsNone(FailStore("phone").get("127.0.0.1|*"))      # 后台和小手机各记各的

    def test_first_run_setup(self):
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertTrue(self.c.get("/").headers["Location"].endswith("/setup"))
        t = token(self.c, "/setup")
        r = self.c.post("/setup", data={"username": "a", "password": "longenough1", "again": "longenough1", "_csrf": t})
        self.assertIn("2 到 20", self.c.post("/setup", data={"username": "a", "password": "longenough1", "again": "longenough1", "_csrf": t}, follow_redirects=True).get_data(as_text=True))
        self.assertIn("不一样", self.c.post("/setup", data={"username": "站长", "password": "longenough1", "again": "zzz", "_csrf": t}, follow_redirects=True).get_data(as_text=True))
        r = self.c.post("/setup", data={"username": "站长", "password": "longenough1", "again": "longenough1", "_csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.c.get("/").status_code, 200)                       # 建完直接登录
        self.assertTrue(self.c.get("/setup").headers["Location"].endswith("/login"))   # 之后 setup 不能再用

    def _race_setup(self, names):
        """两个浏览器同时提交首次设置：都停在「算密码哈希」这一步，等齐了再一起往下走（旧代码这时已经查完重了）。"""
        import threading
        from unittest import mock
        clients = [self.app.test_client() for _ in names]
        toks = [token(c, "/setup") for c in clients]
        barrier, real, out = threading.Barrier(len(names)), webusers.generate_password_hash, []

        def slow_hash(pw):
            barrier.wait(10)
            return real(pw)

        def go(c, name, t):
            r = c.post("/setup", data={"username": name, "password": "longenough1", "again": "longenough1", "_csrf": t})
            out.append((r.status_code, r.headers.get("Location", ""), c))

        with mock.patch.object(webusers, "generate_password_hash", slow_hash):
            ts = [threading.Thread(target=go, args=a) for a in zip(clients, names, toks)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(20)
        self.assertEqual([r[0] for r in out], [302, 302])
        with get_conn() as c:
            self.assertEqual([r["role"] for r in c.execute("SELECT role FROM web_users")], ["owner"])   # 只建出一个主账号
        loser = [r for r in out if r[1].endswith("/login")]
        self.assertEqual(len(loser), 1)
        self.assertIn("账号已经建好", loser[0][2].get("/login").get_data(as_text=True))

    def test_setup_double_submit_same_name(self):
        self._race_setup(["站长", "站长"])
        self.assertTrue(webusers.verify("站长", "longenough1"))

    def test_setup_double_submit_two_names(self):
        self._race_setup(["站长甲", "站长乙"])

    def test_setup_late_submit(self):
        """第二次提交晚一步到：不报错，登录页上说明账号已经建好。"""
        c2 = self.app.test_client()
        t2 = token(c2, "/setup")
        webusers.create_user("站长", "longenough1", "owner")
        r = c2.post("/setup", data={"username": "站长", "password": "longenough1", "again": "longenough1", "_csrf": t2}, follow_redirects=True)
        self.assertIn("账号已经建好", r.get_data(as_text=True))

    def test_login_csrf_and_lockout(self):
        webusers.create_user("boss", "longenough1", "owner")
        r = self.c.post("/login", data={"username": "boss", "password": "longenough1"})          # 没带 CSRF：不登录，回登录页说清楚（以前是 400）
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/login"))
        self.assertEqual(self.c.get("/roles").status_code, 302)                   # 没登进去
        token(self.c)                                                             # 有了 cookie 以后，校验码过期的提示
        html = self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": "过期的"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("页面过期了", html)
        self.assertIsNotNone(self.c.get_cookie("changri_admin"))                  # cookie 用专属名字，不和同一台服务器上的别的网站抢「session」
        self.assertIn("不对", self.c.post("/login", data={"username": "boss", "password": "bad", "_csrf": token(self.c)}, follow_redirects=True).get_data(as_text=True))
        self.assertEqual(self.login().status_code, 302)
        self.c.post("/logout", data={"_csrf": token(self.c, "/accounts")})
        self.assertEqual(self.c.get("/roles").status_code, 302)                   # 退出后进不去
        for _ in range(5):
            self.c.post("/login", data={"username": "boss", "password": "bad", "_csrf": token(self.c)})
        r = self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c)})
        self.assertEqual(r.status_code, 429)                                      # 连错 5 次后，连正确密码也先锁住
        admin_mod._fails.clear()
        self.assertEqual(self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c)}).status_code, 302)

    def test_all_pages_render(self):
        roles.create_role("甲", "B1", "G1", "M1"); roles.create_role("乙", "B1", "G2", "M2")
        a, b = (roles.get_role_by_name(n)["id"] for n in "甲乙")
        lovemail.add_mail(a, b, "匿名", "你好")
        self.login()
        for p in ["/", "/extensions", "/backup-pool", "/forum", "/rpg", "/lovemail", "/relations", "/admins", "/bots", "/accounts"]:
            self.assertEqual(self.c.get(p, follow_redirects=True).status_code, 200, p)
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn("今日通告", html); self.assertIn("22:00", html); self.assertIn("信池里 1 封", html)

    def test_owner_and_generated_admins(self):
        self.login()
        me = webusers.list_users()[0]
        self.assertEqual(me["role"], "owner")
        # 主账号不能删、不能停用、不能被重置
        self.assertIn("主账号不能删除", self.post(f"/accounts/{me['id']}/delete").get_data(as_text=True))
        self.assertIn("主账号不能停用", self.post(f"/accounts/{me['id']}/disable", off="1").get_data(as_text=True))
        self.assertIn("不能重置", self.post(f"/accounts/{me['id']}/reset").get_data(as_text=True))
        self.assertEqual(webusers.create_user("另一个主", "longenough9", "owner")[0], False)      # 主账号只能有一个
        # 生成管理员：密码只显示一次
        html = self.post("/accounts/generate", note="活动搭档").get_data(as_text=True)
        cred = re.search(r"账号 <b[^>]*>(admin\d{4})</b>.*?密码 <b[^>]*>([\w-]+)</b>", html, re.S)
        self.assertIsNotNone(cred)
        self.assertNotIn(cred.group(2), self.c.get("/accounts").get_data(as_text=True))
        self.assertEqual(webusers.verify(cred.group(1), cred.group(2))["role"], "admin")
        aid = webusers.verify(cred.group(1), cred.group(2))["id"]
        # 管理员登录：能用日常页面，不能管账号，也看不到账号列表
        c2 = self.app.test_client()
        self.assertEqual(c2.post("/login", data={"username": cred.group(1), "password": cred.group(2), "_csrf": token(c2)}).status_code, 302)
        self.assertEqual(c2.get("/").status_code, 200)
        page = c2.get("/accounts").get_data(as_text=True)
        self.assertIn("你是管理员账号", page); self.assertNotIn("生成管理员账号", page)
        t = token(c2, "/accounts")
        self.assertEqual(c2.post("/accounts/generate", data={"_csrf": t}).status_code, 403)
        self.assertEqual(c2.post(f"/accounts/{me['id']}/delete", data={"_csrf": t}).status_code, 403)
        # 停用：马上无法继续使用（已登录的会话也失效），恢复后又能用
        self.assertIn("已停用", self.post(f"/accounts/{aid}/disable", off="1").get_data(as_text=True))
        self.assertEqual(c2.get("/roles").status_code, 302)
        c3 = self.app.test_client()
        r = c3.post("/login", data={"username": cred.group(1), "password": cred.group(2), "_csrf": token(c3)})
        self.assertEqual(r.status_code, 403); self.assertIn("已被停用", r.get_data(as_text=True))
        self.post(f"/accounts/{aid}/disable", off="0")
        self.assertEqual(c3.post("/login", data={"username": cred.group(1), "password": cred.group(2), "_csrf": token(c3)}).status_code, 302)
        # 重置密码：旧密码立刻失效
        self.post(f"/accounts/{aid}/reset")
        self.assertIsNone(webusers.verify(cred.group(1), cred.group(2)))
        # 删除
        self.assertIn("已删除", self.post(f"/accounts/{aid}/delete").get_data(as_text=True))
        self.assertEqual(webusers.count(), 1)

    def test_reset_owner_cli(self):
        """主账号忘了密码：命令行 reset-owner 打印新密码，旧密码失效，攒下的登录锁跟着作废。"""
        import contextlib
        import io
        from changri import __main__ as cli
        webusers.RESET_FLAG = _tmp / ".owner_reset"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["reset-owner"]), 1)                     # 还没有主账号
        self.assertIn("首次设置", out.getvalue())
        webusers.create_user("boss", "longenough1", "owner")
        webusers.create_user("helper", "longenough2", "admin")
        t = token(self.c)
        for _ in range(admin_mod.LOCK_AFTER):
            self.c.post("/login", data={"username": "boss", "password": "bad", "_csrf": t})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["reset-owner"]), 0)
        self.assertRegex(out.getvalue(), r"账号：\s+boss\n")
        pw = re.search(r"密码：\s+(\S+)", out.getvalue()).group(1)
        self.assertIsNone(webusers.verify("boss", "longenough1"))
        self.assertIsNotNone(webusers.verify("helper", "longenough2"))           # 只动主账号
        r = self.c.post("/login", data={"username": "boss", "password": pw, "_csrf": token(self.c)})
        self.assertEqual(r.status_code, 302)                                      # 锁住了也能马上进
        self.assertFalse(webusers.RESET_FLAG.exists())

    def test_change_own_password(self):

        self.login()
        self.assertIn("原密码不对", self.post("/accounts/password", old="x", new="newpassword1", again="newpassword1").get_data(as_text=True))
        self.assertIn("至少 8 位", self.post("/accounts/password", old="longenough1", new="short", again="short").get_data(as_text=True))
        self.assertIn("不一样", self.post("/accounts/password", old="longenough1", new="newpassword1", again="other").get_data(as_text=True))
        self.assertIn("已修改", self.post("/accounts/password", old="longenough1", new="newpassword1", again="newpassword1").get_data(as_text=True))
        self.assertIsNotNone(webusers.verify("boss", "newpassword1"))

    def test_deleted_user_loses_access_and_legacy_env(self):
        self.login()
        webusers.create_user("second", "longenough2")      # 普通管理员
        c2 = self.app.test_client()
        c2.post("/login", data={"username": "second", "password": "longenough2", "_csrf": token(c2)})
        self.assertEqual(c2.get("/").status_code, 200)
        sid = [u for u in webusers.list_users() if u["username"] == "second"][0]["id"]
        webusers.delete_user(sid, 0)
        self.assertEqual(c2.get("/roles").status_code, 302)                       # 账号被删，已登录的会话也立刻失效
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        os.environ["ADMIN_PASSWORD"] = "legacy-password-1"
        try:
            create_app()
            self.assertEqual(webusers.verify("admin", "legacy-password-1")["role"], "owner")   # 旧部署的 ADMIN_PASSWORD 自动变成主账号 admin
        finally:
            os.environ.pop("ADMIN_PASSWORD")


    def test_entrance_buttons(self):
        import io
        from changri.core import entrance
        self.login()
        for i, n in enumerate(["甲", "乙", "丙"]):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
        entrance.set_stage("B1", "STAGE")

        def go(act, **d):
            return self.c.post(f"/season/entrance/{act}", data={**d, "_csrf": token(self.c, "/season")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("一共 3 位", go("draw"))
        html = go("start")                                               # 测试里没有机器人在线：页面照常打开，说人话
        self.assertIn("没能发到戏群", html)
        self.assertNotIn("Traceback", html)
        a, b, c = entrance.queue()
        self.assertIn("现在已经轮到", go("skip", role=b["role_id"]))         # 页面旧了，点的不是当前这位：不动
        self.assertIn("内容不能是空的", go("submit", role=b["role_id"], text=" "))
        self.assertIn("打不开", go("submit", role=b["role_id"], text="x", images=(io.BytesIO(b"nope"), "a.png")))
        self.assertIn("已替", go("submit", role=b["role_id"], text="<b>乙来了</b>"))
        self.assertIn("这次不出场了", go("remove", role=c["role_id"]))
        self.assertIn("加回来", self.c.get("/season").get_data(as_text=True))
        self.assertIn("排在最后", go("add", role=c["role_id"]))
        self.assertIn("还有 3 位", go("end"))
        self.assertFalse(entrance.active())
        self.assertEqual(self.c.post("/season/entrance/nope", data={"_csrf": token(self.c, "/season")}).status_code, 404)

    def test_season_page_flow(self):
        self.login()
        page = self.c.get("/season").get_data(as_text=True)
        self.assertIn("现在没有进行中的季度", page)
        today = time.strftime("%Y-%m-%d")
        r = self.c.post("/season/book", data={"name": "甲季", "start": today, "end": today, "_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("已预订", r.get_data(as_text=True))
        r = self.c.post("/season/start", data={"name": "甲季", "_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("D0", r.get_data(as_text=True))
        r = self.c.post("/season/day", data={"day": "D4", "_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("现在是 D4", r.get_data(as_text=True))
        r = self.c.post("/season/end", data={"_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("已结束", r.get_data(as_text=True))
        r = self.c.post("/season/wipe", data={"confirm": "不对", "_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("没有清空", r.get_data(as_text=True))
        r = self.c.post("/season/wipe", data={"confirm": "收尾", "_csrf": token(self.c, "/season")}, follow_redirects=True)
        self.assertIn("已收尾", r.get_data(as_text=True))

    def test_season_end_slow_report_returns_page_first(self):
        """季末报告发得慢（每人一张海报）：页面先返回、说还在发，不占着后台线程干等；发完后打开季度页显示一次结果。"""
        import concurrent.futures

        from changri.core import loopbridge
        from changri.features.season import admin as season_admin
        self.login()
        fut = concurrent.futures.Future()

        def slow(coro, timeout=25):
            coro.close()
            raise loopbridge.StillRunning(future=fut)
        old = loopbridge.run
        loopbridge.run = slow
        try:
            r = self.c.post("/season/end", data={"_csrf": token(self.c, "/season")}, follow_redirects=True)
            self.assertIn("季末报告还在往玩家那里发", r.get_data(as_text=True))
            r = self.c.post("/season/end", data={"_csrf": token(self.c, "/season")}, follow_redirects=True)    # 还在发：不再结束一次
            self.assertIn("季末报告还在往玩家那里发", r.get_data(as_text=True))
            fut.set_result((True, "季度「甲季」已结束（测试）"))
            self.assertIn("已结束（测试）", self.c.get("/season").get_data(as_text=True))
            self.assertNotIn("已结束（测试）", self.c.get("/season").get_data(as_text=True))   # 只显示一次
        finally:
            loopbridge.run = old
            season_admin._ending.clear()


if __name__ == "__main__":
    unittest.main()


class BottleRecordTests(AdminTests):
    def test_bottle_records_show_real_names(self):
        """漂流瓶记录（照老系统管理手机）：后台能看到真正的抛瓶人、捡瓶人和每一句；功能关着时页面 404。"""
        import time as _t

        from changri.core import roles as _roles
        from changri.core.db import set_config as _set
        self.login()
        _roles.create_role("甲", "B1", "G1", "M1"); _roles.create_role("乙", "B1", "G2", "M2")
        a, b = _roles.get_role_by_name("甲")["id"], _roles.get_role_by_name("乙")["id"]
        with get_conn() as c:
            bid = c.execute("INSERT INTO drift_bottles(thrower_id, catcher_id, created_ts) VALUES(?,?,?)", (a, b, int(_t.time()))).lastrowid
            c.execute("INSERT INTO drift_msgs(bottle_id, from_id, content, ts) VALUES(?,?,?,?)", (bid, a, "有人在吗", int(_t.time())))
            c.execute("INSERT INTO drift_msgs(bottle_id, from_id, content, ts) VALUES(?,?,?,?)", (bid, b, "我在", int(_t.time())))
        self.assertEqual(self.c.get("/bottles").status_code, 404)
        _set("ext:bottle", "1")
        html = self.c.get("/bottles").get_data(as_text=True)
        for w in ("抛瓶人：<b>甲</b>", "捡瓶人：<b>乙</b>", "有人在吗", "我在"):
            self.assertIn(w, html)
        self.assertNotIn("有人在吗", self.c.get("/bottles?q=丙").get_data(as_text=True))


class GongzhiEditTests(AdminTests):
    def test_admin_edits_gongzhi_text(self):
        from changri.core import roles as _roles, sheets
        self.login()
        _roles.create_role("甲", "B1", "G1", "M1")
        a = _roles.get_role_by_name("甲")["id"]
        sheets.submit(a, "gongzhi", "原来的公知")
        tok = token(self.c, "/relations?view=sheets")
        self.c.post(f"/sheets/gongzhi/{a}/edit", data={"_csrf": tok, "text": "管理员改过的公知"})
        self.assertEqual(sheets.get(a, "gongzhi")["text"], "管理员改过的公知")
        self.assertIn("gzEdit", self.c.get("/relations?view=sheets").get_data(as_text=True))
