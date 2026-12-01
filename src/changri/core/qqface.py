"""QQ 自带表情的标签 <faceType=1,faceId="119",ext="base64"> 换成 [勾引] 这样的文字。

适配器自己会认这种标签，但它的正则不允许 ext 里有 + 和 /，base64 里碰巧有这两个字符的表情就会漏成文字。
"""
from __future__ import annotations

import base64
import json
import re

_FACE = re.compile(r'<faceType=\d+,faceId="[^"<>]*",ext="([^"<>]*)">')


def _name(m: re.Match) -> str:
    try:
        data = json.loads(base64.b64decode(m.group(1), validate=True))
        name = data.get("text") if isinstance(data, dict) else ""
        name = re.sub(r"[\[\]<>\s]", "", name).lstrip("/")[:20] if isinstance(name, str) else ""
    except (ValueError, RecursionError):
        name = ""
    return f"[{name or '表情'}]"


def to_text(text: str) -> str:
    """没有标签的原样返回；解不出名字的写 [表情]。"""
    return _FACE.sub(_name, str(text or ""))
