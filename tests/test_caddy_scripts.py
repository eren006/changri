"""装 Caddy 的两个脚本：来源、版本、校验值两边一致；没有不核对就装的路。"""
import re
import unittest
from pathlib import Path

D = Path(__file__).resolve().parent.parent / "src/changri/scripts"
PS, SH = (D / "install_caddy.ps1").read_text(encoding="utf-8-sig"), (D / "install_caddy.sh").read_text(encoding="utf-8")


class Caddy(unittest.TestCase):
    def test_same_version(self):
        v = re.search(r'\$Want = \[version\]"([\d.]+)"', PS)[1]
        self.assertEqual(re.search(r'^WANT="([\d.]+)"', SH, re.M)[1], v)
        from changri.core import httpsproxy
        self.assertGreaterEqual(tuple(map(int, v.split("."))), httpsproxy.MIN_VERSION)

    def test_four_different_checksums(self):
        got = re.findall(r'(?:amd64|arm64) = "([0-9a-f]{64})"', PS) + re.findall(r"^SHA_(?:amd64|arm64)=([0-9a-f]{64})$", SH, re.M)
        self.assertEqual((len(got), len(set(got))), (4, 4))

    def test_sources_in_order_and_https(self):
        want = ["https://system.changri.work/caddy/", "https://gh-proxy.com/https://github.com/caddyserver/", "https://github.com/caddyserver/"]
        ps = re.findall(r'"(https://[^"]+\$File)"', PS)
        sh = re.search(r'^SOURCES="([^"]+)"', SH, re.M)[1].split()
        for got in (ps, sh):
            self.assertEqual(len(got), 3)
            for g, w in zip(got, want):
                self.assertTrue(g.startswith(w), g)

    def test_nothing_is_downloaded_unchecked(self):
        for s in (PS, SH):
            self.assertNotIn("caddyserver.com/api/download", s)        # 这个地址的文件没有固定的校验值
        self.assertNotIn("Invoke-WebRequest -UseBasicParsing -TimeoutSec 180", PS)
        self.assertIn("Get-FileHash", PS)
        self.assertIn("sha256sum -c", SH)

    def test_ps1_survives_windows_powershell_5(self):
        raw = (D / "install_caddy.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))                # 没有 BOM，PowerShell 5 会把中文读成乱码
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        for bad in ("??", "?.", " ? ", "&&", "||"):                       # PowerShell 7 才有的写法
            self.assertNotIn(bad, re.sub(r"#.*", "", PS), bad)


if __name__ == "__main__":
    unittest.main()
