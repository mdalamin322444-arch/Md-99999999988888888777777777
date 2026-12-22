"""V20.8: ছবি/ভিডিওর ক্যাপশন লাইন বাছাই, শব্দ বদলানো ও আগের লেখা ফেরানো।"""
import testsupport  # noqa: F401

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import publisher
from test_v207_single_media import UID, cb, make_bot, video_msg


class CaptionControlTests(unittest.TestCase):
    def setUp(self):
        publisher._album_ready.clear()
        self.bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("এক\nদুই\nতিন"), self.bot))

    def press(self, data):
        q = cb(data)
        q.message.edit_reply_markup = AsyncMock()
        asyncio.run(publisher.album_approval(q, self.bot))

    def caption(self):
        return publisher._album_ready[UID]["caption"]

    def test_lines_and_undo(self):
        for data in ("alb:lines", "alb:ln:1", "alb:lndone"):
            self.press(data)
        self.assertEqual(self.caption(), "এক\nতিন")
        self.press("alb:undo")
        self.assertEqual(self.caption(), "এক\nদুই\nতিন")

    def test_find_replace(self):
        self.press("alb:find")
        msg = SimpleNamespace(from_user=SimpleNamespace(id=UID), text="দুই => ২\n- তিন", answer=AsyncMock())
        asyncio.run(publisher.save_album_find(msg, self.bot))
        self.assertEqual(self.caption(), "এক\n২")


if __name__ == "__main__":
    unittest.main()
