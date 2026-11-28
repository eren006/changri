"""团专属 App 送的代表色主题：只在 App 里出现；App 里默认用它，可以改回跟随本季；网页带着 cookie 也不生效；任何代表色配白字都看得清。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "tt.db"))

from changri.core import phonecodes, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402
from changri.phone.themes import contrast, phone_theme, team_theme  # noqa: E402

UA = "Mozilla/5.0 ChangriTeamApp/1.1.0 Accent/00c3ff"


class TeamTheme(unittest.TestCase):
    def test_readable_for_any_color(self):
        for c in ("00c3ff", "ffff00", "ffffff", "000000", "ff0000", "7a6fe0", "00ff00", "f2c6d8", "808080"):
            t = team_theme(f"ChangriTeamApp/1.0 Accent/{c}")
            for k in ("accent", "end"):
                self.assertGreaterEqual(contrast(t[k], "#ffffff"), 4.5, (c, k, t[k]))
            for f in t["fill"]:
                self.assertGreaterEqual(contrast(f, t["on"]), 4.5, (c, f, t["on"]))
            for mode in ("light", "dark"):
                bg, _, text, muted = t[mode]
                self.assertGreaterEqual(contrast(bg, text), 7); self.assertGreaterEqual(contrast(bg, muted), 4.5)

    def test_bad_user_agent_ignored(self):
        for ua in ("", "Mozilla/5.0", "ChangriTeamApp/1.0", "ChangriTeamApp/1.0 Accent/zzzzzz", "ChangriTeamApp/1.0 Accent/00c3ff}x", "ChangriTeamApp/1.0 Accent/00c3ff00"):
            t = team_theme(ua)
            if t:
                self.assertRegex(t["accent"], "^#[0-9a-f]{6}$")          # 只取六位颜色，别的字符进不了样式
        self.assertIsNone(team_theme("ChangriTeamApp/1.0 Accent/00c3ff00"))
        self.assertEqual(phone_theme("", "team", "Mozilla/5.0")["visual"], "modern")

    def test_only_in_app_and_default_there(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_codes", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1"); set_config("phone_theme_config", '{"visual":"classic"}')
        roles.create_role("甲", "B1", "P0", "M0")
        c = create_phone_app("k" * 32).test_client(); c.get("/p")
        with c.session_transaction() as s:
            s["csrf"] = "tok"
        c.post("/p", data={"code": phonecodes.code_for_role(roles.get_role_by_name("甲")["id"]), "_csrf": "tok"})
        app, web = {"User-Agent": UA}, {"User-Agent": "Mozilla/5.0"}
        get = lambda h: c.get("/p/me/profile", headers=h).get_data(as_text=True)  # noqa: E731
        self.assertNotIn('value="team"', get(web)); self.assertIn('value="team"', get(app))
        self.assertIn('data-visual="team"', get(app)); self.assertIn('data-visual="classic"', get(web))      # App 默认专属，网页跟后台
        import re
        url = re.search(r'action="([^"]*skin[^"]*)"', get(app))[1]
        for pick, in_app, in_web in (("", "classic", "classic"), ("blush", "blush", "blush"), ("team", "team", "classic")):
            c.post(url, data={"skin": pick, "_csrf": "tok"}, headers=app)
            self.assertIn(f'data-visual="{in_app}"', get(app), pick); self.assertIn(f'data-visual="{in_web}"', get(web), pick)


if __name__ == "__main__":
    unittest.main()
