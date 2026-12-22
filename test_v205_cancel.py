import testsupport  # noqa: F401

import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cancel_all
import menu_settings
import pay_timeout
import publisher
from db import db


def query(data, uid):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid), answer=AsyncMock(),
                           message=SimpleNamespace(answer=AsyncMock(), edit_reply_markup=AsyncMock()))


class CancelAllTests(unittest.TestCase):
    def test_clears_every_waiting_state(self):
        menu_settings._waiting[5] = ("search",)
        publisher._album_wait_schedule.add(5)
        asyncio.run(cancel_all.cancel_current(query("xcancel", 5)))
        self.assertFalse(cancel_all.has_waiting(5))

    def test_payment_warns_first_and_keeps_order(self):
        n = 77001
        db.execute("INSERT INTO shop_products(id,category,name,price,created) VALUES(?,?,?,?,0)", (n, "c", "P", 200))
        db.execute("INSERT INTO shop_orders(id,order_code,user_id,product_id,amount,created,updated) VALUES(?,?,?,?,?,0,0)",
                   (n, "MAX-C1", 992, n, 200))
        db.execute("INSERT INTO shop_payments(id,order_id,user_id,method,created) VALUES(?,?,?,?,0)", (n, n, 992, "bkash"))
        db.execute("INSERT OR REPLACE INTO shop_payment_sessions(user_id,payment_id,stage,created) VALUES(?,?,?,?)",
                   (992, n, "txid", time.time()))
        status = lambda: db.execute("SELECT status FROM shop_orders WHERE id=?", (n,)).fetchone()[0]
        asyncio.run(pay_timeout.cancel_by_user(query(f"paycancel:{n}", 992)))
        asyncio.run(pay_timeout.keep_payment(query(f"paykeep:{n}", 992)))
        self.assertEqual(status(), "Pending")
        bot = AsyncMock()
        asyncio.run(pay_timeout.confirm_cancel(query(f"paycancelyes:{n}", 992), bot))
        self.assertEqual(status(), "Cancelled")
        bot.send_message.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
