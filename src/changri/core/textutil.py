import re


class ReviewText(str):
    """复盘的可读原文附带角色名的行号，画图时无需猜测玩家写的内容。"""
    def __new__(cls, text, speakers=(), room_id=0, page=1):
        obj = super().__new__(cls, text)
        obj.speakers = tuple(speakers)
        obj.room_id = room_id
        obj.page = max(1, page)
        return obj

    def from_page(self, page):
        return ReviewText(self, self.speakers, self.room_id, page)


class ReviewPageError(ValueError):
    """请求的页码超过长图总页数。"""


def keep_review(original: str, changed: str) -> str:
    """添加或去掉不占行的发送标记，保留复盘行号。"""
    return ReviewText(changed, original.speakers, original.room_id, original.page) if isinstance(original, ReviewText) else changed


CHUNK = 700  # 单条消息的字数上限，超过就拆成几条


def chunk_text(text: str, size: int = CHUNK) -> list[str]:
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if cur:
                out.append(cur); cur = ""
            out.append(line[:size]); line = line[size:]
        if len(cur) + len(line) + 1 > size and cur:
            out.append(cur); cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def next_day_mark(a: str, b: str) -> str:
    """跨午夜的（结束钟点早于开始）返回「次日」，否则空串。后台、小手机模板里写 {{ a }}–{{ next_day(a, b) }}{{ b }}。"""
    return "次日" if a and b and len(a) == 5 and len(b) == 5 and b <= a else ""


def hm_text(a: str, b: str) -> str:
    """显示约会时间：跨午夜的在结束时间前加「次日」，如 23:00-次日01:00。"""
    return f"{a}-{next_day_mark(a, b)}{b}"


def form_fields(text: str, labels: tuple[str, ...], late: tuple[str, ...] = ()) -> dict[str, str] | None:
    """玩家照格式一行一栏填的：「收件人：乙 / 内容：…」→ {"收件人": "乙", "内容": "…"}。以前教的写法【收件人】乙 也一直认。
    第一个字就得是栏目名（或带【栏目名】），不然返回 None，当成一句话写完的那种。
    正文里碰巧也有「日期：…」这样开头的行：同一栏写了两次时取第一次；late 里的栏目（排在正文后面的）取最后一次，多出来的都留在正文里。"""
    import re
    names = "|".join(map(re.escape, labels))
    old = list(re.finditer(rf"【({names})】", text))
    if old:
        out: dict[str, str] = {}
        for m in old:                                        # 旧写法：到下一个【为止
            out.setdefault(m[1], re.split("【", text[m.end():], maxsplit=1)[0].strip())
        return out
    marks = list(re.finditer(rf"^[ \t　]*({names})[ \t　]*[:：]", text, re.M))
    if not marks or text[:marks[0].start()].strip():
        return None
    pick = {}
    for m in marks:
        if m[1] in late or m[1] not in pick:
            pick[m[1]] = m
    marks = sorted(pick.values(), key=lambda m: m.start())
    ends = [m.start() for m in marks[1:]] + [len(text)]
    return {m[1]: text[m.end():e].strip() for m, e in zip(marks, ends)}


_WIDE = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
                      "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
_BRACKETS = ("[]", "【】", "()", "（）", "「」", "<>", "《》")


def parse_id(text: str, prefix: str = "") -> int | None:
    """玩家填的编号 / 序号 / 座位号 → 数字；不是编号写法返回 None。全部指令共用，写法统一。
    作者定的：能认的放宽（玩家照按钮「摘 #1」、房间号「R12」抄也能用），用法回执里只教一种写法（纯数字，房间号写 R12），不列一串变体。
    认的写法：
    3、03、#3、＃3、[3]、【3】、（3）、全角 ３ 都认；prefix 给了字母（房间号是 "R"）时 R3、r3、[R3]、#R3 也认，别的字母不认。
    上标² 这类 isdigit() 为真、int() 却会报错的字符不认（以前直接崩）。"""
    import re
    t = (text or "").strip().translate(_WIDE)
    for a, b in _BRACKETS:
        if len(t) >= 2 and t[0] == a and t[-1] == b:
            t = t[1:-1].strip()
            break
    m = re.fullmatch(r"[#＃﹟]?\s*([A-Za-z]?)\s*([0-9]{1,9})", t)
    if not m or (m[1] and m[1].upper() not in prefix.upper()):
        return None
    return int(m[2])


# 时间段里的连接号：输入法常打出来的各种横线、波浪线都算「-」
_DASHES = "-~～〜—–－﹣―‐−"
_TIME_PUNCT = str.maketrans({"：": ":", **{c: "-" for c in _DASHES}})


def norm_time(text: str) -> str:
    """约时间用的写法统一成半角：全角数字 → 半角，「：」→「:」，「～ — － – ﹣」这类横线 / 波浪线 → 「-」，去掉首尾空白。
    「１４：００～１５：００」→「14:00-15:00」。只给时间这一段用，别拿去洗角色名（名字里的全角字母要保留）。"""
    return (text or "").strip().translate(_WIDE).translate(_TIME_PUNCT)


_D = "[0-9０-９]"
# 只认开头的时间段：前面最多带几个「R12」「D1」「#12」这样的编号词（修改时间线 R12 D1 1400 - 1500）。
# 不在中间找：故事历写「3月5日 花园 …」、心愿内容里写「想 2000 - 2100 看星星」时，后面的数字原样不动。
_RANGE_GAP = re.compile(rf"^((?:\s*[RrＲｒDdＤｄ#＃]{_D}+\s+)*)\s*({_D}{{1,2}}[:：]?{_D}{{2}})\s*(?:[{_DASHES}]+|到|至)\s*({_D}{{1,2}}[:：]?{_D}{{2}})(?=\s|$)")


_RANGE_ANY = re.compile(rf"(?<![0-9０-９:：])\s*({_D}{{1,2}}[:：]?{_D}{{2}})\s*(?:[{_DASHES}]+|到|至)\s*({_D}{{1,2}}[:：]?{_D}{{2}})(?![0-9０-９:：])\s*")


def spread_time(text: str) -> str:
    """时间写在后面的写法（约会 张三 咖啡厅 1400 - 1500）按空格拆之前先调这个：不管在哪儿的时间段都并成一个词，跟前后的字隔开
    （按钮填好以后直接接着打「张三1400-1500」，没空格也认）。后面跟着玩家自己写的内容时别用，内容里的数字会被动到。"""
    return _RANGE_ANY.sub(lambda m: f" {norm_time(m[1])}-{norm_time(m[2])} ", text or "").strip()


def cut_last_time(text: str) -> tuple[str, str]:
    """把写在最末尾的时间段切下来：「一起散步 1400 - 1500」→ ("一起散步", "1400-1500")；末尾不是时间段返回 (原文, "")。
    前面是玩家自己写的内容，里面的钟点、换行原样不动；跟内容连着写的「散步1400-1500」也认。"""
    text = (text or "").strip()
    m = next((m for m in _RANGE_ANY.finditer(text) if m.end() == len(text)), None)
    return (text[:m.start()].strip(), f"{norm_time(m[1])}-{norm_time(m[2])}") if m else (text, "")


def split_count(text: str, exists) -> tuple[str, int]:
    """「苹果 3」→ ("苹果", 3)；没写数量是 1。数量前的 x、× 也认。
    名字最后就是数字的（叫「新年 2024」的池子、「药水 2」）：exists(整串) 说有这个东西，就整串当名字，不把末尾拆成数量。"""
    text = " ".join((text or "").split())
    if exists(text):
        return text, 1
    m = re.fullmatch(r"(.+) [xX×]?([0-9０-９]{1,9})", text)
    return (m[1], int(m[2])) if m else (text, 1)


def is_time_range(text: str) -> bool:
    """是不是「1400-1500」这样的一段（钟点对不对不管）。"""
    return bool(_RANGE_ANY.fullmatch((text or "").strip()))


def join_time_range(text: str) -> str:
    """指令参数按空格拆之前先调这个：把开头的「1400 - 1500」「14：00～15：00」这种中间有空格 / 全角符号的时间段并成一个词「1400-1500」，
    不然按空格一拆，时间就被拆成三段，后面的地点、名字全错位。只动第一个时间段，别的字原样不动。"""
    return _RANGE_GAP.sub(lambda m: f"{m[1]}{norm_time(m[2])}-{norm_time(m[3])}", text or "", count=1)
