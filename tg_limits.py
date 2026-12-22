"""Telegram-এর সীমা পেরোনো ঠেকায়: বড় কিবোর্ড পেজে ভাগ, লম্বা লেখা টুকরো, লম্বা callback_data ছোট করা।"""
import hashlib
import json
import logging
import re

from aiogram import BaseMiddleware, F, Router
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from db import db

router = Router()
PRIORITY = 1

MAX_BYTES = 7000      # কিবোর্ডের আনুমানিক আকার (Telegram সঠিক সীমা প্রকাশ করে না)
MAX_BUTTONS = 90
TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024


# ---------------- সংরক্ষণ (রিস্টার্টের পরেও পুরোনো বোতাম কাজ করে) ----------------
def _table():
    db.execute("CREATE TABLE IF NOT EXISTS tg_store (token TEXT PRIMARY KEY, data TEXT)")


def _save(data: str) -> str:
    token = hashlib.sha256(data.encode()).hexdigest()[:20]
    _table()
    db.execute("INSERT OR REPLACE INTO tg_store (token, data) VALUES (?, ?)", (token, data))
    db.execute("DELETE FROM tg_store WHERE rowid NOT IN (SELECT rowid FROM tg_store ORDER BY rowid DESC LIMIT 2000)")
    return token


def _load(token: str):
    _table()
    row = db.execute("SELECT data FROM tg_store WHERE token=?", (token,)).fetchone()
    return row[0] if row else None


# ---------------- কিবোর্ড ----------------
def _size(button) -> int:
    extra = button.callback_data or getattr(button, "url", None) or ""
    return len((button.text or "").encode()) + len(extra.encode()) + 24


def _short(button):
    data = button.callback_data
    if data and len(data.encode()) > 64:
        return button.model_copy(update={"callback_data": "kbl:" + _save(data)})
    return button


def _is_footer(row) -> bool:
    return all(any(w in (b.callback_data or "") for w in ("cancel", "back")) or (b.text or "").startswith(("↩", "⬅", "🔙", "❌"))
               for b in row)


def split_pages(rows, max_bytes=MAX_BYTES, max_buttons=MAX_BUTTONS):
    """(পেজগুলো, ফুটার)। ফুটার (ফিরে যান/বাতিল) প্রতিটি পেজে থাকে।"""
    rows = [list(r) for r in rows if r]
    footer = [rows.pop()] if len(rows) > 1 and _is_footer(rows[-1]) else []
    room_bytes = max_bytes - sum(_size(b) for r in footer for b in r) - 200
    room_count = max_buttons - sum(len(r) for r in footer) - 3
    pages, page, used, count = [], [], 0, 0
    for row in rows:
        size = sum(_size(b) for b in row)
        if page and (used + size > room_bytes or count + len(row) > room_count):
            pages.append(page)
            page, used, count = [], 0, 0
        page.append(row)
        used += size
        count += len(row)
    pages.append(page)
    return pages, footer


def _page_markup(pages, footer, token, index):
    nav = []
    if index > 0:
        nav.append(InlineKeyboardButton(text="⬅️ আগের পাতা", callback_data=f"kbp:{token}:{index - 1}"))
    nav.append(InlineKeyboardButton(text=f"{index + 1}/{len(pages)}", callback_data="kbp:noop:0"))
    if index < len(pages) - 1:
        nav.append(InlineKeyboardButton(text="পরের পাতা ➡️", callback_data=f"kbp:{token}:{index + 1}"))
    return InlineKeyboardMarkup(inline_keyboard=[*pages[index], nav, *footer])


def fit_markup(markup, max_bytes=MAX_BYTES):
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = [[_short(b) for b in row] for row in markup.inline_keyboard]
    buttons = [b for r in rows for b in r]
    if len(buttons) <= MAX_BUTTONS and sum(map(_size, buttons)) <= max_bytes:
        return InlineKeyboardMarkup(inline_keyboard=rows)
    pages, footer = split_pages(rows, max_bytes)
    if len(pages) < 2:
        return InlineKeyboardMarkup(inline_keyboard=rows)
    dump = [[[b.model_dump(exclude_none=True) for b in r] for r in p] for p in [*pages, footer]]
    token = _save(json.dumps(dump, ensure_ascii=False))
    return _page_markup(pages, footer, token, 0)


@router.callback_query(F.data.startswith("kbp:"))
async def change_page(query: CallbackQuery):
    _, token, index = query.data.split(":")
    if token == "noop":
        return await query.answer()
    data = _load(token)
    if data is None:
        return await query.answer("মেনুটি পুরোনো হয়ে গেছে, আবার খুলুন।", show_alert=True)
    *pages, footer = [[[InlineKeyboardButton(**b) for b in r] for r in p] for p in json.loads(data)]
    await query.answer()
    await query.message.edit_reply_markup(reply_markup=_page_markup(pages, footer, token, int(index)))


class LongCallbackMiddleware(BaseMiddleware):
    """ছোট করা callback_data আসল রূপে ফেরায় (অনুমতি যাচাইয়ের আগে)।"""

    async def __call__(self, handler, event, data):
        value = getattr(event, "data", None)
        if value and value.startswith("kbl:"):
            original = _load(value[4:])
            if original is None:
                return await event.answer("বোতামটি পুরোনো হয়ে গেছে, মেনু আবার খুলুন।", show_alert=True)
            event = event.model_copy(update={"data": original})
        return await handler(event, data)


# ---------------- লেখা ----------------
def _len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def split_text(text: str, first: int = TEXT_LIMIT, rest: int = TEXT_LIMIT):
    parts, limit = [], first
    while _len(text) > limit:
        cut = limit
        while _len(text[:cut]) > limit:
            cut -= 1
        for sep in ("\n", " "):
            pos = text.rfind(sep, 0, cut)
            if pos > cut // 2:
                cut = pos + 1
                break
        parts.append(text[:cut])
        text, limit = text[cut:], rest
    return parts + [text]


def _balanced(part: str) -> bool:
    stack = []
    for close, tag in re.findall(r"<(/?)([a-zA-Z-]+)[^>]*>", part):
        if not close:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def safe_parts(method, text, first):
    """টুকরোগুলো; ভাগ করলে ফরম্যাটিং ভাঙলে None।"""
    if getattr(method, "entities", None) or getattr(method, "caption_entities", None):
        return None
    parts = split_text(text, first)
    mode = getattr(method, "parse_mode", None)
    if isinstance(mode, str) and not (mode.upper() == "HTML" and all(map(_balanced, parts))):
        return None
    return parts


class LimitMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        name = type(method).__name__
        extra, markup = [], getattr(method, "reply_markup", None)
        try:
            if name == "AnswerCallbackQuery" and method.text and _len(method.text) > 200:
                method.text = split_text(method.text, 199)[0] + "…"
            field, limit = ("text", TEXT_LIMIT) if name in ("SendMessage", "EditMessageText") else ("caption", CAPTION_LIMIT)
            value = getattr(method, field, None) if name != "AnswerCallbackQuery" else None
            if isinstance(value, str) and _len(value) > limit:
                parts = safe_parts(method, value, limit)
                if parts and getattr(method, "chat_id", None) is not None:
                    setattr(method, field, parts[0])
                    extra = parts[1:]
            if markup is not None:
                method.reply_markup = fit_markup(markup)
        except Exception:
            logging.exception("সীমা যাচাই ব্যর্থ")

        # বাকি লেখা থাকলে বোতাম যায় সবশেষ মেসেজে (নতুন মেসেজ পাঠানোর সময়)
        final_markup = None
        if extra and name.startswith("Send") and getattr(method, "reply_markup", None) is not None:
            final_markup, method.reply_markup = method.reply_markup, None

        try:
            result = await make_request(bot, method)
        except Exception as e:
            error = str(e).lower()
            if "message is not modified" in error:
                return True
            if "reply markup is too long" not in error or markup is None:
                raise
            method.reply_markup = fit_markup(markup, MAX_BYTES // 2)
            result = await make_request(bot, method)

        for i, part in enumerate(extra):
            mode = getattr(method, "parse_mode", None)
            await bot.send_message(method.chat_id, part,
                                   parse_mode=mode if isinstance(mode, str) else None,
                                   message_thread_id=getattr(method, "message_thread_id", None),
                                   reply_markup=final_markup if i == len(extra) - 1 else None)
        return result
