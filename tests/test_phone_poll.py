"""小手机聊天页的轮询：快慢、后台停、不叠请求、结束停（_phone_poll.html 用 node 跑真代码）；房间接口只取新增的。"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "poll.db")

from changri.core import roomlog  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

TPL = Path(__file__).resolve().parent.parent / "src" / "changri" / "phone" / "templates"

# 假时钟：setTimeout / Date.now 都走 clock，advance() 一步步往前拨
HARNESS = """
const assert = require('assert');
let clock = 1e6, timers = [], seq = 0, vis = [];
Date.now = () => clock;
global.setTimeout = (f, ms) => { timers.push({ id: ++seq, at: clock + ms, f }); return seq; };
global.clearTimeout = id => { timers = timers.filter(t => t.id !== id); };
global.window = { AbortController };
global.document = { hidden: false, addEventListener: (_, f) => vis.push(f) };
const flush = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };
async function advance(ms) {
  const end = clock + ms;
  for (;;) {
    const t = timers.filter(x => x.at <= end).sort((a, b) => a.at - b.at)[0];
    if (!t) break;
    timers = timers.filter(x => x !== t); clock = t.at; t.f(); await flush();
  }
  clock = end; await flush();
}
function setHidden(h) { document.hidden = h; vis.forEach(f => f()); }
const O = { hot: 1500, mid: 4000, slow: 10000 };
"""


@unittest.skipUnless(shutil.which("node"), "没装 node")
class Poller(unittest.TestCase):
    def js(self, body):
        src = re.search(r"<script>(.*)</script>", (TPL / "_phone_poll.html").read_text(encoding="utf-8"), re.S).group(1)
        code = HARNESS + src + "\n(async () => {" + body + "\n})().catch(e => { console.error(e); process.exit(1); });"
        r = subprocess.run(["node", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_pace(self):
        self.js("""let n = 0, fresh = false;
        window.phonePoll(async () => { n++; return fresh; }, O);
        await advance(3999); assert.equal(n, 0); await advance(1); assert.equal(n, 1);
        fresh = true; await advance(4000); assert.equal(n, 2); fresh = false;
        await advance(15000); assert.equal(n, 12);                     // 刚有新消息：1.5 秒一次
        await advance(60000); n = 0; await advance(40000); assert.equal(n, 10);   // 安静 1 分钟：4 秒
        await advance(300000); n = 0; await advance(100000); assert.equal(n, 10);  // 安静 5 分钟：10 秒""")

    def test_hidden(self):
        self.js("""let n = 0; window.phonePoll(async () => { n++; }, O);
        setHidden(true); await advance(600000); assert.equal(n, 0);
        setHidden(false); await flush(); assert.equal(n, 1);
        await advance(4000); assert.ok(n >= 2);""")

    def test_hidden_while_asking(self):
        self.js("""let n = 0, go; window.phonePoll(() => { n++; return new Promise(r => go = r); }, O);
        await advance(4000); setHidden(true); go(false); await flush();
        await advance(600000); assert.equal(n, 1);""")

    def test_no_overlap_and_now_asks_again(self):
        self.js("""let n = 0, live = 0, max = 0, go;
        const p = window.phonePoll(() => { n++; live++; max = Math.max(max, live); return new Promise(r => go = () => { live--; r(false); }); }, O);
        await advance(4000); assert.equal(n, 1);
        await advance(5000); assert.equal(n, 1);
        let done = false; p.now(); p.now().then(() => { done = true; });        // 正在拉：等它回来再拉一次，两下合成一次
        setHidden(false); await flush(); assert.equal(n, 1);
        go(); await flush(); assert.equal(n, 2); assert.equal(done, false);
        go(); await flush(); assert.equal(done, true); assert.equal(max, 1); assert.equal(n, 2);""")

    def test_stop(self):
        self.js("""let n = 0; const p = window.phonePoll(async () => { n++; return 'stop'; }, O);
        await advance(600000); assert.equal(n, 1);
        await p.now(); setHidden(false); await advance(60000); assert.equal(n, 1);""")

    def test_errors_back_off_then_recover(self):
        self.js("""let at = [], bad = true;
        window.phonePoll(async () => { at.push(clock); if (bad) throw new Error('x'); }, O);
        await advance(120000);
        const gaps = at.slice(1).map((t, i) => t - at[i]);
        assert.deepEqual(gaps.slice(0, 5), [4000, 8000, 16000, 30000, 30000]);
        bad = false; await advance(30000); at = []; await advance(40000); assert.equal(at.length, 10);""")

    def test_hung_request_times_out(self):
        self.js("""let n = 0, sig; window.phonePoll(s => { n++; sig = s; return new Promise(() => {}); }, O);
        await advance(4000); const first = sig; await advance(15000); assert.ok(first.aborted);
        await advance(4000); assert.equal(n, 2);""")

    def test_sync_throw(self):
        self.js("""let n = 0; window.phonePoll(() => { n++; throw new Error('x'); }, O);
        await advance(8000); assert.equal(n, 2);""")


class Pages(unittest.TestCase):
    def test_chat_pages_use_it(self):
        for name in ("room.html", "precall_call.html", "masquerade.html"):
            t = (TPL / name).read_text(encoding="utf-8")
            with self.subTest(name):
                self.assertIn("{% include '_phone_poll.html' %}", t)
                self.assertNotIn("setInterval(poll", t)
                self.assertLess(t.index("_phone_poll.html' %}"), t.index("phonePoll(function") if "phonePoll(function" in t else t.index("phonePoll(ask"))

    def test_lines_after(self):
        init_db()
        with get_conn() as c:
            c.execute("PRAGMA foreign_keys=OFF")
            for i, ts in ((1, 10), (2, 30), (3, 20)):        # 3 是补录的旧消息：编号新、时间早
                c.execute("INSERT INTO room_lines(id, room_id, ts, name, text) VALUES(?,1,?,'甲',?)", (i, ts, f"第{i}句"))
            c.execute("INSERT INTO room_lines(id, room_id, ts, name, text) VALUES(9,2,1,'乙','别的房间')")
        self.assertEqual([r["id"] for r in roomlog.lines(1)], [1, 3, 2])
        self.assertEqual([r["id"] for r in roomlog.lines(1, 1)], [3, 2])
        self.assertEqual([r["id"] for r in roomlog.lines(1, 3)], [])


if __name__ == "__main__":
    unittest.main()
