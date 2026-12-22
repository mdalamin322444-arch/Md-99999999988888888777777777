"""পেমেন্টের আগে লক করা ZIP, Approve-এর পর শুধু পাসওয়ার্ড।"""
import testsupport  # noqa: F401
import asyncio
import os
import unittest
from unittest.mock import AsyncMock

os.environ.setdefault("DB_PATH", ":memory:")
os.environ.setdefault("BOT_TOKEN", "123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
os.environ.setdefault("ADMIN_ID", "1")
import commerce
from db import db


class LockedZipTest(unittest.TestCase):
    def make(self, n, password="s3cret", payment="Pending"):
        enc = commerce._encrypt_password(password) if password else None
        db.execute("INSERT INTO shop_products(id,category,name,price,file_id,file_name,zip_password,created) "
                   "VALUES(?,'c','P',100,'FILE','a.zip',?,0)", (n, enc))
        db.execute("INSERT INTO shop_orders(id,order_code,user_id,product_id,amount,payment_status,created,updated) "
                   "VALUES(?,?,42,?,100,?,0,0)", (n, f"T{n}", n, payment))

    def test_zip_first_password_after_approval(self):
        self.make(8801)
        bot = AsyncMock()
        asyncio.run(commerce._send_locked_zip(bot, 8801, 42, 8801, "T8801"))
        self.assertEqual(bot.send_document.await_count, 1)
        self.assertNotIn("s3cret", bot.send_document.await_args.kwargs["caption"])
        self.assertFalse(asyncio.run(commerce._deliver(bot, 8801, 42, notify=False)))  # পেমেন্টের আগে নয়
        bot.send_message.assert_not_awaited()
        db.execute("UPDATE shop_orders SET payment_status='Approved' WHERE id=8801")
        self.assertTrue(asyncio.run(commerce._deliver(bot, 8801, 42, notify=False)))
        self.assertEqual(bot.send_document.await_count, 1)  # ZIP আর দ্বিতীয়বার যায় না
        self.assertIn("s3cret", bot.send_message.await_args.args[1])

    def test_unprotected_file_never_sent_early(self):
        self.make(8802, password=None)
        bot = AsyncMock()
        asyncio.run(commerce._send_locked_zip(bot, 8802, 42, 8802, "T8802"))
        bot.send_document.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
