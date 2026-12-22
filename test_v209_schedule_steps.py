"""V20.9: শিডিউল দুই ধাপে — আগে তারিখ, তারপর সময়।"""
import testsupport  # noqa: F401

import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import publisher
from test_v207_single_media import UID, cb, make_bot, video_msg


class ScheduleStepTests(unittest.TestCase):
    def setUp(self):
        publisher._album_ready.clear()
        publisher._album_wait_schedule.clear()
        self.bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("x"), self.bot))
        self.tomorrow = datetime.now(publisher.config.tz).date() + timedelta(days=1)

    def test_date_then_time(self):
        asyncio.run(publisher.album_approval(cb("alb:schedule"), self.bot))
        asyncio.run(publisher.album_approval(cb(f"alb:d:{self.tomorrow}"), self.bot))
        self.assertEqual(publisher._album_ready[UID]["sched_date"], self.tomorrow.isoformat())
        with patch.object(publisher, "_finish_schedule", new=AsyncMock()) as done:
            asyncio.run(publisher.album_approval(cb("alb:t:2000"), self.bot))
        self.assertEqual(done.await_args.args[3], "20:00")

    def test_typed_date(self):
        asyncio.run(publisher.album_approval(cb("alb:schedule"), self.bot))
        msg = SimpleNamespace(from_user=SimpleNamespace(id=UID), text=f"{self.tomorrow:%d/%m}", answer=AsyncMock())
        asyncio.run(publisher.save_album_schedule(msg))
        self.assertEqual(publisher._album_ready[UID]["sched_date"], self.tomorrow.isoformat())
        self.assertIn(UID, publisher._album_wait_schedule)

    def test_bad_date(self):
        self.assertIsNone(publisher._parse_date("abc"))
        self.assertIsNone(publisher._parse_date("31/02"))


if __name__ == "__main__":
    unittest.main()
