"""一个测试进程：只跑一个文件（或其中几个测试），顺便记下每个测试走到了哪些代码、读了哪些文件。

由 tests/run.py 调用，不用自己跑：python tests/_worker.py test_xxx.py 要求.json 结果.json

省时间的几招（只动测试环境，程序本身的代码一行不改）：
- 建库：同一套迁移每个测试都从头跑一遍，改成第一次建好存着，后面直接复制。test_migrate 不用这招，照样从头跑。
- 数据库不等硬盘写完（synchronous=OFF）；测试用的库用完就扔，不怕断电。
- 密码加密用最省的档位（平时故意算得慢，防人猜密码；测试里用不着）。
- 不看这台电脑的硬盘剩多少。
- 页面模板编译一次，各个进程共用。
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NO_TEMPLATE_DB = {"test_migrate"}          # 专门测迁移的，要真的从头跑


# ---------- 省时间 ----------

def speed_up(stem: str, cache: Path) -> None:
    real_connect = sqlite3.connect

    def connect(*a, **kw):
        conn = real_connect(*a, **kw)
        try:
            conn.execute("PRAGMA synchronous=OFF")
        except sqlite3.Error:                # 坏库、锁着的库：留给程序自己碰到
            pass
        return conn
    sqlite3.connect = connect

    import werkzeug.security as ws
    real_hash = ws.generate_password_hash

    def generate_password_hash(password, method="scrypt:256:8:1", salt_length=16):
        return real_hash(password, method, salt_length)
    ws.generate_password_hash = generate_password_hash

    import jinja2
    pages = cache / "jinja"
    pages.mkdir(parents=True, exist_ok=True)
    real_init = jinja2.Environment.__init__

    def env_init(self, *a, **kw):
        real_init(self, *a, **kw)
        if self.bytecode_cache is None:
            self.bytecode_cache = jinja2.FileSystemBytecodeCache(str(pages))   # 按模板内容认，改了模板自动重新编译
    jinja2.Environment.__init__ = env_init

    if stem in NO_TEMPLATE_DB:
        return
    from changri.storage import migrate as mig
    real_migrate = mig.migrate
    h = hashlib.sha256()
    for _, p in mig.available():
        h.update(p.name.encode() + p.read_bytes())
    ready = cache / f"empty-{h.hexdigest()[:16]}.db"

    def migrate(path, legacy=None, folder=mig.MIGRATIONS_DIR):
        path = Path(path)
        if folder != mig.MIGRATIONS_DIR or path.exists():
            return real_migrate(path, legacy, folder)
        if not ready.exists():
            tmp = cache / f"building-{os.getpid()}.db"
            real_migrate(tmp)
            os.replace(tmp, ready)
        shutil.copyfile(ready, path)
        return mig.latest()
    mig.migrate = migrate


# ---------- 记下走到哪 ----------

_INNER = re.compile(r"(\.<locals>)?\.?<(?!locals)\w+>.*$")          # lambda、推导式算在外面那个函数头上


def func_name(qualname: str) -> str:
    return _INNER.sub("", qualname)


class Recorder:
    """sys.monitoring（Python 3.12 起）：每个函数在每个测试里第一次进入时记一笔，之后不再打扰，几乎不拖慢。"""

    def __init__(self):
        self.on = hasattr(sys, "monitoring")
        self.root = str(ROOT) + os.sep
        self.paths: dict[str, str] = {}
        self.hits: set[tuple[str, str]] = set()
        self.opened: set[str] = set()

    def rel(self, name: str) -> str:
        r = self.paths.get(name)
        if r is None:
            r = os.path.abspath(name)
            r = r[len(self.root):].replace(os.sep, "/") if r.startswith(self.root) else ""
            if not r.startswith(("src/", "tools/", "packaging/", "docs/")) or "__pycache__" in r:
                r = ""
            self.paths[name] = r
        return r

    def start(self) -> None:
        if not self.on:
            return
        mon = sys.monitoring
        self.tool = 4                           # 0-3、5 是给调试器、性能分析留的
        mon.use_tool_id(self.tool, "changri-tests")

        def entered(code, _offset):
            r = self.rel(code.co_filename)
            if r.endswith(".py") and not code.co_name.startswith("<module"):      # 页面模板编译出来的函数不算，页面按「读了哪个文件」记
                self.hits.add((r, func_name(code.co_qualname)))
            return mon.DISABLE
        mon.register_callback(self.tool, mon.events.PY_START, entered)
        mon.set_events(self.tool, mon.events.PY_START)

        def audit(event, args):
            if event != "open" or not isinstance(args[0], str):
                return
            mode = args[1]
            if args[0].endswith(".py") and mode != "r":      # 导入模块用 rb 打开；当文字读（查写法的测试）才算
                return
            if r := self.rel(args[0]):
                self.opened.add(r)
        sys.addaudithook(audit)

    def take(self) -> tuple[list, list]:
        got = sorted(self.hits), sorted(self.opened)
        self.hits, self.opened = set(), set()
        if self.on:
            sys.monitoring.restart_events()
        return got


class Result(unittest.TextTestResult):
    rec: Recorder
    rows: list

    def startTest(self, test):
        self.outside.append(self.rec.take())        # 两个测试之间的（导入、setUpClass）算整个文件的
        self._t = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        hits, opened = self.rec.take()
        self.rows.append({"id": short(test), "secs": round(time.perf_counter() - self._t, 3), "hits": hits, "opened": opened})


def short(test) -> str:
    return unittest.TestCase.id(test).partition(".")[2]     # test_play_e2e.PlayTests.test_x → PlayTests.test_x；有的测试自己有个叫 id 的东西，不能写 test.id()


def flat(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t


def main() -> int:
    name, spec_file, out_file = sys.argv[1:4]
    spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
    stem = Path(name).stem
    sys.argv = [sys.argv[0]]
    speed_up(stem, Path(spec["cache"]))
    rec = Recorder()
    rec.start()
    tests = list(flat(unittest.TestLoader().discover(str(HERE), pattern=name, top_level_dir=str(HERE))))
    # 等测试文件导入完再导入它：有的测试自己指定 CHANGRI_HOME，提前导入会先把数据目录定死
    from changri.core import diskwatch
    diskwatch.space = lambda: None            # 跑测试的电脑自己硬盘快满了，不能让别的测试多出一条提醒
    broken = [t for t in tests if type(t).__name__ == "_FailedTest"]        # 文件导入就出错
    if not broken:
        only, skip = spec.get("only"), set(spec.get("skip") or ())
        tests = [t for t in tests if (only is None or short(t) in only) and short(t) not in skip]
    Result.rec, Result.rows, Result.outside = rec, [], []
    res = unittest.TextTestRunner(resultclass=Result, verbosity=1).run(unittest.TestSuite(tests))
    Result.outside.append(rec.take())
    bad = set()
    for t, _ in res.failures + res.errors:
        t = getattr(t, "test_case", t)              # subTest 算在它那个测试头上
        bad.add(short(t) if isinstance(t, unittest.TestCase) else "*")     # "*"：setUpClass 之类，整个文件没过
    bad |= {short(t) for t in res.unexpectedSuccesses}
    Path(out_file).write_text(json.dumps({
        "tests": Result.rows, "bad": sorted(bad), "skipped": len(res.skipped),
        "outside": [sorted({tuple(x) for a, _ in Result.outside for x in a}), sorted({x for _, b in Result.outside for x in b})],
    }, ensure_ascii=False), encoding="utf-8")
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
