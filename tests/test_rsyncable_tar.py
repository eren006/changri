"""完整安装包的 tar.gz 要「rsync 友好」：同样内容的文件压出来的字节一样，不受路径里版本号的影响，
发版时 rsync 拿上一版做底只传变了的部分（作者 2026-12-18 定）。"""
import io
import os
import random
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packaging"))
import build  # noqa: E402


class RsyncableTar(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        src = self.tmp / "src"
        (src / "runtime" / "lib").mkdir(parents=True)
        rnd = random.Random(7)
        self.files = {}
        for i in range(12):
            words = ["def", "self", "return", "import", "class", "value", "None", "for", "in", "if", "data", "name", "path", "len"]
            data = " ".join(rnd.choice(words) + str(rnd.randrange(1000)) for _ in range(12000)).encode()   # 像代码的文字，能压缩
            (src / "runtime" / "lib" / f"m{i}.py").write_bytes(data)
            self.files[f"runtime/lib/m{i}.py"] = data
        self.src = src

    def _pack(self, name: str, rsyncable: bool) -> bytes:
        out = self.tmp / f"{name}.tar.gz"
        with build._ReproTar(out, rsyncable=rsyncable) as t:
            t.add(self.src, arcname=name)
        return out.read_bytes()

    def test_extracts_same_content(self):
        blob = self._pack("changri-bot-0.1.0-linux-x64", True)
        with tarfile.open(fileobj=io.BytesIO(blob)) as t:
            for rel, data in self.files.items():
                self.assertEqual(t.extractfile(f"changri-bot-0.1.0-linux-x64/{rel}").read(), data)

    def test_reproducible(self):
        self.assertEqual(self._pack("x", True), self._pack("x", True))

    def test_same_files_compress_to_same_bytes_across_versions(self):
        a = self._pack("changri-bot-0.1.0-linux-x64", True)
        b = self._pack("changri-bot-0.1.1-linux-x64", True)
        chunks = [a[i:i + 512] for i in range(2048, len(a) - 2048, 4096)]
        shared = sum(1 for c in chunks if c in b)
        self.assertGreater(shared / len(chunks), 0.8)
        old_a = self._pack("changri-bot-0.1.0-linux-x64", False)          # 不开时几乎全不一样（对照）
        old_b = self._pack("changri-bot-0.1.1-linux-x64", False)
        chunks = [old_a[i:i + 512] for i in range(2048, len(old_a) - 2048, 4096)]
        self.assertLess(sum(1 for c in chunks if c in old_b) / len(chunks), 0.5)


if __name__ == "__main__":
    unittest.main()
