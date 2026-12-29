"""跑测试。平时跑改到的，发版前跑全量，跑过的不重跑。规矩见 docs/架构.md「测试」。

用法（在 长日bot/ 下）：
    python tests/run.py --changed          # 平时用这个：只跑走到过改动那段代码的测试，几分钟内
    python tests/run.py --overlap          # 合并 main 之后：只跑两边都改过的那几处
    python tests/run.py --failed           # 只重跑上次没过的
    python tests/run.py storycal play      # 只跑文件名里带这些词的
    python tests/run.py                    # 全量：发版前跑一次（tools/release.py 会自动跑）
    python tests/run.py --save-map         # 更新 tests/_map.json（挑测试用的地图 + 这份代码已经全量跑过的记号）；刚跑过全量就直接用那次的，不再跑
  加 --dry 只列出会跑哪些；加 --again 不管跑没跑过都再跑；-j 1 不并行；-v 打印全部输出。

跑过的不重跑：代码一个字没变，已经过了的测试直接跳过。全量过了以后只改了更新说明、版本号、文档，就只跑读这些文件的测试。

为什么不直接 `python -m unittest discover`：各测试文件在导入时设 CHANGRI_DB_PATH 等环境变量，而 core/db.py 第一次导入就把
库路径定死了，一起跑会共用一个库、互相影响。这里一个文件一个进程（大文件再拆成几份），每个进程的 CHANGRI_HOME 是新的临时目录，
PYTHONPATH 指到本目录的 src/（在 worktree 里借主目录的 .venv 跑，测的也是这份代码）。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import _affected  # noqa: E402

# 只测 tools/ 里作者自用工具的测试（主站服务器上的 console / errors / wishes 服务、发版脚本）：这些东西只在 Linux 主站
# 和作者的 Mac 上跑，不进安装包。Windows 上跳过，免得为用不到的平台改它们（文件锁、改名覆盖、sh 脚本都和 Linux 不一样）。
POSIX_ONLY = {"test_console_service", "test_console_setbackup", "test_errors_service", "test_wishes_service", "test_release_fetch"}
SPLIT_OVER = 25          # 一个文件超过这么多秒就拆成几份同时跑
KEEP_STATES = 8


# ---------- 这份代码跑过没有 ----------

def fingerprint() -> tuple[str, dict[str, str]]:
    """本目录下所有文件（git 管的 + 新加的）的内容合成一个指纹。地图自己不算。"""
    names = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True).stdout.decode("utf-8").split("\0")
    files = {}
    for n in sorted(set(names)):
        p = ROOT / n
        if n and n != "tests/_map.json" and p.is_file():
            files[n] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return digest(files), files


def digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16] if files else ""


def is_text(name: str) -> bool:
    """改了也不会让程序行为变的：更新说明、版本号、文档。"""
    return name in ("src/changri/changelog.json", "src/changri/VERSION") or name.startswith("docs/") or ("/" not in name and name.endswith(".md"))


def split_print(files: dict[str, str]) -> dict:
    """指纹拆成两半：程序和测试（code），更新说明 / 版本号 / 文档（text，逐个文件记）。"""
    return {"code": digest({k: v for k, v in files.items() if not is_text(k)}), "text": {k: v for k, v in files.items() if is_text(k)}}


class State:
    """记在 git 目录里（各个 worktree 共用，不提交）：最近几份代码各跑过了哪些测试，上次没过的是哪些。"""

    def __init__(self):
        r = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True)
        self.path = (ROOT / r.stdout.strip()) / "changri-tests.json" if r.returncode == 0 and r.stdout.strip() else None
        self.data = {"passed": {}, "full": [], "failed": {}}
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError):
            pass

    def last_map(self) -> dict:
        try:
            return json.loads(self.path.with_name("changri-tests-map.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return {}

    def keep_map(self, m: dict) -> None:
        if self.path is not None:
            self.path.with_name("changri-tests-map.json").write_text(_affected.dump_map(m), encoding="utf-8")

    def save(self) -> None:
        if self.path is None:
            return
        self.data["passed"] = dict(list(self.data["passed"].items())[-KEEP_STATES:])
        self.data["full"] = self.data["full"][-KEEP_STATES:]
        try:
            tmp = self.path.with_suffix(f".{os.getpid()}")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


# ---------- 跑 ----------

def run_unit(unit: dict, work: Path) -> dict:
    """unit：{"stem", "only": 只跑这些 | None, "skip": 别的份已经跑的 | None}"""
    stem = unit["stem"]
    d = Path(tempfile.mkdtemp(prefix=f"{stem}-", dir=work))
    (d / "home").mkdir()
    (d / "tmp").mkdir()
    env = dict(os.environ)
    for k in ("CHANGRI_DB_PATH", "HOST", "PORT", "LOG_LEVEL", "CHANGRI_TZ"):   # 外面设的库、端口别带进来：测里写死的 5091 会对不上
        env.pop(k, None)
    env["CHANGRI_HOME"] = str(d / "home")            # 兜底：没自己设库的测试也碰不到真的 data/
    env["TMPDIR"] = str(d / "tmp")                   # 测试建的临时文件都在这里，跑完一起删
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["CHANGRI_OFFLINE"] = "1"                     # 不去问作者的服务器有没有新版：不然开发机会在监控后台里冒出一台「版本不明」的机器（core/updater.offline）
    env["PYTHONIOENCODING"] = "utf-8"                # 子进程的输出按 UTF-8 写、按 UTF-8 读；不然中文 Windows / CI 的控制台编码对不上，读输出就崩
    (work / "cache").mkdir(exist_ok=True)
    (d / "spec.json").write_text(json.dumps({"cache": str(work / "cache"), "only": unit.get("only"), "skip": unit.get("skip")}), encoding="utf-8")
    t = time.time()
    p = subprocess.run([sys.executable, str(HERE / "_worker.py"), f"{stem}.py", str(d / "spec.json"), str(d / "out.json")],
                       cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        got = json.loads((d / "out.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = {"tests": [], "bad": ["*"], "skipped": 0, "outside": [[], []]}      # 进程半路没了
    if p.returncode != 0 and not got["bad"]:
        got["bad"] = ["*"]
    shutil.rmtree(d, ignore_errors=True)
    return {"unit": unit, "stem": stem, "ok": not got["bad"], "secs": time.time() - t, "out": p.stdout + p.stderr, **got}


def make_units(plan: dict[str, list[str] | None], times: dict[str, dict[str, float]], jobs: int) -> list[dict]:
    """大文件拆成几份，长的先跑：不然最后总剩一个大文件在跑，别的核都闲着。"""
    units = []
    for stem, only in plan.items():
        known = times.get(stem, {})
        ids = only if only is not None else list(known)
        total = sum(known.get(i, 1) for i in ids)
        parts = min(jobs, len(ids), int(total // SPLIT_OVER) + 1) if jobs > 1 and ids else 1
        if parts <= 1:
            units.append({"stem": stem, "only": only, "secs": total + _affected.START_SECS})
            continue
        groups, acc = [[] for _ in range(parts)], 0.0          # 按原来的顺序切成几段，同一个类的尽量在一起
        for i in ids:
            groups[min(parts - 1, int(acc / total * parts))].append(i)
            acc += known.get(i, 1)
        groups = [g for g in groups if g]
        for n, g in enumerate(groups):
            u = {"stem": stem, "only": g, "secs": sum(known.get(i, 1) for i in g) + _affected.START_SECS}
            if only is None and n == len(groups) - 1:          # 最后一份：别的份没点到的都归它，新加的测试不会漏
                u["only"], u["skip"] = None, [i for x in groups[:-1] for i in x]
            units.append(u)
    return sorted(units, key=lambda u: -u["secs"])


def run_all(units: list[dict], jobs: int, verbose: bool) -> tuple[list[dict], list[str]]:
    work = Path(tempfile.mkdtemp(prefix="changri-tests-"))
    try:
        t0, done, shown = time.time(), [], [time.time()]

        def go(u):
            r = run_unit(u, work)
            done.append(r)
            if time.time() - shown[0] > 30 or not r["ok"]:
                shown[0] = time.time()
                print(f"  {len(done)}/{len(units)} 份跑完，{time.time() - t0:.0f} 秒" + ("" if r["ok"] else f"；{r['stem']} 有没过的"), flush=True)
            return r
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            results = list(ex.map(go, units))
        flaky = []
        bad = [r for r in results if not r["ok"]]
        for r in bad if len(bad) <= 5 else []:       # 没过的单独再跑一次：电脑忙的时候有的测试会等超时。坏得多就不试了，是真坏了
            again = run_unit({"stem": r["stem"], "only": None if "*" in r["bad"] else r["bad"]}, work)
            if again["ok"] and "*" not in r["bad"]:
                flaky += [f"{r['stem']}：{x}" for x in r["bad"]]
                print(f"\n{'=' * 70}\n{r['stem']}：第一次没过，单独重跑过了。第一次的输出：\n{'=' * 70}\n{r['out'].rstrip()}")
                r["bad"], r["ok"] = [], True
        for r in results:
            if verbose or not r["ok"]:
                print(f"\n{'=' * 70}\n{r['stem']}\n{'=' * 70}\n{r['out'].rstrip()}")
        return results, flaky
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="长日bot 测试", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("words", nargs="*", help="只跑文件名里带这些词的")
    ap.add_argument("-j", type=int, default=os.cpu_count() or 4, help="同时跑几份")
    ap.add_argument("-v", action="store_true", help="打印每个文件的输出")
    ap.add_argument("--changed", nargs="?", const="origin/main", metavar="BASE", help="只跑跟改动有关的（相对 BASE，默认 origin/main）")
    ap.add_argument("--overlap", action="store_true", help="合并之后用：只跑两边都改过的那几处")
    ap.add_argument("--failed", action="store_true", help="只重跑上次没过的")
    ap.add_argument("--budget", type=float, default=180, metavar="秒", help="--changed / --overlap 最多跑多久（估计值，默认 180）")
    ap.add_argument("--save-map", action="store_true", help="更新 tests/_map.json：刚跑过全量就用那次记的，没有就先跑一遍全量")
    ap.add_argument("--again", action="store_true", help="不管跑没跑过，都再跑一遍")
    ap.add_argument("--dry", action="store_true", help="只列出要跑的，不跑")
    a = ap.parse_args()

    stems = [f.stem for f in sorted(HERE.glob("test_*.py"))]
    tmap = _affected.load_map()
    state, (fp, files) = State(), fingerprint()
    parts = split_print(files)
    full = not (a.words or a.changed or a.overlap or a.failed)
    plan: dict[str, list[str] | None] = {s: None for s in stems}

    if a.changed or a.overlap:
        if a.overlap:
            changed, note = _affected.overlap_files()
            print(note)
        else:
            changed = _affected.changed_files(a.changed)
            print(f"相对 {a.changed} 改了 {len(changed)} 个文件")
        plan, notes = _affected.pick(changed, a.budget, a.j, tmap)
        for n in notes:
            print(f"  · {n}")
    elif a.failed:
        plan = {s: (None if "*" in ids else ids) for s, ids in state.data["failed"].items() if s in stems}
    if a.words:
        plan = {s: v for s, v in plan.items() if any(w in s for w in a.words)}
        if not plan:
            print("没有匹配的测试文件")
            return 1
    if a.save_map and not a.again and (m := state.last_map()).get("passed", {}).get("code") == parts["code"]:
        _affected.MAP_FILE.write_text(_affected.dump_map(m), encoding="utf-8")
        print(f"程序跟 {m['passed']['when']} 全量跑过的一样，直接用那次记下的地图，没有再跑。把 tests/_map.json 一起提交。")
        return 0
    if full and not a.again and not a.save_map:
        for rec in reversed([tmap.get("passed") or {}, *state.data["full"]]):
            if rec.get("code") != parts["code"]:
                continue
            text = sorted(k for k in rec["text"].keys() | parts["text"].keys() if rec["text"].get(k) != parts["text"].get(k))
            if not text:
                print(f"这份代码在 {rec['when']} 已经全量跑过、全部通过，一个字没变，不再跑。（要硬跑加 --again）")
                return 0
            plan = {}
            for n in text:
                for i in tmap["files"].get(n, []):
                    s, tid, _ = tmap["tests"][i]
                    if s in stems:
                        plan.setdefault(s, []).append(tid)
            for s in ("test_changelog_internal", "test_config"):
                if s in stems:
                    plan[s] = None
            print(f"程序跟 {rec['when']} 全量跑过的一样，只有 {'、'.join(text)} 变了：只跑读这些文件的测试。")
            break
    seen = set(state.data["passed"].get(fp, []))
    if not a.again and not a.save_map and seen:
        n0 = len(plan)
        for s in list(plan):
            if f"{s}::*" in seen:
                del plan[s]
            elif plan[s] is not None:
                plan[s] = [i for i in plan[s] if f"{s}::{i}" not in seen]
                if not plan[s]:
                    del plan[s]
        if n0 != len(plan):
            print(f"{n0 - len(plan)} 个文件刚才跑过、代码没变，跳过")
    if sys.platform == "win32":
        for s in sorted(POSIX_ONLY & plan.keys()):
            print(f"Windows 上跳过只测作者工具的：{s}")
            del plan[s]
    if not plan:
        print("没有要跑的测试")
        return 0
    if a.dry:
        print("\n".join(s + ("" if ids is None else f"（{len(ids)} 个）") for s, ids in sorted(plan.items())))
        return 0

    times: dict[str, dict[str, float]] = {}
    for s, tid, secs in tmap["tests"]:
        times.setdefault(s, {})[tid] = secs
    t0 = time.time()
    results, flaky = run_all(make_units(plan, times, a.j), a.j, a.v)

    merged: dict[str, dict] = {}                     # 拆开跑的并回一个文件
    for r in results:
        m = merged.setdefault(r["stem"], {"tests": [], "bad": [], "skipped": 0, "outside": [[], []], "secs": 0})
        m["tests"] += r["tests"]
        m["bad"] += r["bad"]
        m["skipped"] += r["skipped"]
        m["secs"] += r["secs"]
        for i in (0, 1):
            m["outside"][i] += r["outside"][i]
    bad = {s: m["bad"] for s, m in merged.items() if m["bad"]}
    unchanged = fingerprint()[0] == fp               # 跑的时候又改了代码：结果不能算在哪一份头上
    if unchanged:
        got = seen | {f"{s}::{t['id']}" for s, m in merged.items() if not m["bad"] for t in m["tests"]}
        got |= {f"{s}::*" for s, only in plan.items() if only is None and s not in bad}
        state.data["passed"].pop(fp, None)
        state.data["passed"][fp] = sorted(got)
    state.data["failed"] = bad
    n = sum(len(m["tests"]) for m in merged.values())
    slow = sorted(merged.items(), key=lambda x: -x[1]["secs"])[:3]
    print(f"\n{len(merged)} 个文件，{n} 个测试，用时 {time.time() - t0:.0f} 秒（最慢：{'、'.join(f'{s} {m['secs']:.0f}s' for s, m in slow)}）")
    if flaky:
        print(f"第一次没过、单独重跑过了 {len(flaky)} 个（多半是电脑忙；同一个老出现就要修）：{'、'.join(flaky)}")
    if bad:
        state.save()
        print(f"没过 {sum(len(v) for v in bad.values())} 个，在这些文件里：{'、'.join(bad)}。修完用 --failed 只重跑它们。")
        return 1
    if full and unchanged and all(f"{s}::*" in state.data["passed"][fp] for s in stems if s not in POSIX_ONLY or sys.platform != "win32"):
        parts["when"] = time.strftime("%Y-%m-%d %H:%M")
        state.data["full"].append(parts)
        if hasattr(sys, "monitoring") and set(merged) >= set(stems) - POSIX_ONLY:      # 每次全量都顺手记一份，要提交时 --save-map 拿来用，不用再跑
            m = _affected.build_map(merged)
            m["passed"] = parts
            state.keep_map(m)
            if a.save_map:
                _affected.MAP_FILE.write_text(_affected.dump_map(m), encoding="utf-8")
                print("地图更新了：tests/_map.json，跟代码一起提交")
    state.save()
    print(f"全部通过（跳过 {sum(m['skipped'] for m in merged.values())}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
