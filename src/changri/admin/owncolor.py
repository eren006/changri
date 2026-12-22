"""后台外观「自选颜色」：挑一个颜色，算出整套后台的配色（浅色、深色两套），电脑网页和手机后台（/m）共用。

做法：在 OKLCH（按人眼感觉排的明暗、鲜艳、色相）里调。挑的颜色决定色相和鲜艳程度，每一处的明暗由这里定，
再按 WCAG 对比度一点点推到看得清为止——所以挑近乎白、近乎黑、荧光色都不会糊成一片：
  · 浅的颜色（粉、鹅黄、薄荷）：侧栏就是这个浅色，配深色字；其余的：侧栏是它压深一点，配浅色字；
  · 太艳的颜色收一收鲜艳程度；灰、黑、白不硬加颜色，就是一套素净的灰；
  · 黄色压深会发绿发脏，压深时往琥珀色偏。
"""
import math
import re

KEY = "own"
COOKIE = "admin_color"
DEFAULT = "#7d9cc9"
# 现成的颜色：(名字, 颜色)。最后面还有一个能随便挑的
SWATCHES = [("烟雨", "#7d9cc9"), ("沧海", "#2563a8"), ("春水", "#3f9c96"), ("新芽", "#b5e2cf"), ("松间", "#3c6b4f"), ("迎春", "#f6dc84"), ("落日", "#ee9a5b"),
            ("晚枫", "#b04a3a"), ("桃夭", "#ffc9b8"), ("蔷薇", "#e0628a"), ("丁香", "#d3bfe6"), ("暮山", "#6b4a94"), ("旧书", "#7a5b4a"), ("夜航", "#3d424b")]


def parse(text) -> str:
    """认得出就回 #rrggbb（小写），认不出回空字符串。写进样式表的颜色都要先过这里。"""
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", (text or "").strip())
    return "#" + m[1].lower() if m else ""


# ---------- 颜色换算 ----------

def _to_linear(v: float) -> float:
    return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4


def _rgb(hx: str) -> list[float]:
    return [_to_linear(int(hx[i:i + 2], 16) / 255) for i in (1, 3, 5)]


def to_lch(hx: str) -> tuple[float, float, float]:
    r, g, b = _rgb(hx)
    l_, m_, s_ = (math.cbrt(x) for x in (.4122214708 * r + .5363325363 * g + .0514459929 * b, .2119034982 * r + .6806995451 * g + .1073969566 * b,
                                         .0883024619 * r + .2817188376 * g + .6299787005 * b))
    li = .2104542553 * l_ + .7936177850 * m_ - .0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + .4505937099 * s_
    b2 = .0259040371 * l_ + .7827717662 * m_ - .8086757660 * s_
    return li, math.hypot(a, b2), math.degrees(math.atan2(b2, a)) % 360


def _linear(li: float, c: float, h: float) -> list[float]:
    a, b = c * math.cos(math.radians(h)), c * math.sin(math.radians(h))
    l_, m_, s_ = (li + .3963377774 * a + .2158037573 * b) ** 3, (li - .1055613458 * a - .0638541728 * b) ** 3, (li - .0894841775 * a - 1.2914855480 * b) ** 3
    return [4.0767416621 * l_ - 3.3077115913 * m_ + .2309699292 * s_, -1.2684380046 * l_ + 2.6097574011 * m_ - .3413193965 * s_,
            -.0041960863 * l_ - .7034186147 * m_ + 1.7076147010 * s_]


def from_lch(li: float, c: float, h: float) -> str:
    """屏幕显示不出来的颜色：明暗、色相不动，只把鲜艳程度往回收。"""
    li = min(1.0, max(0.0, li))
    lo, hi = 0.0, c
    if not all(-.0005 <= v <= 1.0005 for v in _linear(li, c, h)):
        for _ in range(18):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if all(-.0005 <= v <= 1.0005 for v in _linear(li, mid, h)) else (lo, mid)
        c = lo
    out = []
    for v in _linear(li, c, h):
        v = min(1.0, max(0.0, v))
        out.append(round(255 * (12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055)))
    return "#" + "".join(f"{v:02x}" for v in out)


def contrast(a: str, b: str) -> float:
    x, y = sorted(.2126 * r + .7152 * g + .0722 * b2 for r, g, b2 in (_rgb(a), _rgb(b)))
    return (y + .05) / (x + .05)


# ---------- 配色 ----------

def _ramp(v: float, lo: float, hi: float) -> float:
    t = min(1.0, max(0.0, (v - lo) / (hi - lo)))
    return t * t * (3 - 2 * t)


class _Hue:
    """挑的颜色的色相。压深的黄往琥珀色偏（不然是发绿的土黄），越深偏得越多；偏绿的黄慢慢过渡到不偏。"""

    def __init__(self, h: float):
        self.h = h
        self.yellow = _ramp(h, 72, 88) * (1 - _ramp(h, 108, 132))

    def at(self, li: float) -> float:
        h = self.h - max(0, self.h - 96) * self.yellow * .8          # 柠檬黄铺成大片会发绿，先往暖里收一点
        return h - (h - 70) * self.yellow * _ramp(.88 - li, 0, .4)

    def near(self, li: float) -> float:
        """渐变用的邻居色：黄往橘走，橘往红、红往玫瑰走（往后走会发褐），其余往后走（粉→桃、绿→青、蓝→紫）。"""
        return self.at(li) + (-24 if 60 < self.h < 128 else -18 if 12 < self.h <= 60 else 24)


def _solve(li: float, c: float, hue: _Hue, backs: list[str], need: float, step: float) -> str:
    """从 li 这个明暗开始，一点点变深（step < 0）或变浅，直到压在 backs 每一个底色上都够清楚。"""
    while True:
        hx = from_lch(li, c, hue.at(li))
        if all(contrast(hx, b) >= need for b in backs) or not 0 < li < 1:
            return hx
        li += step


def palette(color: str) -> dict:
    """→ {"light": {变量: 颜色}, "dark": {...}}。变量名跟 base.html 的一样，另有 sun*（挑的颜色本身，只当点缀）、glow*（页面角上的光晕）。"""
    li, c, h = to_lch(parse(color) or DEFAULT)
    hue = _Hue(h)
    tint = _ramp(c, .004, .05)                                  # 灰、黑、白 → 0：不硬加颜色
    vivid = min(.17, c + .055 * tint)                           # 淡颜色的按钮、链接要比它自己艳一点，不然压深了发灰

    def tone(lt: float, ch: float, near: bool = False) -> str:
        return from_lch(lt, ch, hue.near(lt) if near else hue.at(lt))

    def sun(paper: str, dark: bool) -> dict:
        s = min(li, .9) if not dark else max(li, .5)
        mid = tone(s, min(c, .2))
        while contrast(mid, paper) < 1.5 and 0 < s < 1:
            s += .01 if dark else -.01
            mid = tone(s, min(c, .2))
        hi, lo = tone(min(.97, s + .14), min(c, .1)), tone(max(.2, s - .16), min(c, .17))
        on = max((tone(.2, .03 * tint), "#ffffff"), key=lambda t: contrast(t, mid))
        return {"sun": mid, "sun-hi": hi, "sun-lo": lo, "sun-on": on}

    def rail(is_light: bool, dark: bool) -> dict:
        if is_light:
            base = min(.93, max(.86, li))
            ch = min(c, .085)
            top, mid, end = tone(min(.965, base + .03), ch * .7), tone(base, ch), tone(base - .035, ch * 1.1, near=True)
            backs, step, ink = [top, mid, end], -.01, tone(.25, .035 * tint)
            mute, accent = .48, _solve(.6, vivid, hue, backs, 3.2, -.01)
            line, veil = tone(base - .1, ch), "255 255 255"
            hover, active = f"rgb({veil} / .38)", f"rgb({veil} / .6)"
        else:
            base = (.215 if dark else min(.42, max(.29, li)))
            ch = min(c, .038 if dark else .105)
            top, mid, end = tone(base + .035, ch), tone(base, ch), tone(base - .045, ch * .95, near=True)
            lit = tone(base + .09, ch)                          # 选中的菜单项底下垫了一层白，也要看得清
            backs, step, ink = [top, mid, end, lit], .01, tone(.95, .015 * tint)
            mute, accent = .74, _solve(.78, min(vivid, .13), hue, backs, 3.2, .01)
            line, veil = tone(base + .11, ch), "255 255 255"
            hover, active = f"rgb({veil} / .07)", f"rgb({veil} / .11)"
        return {"night": mid, "night-ink": ink, "night-mute": _solve(mute, .03 * tint, hue, backs, 4.6, step), "night-line": line,
                "rail-accent": accent, "rail-hover": hover, "rail-active": active, "rail-top": top, "rail-end": end}

    def side(dark: bool) -> dict:
        if dark:
            paper, surface, soft, line = tone(.185, .016 * tint), tone(.225, .02 * tint), tone(.275, .028 * tint), tone(.33, .03 * tint)
            glow, glow2 = tone(.26, min(c, .055)), tone(.235, min(c, .045), near=True)
            press, badbg = tone(.32, .034 * tint), from_lch(.29, .055, 25)
            step, l0, field0 = .01, dict(ink=.945, mute=.72, dusk=max(.72, min(li, .84)), sem=.76), .55
        else:
            paper, surface, soft, line = tone(.968, .010 * tint), tone(.992, .004 * tint), tone(.935, .020 * tint), tone(.885, .024 * tint)
            glow, glow2 = tone(.925, min(c, .055)), tone(.945, min(c, .045), near=True)
            press, badbg = tone(.9, .03 * tint), from_lch(.94, .03, 30)
            step, l0, field0 = -.01, dict(ink=.24, mute=.5, dusk=min(.56, max(.36, li)), sem=.52), .62
        backs = [paper, surface, soft, glow, glow2]
        dusk = _solve(l0["dusk"], min(vivid, .135) if dark else vivid, hue, backs, 4.6, step)
        out = {"paper": paper, "surface": surface, "soft": soft, "line": line, "card-line": line, "glow": glow, "glow2": glow2, "press": press, "badbg": badbg,
               "ink": tone(l0["ink"], (.014 if dark else .026) * tint), "mute": _solve(l0["mute"], .022 * tint, hue, [*backs, press], 4.6, step),
               "field": _solve(field0, .03 * tint, hue, [paper, surface], 3.1, step),
               "dusk": dusk, "dusk-ink": tone(.19, .04 * tint) if dark else "#ffffff", "dusk2": tone(.7 if dark else .66, min(vivid, .13), near=True)}
        for k, hs, cs in (("ok", 160, .1), ("warn", 70, .11), ("bad", 27, .16)):      # 好、注意、坏：颜色的意思不变，只按底色调明暗
            out[k] = _solve(l0["sem"], cs, _Hue(hs) if k != "warn" else _Hue(60), [*backs, badbg], 4.6, step)
        out.update(sun(paper, dark))
        out.update(rail(not dark and li >= .74, dark))
        return out

    return {"light": side(False), "dark": side(True)}


def papers(color: str) -> tuple[str, str]:
    """浅色、深色两套的页面底色：手机状态栏用。"""
    p = palette(color)
    return p["light"]["paper"], p["dark"]["paper"]


def _vars(p: dict, dark: bool) -> str:
    v = "".join(f"--{k}:{x}!important;" for k, x in p.items())           # !important：手机 App 的皮肤（static/app/skin.css）也是这样写的，要压得过它
    a, b = ("55%", "45%") if dark else ("90%", "80%")
    v += (f"--page-bg:radial-gradient(52% 460px at 100% 0,color-mix(in srgb,var(--glow) {a},transparent),transparent 74%),"
          f"radial-gradient(44% 420px at 0 100%,color-mix(in srgb,var(--glow2) {b},transparent),transparent 74%),var(--paper)!important;")
    # 侧栏底下一轮快落下去的太阳：几圈很淡的圆
    ring = "transparent {0}px,color-mix(in srgb,var(--rail-accent) {2}%,transparent) {0}px {1}px"
    v += ("--rail-bg:radial-gradient(circle at 100% 100%," + ",".join(ring.format(*x) for x in ((0, 74, 15), (74, 122, 10), (122, 176, 6))) + ",transparent 176px),"
          "linear-gradient(172deg,var(--rail-top),var(--night) 46%,var(--rail-end))!important;")
    # 手机后台（/m）的变量名不一样
    v += ("--bg:var(--paper)!important;--card:var(--surface)!important;--gold:var(--dusk)!important;--gold2:var(--dusk2)!important;--on:var(--dusk-ink)!important;")
    return v + f"color-scheme:{'dark' if dark else 'light'}"


def css(color: str) -> str:
    """整套样式。选择器都带 [data-theme=own]，别的外观一点不受影响；只在选了这款时才写进页面。"""
    p = palette(color)
    r = f':root:root[data-theme="{KEY}"]'
    orb = "radial-gradient(circle at 34% 28%,var(--sun-hi),var(--sun) 48%,var(--sun-lo))"
    return f"""{r}{{{_vars(p['light'], False)}}}
@media (prefers-color-scheme:dark){{{r}{{{_vars(p['dark'], True)}}}}}
{r} main h1::before{{content:"";display:block;width:34px;height:17px;margin:0 0 16px;border-radius:34px 34px 0 0;background:var(--sun);}}
{r} .sw input:checked~i{{background:var(--dusk)}}
{r} .sw input:checked~i::after{{background:var(--dusk-ink)}}
{r} :is(.c-pink,.c-blue,.c-green,.c-purple,.c-teal,.c-gray),{r} .tiles .c-orange{{background:color-mix(in srgb,var(--dusk) 13%,var(--surface));color:var(--dusk)}}
{r} ::selection{{background:color-mix(in srgb,var(--dusk) 24%,transparent);color:inherit}}
{r}{{accent-color:var(--dusk);scrollbar-color:var(--line) transparent}}
{r} .rail{{scrollbar-color:var(--night-line) transparent}}
{r} :is(.plus,.pull,.orb){{background:{orb}}}
{r} .plus{{color:var(--sun-on)!important;box-shadow:0 5px 12px -3px color-mix(in srgb,var(--sun-lo) 60%,transparent)}}
{r} .rng::-webkit-slider-thumb{{background:{orb}}}
{r} .rng::-moz-range-thumb{{background:var(--sun)}}
{r} #g stop:nth-child(1){{stop-color:var(--sun-hi)}}{r} #g stop:nth-child(2){{stop-color:var(--sun)}}{r} #g stop:nth-child(3){{stop-color:var(--sun-lo)}}
"""
