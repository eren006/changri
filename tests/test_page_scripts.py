"""后台每一页的内联脚本语法都要对（0.23.10 手机后台少一个括号整页白屏，作者 2026-12-02 要求查全）。
登录后把所有不带参数的 GET 页面都打开一遍，把 <script> 里的东西交给 node --check。没装 node 就跳过。"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "ps.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri.admin import create_app  # noqa: E402
from changri.core import webusers  # noqa: E402
from changri.core.db import init_db  # noqa: E402

PW = "longenough1"
SKIP = ("/logout", "/m/sw", "/m-sw.js", "/update/", "/restart", "/healthz")   # 会退出登录、改状态或者不是页面的


class PageScripts(unittest.TestCase):
    def test_every_page_script_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("没装 node")
        init_db()
        webusers.create_user("boss", PW, "owner")
        app = create_app()
        c = app.test_client()
        csrf = re.search(r'name="_csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
        c.post("/login", data={"username": "boss", "password": PW, "_csrf": csrf})
        pages = sorted({r.rule for r in app.url_map.iter_rules()
                        if "GET" in r.methods and not r.arguments and not r.rule.startswith("/static") and not any(r.rule.startswith(s) for s in SKIP)})
        d = tempfile.mkdtemp()
        n, bad = 0, []
        for p in pages:
            try:
                res = c.get(p)
            except Exception:  # noqa: BLE001  页面本身出错不归这里管，别的测试会查
                continue
            if res.status_code != 200 or "html" not in (res.content_type or ""):
                continue
            for js in re.findall(r"<script(?![^>]*src)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>(.*?)</script>", res.get_data(as_text=True), re.S):
                if not js.strip():
                    continue
                f = os.path.join(d, f"s{n}.js")
                n += 1
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(js)
                r = subprocess.run([node, "--check", f], capture_output=True, text=True)
                if r.returncode:
                    bad.append(f"{p}：{r.stderr.strip().splitlines()[-1] if r.stderr.strip() else '语法错误'}")
        self.assertGreater(n, 20)
        self.assertEqual(bad, [], "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
