"""测试工具自己：挑得准（tests/_affected.py）、拆得不漏、跑过的不重跑（tests/run.py）。"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _affected  # noqa: E402
import run  # noqa: E402
from _worker import func_name  # noqa: E402

OLD = '''LIMIT = 3
def a():
    """说明"""
    return LIMIT
def b():
    def inner():
        return 1
    return inner
class C:
    x = 1
    def m(self):
        return self.x
'''


def diff(new):
    (f1, t1), (f2, t2) = _affected.pieces(OLD), _affected.pieces(new)
    return _affected._diff(f1, f2), _affected._diff(t1, t2)


class PiecesTests(unittest.TestCase):
    def test_only_changed_function(self):
        self.assertEqual(diff(OLD.replace("return 1", "return 2")), ({"b.<locals>.inner"}, set()))      # 套在里面的单独算，外面那层不算变
        self.assertEqual(diff(OLD.replace("return self.x", "return 0")), ({"C.m"}, set()))
        self.assertEqual(diff(OLD.replace("x = 1", "x = 2")), ({"C.*"}, set()))
        self.assertEqual(diff(OLD.replace("LIMIT = 3", "LIMIT = 4")), (set(), {"LIMIT"}))
        self.assertEqual(diff(OLD + "def new():\n    pass\n"), ({"new"}, set()))

    def test_comments_do_not_count(self):
        self.assertEqual(diff("# 注释\nimport os\n\n" + OLD.replace("    return LIMIT", "    # 再说一句\n\n    return LIMIT")), (set(), set()))

    def test_names_match_what_python_reports(self):
        ns = {}
        exec(OLD, ns)                                    # 地图里记的是 Python 报的名字，两边要对得上
        self.assertEqual(func_name(ns["b"]().__code__.co_qualname), "b.<locals>.inner")
        self.assertEqual(func_name("a.<locals>.<lambda>"), "a")
        self.assertEqual(func_name("a.<locals>.b.<locals>.<genexpr>"), "a.<locals>.b")
        self.assertEqual(func_name("<lambda>"), "")


class PickTests(unittest.TestCase):
    def setUp(self):
        # 100 个文件都走 hub()；只有 test_play_e2e 的一个走 rare()
        self.map = {"tests": [["test_play_e2e", "T.rare", 1.0]] + [[p.stem, "T.x", 2.0] for p in sorted(_affected.HERE.glob("test_*.py"))[:100]],
                    "funcs": {"src/changri/core/zz.py": {"hub": list(range(1, 101)), "rare": [0]}}, "files": {"src/changri/phone/templates/zz.html": [0]}}

    def pick(self, old, new, path="src/changri/core/zz.py", budget=999):
        with mock.patch.object(_affected, "_read", side_effect=lambda p, rev: old if rev else new):
            return _affected.pick({path: ("old", None)}, budget, 4, self.map)[0]

    def test_picks_the_one_that_goes_there(self):
        got = self.pick("def rare():\n    return 1\n", "def rare():\n    return 2\n")
        self.assertEqual(got.pop("test_play_e2e"), ["T.rare"])
        self.assertEqual(set(got), set(_affected.STYLE))                                          # 查写法的总要带上

    def test_hub_is_thinned_and_budget_thins_more(self):
        a = self.pick("def hub():\n    return 1\n", "def hub():\n    return 2\n")
        b = self.pick("def hub():\n    return 1\n", "def hub():\n    return 2\n", budget=1)
        self.assertLessEqual(len(a) - len(_affected.STYLE), 8)
        self.assertLess(len(b), len(a))

    def test_page_and_comment(self):
        self.assertIn("test_play_e2e", self.pick("a", "b", "src/changri/phone/templates/zz.html"))
        self.assertEqual(set(self.pick("def hub():\n    return 1\n", "def hub():\n    return 1  # 注释\n")), set(_affected.STYLE))

    def test_changed_test_file_runs_whole(self):
        self.assertEqual(self.pick("", "", "tests/test_core.py"), {"test_core": None})


class RunTests(unittest.TestCase):
    def test_split_loses_nothing(self):
        times = {"test_big": {f"T.t{i}": 10.0 for i in range(10)}}
        units = run.make_units({"test_big": None, "test_new": None}, times, 4)
        big = [u for u in units if u["stem"] == "test_big"]
        self.assertGreater(len(big), 1)
        rest = [u for u in big if u["only"] is None]
        self.assertEqual(len(rest), 1)                                                            # 有且只有一份管「其余全部」，新加的测试归它
        self.assertEqual(sorted(rest[0]["skip"]), sorted(i for u in big if u["only"] for i in u["only"]))
        self.assertEqual([u for u in units if u["stem"] == "test_new"][0]["only"], None)

    def test_fingerprint_halves(self):
        base = {"src/changri/core/db.py": "1", "src/changri/changelog.json": "2", "src/changri/VERSION": "3", "docs/a.md": "4"}
        a, b = run.split_print(base), run.split_print({**base, "src/changri/changelog.json": "9"})
        self.assertEqual(a["code"], b["code"])
        self.assertNotEqual(a["text"], b["text"])
        self.assertNotEqual(a["code"], run.split_print({**base, "src/changri/core/db.py": "9"})["code"])

    def full(self, recs, ran):
        """假装跑全量：记录里有 recs，返回真去跑了哪些文件。"""
        state = mock.Mock(data={"passed": {}, "full": recs, "failed": {}})
        state.last_map.return_value = {}

        def fake(units, jobs, verbose):
            ran.extend(u["stem"] for u in units)
            return [], []
        files = {"src/changri/core/db.py": "1", "src/changri/changelog.json": "2"}
        with mock.patch.object(run, "State", return_value=state), mock.patch.object(run, "run_all", fake), mock.patch("builtins.print"), \
                mock.patch.object(run, "fingerprint", return_value=("fp", files)), mock.patch.object(run._affected, "load_map", return_value={"tests": [], "funcs": {}, "files": {}}), \
                mock.patch.object(sys, "argv", ["run.py"]):
            run.main()
        return ran

    def test_same_code_is_not_run_again(self):
        same = {**run.split_print({"src/changri/core/db.py": "1", "src/changri/changelog.json": "2"}), "when": "昨天"}
        words = {**run.split_print({"src/changri/core/db.py": "1", "src/changri/changelog.json": "0"}), "when": "昨天"}
        other = {**run.split_print({"src/changri/core/db.py": "0", "src/changri/changelog.json": "2"}), "when": "昨天"}
        self.assertEqual(self.full([same], []), [])
        self.assertEqual(set(self.full([words], [])), {"test_changelog_internal", "test_config"})  # 只改了更新说明
        self.assertGreater(len(self.full([other], [])), 200)                                       # 程序变了：全部

    def test_map_file_is_readable(self):
        m = {"tests": [["test_a", "T.x", 0.1]], "funcs": {"src/a.py": {"f": [0]}}, "files": {}, "passed": {}}
        self.assertEqual(json.loads(_affected.dump_map(m)), m)


if __name__ == "__main__":
    unittest.main()
