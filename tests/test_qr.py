"""自己写的二维码：结构和纠错对不对（真扫码在 App 的单元测试里用 ZXing 验）。"""
import unittest

from changri.core import qr


class QR(unittest.TestCase):
    def test_sizes(self):
        for n, size in ((1, 21), (14, 21), (15, 25), (26, 25), (62, 33), (84, 37), (106, 41), (122, 45), (152, 49), (180, 53), (213, 57)):
            self.assertEqual(len(qr.matrix("a" * n)), size, n)

    def test_too_long(self):
        with self.assertRaises(ValueError):
            qr.matrix("a" * 214)

    def test_known_ecc(self):
        """规范附录里的例子：版本 1-M「01234567」。"""
        d = [0x10, 0x20, 0x0C, 0x56, 0x61, 0x80, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11]
        self.assertEqual(qr._ecc(d, 10), [0xA5, 0x24, 0xD4, 0xC1, 0xED, 0x36, 0xC7, 0x87, 0x2C, 0x55])

    def test_bch(self):
        self.assertEqual(qr._bch(7, 0x1F25, 12), 0x07C94)
        self.assertEqual(qr._bch(0b00101, 0x537, 10) ^ 0x5412, 0b100000011001110)

    def test_finders(self):
        m = qr.matrix("changri-admin://add?u=http%3A%2F%2F1.2.3.4%3A5091")
        n = len(m)
        for r, c in ((0, 0), (0, n - 7), (n - 7, 0)):
            self.assertTrue(all(m[r][c + i] and m[r + 6][c + i] and m[r + i][c] for i in range(7)))
        self.assertTrue(m[n - 8][8])

    def test_svg_escapes_label(self):
        self.assertNotIn("<b>", qr.svg("x", '"><b>'))


if __name__ == "__main__":
    unittest.main()
