"""装的人自己装的扩展写错了（指令里抛异常）：只在本机后台用大白话提醒，不发给作者；装的时候拦下 await xx.got(...)。"""
import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "ue.db")
EXT_DIR = Path(tempfile.mkdtemp()) / "data" / "extensions"
os.environ["CHANGRI_EXT_DIR"] = str(EXT_DIR)
from changri.core import errlog, extensions as E  # noqa: E402
from changri.core.db import init_db, set_config  # noqa: E402

WIN_TRACE = r'''Traceback (most recent call last):
  File "C:\Users\A\Desktop\changri-bot-0.20.0-windows-x64\runtime\r#e\Lib\site-packages\nonebot\message.py", line 461, in _run_matcher
    await matcher.run(bot, event, state, stack, dependency_cache)
  File "C:\Users\A\Desktop\changri-bot-0.20.0-windows-x64\runtime\r#e\Lib\site-packages\nonebot\dependencies\__init__.py", line 113, in __call__
    return await cast(Callable[..., Awaitable[R]], self.call)(**values)
  File "C:\Users\A\Desktop\changri-bot-0.20.0-windows-x64\data\extensions\ticket_desk\__init__.py", line 102, in _
    form = await ticket.got("工单内容", prompt=FORM)
TypeError: object function can't be used in 'await' expression
'''


def _exc_in(path: Path, code: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")
    try:
        exec(compile(code, str(path), "exec"), {})
    except Exception as e:  # noqa: BLE001
        return type("X", (), {"type": type(e), "value": e, "traceback": e.__traceback__})()


class Msg:
    def __init__(self, text, exc, no=40):
        f = type("F", (), {"path": "/x/nonebot/message.py"})()
        self.record = {"level": type("L", (), {"no": no})(), "exception": exc, "name": "nonebot", "function": "_run_matcher",
                       "line": 463, "message": text, "file": f, "extra": {}}


class UserExtErrors(unittest.TestCase):
    def setUp(self):
        init_db()
        set_config("error_report_url", "")
        errlog.clear()

    def test_which_ext(self):
        self.assertEqual(errlog.user_ext_of(WIN_TRACE), "ticket_desk")
        own = WIN_TRACE.replace('TypeError', f'  File "{errlog._PKG_DIR}/core/extdata.py", line 9, in data_get\n    x\nTypeError')
        self.assertEqual(errlog.user_ext_of(own), "")          # 扩展调了 changri_api、错在我们自己的代码里：还是我们的错
        self.assertEqual(errlog.user_ext_of(WIN_TRACE.replace(r"data\extensions\ticket_desk", r"src\changri\plugins")), "")

    def test_user_ext_error_is_local_plain_text(self):
        d = EXT_DIR / "ticket_desk"
        d.mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(json.dumps({"id": "ticket_desk", "name": "工单台"}), encoding="utf-8")
        exc = _exc_in(d / "__init__.py", "def f():\n    raise TypeError(\"object function can't be used in 'await' expression\")\nf()\n")
        for _ in range(2):
            errlog._loguru_sink(Msg("Running Matcher(type='message', module=data.extensions.ticket_desk, lineno=89) failed.", exc))
        rows = errlog.read_all()
        self.assertEqual([r["kind"] for r in rows], ["config"])           # 不算「出错」，同一个扩展只记一条
        self.assertEqual(rows[0]["reported"], 1)                           # 不发给作者
        self.assertIn("「工单台」", rows[0]["message"])
        self.assertNotIn("TypeError", rows[0]["message"])                 # 大白话里没有英文报错
        self.assertIn("TypeError", rows[0]["trace"])                       # 原文收进折叠里

    def test_stock_ready_made_still_reported(self):
        src = (E.READY_DIR / "daily_fortune" / "__init__.py").read_text(encoding="utf-8")
        (EXT_DIR / "daily_fortune").mkdir(parents=True, exist_ok=True)
        (EXT_DIR / "daily_fortune" / "__init__.py").write_text(src, encoding="utf-8")
        tr = WIN_TRACE.replace("ticket_desk", "daily_fortune")
        self.assertEqual(errlog.user_ext_of(tr), "")                       # 作者写的现成插件没改过：照常算作者的

    def test_check_code_await_got(self):
        bad = {"__init__.py": "from changri_api import on_command\nt = on_command('提工单')\n" "@t.handle()\nasync def _():\n    x = await t.got('内容', prompt='写')\n".encode()}
        errs, _ = E.check_code(bad)
        self.assertTrue(any("@t.got" in e for e in errs), errs)
        errs, warns = E.check_code(bad, strict=False)                      # 已经装好的：只标黄，不停掉
        self.assertFalse(errs)
        self.assertTrue(any("got" in w for w in warns))
        ok = {"__init__.py": "from nonebot.params import ArgPlainText\nfrom changri_api import on_command\nt = on_command('提工单')\n"
              "@t.got('内容', prompt='写')\nasync def _(c: str = ArgPlainText('内容')):\n    await t.finish(c)\n".encode()}
        self.assertEqual(E.check_code(ok), ([], []))


if __name__ == "__main__":
    unittest.main()
