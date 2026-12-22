"""ওনার লক: Environment/.env-এর ADMIN_ID-ই একমাত্র আসল Owner।

চালুর সময় একবার পড়া হয়; বটের কোনো কমান্ড, মেনু, ডাটাবেস বা রিস্টোর করা ব্যাকআপ এটি বদলাতে পারে না।
Owner বদলানোর একমাত্র উপায়: হোস্টিং/.env-এ ADMIN_ID বদলে বট রিস্টার্ট করা।
"""
from typing import Final

from config import config

OWNER_ID: Final[int] = int(config.admin_id)

if OWNER_ID <= 0:
    raise SystemExit("❌ ADMIN_ID অবশ্যই আপনার ব্যক্তিগত Telegram ইউজার আইডি (ধনাত্মক সংখ্যা) হতে হবে।")


def is_real_owner(user_id) -> bool:
    return user_id is not None and int(user_id) == OWNER_ID
