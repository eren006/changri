"""挑测试：改了哪段代码，就跑走到过那段代码的测试（tests/run.py --changed / --overlap 用）。

靠一张「地图」tests/_map.json：全量跑的时候记下每个测试走到了哪些函数、读了哪些页面和文件（tests/_worker.py 记，
tests/run.py --save-map 存）。地图旧一点没关系：它记的是函数名，不是行号。

怎么挑：
1. 比较改动前后的代码，找出真正变了的函数（只改注释、空行、换行不算）；改了常量、表格，算用到它的那些函数变了。
2. 走到过这个函数的测试就是候选。人人都走的函数（比如读设置）候选有上千个，只留跟它同名的那几个文件，
   再从别的文件里各挑最快的补几个。
3. 地图里没有的（新文件、新函数、tools/ 里的脚本）按名字找：文件名带它的、直接导入它的、正文里提到它的。
4. 改了测试文件，那个文件整个跑；改了 src/ 就带上查写法的那几个（test_static、test_terms 等，几秒钟）。
5. 估一下要跑多久，超过预算（默认 3 分钟）就每段代码少挑几个，直到放得下。没挑到的由发版前的全量兜底。
"""
import ast
import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MAP_FILE = HERE / "_map.json"
STYLE = ["test_static", "test_terms", "test_no_brackets", "test_ui_rules"]      # 扫一遍全部代码、页面写法的，加起来几秒
LEVELS = [(20, 8), (10, 4), (5, 2), (2, 1)]                      # （同名文件里最多挑几个，别的文件里补几个），预算不够就往后退一档
START_SECS = 2.5                                                 # 开一个测试进程、导入程序要的时间
KEEP_NEAR, KEEP_FAR = 30, 12                                     # 地图里每个函数最多留几个，多了没用，文件还大


# ---------- 地图 ----------

def load_map() -> dict:
    try:
        return json.loads(MAP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tests": [], "funcs": {}, "files": {}}


def near(test_file: str, path: str) -> bool:
    """测试文件名里带这个模块的名字：core/paidan.py ↔ test_paidan_e2e。"""
    words = test_file.removeprefix("test_").split("_")
    p = Path(path)
    names = {p.stem, p.parent.name} - {"__init__", "core", "plugins", "admin", "phone", "templates", "features", "changri", "src", "app", "tools"}
    return any(n in words or test_file == f"test_{n}" for n in names)


def thin(path: str, ids: list[int], tests: list, n_near: int, n_far: int) -> list[int]:
    """候选太多时留哪些：同名文件里的先留，别的文件里每个文件挑最快的一个。"""
    if len(ids) <= n_far:
        return ids
    ids = sorted(ids, key=lambda i: tests[i][2])
    out = [i for i in ids if near(tests[i][0], path)][:n_near]
    seen = {tests[i][0] for i in out}
    left = n_far
    for i in ids:
        if left <= 0:
            break
        if tests[i][0] not in seen:
            seen.add(tests[i][0])
            out.append(i)
            left -= 1
    return sorted(out)


def build_map(results: dict[str, dict]) -> dict:
    """results：测试文件 → _worker 的结果（拆成几份跑的已经并在一起）。"""
    tests, funcs, files = [], {}, {}
    for stem in sorted(results):
        first = None
        for r in results[stem]["tests"]:
            i = len(tests)
            first = i if first is None or r["secs"] < tests[first][2] else first
            tests.append([stem, r["id"], round(r["secs"], 2)])
            for path, fn in r["hits"]:
                funcs.setdefault(path, {}).setdefault(fn, set()).add(i)
            for path in r["opened"]:
                files.setdefault(path, set()).add(i)
        if first is not None:                         # 导入时、setUpClass 里走到的：跑这个文件里任何一个都会走到，记最快的那个
            for path, fn in results[stem]["outside"][0]:
                funcs.setdefault(path, {}).setdefault(fn, set()).add(first)
            for path in results[stem]["outside"][1]:
                files.setdefault(path, set()).add(first)

    def pack(path, ids):
        return thin(path, sorted(ids), tests, KEEP_NEAR, KEEP_FAR)
    return {"tests": tests,
            "funcs": {p: {f: pack(p, ids) for f, ids in sorted(fs.items())} for p, fs in sorted(funcs.items())},
            "files": {p: pack(p, ids) for p, ids in sorted(files.items())}}


def dump_map(m: dict) -> str:
    """一个源文件一行：git 里看得出改了哪，也不至于一个数字一行。"""
    def block(d):
        return "{\n" + ",\n".join(f"{json.dumps(k, ensure_ascii=False)}:{json.dumps(v, ensure_ascii=False, separators=(',', ':'))}" for k, v in d.items()) + "\n}"
    tests = "[\n" + ",\n".join(json.dumps(t, ensure_ascii=False, separators=(",", ":")) for t in m["tests"]) + "\n]"
    return (f'{{"passed":{json.dumps(m.get("passed") or {}, ensure_ascii=False)},\n"tests":{tests},\n'
            f'"funcs":{block(m["funcs"])},\n"files":{block(m["files"])}}}\n')


# ---------- 改了什么 ----------

def git(*args, check=True) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        if check:
            raise SystemExit(f"git {' '.join(args)} 出错：{r.stderr.strip()}")
        return ""
    return r.stdout


def _lines(out: str) -> set[str]:
    return {ln for ln in out.splitlines() if ln}


def changed_files(base: str) -> dict[str, tuple[str, str | None]]:
    """相对 base 改过的（含没提交的、新文件）→ {路径: (旧版本, 新版本)}，新版本 None 表示看磁盘上现在的样子。"""
    if base == "origin/main" and not git("rev-parse", "-q", "--verify", base, check=False).strip():
        base = "main"
    old = git("merge-base", base, "HEAD").strip()
    names = _lines(git("diff", "--relative", "--name-only", "--no-renames", old)) | _lines(git("ls-files", "--others", "--exclude-standard"))
    return {n: (old, None) for n in sorted(names)}


def overlap_files() -> tuple[dict[str, tuple[str, str | None]], str]:
    """刚合并完（或正合并到一半）：两边都改过的文件，才有可能撞出问题。"""
    if other := git("rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).strip():
        mine = git("rev-parse", "HEAD").strip()
    else:
        merge = git("rev-list", "--merges", "--first-parent", "-n", "1", "HEAD").strip()
        if not merge:
            raise SystemExit("没找到合并记录")
        mine, other = git("rev-parse", f"{merge}^1", f"{merge}^2").split()
    old = git("merge-base", mine, other).strip()
    a, b = (_lines(git("diff", "--relative", "--name-only", "--no-renames", old, x)) for x in (mine, other))
    both = sorted(a & b)
    return {n: (old, None) for n in both}, f"一边改了 {len(a)} 个文件，另一边改了 {len(b)} 个，两边都改过的 {len(both)} 个"


def _read(path: str, rev: str | None) -> str | None:
    if rev is None:
        try:
            return (ROOT / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
    r = subprocess.run(["git", "show", f"{rev}:./{path}"], cwd=ROOT, capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def pieces(src: str) -> tuple[dict[str, str], dict[str, str]]:
    """把一个 .py 拆开：函数名 → 内容（里面再套的函数单独算），顶层的名字 → 内容（常量、导入、别的语句）。"""
    funcs, tops = {}, {}

    def strip(node):
        """去掉套在里面的函数 / 类，只留这一层自己的内容；拿出来的交给 walk。"""
        inner = []

        class Cut(ast.NodeTransformer):
            def visit(self, n):
                if n is not node and isinstance(n, _DEFS):
                    inner.append(n)
                    return ast.Pass()
                return self.generic_visit(n)
        new = Cut().visit(node)
        return ast.dump(new).replace("Pass(), ", "").replace(", Pass()", "").replace("Pass()", ""), inner

    def walk(node, name):
        body, inner = strip(node)
        if isinstance(node, ast.ClassDef):
            funcs[name + ".*"] = funcs.get(name + ".*", "") + body       # 类里的常量、继承谁
            nxt = name + "."
        else:
            funcs[name] = funcs.get(name, "") + body
            nxt = name + ".<locals>."
        for n in inner:
            walk(n, nxt + n.name)

    for st in ast.parse(src).body:
        if isinstance(st, _DEFS):
            walk(st, st.name)
        elif isinstance(st, (ast.Import, ast.ImportFrom)):
            continue                                  # 导入变了，用到它的函数也会变；漏导入由 test_static 查
        else:
            names = [n.id for n in ast.walk(st) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)] or ["(顶层语句)"]
            body = ast.dump(st)
            for n in names:
                tops[n] = tops.get(n, "") + body
    return funcs, tops


def _diff(a: dict, b: dict) -> set[str]:
    return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


class Users:
    """哪些函数用到了某个常量（按名字找，宁可多算）。"""

    def __init__(self):
        self.all = None

    def of(self, name: str, home: str) -> set[tuple[str, str]]:
        if self.all is None:
            self.all = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8", errors="replace")
                        for d in ("src", "tools") for p in (ROOT / d).rglob("*.py")}
        word, out = re.compile(rf"\b{re.escape(name)}\b"), set()
        mod = Path(home).parent.name if home.endswith("__init__.py") else Path(home).stem
        for path, text in self.all.items():
            if not word.search(text) or (path != home and not re.search(rf"\b{re.escape(mod)}\b", text)):
                continue
            try:
                funcs, _ = pieces(text)
            except SyntaxError:
                continue
            quoted = re.compile(rf"'{re.escape(name)}'")
            out |= {(path, f) for f, body in funcs.items() if quoted.search(body)}
        return out


# ---------- 挑 ----------

def pick(changed: dict[str, tuple[str, str | None]], budget: float, jobs: int, m: dict | None = None) -> tuple[dict[str, list[str] | None], list[str]]:
    """返回 ({测试文件: 要跑的测试 id；None = 整个文件}, 说明)。"""
    m = m or load_map()
    tests, notes = m["tests"], []
    texts = {p.stem: p.read_text(encoding="utf-8") for p in HERE.glob("test_*.py")}
    known = {t[0] for t in tests}
    whole: set[str] = set()                    # 整个文件都跑
    wants: list[tuple[str, list[int]]] = []    # （改动的文件, 候选测试）
    users = Users()

    def by_name(path: str) -> set[str]:
        p = Path(path)
        name = p.parent.name if p.stem == "__init__" else p.stem
        words = [re.escape(p.name)] if p.suffix != ".py" else [rf"(?<![\w.]){re.escape(name)}(?!\w)"]
        if "/features/" in path:
            words.append(rf"ext:{re.escape(path.split('/features/')[1].split('/')[0])}\b")
        rx = re.compile("|".join(words))
        lines = {t: "\n".join(ln for ln in txt.splitlines() if p.suffix != ".py" or re.search(r"import|load_plugin|tools|ext:", ln)) for t, txt in texts.items()}
        return {t for t in texts if near(t, path)} | {t for t, txt in lines.items() if rx.search(txt)}

    def want_files(path: str, names: set[str]) -> None:
        ids = [i for i, t in enumerate(tests) if t[0] in names]
        if ids:
            wants.append((path, ids))
        whole.update(names - known)            # 地图里还没有的新测试文件：整个跑

    code = False
    for path, (old_rev, new_rev) in changed.items():
        if path.startswith("tests/"):
            stem = Path(path).stem
            if stem in ("_map", "_affected", "_worker", "run"):
                notes.append(f"{path}：测试工具本身，跑 test_testtools")
                whole |= {"test_testtools"} & texts.keys()
            elif stem in texts:
                whole.add(stem)
            elif stem not in texts and not stem.startswith("test_"):
                whole |= {t for t, txt in texts.items() if re.search(rf"\b{re.escape(stem)}\b", txt)}      # 几个测试共用的帮手文件
            continue
        code = code or path.startswith("src/")
        old, new = _read(path, old_rev), _read(path, new_rev)
        if path.endswith(".py"):
            try:
                (of, ot), (nf, nt) = pieces(old or ""), pieces(new or "")
            except SyntaxError as e:
                notes.append(f"{path}：第 {e.lineno} 行写错了，先改好")
                whole.add("test_static")
                continue
            hits = m["funcs"].get(path, {})
            funcs = {(path, f) for f in _diff(of, nf)}
            for n in _diff(ot, nt):
                funcs |= users.of(n, path) if n != "(顶层语句)" else {(path, "*")}
            miss = 0
            for p, f in sorted(funcs):
                got = m["funcs"].get(p, {})
                if f.endswith("*"):                                     # 类的内容、顶层语句变了：算里面每个函数
                    ids = sorted({i for k, v in got.items() if k.startswith(f[:-1]) for i in v})
                else:
                    ids = got.get(f, [])
                if ids:
                    wants.append((p, ids))
                else:
                    miss += 1
            if funcs and (miss == len(funcs) or not hits):
                want_files(path, by_name(path))
            if not funcs:
                notes.append(f"{path}：只改了注释、导入，不用专门跑")
        elif old != new or old is None:
            if "/migrations/" in path:
                whole.add("test_migrate")
            ids = m["files"].get(path, [])
            if ids:
                wants.append((path, ids))
            elif found := by_name(path):
                want_files(path, found)
            elif path.startswith("src/"):
                notes.append(f"{path}：没有测试用到它，自己打开看一眼")
    if code:
        whole |= {s for s in STYLE if s in texts}

    cost = {}
    for t in tests:
        cost[t[0]] = cost.get(t[0], 0) + t[2]
    for n_near, n_far in LEVELS:
        chosen = {i for path, ids in wants for i in thin(path, ids, tests, n_near, n_far) if tests[i][0] in texts and tests[i][0] not in whole}
        files = whole | {tests[i][0] for i in chosen}
        secs = sum(tests[i][2] for i in chosen) + sum(cost.get(f, 5) for f in whole) + START_SECS * len(files)
        if secs / jobs <= budget:
            break
    out: dict[str, list[str] | None] = {f: None for f in sorted(whole)}
    for i in sorted(chosen):
        out.setdefault(tests[i][0], []).append(tests[i][1])
    cand = len({i for _, ids in wants for i in ids})
    notes.append(f"{len(wants)} 处改动有测试走到，相关测试 {cand} 个，挑了 {len(chosen)} 个"
                 + (f"，另有 {len(whole)} 个文件整个跑" if whole else "") + f"；估计 {max(secs / jobs, 1):.0f} 秒")
    return out, notes
