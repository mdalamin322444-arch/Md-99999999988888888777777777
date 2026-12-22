"""যেকোনো মেসেজ (ছবি, ভিডিও, ফাইল, পোল) চ্যানেলে এখনই বা পরে পোস্ট। অটো-ফুটারসহ।"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity,
                            InputMediaPhoto, InputMediaVideo)

from admin import admin_log
from admins import ADMIN_IDS
from config import config
from db import db, get_setting
from filters import add_footer
from footer import footer_text
from ai_brain import generate_post_caption
import post_buttons
import reactions
from upload_wizard import FIND_HELP, MAX_LINES, apply_find_edits

TEXT_LIMIT, CAPTION_LIMIT = 4096, 1024  # টেলিগ্রামের সীমা
router = Router()
_album_batches = {}  # media_group_id -> {messages, task}
_album_ready = {}    # admin uid -> staged album
_album_wait_caption = set()
_album_wait_schedule = set()
_album_wait_find = set()  # শব্দ বদলানো/মোছার লেখার অপেক্ষা
_ai_busy = set()  # AI ক্যাপশন লেখার সময় বোতাম বারবার চাপলে একবারই চলবে
router.message.filter(F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")


def _cancel_schedule_keys(table: str, row_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ বাতিল", callback_data=f"xsch:{table}:{row_id}")]])


def keyboard(button: str):
    if not button:
        return None
    name, url = button.split(" - ", 1)
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=name.strip(), url=url.strip())]])



async def _finish_album(bot: Bot, group_id: str, admin_id: int):
    """Telegram album-এর আলাদা update একত্র করে admin-কে preview ও approval দেয়।"""
    await asyncio.sleep(1.2)  # Telegram-এর একই album-এর বাকি update আসার সময়
    batch = _album_batches.pop(group_id, None)
    if not batch:
        return
    messages = sorted(batch["messages"], key=lambda m: m.message_id)
    if len(messages) < 2:
        return
    messages = messages[:10]
    items = []
    for msg in messages:
        if msg.photo:
            items.append({"type": "photo", "file_id": msg.photo[-1].file_id})
        elif msg.video:
            items.append({"type": "video", "file_id": msg.video.file_id})
    if len(items) < 2:
        return await bot.send_message(admin_id, "❌ অ্যালবামে অন্তত ২টি ছবি/ভিডিও থাকতে হবে।")
    first = messages[0]
    caption = (first.caption or "").strip()
    if not caption:
        caption = await generate_post_caption("একটি ছবি/ভিডিওর অ্যালবাম")
    _album_ready[admin_id] = {"items": items, "caption": caption, "created": time.time()}
    text = ("🖼️ **অ্যালবাম Preview**\n"
            f"মিডিয়া: {len(items)}টি\n"
            f"ক্যাপশন: {caption or '(ক্যাপশন নেই)'}\n\n"
            "গন্তব্য বেছে নিন। পোস্ট করার আগে অনুমোদন দিতে হবে।")
    keys = _album_keyboard()
    await bot.send_message(admin_id, text.replace("**", ""), reply_markup=keys)


def _album_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ ক্যাপশন লিখুন/বদলান", callback_data="alb:caption"),
         InlineKeyboardButton(text="🤖 AI ক্যাপশন", callback_data="alb:ai")],
        [InlineKeyboardButton(text="✂️ লাইন বাছাই", callback_data="alb:lines"),
         InlineKeyboardButton(text="🔤 শব্দ বদলান/মুছুন", callback_data="alb:find")],
        [InlineKeyboardButton(text="↩️ আগের লেখা ফেরান", callback_data="alb:undo")],
        [InlineKeyboardButton(text="🗑 ক্যাপশন মুছুন", callback_data="alb:clear"),
         InlineKeyboardButton(text="🕒 সময় নির্ধারণ", callback_data="alb:schedule")],
        [InlineKeyboardButton(text="শুধু গ্রুপে", callback_data="alb:publish:group"),
         InlineKeyboardButton(text="শুধু চ্যানেলে", callback_data="alb:publish:channel")],
        [InlineKeyboardButton(text="গ্রুপ + চ্যানেল", callback_data="alb:publish:both")],
        [InlineKeyboardButton(text="❌ বাতিল", callback_data="alb:cancel")]])


def _set_caption(staged, text: str):
    """ক্যাপশন বদলায় এবং আগেরটি মনে রাখে, যাতে ফেরানো যায়।"""
    staged.pop("lines", None)
    if text != staged["caption"]:
        staged["previous"], staged["caption"] = staged["caption"], text[:CAPTION_LIMIT]


def _lines_keyboard(staged):
    rows = []
    for i, line in enumerate(staged["lines"][:MAX_LINES]):
        if not line.strip():
            continue
        short = line if len(line) <= 38 else line[:37] + "…"
        mark = "✅ " if staged["keep"][i] else "❌ "
        rows.append([InlineKeyboardButton(text=mark + short, callback_data=f"alb:ln:{i}")])
    rows.append([InlineKeyboardButton(text="✔️ সম্পন্ন (✅ লাইনগুলো থাকবে)", callback_data="alb:lndone")])
    rows.append([InlineKeyboardButton(text="↩️ ফিরে যান", callback_data="alb:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _album_find_filter(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in _album_wait_find and message.text
                and not message.text.startswith("/"))


@router.message(F.text, _album_find_filter)
async def save_album_find(message: Message, bot: Bot):
    uid = message.from_user.id
    _album_wait_find.discard(uid)
    staged = _album_ready.get(uid)
    if not staged:
        return await message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    caption, report = apply_find_edits(staged["caption"], message.text)
    _set_caption(staged, caption)
    if report:
        await message.answer("\n".join(report)[:TEXT_LIMIT])
    await _show_preview(bot, uid)


def _kind_word(staged) -> str:
    items = staged["items"]
    if len(items) > 1:
        return "অ্যালবাম"
    return "ছবি" if items[0]["type"] == "photo" else "ভিডিও"


async def _show_preview(bot: Bot, uid: int):
    """একক ছবি/ভিডিও: মিডিয়ার নিচে ক্যাপশনসহ Preview দেখায়; আগের Preview থাকলে সেটিই হালনাগাদ করে।
    অ্যালবাম: আগের মতো লেখার Preview।"""
    staged = _album_ready.get(uid)
    if not staged:
        return
    keys = _album_keyboard()
    if len(staged["items"]) > 1:
        return await bot.send_message(
            uid, f"🖼️ Preview আপডেট হয়েছে\nমিডিয়া: {len(staged['items'])}টি\n"
                 f"ক্যাপশন: {staged['caption'] or '(ক্যাপশন নেই)'}", reply_markup=keys)
    if staged.get("preview_id"):
        try:
            await bot.edit_message_caption(chat_id=staged["chat_id"], message_id=staged["preview_id"],
                                           caption=staged["caption"] or "", reply_markup=keys)
            return
        except TelegramAPIError as exc:
            if "not modified" in str(exc).lower():
                return
    item = staged["items"][0]
    send = bot.send_photo if item["type"] == "photo" else bot.send_video
    sent = await send(staged["chat_id"], item["file_id"], caption=staged["caption"] or None,
                      reply_markup=keys)
    staged["preview_id"] = sent.message_id


async def _set_status(query, text: str):
    """বোতামের মেসেজ লেখা হলে লেখা, মিডিয়া হলে ক্যাপশন বদলে ফলাফল দেখায়।"""
    try:
        await query.message.edit_text(text)
    except TelegramAPIError:
        try:
            await query.message.edit_caption(caption=text[:CAPTION_LIMIT], reply_markup=None)
        except TelegramAPIError:
            await query.message.answer(text)


def _single_media_filter(message: Message) -> bool:
    """অ্যাডমিনের পাঠানো একটিমাত্র ছবি/ভিডিও। ক্যাপশনে /কমান্ড থাকলে (যেমন /preset_preview) ছোঁয় না।"""
    return bool(message.from_user and (message.photo or message.video) and not message.media_group_id
                and not (message.caption or "").lstrip().startswith("/"))


@router.message(_single_media_filter)
async def stage_single_media(message: Message, bot: Bot):
    """ছবি/ভিডিও পাঠালেই Preview আসে; ক্যাপশন নিজে লিখুন বা 🤖 চেপে AI দিয়ে লেখান।"""
    uid = message.from_user.id
    if message.video:
        item = {"type": "video", "file_id": message.video.file_id}
    else:
        item = {"type": "photo", "file_id": message.photo[-1].file_id}
    _album_wait_caption.discard(uid)
    _album_wait_schedule.discard(uid)
    _album_wait_find.discard(uid)
    _album_ready[uid] = {"items": [item], "caption": (message.caption or "").strip()[:CAPTION_LIMIT],
                         "created": time.time(), "chat_id": message.chat.id, "preview_id": None}
    await _show_preview(bot, uid)


def _album_caption_filter(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in _album_wait_caption and message.text
                and not message.text.startswith("/"))


@router.message(F.text, _album_caption_filter)
async def save_album_caption(message: Message, bot: Bot):
    _album_wait_caption.discard(message.from_user.id)
    staged = _album_ready.get(message.from_user.id)
    if not staged:
        return await message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    _set_caption(staged, message.text.strip())
    await _show_preview(bot, message.from_user.id)


def _date_keyboard():
    today = datetime.now(config.tz).date()
    row = []
    for offset, label in enumerate(("আজ", "কাল", "পরশু")):
        day = today + timedelta(days=offset)
        row.append(InlineKeyboardButton(text=f"{label} ({day:%d/%m})", callback_data=f"alb:d:{day:%Y-%m-%d}"))
    return InlineKeyboardMarkup(inline_keyboard=[row,
        [InlineKeyboardButton(text="↩️ ফিরে যান", callback_data="alb:back")]])


def _time_keyboard():
    times = (("সকাল ৯টা", "0900"), ("দুপুর ১২টা", "1200"), ("বিকাল ৪টা", "1600"),
             ("সন্ধ্যা ৬টা", "1800"), ("রাত ৮টা", "2000"), ("রাত ১০টা", "2200"))
    buttons = [InlineKeyboardButton(text=t, callback_data=f"alb:t:{v}") for t, v in times]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="📅 তারিখ বদলান", callback_data="alb:schedule")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _parse_date(text: str):
    """'২৫', '25/12' বা '2026-12-25' থেকে তারিখ; ভুল বা অতীত হলে None।"""
    parts = re.split(r"[-/. ]+", text.strip())
    today = datetime.now(config.tz).date()
    try:
        nums = [int(x) for x in parts]
        if len(nums) == 3 and nums[0] > 31:
            day = today.replace(year=nums[0], month=nums[1], day=nums[2])
        elif len(nums) == 3:
            day = today.replace(year=nums[2], month=nums[1], day=nums[0])
        elif len(nums) == 2:
            day = today.replace(month=nums[1], day=nums[0])
            if day < today:
                day = day.replace(year=day.year + 1)
        else:
            day = today.replace(day=nums[0])
    except ValueError:
        return None
    return day if day >= today else None


async def _ask_time(message, staged, day):
    staged["sched_date"] = day.isoformat()
    await message.answer(f"✅ তারিখ: {day:%d/%m/%Y}\n\n⏰ ধাপ ২/২: সময় বেছে নিন, বা লিখে পাঠান (যেমন 21:30)।",
                         reply_markup=_time_keyboard())


def _album_schedule_filter(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in _album_wait_schedule and message.text
                and not message.text.startswith("/"))


@router.message(F.text, _album_schedule_filter)
async def save_album_schedule(message: Message):
    uid = message.from_user.id
    _album_wait_schedule.discard(uid)
    staged = _album_ready.get(uid)
    if not staged:
        return await message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    text = message.text.strip()
    if "sched_date" not in staged:  # ধাপ ১: তারিখ
        day = _parse_date(text)
        if not day:
            _album_wait_schedule.add(uid)
            return await message.answer("❌ তারিখ ঠিক নয়। যেমন 25/12 লিখুন, বা বোতাম চাপুন।")
        _album_wait_schedule.add(uid)
        return await _ask_time(message, staged, day)
    await _finish_schedule(message, uid, staged, text)


async def _finish_schedule(message, uid: int, staged, clock: str):
    """ধাপ ২: সময় নিয়ে পোস্ট শিডিউল করে।"""
    try:
        when = datetime.strptime(f"{staged['sched_date']} {clock}", "%Y-%m-%d %H:%M").replace(
            tzinfo=config.tz).timestamp()
        if when <= time.time():
            raise ValueError
    except ValueError:
        _album_wait_schedule.add(uid)
        return await message.answer("❌ সময় ঠিক নয় বা পেরিয়ে গেছে। যেমন 21:30 লিখুন।")
    import botset
    group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
    group_id = group_row[0] if group_row and group_row[0] else config.group_id
    choice = botset.get("post_target")
    targets = []
    if choice in ("group", "both") and group_id:
        targets.append(group_id)
    if choice in ("channel", "both") and config.channel_id:
        targets.append(config.channel_id)
    if not targets or (choice == "both" and len(targets) != 2):
        return await message.answer("❌ নির্বাচিত পোস্টের গন্তব্য সম্পূর্ণ সেট করা নেই। /settings থেকে Group ও Channel ID দিন।")
    cur = db.execute("INSERT INTO album_queue(send_at,targets_json,items_json,caption,created_by) VALUES(?,?,?,?,?)",
                     (when, json.dumps(targets), json.dumps(staged["items"]), staged["caption"], uid))
    _album_ready.pop(uid, None)
    await message.answer(f"✅ অ্যালবাম শিডিউল হয়েছে। ID: {cur.lastrowid} · {datetime.fromtimestamp(when, config.tz):%Y-%m-%d %H:%M}",
                         reply_markup=_cancel_schedule_keys("album_queue", cur.lastrowid))


def _admin_private_album(message: Message) -> bool:
    """শুধু অ্যাডমিনের ইনবক্সের অ্যালবাম; অন্যের অ্যালবাম আটকায় না, পরের হ্যান্ডলারে (রিপ্লাই/এআই) যায়।"""
    return bool(message.chat.type == "private" and message.from_user and message.from_user.id in ADMIN_IDS)


@router.message(F.media_group_id, _admin_private_album)
async def collect_album(message: Message, bot: Bot):
    """অ্যাডমিন বটে একসঙ্গে ছবি/ভিডিও অ্যালবাম পাঠালে preview workflow শুরু হয়।"""
    group_id = str(message.media_group_id)
    batch = _album_batches.setdefault(group_id, {"messages": [], "task": None})
    batch["messages"].append(message)
    if batch["task"] is None:
        batch["task"] = asyncio.create_task(_finish_album(bot, group_id, message.from_user.id))


@router.callback_query(F.data.startswith("alb:"), F.from_user.id.in_(ADMIN_IDS))
async def album_approval(query, bot: Bot):  # অ্যালবাম + একক ছবি/ভিডিও, দুটোর Preview বোতাম
    await query.answer()
    action = query.data.split(":", 2)[1:]
    uid = query.from_user.id
    # অন্য বোতাম চাপলে আগের "লিখে পাঠান" অপেক্ষাগুলো বাতিল
    for waiting in (_album_wait_caption, _album_wait_schedule, _album_wait_find):
        waiting.discard(uid)
    if action[0] in ("lines", "ln", "lndone", "back", "find", "undo"):
        staged = _album_ready.get(uid)
        if not staged:
            return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
        if action[0] == "find":
            if not staged["caption"]:
                return await query.message.answer("আগে ক্যাপশন লিখুন বা 🤖 AI ক্যাপশন চাপুন।")
            _album_wait_find.add(uid)
            return await query.message.answer(FIND_HELP)
        if action[0] == "undo":
            if "previous" not in staged:
                return await query.message.answer("ফেরানোর মতো আগের লেখা নেই।")
            _set_caption(staged, staged["previous"])
            return await _show_preview(bot, uid)
        if action[0] == "lines":
            if not staged["caption"]:
                return await query.message.answer("আগে ক্যাপশন লিখুন বা 🤖 AI ক্যাপশন চাপুন।")
            staged["lines"] = staged["caption"].split("\n")
            staged["keep"] = [True] * len(staged["lines"])
            return await query.message.answer("যে লাইন বাদ দেবেন সেটিতে চাপুন:",
                                              reply_markup=_lines_keyboard(staged))
        if "lines" not in staged:  # পুরোনো তালিকার বোতাম
            return await query.message.answer("তালিকাটি পুরোনো। আবার ✂️ লাইন বাছাই চাপুন।")
        if action[0] == "ln":
            i = int(action[1])
            if i < len(staged["keep"]):
                staged["keep"][i] = not staged["keep"][i]
                await query.message.edit_reply_markup(reply_markup=_lines_keyboard(staged))
            return
        if action[0] == "lndone":
            kept = "\n".join(l for l, k in zip(staged["lines"], staged["keep"]) if k)
            _set_caption(staged, kept.strip())
        staged.pop("lines", None)
        try:
            await query.message.delete()
        except TelegramAPIError:
            pass
        if action[0] == "lndone":
            await _show_preview(bot, uid)
        return
    if action[0] == "cancel":
        _album_ready.pop(query.from_user.id, None)
        _album_wait_caption.discard(query.from_user.id)
        _album_wait_schedule.discard(query.from_user.id)
        return await _set_status(query, "❌ পোস্ট বাতিল করা হয়েছে।")
    if action[0] == "caption":
        staged = _album_ready.get(query.from_user.id)
        if not staged:
            return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
        _album_wait_caption.add(query.from_user.id)
        text = "✏️ নতুন ক্যাপশন লিখে পাঠান (সর্বোচ্চ ১০২৪ অক্ষর)।"
        if staged["caption"]:
            text += ("\n\nবর্তমান ক্যাপশন — ট্যাপ করে কপি করুন, কাটাকুটি করে আবার পাঠান:\n"
                     f"<code>{escape(staged['caption'])}</code>")
        return await query.message.answer(text, parse_mode="HTML")
    if action[0] == "clear":
        staged = _album_ready.get(query.from_user.id)
        if not staged:
            return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
        _set_caption(staged, "")
        _album_wait_caption.discard(query.from_user.id)
        return await _show_preview(bot, query.from_user.id)
    if action[0] == "ai":
        uid = query.from_user.id
        staged = _album_ready.get(uid)
        if not staged:
            return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
        if uid in _ai_busy:
            return
        _ai_busy.add(uid)
        wait = await query.message.answer("🤖 AI ক্যাপশন লিখছে...")
        try:
            caption = await generate_post_caption(_kind_word(staged))
        finally:
            _ai_busy.discard(uid)
            try:
                await wait.delete()
            except TelegramAPIError:
                pass
        if not caption:
            return await query.message.answer(
                "❌ AI ক্যাপশন বানাতে পারেনি (AI key/মডেল চালু আছে কিনা দেখুন)। চাইলে আবার চাপুন বা নিজে লিখুন।")
        if _album_ready.get(uid) is not staged:
            return  # এর মধ্যে পোস্ট বাতিল/বদলে গেছে
        _set_caption(staged, caption)
        _album_wait_caption.discard(uid)
        return await _show_preview(bot, uid)
    if action[0] in ("schedule", "d", "t"):
        staged = _album_ready.get(uid)
        if not staged:
            return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
        if action[0] == "schedule":
            staged.pop("sched_date", None)
            _album_wait_schedule.add(uid)
            return await query.message.answer(
                "📅 ধাপ ১/২: তারিখ বেছে নিন, বা লিখে পাঠান (যেমন 25/12)।", reply_markup=_date_keyboard())
        _album_wait_schedule.add(uid)  # বোতাম ছাড়াও লিখে দেওয়া যাবে
        if action[0] == "d":
            day = _parse_date(action[1])
            if not day:
                return await query.message.answer("❌ তারিখটি পেরিয়ে গেছে। আবার 🕒 সময় নির্ধারণ চাপুন।")
            return await _ask_time(query.message, staged, day)
        if "sched_date" not in staged:
            return await query.message.answer("আগে তারিখ দিন: 🕒 সময় নির্ধারণ চাপুন।")
        _album_wait_schedule.discard(uid)
        return await _finish_schedule(query.message, uid, staged, f"{action[1][:2]}:{action[1][2:]}")
    dest = action[1] if len(action) > 1 else ""
    staged = _album_ready.get(query.from_user.id)
    if not staged:
        return await query.message.answer("পোস্টটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    targets = []
    group = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
    group_id = (group[0] if group and group[0] else config.group_id)
    if dest in ("group", "both") and group_id:
        targets.append(("গ্রুপ", group_id))
    if dest in ("channel", "both") and config.channel_id:
        targets.append(("চ্যানেল", config.channel_id))
    if not targets:
        return await query.message.answer("❌ নির্বাচিত গন্তব্য সেট করা নেই। /settings থেকে গ্রুপ/চ্যানেল ID দিন।")
    caption = staged["caption"]
    if dest == "both" and len(targets) != 2:
        return await query.message.answer("❌ গ্রুপ ও চ্যানেল দুটোই সেট করা নেই। /settings থেকে দুটো ID দিন।")
    result = []
    for label, chat_id in targets:
        try:
            await _send_album_to(bot, chat_id, staged["items"], caption)
            result.append(f"✅ {label}")
        except Exception as exc:
            result.append(f"❌ {label}: {exc}")
    _album_ready.pop(query.from_user.id, None)
    await _set_status(query, "\n".join(result) + "\n\nঅনুমোদিত পোস্টের ফলাফল।")



async def _send_album_to(bot: Bot, chat_id, items, caption: str):
    footer = footer_text()
    final_caption = add_footer(caption, footer, CAPTION_LIMIT) if footer else caption
    footer_separate = bool(footer and final_caption is None)
    if final_caption is None:
        final_caption = caption
    if len(items) == 1:  # একক ছবি/ভিডিও (send_media_group-এ কমপক্ষে ২টি লাগে)
        item = items[0]
        send = bot.send_photo if item["type"] == "photo" else bot.send_video
        sent_one = await send(chat_id, item["file_id"], caption=final_caption or None)
        if botset_react_posts():
            await reactions.react_to_post(bot, chat_id, sent_one)
        markup = await post_buttons.markup(bot)
        if markup or footer_separate:
            await bot.send_message(chat_id, footer if footer_separate else "👇", reply_markup=markup)
        return
    media = []
    for index, item in enumerate(items):
        cap = final_caption if index == 0 and final_caption else None
        if item["type"] == "photo":
            media.append(InputMediaPhoto(media=item["file_id"], caption=cap))
        else:
            media.append(InputMediaVideo(media=item["file_id"], caption=cap))
    sent = await bot.send_media_group(chat_id=chat_id, media=media)
    for sent_item in sent:
        if botset_react_posts():
            await reactions.react_to_post(bot, chat_id, sent_item)
    markup = await post_buttons.markup(bot)
    if markup or footer_separate:
        await bot.send_message(chat_id, footer if footer_separate else "👇", reply_markup=markup)


def botset_react_posts():
    try:
        import botset
        return botset.get_bool("react_posts_on")
    except Exception:
        return False

def describe(message: Message):
    """মেসেজের ধরন, লেখা ও এন্টিটি (বোল্ড/লিংক) ফেরত দেয়, যাতে ফুটার বসানো যায়।"""
    def dump(entities):
        return json.dumps([e.model_dump(exclude_none=True) for e in entities or []])
    if message.text:
        return "text", message.text, dump(message.entities)
    if (message.photo or message.video or message.document or message.animation
            or message.audio or message.voice):
        return "media", message.caption or "", dump(message.caption_entities)
    return "plain", "", "[]"  # স্টিকার, পোল ইত্যাদিতে ক্যাপশন বসে না


def load_entities(raw: str):
    try:
        return [MessageEntity.model_validate(d) for d in json.loads(raw or "[]")] or None
    except (ValueError, TypeError):
        return None


async def send_item(bot: Bot, from_chat: int, msg_id: int, button: str, kind: str,
                    body: str, entities: str, use_footer: bool, chat=None) -> bool:
    """চ্যানেলে পাঠায়। ফুটার চাওয়া হলেও লেখা বেশি লম্বা হলে True ফেরত দেয় (ফুটার বসেনি)।"""
    if chat is None:
        import botset
        group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
        group_id = (group_row[0] if group_row and group_row[0] else config.group_id)
        target = botset.get("post_target")
        targets = []
        if target in ("group", "both") and group_id:
            targets.append(group_id)
        if target in ("channel", "both") and config.channel_id:
            targets.append(config.channel_id)
        if not targets:
            raise RuntimeError("পোস্টের গন্তব্য সেট করা নেই; /settings থেকে Group/Channel ID দিন।")
        skipped = False
        for target_chat in targets:
            skipped = await send_item(bot, from_chat, msg_id, button, kind, body, entities,
                                      use_footer, chat=target_chat) or skipped
        return skipped
    markup = await post_buttons.markup(bot, button)
    footer = footer_text() if use_footer else ""
    ents = load_entities(entities)
    if kind == "text":
        text = add_footer(body, footer, TEXT_LIMIT)
        sent = await bot.send_message(chat, text if text is not None else body,
                                      entities=ents, parse_mode=None, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return bool(footer) and text is None
    if kind == "media" and not body.strip():
        body = await generate_post_caption("ছবি বা ভিডিও")
    if kind == "media" and body.strip():
        caption = add_footer(body, footer, CAPTION_LIMIT) if footer else body[:CAPTION_LIMIT]
        if caption is not None:
            sent = await bot.copy_message(chat, from_chat, msg_id, caption=caption,
                                          caption_entities=ents if body != ("" ) else None,
                                          parse_mode=None, reply_markup=markup)
            await reactions.react_to_post(bot, chat, sent)
            return False
        sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return True
    if kind == "media" and footer:
        sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return True
    sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
    await reactions.react_to_post(bot, chat, sent)
    return False


@router.message(Command("post"), F.reply_to_message)
async def post(message: Message, command: CommandObject, bot: Bot):
    # /post [YYYY-MM-DD HH:MM [REPEAT_MINUTES]] [nofooter] [| বোতাম - https://link]
    head, _, button = (command.args or "").partition("|")
    button, tokens = button.strip(), head.split()
    use_footer = "nofooter" not in tokens
    parts = [t for t in tokens if t != "nofooter"]
    try:
        if button and not button.partition(" - ")[2].strip().startswith("https://"):
            raise ValueError
        import botset
        if len(parts) not in (0, 2, 3):
            raise ValueError
        if not parts:
            # তাৎক্ষণিক পোস্টে নির্বাচিত গন্তব্য যাচাই; শিডিউলে execution-এর সময় গন্তব্য পড়া হবে।
            group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
            group_id = group_row[0] if group_row and group_row[0] else config.group_id
            target = botset.get("post_target")
            if not ((target in ("channel", "both") and config.channel_id)
                    or (target in ("group", "both") and group_id)):
                raise ValueError
        when, every = time.time(), 0
        if parts:
            when = datetime.strptime(" ".join(parts[:2]), "%Y-%m-%d %H:%M").replace(
                tzinfo=config.tz).timestamp()
            every = int(parts[2]) if len(parts) == 3 else 0
            if when <= time.time() or every < 0:
                raise ValueError
    except ValueError:
        return await message.answer(
            "ব্যবহার: /post [2026-12-20 18:00 [1440]] [nofooter] [| বোতাম - https://link]\n"
            "/settings → Post Settings থেকে গন্তব্য নির্বাচন করুন; Group/Channel Settings-এ ID দিন।")
    source = message.reply_to_message
    kind, body, entities = describe(source)
    if not parts:
        try:
            skipped = await send_item(bot, message.chat.id, source.message_id, button, kind,
                                      body, entities, use_footer)
        except Exception as e:
            return await message.answer(f"❌ পোস্ট হয়নি: {e}")
        return await message.answer("✅ পোস্ট হয়েছে।" + (
            "\n⚠️ লেখা বেশি লম্বা, তাই ফুটার বসেনি।" if skipped else ""))
    cur = db.execute(
        "INSERT INTO queue(send_at,every_min,from_chat,msg_id,button,kind,body,entities,footer) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (when, every, message.chat.id, source.message_id, button, kind, body, entities,
         int(use_footer)))
    await message.answer(f"শিডিউল হয়েছে, আইডি {cur.lastrowid}। মূল মেসেজটি মুছবেন না।",
                         reply_markup=_cancel_schedule_keys("queue", cur.lastrowid))


@router.message(Command("queue"))
async def show_queue(message: Message):
    rows = db.execute("SELECT id,send_at,every_min,kind,footer FROM queue ORDER BY send_at LIMIT 20")
    await message.answer("\n".join(
        f"#{i} {datetime.fromtimestamp(t, config.tz):%m-%d %H:%M} /{e}m {k}"
        f"{'' if f else ' · ফুটার বন্ধ'}" for i, t, e, k, f in rows) or "খালি।")


@router.message(Command("cancel"))
async def cancel(message: Message, command: CommandObject):
    cur = db.execute("DELETE FROM queue WHERE id=?", (command.args,))
    await message.answer("বাতিল হয়েছে।" if cur.rowcount else "আইডি পাওয়া যায়নি।")


async def background(bot: Bot):
    while True:
        if get_setting("emergency_stop", "0") == "1":
            await asyncio.sleep(5)
            continue
        now = time.time()
        rows = db.execute(
            "SELECT id,send_at,every_min,from_chat,msg_id,button,kind,body,entities,footer "
            "FROM queue WHERE send_at<=?", (now,)).fetchall()
        for aid, send_at, targets_json, items_json, caption in db.execute(
                "SELECT id,send_at,targets_json,items_json,caption FROM album_queue WHERE send_at<=?", (now,)).fetchall():
            try:
                for target_chat in json.loads(targets_json):
                    await _send_album_to(bot, target_chat, json.loads(items_json), caption)
            except Exception as exc:
                logging.exception("অ্যালবাম শিডিউল #%s ব্যর্থ", aid)
                await admin_log(bot, f"অ্যালবাম শিডিউল #{aid} ব্যর্থ: {exc}")
            finally:
                db.execute("DELETE FROM album_queue WHERE id=?", (aid,))
        for pid, send_at, every, chat, msg, button, kind, body, entities, use_footer in rows:
            try:
                if await send_item(bot, chat, msg, button, kind, body, entities, use_footer):
                    await admin_log(bot, f"ℹ️ পোস্ট #{pid}: লেখা বেশি লম্বা, ফুটার বসেনি।")
            except Exception as e:
                logging.exception("পোস্ট ব্যর্থ")
                await admin_log(bot, f"পোস্ট #{pid} ব্যর্থ, বাতিল করা হলো: {e}")
                every = 0
            if every:
                send_at += every * 60 * (int((now - send_at) // (every * 60)) + 1)
                db.execute("UPDATE queue SET send_at=? WHERE id=?", (send_at, pid))
            else:
                db.execute("DELETE FROM queue WHERE id=?", (pid,))
        await asyncio.sleep(20)
