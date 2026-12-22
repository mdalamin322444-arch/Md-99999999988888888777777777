"""সব জায়গায় ❌ বাতিল: বট যখন কারও কাছ থেকে লেখা/ফাইল/অনুমোদনের অপেক্ষায়, তখন মেসেজে বাতিল বোতাম জোড়ে।

পেমেন্টের বাতিল আলাদা (pay_timeout.py), সেখানে আগে সতর্ক করা হয়।
"""
import logging
import sys

from aiogram import F, Router
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from db import db
from user_lang import CURRENT_USER

router = Router()
PRIORITY = 2

# (মডিউল, অপেক্ষার তালিকা)
STATES = (
    ("admin_menu", "_waiting"), ("ai_agent_settings", "_waiting"), ("ai_persona", "_waiting"),
    ("ai_persona", "_pending"), ("menu_settings", "_waiting"), ("publisher", "_album_ready"),
    ("publisher", "_album_wait_caption"), ("publisher", "_album_wait_schedule"),
    ("upload_wizard", "_state"), ("v203_security", "_pending"),
)


def _boxes():
    for module, name in STATES:
        box = getattr(sys.modules.get(module), name, None)
        if box is not None:
            yield box


def has_waiting(uid: int) -> bool:
    return any(uid in box for box in _boxes())


def clear_waiting(uid: int) -> bool:
    found = False
    for box in _boxes():
        if uid in box:
            found = True
            box.discard(uid) if isinstance(box, set) else box.pop(uid, None)
    return found


def button(data: str = "xcancel") -> InlineKeyboardButton:
    return InlineKeyboardButton(text="❌ বাতিল", callback_data=data)


def with_cancel(markup):
    """বোতামে আগে থেকে বাতিল না থাকলে নিচে যোগ করে; অন্য ধরনের কিবোর্ড অপরিবর্তিত থাকে।"""
    if markup is None:
        return InlineKeyboardMarkup(inline_keyboard=[[button()]])
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    if any("cancel" in (b.callback_data or "") for row in markup.inline_keyboard for b in row):
        return markup
    return InlineKeyboardMarkup(inline_keyboard=[*markup.inline_keyboard, [button()]])


class CancelButtonMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        try:
            uid = CURRENT_USER.get()
            if (uid and type(method).__name__ in ("SendMessage", "EditMessageText")
                    and method.chat_id == uid and has_waiting(uid)):
                method.reply_markup = with_cancel(method.reply_markup)
        except Exception:
            logging.exception("বাতিল বোতাম যোগ করা যায়নি")
        return await make_request(bot, method)


async def _close(query: CallbackQuery, text: str):
    await query.answer()
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await query.message.answer(text)


@router.callback_query(F.data == "xcancel")
async def cancel_current(query: CallbackQuery):
    done = clear_waiting(query.from_user.id)
    await _close(query, "❌ বাতিল হয়েছে।" if done else "চলমান কোনো কাজ নেই।")


@router.callback_query(F.data.startswith("xsch:"))
async def cancel_schedule(query: CallbackQuery):
    from admins import is_admin, has_task_permission
    _, table, row_id = query.data.split(":")
    uid = query.from_user.id
    if not is_admin(uid) or not has_task_permission(uid, "/cancel") or table not in ("queue", "album_queue"):
        return await query.answer("অনুমতি নেই।", show_alert=True)
    cur = db.execute(f"DELETE FROM {table} WHERE id=?", (int(row_id),))
    await _close(query, "❌ শিডিউল বাতিল হয়েছে।" if cur.rowcount else "এটি আর শিডিউলে নেই (পোস্ট বা বাতিল হয়ে গেছে)।")
