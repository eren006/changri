"""查页面有没有用规矩外的尺寸（规矩见 docs/界面规矩.md，数字在 src/changri/core/uisizes.py）。

    python tools/check_ui.py                 # 每个文件还有几处，一共几处
    python tools/check_ui.py base.html       # 只看文件名里带这些字的，逐处列出来
    python tools/check_ui.py --save          # 改好旧页面以后，把剩下的数量记下来（只能越来越少，变多了不给记）

旧页面分批改，还没改到的先把数量记在 tests/ui_rules_left.json；tests/test_ui_rules.py 查每个文件有没有变多，新文件一处都不许有。
真的有道理用别的尺寸（装饰画、对齐图案），在同一行写一句注释 /* 规矩外：为什么 */，那一行就不查。
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from changri.core.uisizes import ok_font, ok_radius, ok_space  # noqa: E402

LEFT = ROOT / "tests" / "ui_rules_left.json"
WHERE = ("src/changri/admin/templates/**/*.html", "src/changri/admin/static/app/*.css", "src/changri/phone/templates/**/*.html",
         "packaging/site/*.html.in", "packaging/android_admin/page.html.in", "packaging/android_*/app/src/main/java/**/*.java")

_PX = re.compile(r"(?<![\w.#-])(\d*\.?\d+)px")        # 负的不算：那是把能点的范围往外撑
_SPACE = re.compile(r"(?<![-\w])(?:(?:padding|margin)(?:-(?:top|bottom|left|right|block|inline)(?:-(?:start|end))?)?|(?:row-|column-)?gap)\s*:\s*([^;}\"\n]+)")
_FONT = re.compile(r"(?<![-\w])font(?:-size)?\s*:\s*([^;}\"\n]+)")
_RADIUS = re.compile(r"(?<![-\w])(?:border(?:-\w+-\w+)?-radius|--r(?:s|-card|-ctl)?)\s*:\s*([^;}\"\n]+)")
_JPAD = re.compile(r"(?:setPadding\(([^;]*)\)|(?:top|bottom|left|right)Margin\s*=\s*([^;]*));")
_JDP = re.compile(r"(?<!-)\bdp\((\d+)\)")
_JFONT = re.compile(r"setTextSize\((\d+)\)")


def _blank(m: re.Match) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


def scan(path: Path) -> list[tuple[int, str, str]]:
    """[(第几行, 哪一类, 写的什么)]"""
    text = path.read_text(encoding="utf-8")
    text = "\n".join("" if "规矩外：" in ln else ln for ln in text.split("\n"))
    text = re.sub(r"/\*.*?\*/|\{#.*?#\}|<!--.*?-->", _blank, text, flags=re.S)
    out = []

    def add(m, kind, nums, ok):
        bad = [n for n in nums if not ok(float(n))]
        out.extend((text.count("\n", 0, m.start()) + 1, kind, m.group(0).strip()[:80]) for _ in bad)

    if path.suffix == ".java":
        for m in _JPAD.finditer(text):
            add(m, "间距", _JDP.findall(m.group(1) or m.group(2) or ""), ok_space)
        for m in _JFONT.finditer(text):
            add(m, "字号", [m.group(1)], ok_font)
        return out
    for m in _SPACE.finditer(text):
        add(m, "间距", _PX.findall(m.group(1)), ok_space)
    for m in _FONT.finditer(text):
        add(m, "字号", _PX.findall(m.group(1).split("/")[0]), ok_font)
    for m in _RADIUS.finditer(text):
        add(m, "圆角", _PX.findall(m.group(1)), ok_radius)
    return sorted(out)


def files() -> list[Path]:
    return sorted({p for w in WHERE for p in ROOT.glob(w) if p.is_file()})


def counts() -> dict[str, int]:
    return {p.relative_to(ROOT).as_posix(): n for p in files() if (n := len(scan(p)))}


def left() -> dict[str, int]:
    return json.loads(LEFT.read_text(encoding="utf-8")) if LEFT.exists() else {}


def worse(now: dict[str, int], old: dict[str, int]) -> list[str]:
    return [f"{f}：原来 {old.get(f, 0)} 处，现在 {n} 处" for f, n in now.items() if n > old.get(f, 0)]


def main(argv: list[str]) -> int:
    now = counts()
    if "--save" in argv:
        bad = worse(now, left()) if LEFT.exists() else []
        if bad:
            print("这些变多了，先改好再记：\n  " + "\n  ".join(bad))
            return 1
        LEFT.write_text(json.dumps(now, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    words = [a for a in argv if not a.startswith("-")]
    for p in files() if words else []:
        if any(w in p.as_posix() for w in words):
            for line, kind, what in scan(p):
                print(f"{p.relative_to(ROOT)}:{line} {kind} {what}")
    if not words:
        for f, n in sorted(now.items(), key=lambda x: -x[1]):
            print(f"{n:5d} {f}")
    print(f"一共 {sum(now.values())} 处")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
