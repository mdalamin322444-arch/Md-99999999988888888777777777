"""V20.3 — Group/Channel-এর অতিরিক্ত নিয়ন্ত্রণ (পুরোনো target_manager অক্ষত)।

- /target_check   : প্রতিটি যুক্ত চ্যাটে বটের Telegram অনুমতি আসলে আছে কিনা যাচাই (চ্যানেলে Post Messages ইত্যাদি)।
- /target_preview : পোস্ট না পাঠিয়ে দেখায় কোন কোন চ্যাটে যাবে, কোনটি ধরন-নিয়মে বাদ পড়বে।
- /target_retry   : সর্বশেষ Broadcast-এর ব্যর্থ চ্যাটগুলোতে আবার পাঠায়।
"""
import json
import logging

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS
from db import db, get_setting, set_setting

router = Router()
PRIORITY = 50
ADMIN = lambda m: bool(m.from_user and m.from_user.id in ADMIN_IDS)
PRIVATE = lambda m: m.chat.type == "private"
FAILED_KEY = "last_broadcast_failed"


def save_failed(kind: str, file_id, body: str, ids: list) -> None:
    """সর্বশেষ Broadcast-এর ব্যর্থ তালিকা; সব সফল হলে আগেরটি মুছে যায়।"""
    set_setting(FAILED_KEY, json.dumps({"kind": kind, "file_id": file_id, "body": body, "ids": list(ids)},
                                       ensure_ascii=False) if ids else "")


def load_failed() -> dict:
    raw = get_setting(FAILED_KEY, "") or ""
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) and data.get("ids") else {}


def permission_report(chat_type: str, member) -> tuple:
    """(অবস্থা 'ok'|'warn'|'bad', বার্তা) — Telegram ChatMember অবজেক্ট থেকে।"""
    status = getattr(member, "status", "")
    if status not in ("administrator", "creator"):
        return "bad", "বট অ্যাডমিন নয়"
    if status == "creator":
        return "ok", "সব অনুমতি আছে"
    missing = []
    if chat_type == "channel":
        if not getattr(member, "can_post_messages", False):
            return "bad", "Post Messages অনুমতি নেই"
    else:
        if getattr(member, "can_restrict_members", None) is False:
            missing.append("Ban/Mute")
        if getattr(member, "can_delete_messages", None) is False:
            missing.append("Delete Messages")
    if missing:
        return "warn", "পোস্ট চলবে, তবে মডারেশনের অনুমতি নেই: " + ", ".join(missing)
    return "ok", "প্রয়োজনীয় অনুমতি আছে"


@router.message(Command("target_check"), ADMIN, PRIVATE)
async def target_check(message: Message, bot):
    rows = db.execute("SELECT chat_id,title,chat_type FROM managed_chats ORDER BY added_at").fetchall()
    if not rows:
        return await message.answer("এখনো কোনো গ্রুপ/চ্যানেল যুক্ত নেই।")
    icon = {"ok": "✅", "warn": "⚠️", "bad": "❌"}
    lines = []
    for cid, title, ctype in rows:
        try:
            member = await bot.get_chat_member(cid, bot.id)
            level, note = permission_report(ctype, member)
        except Exception as exc:
            level, note = "bad", f"যাচাই করা যায়নি ({type(exc).__name__})"
        lines.append(f"{icon[level]} {title} ({cid}) — {note}")
    await message.answer("🔐 বটের অনুমতি যাচাই\n" + "\n".join(lines)[:3900])


@router.message(Command("target_preview"), ADMIN, PRIVATE)
async def target_preview(message: Message, command: CommandObject):
    body = (command.args or "").strip()
    if not body:
        return await message.answer("ব্যবহার: /target_preview পোস্টের লেখা\n(কিছুই পাঠানো হয় না; শুধু দেখায় কোথায় যাবে)")
    from target_manager import _allowed_types
    rows = db.execute("SELECT chat_id,title,enabled FROM managed_chats ORDER BY added_at").fetchall()
    go, skip = [], []
    for cid, title, enabled in rows:
        if not enabled:
            skip.append(f"⏸ {title} — বন্ধ")
        elif "text" not in _allowed_types(cid):
            skip.append(f"🚫 {title} — টেক্সট অনুমোদিত নয়")
        else:
            go.append(f"✅ {title}")
    test = " (Test Mode চালু: শুধু Owner-এর কাছে যাবে)" if get_setting("test_mode", "0") == "1" else ""
    await message.answer(
        f"👁 Preview{test}\n────────\n{body[:1500]}\n────────\nযাবে ({len(go)}):\n" + ("\n".join(go) or "—")
        + f"\n\nযাবে না ({len(skip)}):\n" + ("\n".join(skip) or "—") + "\n\nপাঠাতে: /target_broadcast লেখা")


@router.message(Command("target_retry"), ADMIN, PRIVATE)
async def target_retry(message: Message, bot):
    data = load_failed()
    if not data:
        return await message.answer("আবার পাঠানোর মতো কোনো ব্যর্থ Broadcast নেই।")
    from target_manager import _activity, _send_kind
    ok, still = 0, []
    for cid in data["ids"]:
        try:
            await _send_kind(bot, cid, data["kind"], data.get("file_id"), data.get("body", ""))
            ok += 1
            _activity(cid, "broadcast_retry", "sent", data["kind"])
        except Exception as exc:
            still.append(cid)
            _activity(cid, "broadcast_retry", "failed", str(exc)[:300])
            logging.warning("Broadcast retry failed %s: %s", cid, exc)
    save_failed(data["kind"], data.get("file_id"), data.get("body", ""), still)
    await message.answer(f"🔁 Retry শেষ। সফল: {ok} · এখনো ব্যর্থ: {len(still)}"
                         + ("\n/target_check দিয়ে বটের অনুমতি দেখুন।" if still else ""))
