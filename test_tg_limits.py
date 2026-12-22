import asyncio
import unittest

import testsupport  # noqa: F401  (aiogram না থাকলে নকল বসায়)
import tg_limits as t


class TextTests(unittest.TestCase):
    def test_split_keeps_all_text_within_limit(self):
        text = ("বাংলা লাইন 🧪\n" * 900)
        parts = t.split_text(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(t._len(p) <= 4096 for p in parts))

    def test_balanced_html(self):
        self.assertTrue(t._balanced("<b>a</b>"))
        self.assertFalse(t._balanced("<code>a"))
