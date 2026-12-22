"""সেলস সহকারী। AI উত্তর Gemini, Groq বা OpenAI-compatible provider দিয়ে হয়; key না থাকলে লোকাল উত্তর যায়।"""
import base64
import logging
import random
import time
import unicodedata
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, MessageReactionUpdated, ReactionTypeEmoji

import ai_brain
import botset
import reactions
from admins import is_admin
from ai_brain import get_ai_reply_async, get_reaction_reply
from config import config
from db import db, get_setting

PRIORITY = 95
router = Router()


def use_quota(message: Message, user_id: int | None = None) -> bool:
    """দৈনিক সীমা; anonymous group sender হলে chat/sender ID fallback।"""
    sender = getattr(message, "from_user", None)
    uid = int(user_id if user_id is not None else (sender.id if sender else message.chat.id))
    day = f"{datetime.now(config.tz):%Y-%m-%d}"
    row = db.execute("SELECT n FROM ai_usage WHERE user_id=? AND day=?", (uid, day)).fetchone()
    if row and row[0] >= config.ai_limit:
        return False
    db.execute(
        "INSERT INTO ai_usage VALUES(?,?,1) ON CONFLICT(user_id,day) DO UPDATE SET n=n+1",
        (uid, day),
    )
    return True


async def show_typing(message: Message):
    try:
        await message.bot.send_chat_action(message.chat.id, "typing")
    except Exception:
        logging.debug("typing দেখানো যায়নি", exc_info=True)


async def emoji_answer(message: Message, text: str, user_id: int):
    """ইমোজি/স্টিকারের উত্তর AI দেয়; সীমা শেষ বা AI ব্যর্থ হলে আগের মতো একটি ইমোজি।"""
    answer = ""
    if text and use_quota(message, user_id):
        await show_typing(message)
        try:
            answer = await get_ai_reply_async(message.chat.id, text, user_id)
        except Exception:
            logging.exception("ইমোজির AI উত্তর ব্যর্থ")
    if not answer or GENERIC_PREFIX in answer:
        answer = emoji_back()
    try:
        await message.reply(answer[:4000])
    except Exception:
        logging.exception("ইমোজি উত্তর ব্যর্থ")


async def reply_local(message: Message, question: str):
    try:
        await message.react([ReactionTypeEmoji(emoji="👍")])
    except TelegramAPIError as e:
        logging.warning("রিঅ্যাকশন দেওয়া যায়নি: %s", e)
    if not use_quota(message):
        return await message.reply("আজকের প্রশ্নের সীমা শেষ। আগামীকাল আবার প্রশ্ন করতে পারবেন।")
    await show_typing(message)
    try:
        answer = await get_ai_reply_async(message.chat.id, question, message.from_user.id if message.from_user else message.chat.id)
        if answer:
            await message.reply(answer[:4000])
    except Exception:
        logging.exception("Local sales assistant error")
        await message.reply("দুঃখিত, এই মুহূর্তে উত্তর দেওয়া যাচ্ছে না। পরে আবার চেষ্টা করুন।")


@router.message(Command("ask"))
async def ask(message: Message, command: CommandObject):
    if not command.args:
        return await message.reply("ব্যবহার: /ask আপনার প্রশ্ন")
    await reply_local(message, command.args)


def is_emoji_only(text: str) -> bool:
    """লেখায় শুধু ইমোজি (স্পেস/জোড়ার চিহ্নসহ), অন্তত একটি ইমোজি।"""
    seen = False
    for ch in text or "":
        cat = unicodedata.category(ch)
        if cat in ("So", "Sk"):
            seen = True
        elif not (ch.isspace() or ch in "\u200d\ufe0f\u20e3" or cat in ("Mn", "Cf", "Me")):
            return False
    return seen


def emoji_back() -> str:
    return random.choice(botset.emojis())


@router.message(F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def chat(message: Message):
    if not botset.get_bool("reply_private_on"):  # মেনুতে বন্ধ থাকলে ইনবক্সে উত্তর নয়
        return
    if botset.get_bool("emoji_reply_on") and is_emoji_only(message.text):
        return await emoji_answer(message, message.text, message.from_user.id if message.from_user else message.chat.id)
    await reply_local(message, message.text)


MEDIA_KINDS = ("photo", "video", "animation", "video_note")


def media_of(message) -> str:
    """মেসেজটি ছবি/ভিডিও/GIF হলে তার ধরন, নইলে ফাঁকা।"""
    return next((k for k in MEDIA_KINDS if getattr(message, k, None)), "")


async def look_at(message: Message, user_id: int) -> str:
    """ছবি বা স্টিকার দেখে AI ছোট উত্তর লেখে (শুধু Gemini ছবি দেখতে পারে)। না পারলে ফাঁকা।"""
    key = ai_brain._gemini_key()
    if not key or not use_quota(message, user_id):
        return ""
    photo, sticker = getattr(message, "photo", None), getattr(message, "sticker", None)
    item, mime = None, "image/jpeg"
    if photo:
        item = photo[-1]
    elif sticker and not (sticker.is_animated or sticker.is_video):
        item, mime = sticker, "image/webp"
    else:
        media = sticker or getattr(message, media_of(message) or "video", None)
        item = getattr(media, "thumbnail", None)
    if item is None:
        return ""
    try:
        await show_typing(message)
        data = (await message.bot.download(item.file_id)).read()
        language = "English" if (get_setting("ai_reply_language", "bn") or "bn") == "en" else "বাংলা"
        system = (ai_brain._admin_instruction_block()
                  + f"কেউ একটি ছবি বা স্টিকার পাঠিয়েছে। এতে যা সত্যিই দেখা যাচ্ছে তা নিয়ে {language} ভাষায় "
                    "এক-দুই লাইনে, একই মেজাজে, মানানসই ইমোজিসহ উত্তর দাও। দাম বা পণ্যের তথ্য বানাবে না।")
        parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")}},
                 {"text": message.caption or "দেখো"}]
        return await ai_brain._gemini_generate(key, system, [{"role": "user", "parts": parts}])
    except Exception:
        logging.exception("ছবি দেখে উত্তর ব্যর্থ")
        return ""


async def send_back_sticker(message: Message) -> None:
    """একই স্টিকার-প্যাক থেকে অন্য একটি স্টিকার ফেরত দেয় (একই ইমোজির থাকলে সেটি আগে)।"""
    sticker = getattr(message, "sticker", None)
    if not sticker or not getattr(sticker, "set_name", None):
        return
    try:
        pack = await message.bot.get_sticker_set(sticker.set_name)
        others = [s for s in pack.stickers if s.file_unique_id != sticker.file_unique_id]
        same = [s for s in others if s.emoji == sticker.emoji]
        if others:
            await message.answer_sticker(random.choice(same or others).file_id)
    except Exception:
        logging.warning("স্টিকার ফেরত দেওয়া যায়নি", exc_info=True)


async def media_answer(message: Message, user_id: int):
    await send_back_sticker(message)
    answer = await look_at(message, user_id)
    caption = getattr(message, "caption", None)
    if not answer and caption:  # ছবি দেখা না গেলে ক্যাপশনের লেখার উত্তর
        return await emoji_answer(message, caption, user_id)
    try:
        await message.reply((answer or emoji_back())[:4000])
    except Exception:
        logging.exception("মিডিয়ার উত্তর ব্যর্থ")


async def _customer_media(message: Message) -> bool:
    """ইনবক্সে সাধারণ সদস্যের ছবি/ভিডিও; অ্যাডমিনের আপলোড ও পেমেন্ট চলাকালীন স্ক্রিনশট ছোঁয় না।"""
    user = message.from_user
    if not user or is_admin(user.id) or (message.caption or "").startswith("/"):
        return False
    return db.execute("SELECT 1 FROM shop_payment_sessions WHERE user_id=?", (user.id,)).fetchone() is None


@router.message(F.chat.type == "private", F.photo | F.video | F.animation | F.video_note, _customer_media)
async def private_media(message: Message):
    if botset.get_bool("reply_private_on") and botset.get_bool("emoji_reply_on"):
        await reactions.react(message.bot, message.chat.id, message.message_id)
        await media_answer(message, message.from_user.id)


@router.message(F.chat.type == "private", F.sticker)
async def private_sticker(message: Message):
    if botset.get_bool("reply_private_on") and botset.get_bool("emoji_reply_on"):
        await reactions.react(message.bot, message.chat.id, message.message_id)
        await media_answer(message, message.from_user.id if message.from_user else message.chat.id)


# ---------------- গ্রুপ ও চ্যানেলের কমেন্টে সদস্যদের উত্তর ----------------
GROUPS = {"group", "supergroup"}
_last_reply: dict = {}  # (চ্যাট, ইউজার) -> সর্বশেষ উত্তরের সময়
GENERIC_PREFIX = "Lightroom preset সম্পর্কে সাহায্য করতে পারি।"  # লোকাল fallback শনাক্তের স্থিতিশীল বাক্যাংশ
_QUESTION_WORDS = (
    "কি ", "কী ", "কেন", "কিভাবে", "কীভাবে", "কত", "কোথায়", "কবে", "কখন", "কে ", "কার ", "কোন", "কয়",
    "দাম", "প্রাইস", "রেট", "লাগবে", "পাব", "যাবে", "আছে", "হবে", "পারব", "করব", "জানতে", "বলেন", "বলুন",
    "how", "what", "why", "when", "where", "which", "who", "price", "rate", "can ", "do you", "is it",
    "ki ", "kivabe", "kemon", "koto", "kothay", "keno", "ache", "lagbe", "pabo")


_FALLBACK_BN = (
    "ধন্যবাদ আপনার মেসেজের জন্য! 😊 Lightroom preset নিয়ে কিছু জানতে চাইলে লিখুন।",
    "আপনার কথাটা দেখলাম 😊 প্রিসেট বা অর্ডার নিয়ে প্রশ্ন থাকলে সরাসরি লিখে দিন।",
    "ঠিক আছে! ❤️ প্রিসেট নিয়ে কিছু জানার থাকলে আমাকে জিজ্ঞেস করুন।",
    "জি, শুনছি 🙂 কীভাবে সাহায্য করতে পারি বলুন।",
)
_FALLBACK_EN = (
    "Thanks for your message! 😊 Ask me anything about our Lightroom presets.",
    "Got it! ❤️ If you have a question about presets or orders, just write it here.",
)


def friendly_fallback(text: str) -> str:
    """এআই কাজ না করলে Settings-এ নির্বাচিত ভাষায় ছোট উত্তর দেয়।"""
    language = (get_setting("ai_reply_language", "bn") or "bn").strip().lower()
    return random.choice(_FALLBACK_EN if language == "en" else _FALLBACK_BN)


def looks_like_question(text: str) -> bool:
    t = (text or "").lower()
    return any(c in t for c in "?？؟") or any(w in t for w in _QUESTION_WORDS)


async def group_target(message: Message, bot):
    """গ্রুপ/কমেন্টে উত্তর দেওয়ার শর্ত মিললে {text, user_id}, নইলে False।"""
    user = message.from_user
    sender_chat = getattr(message, "sender_chat", None)
    # Telegram-এর "Send as Group" / anonymous admin মেসেজে from_user=None,
    # sender_chat=এই গ্রুপ হয়। আগে এগুলো অকারণে বাদ পড়ত।
    anonymous_group_sender = bool(
        user is None and sender_chat is not None
        and getattr(sender_chat, "id", None) == message.chat.id
    )
    if (not user and not anonymous_group_sender) or (user and user.is_bot) or message.is_automatic_forward:
        return False
    sticker = getattr(message, "sticker", None)
    text = (message.text or message.caption or (getattr(sticker, "emoji", "") if sticker else "") or "").strip()
    media = bool(media_of(message))
    emoji = bool(sticker) or is_emoji_only(text) or (media and not text)
    if emoji and not botset.get_bool("emoji_reply_on"):
        return False
    if text.startswith("/") or (not emoji and (len(text) < 2 or not any(ch.isalnum() for ch in text))):
        return False
    if not reactions.our_group(message.chat, "reply_on"):
        return False
    comment = reactions.is_comment(message)
    if not botset.get_bool("reply_comments_on" if comment else "reply_group_on"):
        return False
    mode = botset.get("reply_mode")
    if mode != "all" and not emoji:  # ইমোজির উত্তরে মোড লাগে না
        me = await bot.me()
        mentioned = bool(me.username and f"@{me.username.lower()}" in text.lower())
        reply_from = getattr(getattr(message.reply_to_message, "from_user", None), "id", None)
        if not (mentioned or reply_from == bot.id or (mode == "question" and looks_like_question(text))):
            return False
    gap = botset.get_int("reply_cooldown")
    key, now = (message.chat.id, user.id if user else message.chat.id), time.monotonic()
    if gap and now - _last_reply.get(key, -1e9) < gap:
        return False
    _last_reply[key] = now
    if len(_last_reply) > 5000:  # স্মৃতি ভরে না যাক
        for old in sorted(_last_reply, key=_last_reply.get)[:2500]:
            _last_reply.pop(old, None)
    return {"text": text, "user_id": user.id if user else message.chat.id, "emoji": emoji}


@router.message(F.chat.type.in_(GROUPS), F.text | F.caption | F.sticker | F.photo | F.video | F.animation | F.video_note,
                group_target)
async def group_chat(message: Message, text: str, user_id: int, emoji: bool = False):
    if getattr(message, "sticker", None) or media_of(message):
        return await media_answer(message, user_id)
    if emoji:
        return await emoji_answer(message, text, user_id)
    if not use_quota(message, user_id):  # anonymous group sender-এরও quota হবে
        return
    await show_typing(message)
    try:
        answer = await get_ai_reply_async(message.chat.id, text, user_id)  # ইতিহাস প্রতিজনের আলাদা
    except Exception:
        logging.exception("গ্রুপ উত্তর ব্যর্থ")
        answer = ""
    generic = (GENERIC_PREFIX in answer) if answer else True
    if (not answer or generic) and botset.get_bool("reply_fallback_on"):
        # এআই না পারলেও গ্রুপে চুপ নয়: ছোট, বন্ধুত্বপূর্ণ উত্তর (মেনুর "এআই না পারলেও ছোট উত্তর" দিয়ে বন্ধ করা যায়)
        answer = friendly_fallback(text)
    elif generic and botset.get("reply_mode") == "all":
        return  # পুরোনো আচরণ: ফলব্যাক বন্ধ থাকলে সাধারণ উত্তর গ্রুপে যায় না
    if answer:
        try:
            await message.reply(answer[:4000])
        except Exception:
            logging.exception("গ্রুপে রিপ্লাই পাঠানো যায়নি")


@router.message_reaction()
async def sales_reaction(event: MessageReactionUpdated, bot):
    if event.chat.type != "private" or not event.new_reaction:
        return
    reply = get_reaction_reply(event.chat.id)
    if reply:
        await bot.send_message(event.chat.id, reply)
