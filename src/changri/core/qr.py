"""二维码（字节模式、M 级纠错，版本 1–10，最多 213 字节），画成 SVG。自己写是因为加一个依赖会让所有人更新时重新下载运行环境。
算法照 ISO/IEC 18004；tests/test_qr.py 和 App 的单元测试（ZXing）对过能不能扫出来。"""

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x = (_x << 1) ^ (0x11D if _x & 0x80 else 0)
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]
# 版本 → (每块纠错码字数, [(块数, 每块数据码字数)…])，都是 M 级
_BLOCKS = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]), 6: (16, [(4, 27)]),
           7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}


def _ecc(data: list[int], n: int) -> list[int]:
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _EXP[_LOG[g] + i] if g else 0
        gen = nxt
    rem = data + [0] * n
    for i in range(len(data)):
        f = rem[i]
        if f:
            for j, g in enumerate(gen):
                rem[i + j] ^= _EXP[_LOG[g] + _LOG[f]] if g else 0
    return rem[len(data):]


def _bch(v: int, poly: int, bits: int) -> int:
    d = v << bits
    while d.bit_length() > bits:
        d ^= poly << (d.bit_length() - poly.bit_length())
    return v << bits | d


_MASKS = [lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3, lambda r, c: (r // 2 + c // 3) % 2,
          lambda r, c: r * c % 2 + r * c % 3, lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2]


def matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    ver = next((v for v, (_e, bl) in _BLOCKS.items() if 4 + (8 if v < 10 else 16) + 8 * len(raw) <= 8 * sum(n * k for n, k in bl)), None)
    if ver is None:
        raise ValueError("内容太长，放不进二维码")
    ecn, blocks = _BLOCKS[ver]
    cap = sum(n * k for n, k in blocks)
    bits = "0100" + format(len(raw), "08b" if ver < 10 else "016b") + "".join(format(b, "08b") for b in raw)
    bits += "0" * min(4, cap * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(cap - len(words))]
    data, at = [], 0
    for n, k in blocks:
        for _ in range(n):
            data.append(words[at:at + k])
            at += k
    ecc = [_ecc(d, ecn) for d in data]
    out = [d[i] for i in range(max(map(len, data))) for d in data if i < len(d)] + [e[i] for i in range(ecn) for e in ecc]
    stream = "".join(format(w, "08b") for w in out)

    n = 17 + 4 * ver
    m = [[False] * n for _ in range(n)]
    fixed = [[False] * n for _ in range(n)]

    def put(r, c, v):
        if 0 <= r < n and 0 <= c < n:
            m[r][c], fixed[r][c] = bool(v), True
    for r0, c0 in ((3, 3), (3, n - 4), (n - 4, 3)):
        for dr in range(-4, 5):
            for dc in range(-4, 5):
                put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) not in (2, 4))
    for i in range(n):
        if not fixed[6][i]:
            put(6, i, i % 2 == 0)
        if not fixed[i][6]:
            put(i, 6, i % 2 == 0)
    pos = _ALIGN[ver]
    for r0 in pos:
        for c0 in pos:
            if (r0, c0) in ((6, 6), (6, pos[-1]), (pos[-1], 6)):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) != 1)
    if ver >= 7:
        vb = _bch(ver, 0x1F25, 12)
        for i in range(18):
            put(i // 3, n - 11 + i % 3, vb >> i & 1)
            put(n - 11 + i % 3, i // 3, vb >> i & 1)

    def fmt(mask, dst):
        f = _bch(mask, 0x537, 10) ^ 0x5412                    # M 级的等级位是 00
        for i in range(15):
            v = bool(f >> i & 1)
            r, c = (i, 8) if i < 6 else (i + 1, 8) if i < 8 else (n - 15 + i, 8)
            dst(r, c, v)
            r, c = (8, n - 1 - i) if i < 8 else (8, 7) if i == 8 else (8, 14 - i)
            dst(r, c, v)
        dst(n - 8, 8, True)
    fmt(0, put)
    cells, up, c = [], True, n - 1
    while c > 0:
        if c == 6:
            c -= 1
        for r in (range(n - 1, -1, -1) if up else range(n)):
            for cc in (c, c - 1):
                if not fixed[r][cc]:
                    cells.append((r, cc))
        up, c = not up, c - 2
    for (r, cc), b in zip(cells, stream):
        m[r][cc] = b == "1"

    def penalty(g):
        s = 0
        for lines in (g, list(zip(*g))):
            for ln in lines:
                run = 1
                for i in range(1, n + 1):
                    if i < n and ln[i] == ln[i - 1]:
                        run += 1
                    else:
                        s += run - 2 if run >= 5 else 0
                        run = 1
                t = "".join("1" if x else "0" for x in ln)
                s += 40 * sum(t[i:i + 11] in ("10111010000", "00001011101") for i in range(n - 10))
        s += 3 * sum(g[r][k] == g[r][k + 1] == g[r + 1][k] == g[r + 1][k + 1] for r in range(n - 1) for k in range(n - 1))
        dark = sum(map(sum, g)) * 100 / (n * n)
        return s + 10 * int(abs(dark - 50) // 5)
    best = None
    for k, fn in enumerate(_MASKS):
        g = [row[:] for row in m]
        for r, cc in cells:
            if fn(r, cc) == 0:
                g[r][cc] = not g[r][cc]

        def setter(r, cc, v, g=g):
            g[r][cc] = v
        fmt(k, setter)
        p = penalty(g)
        if best is None or p < best[0]:
            best = (p, g)
    return best[1]


def svg(text: str, label: str = "二维码") -> str:
    """白底黑块，四周留 4 格（规范要求，少了有的手机扫不出）。深色外观下也是白底。"""
    from markupsafe import escape
    m = matrix(text)
    n = len(m) + 8
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" role="img" aria-label="{escape(label)}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')
