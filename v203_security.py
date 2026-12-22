"""V20.3 Security — (১) স্থায়ী Admin Activity Log, (২) গুরুত্বপূর্ণ সেটিং পরিবর্তনে নিরাপত্তা যাচাই।

যোগ হয়েছে (পুরোনো কিছু বদলায়নি):
- `admin_audit` টেবিল: কোন Admin/Owner কখন কোন কমান্ড বা Settings-বোতাম চালিয়েছে।
  গোপন কী/টোকেন লগে যায় না (সংবেদনশীল কমান্ডের আর্গুমেন্ট [গোপন] হয়ে সংরক্ষিত হয়)।
- `/adminlog [সংখ্যা]` — শুধু Owner।
- Sensitive কমান্ড (Admin যোগ/বাদ/অনুমতি বদল, SMS সেটআপ, ক্লাউড রিস্টোর) প্রথমবার চালালে চালু হয় না;
  বট একটি ৬ সংখ্যার কোড দেয়, ২ মিনিটের মধ্যে `/confirm কোড` দিলে তবেই কাজ হয়।
- `/security_confirm on|off` — শুধু Owner; ডিফল্ট: on।
"""
import logging
import secrets
import time
from datetime import datetime

from aiogram import BaseMiddleware, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS, is_owner
from config import config
from db import db, get_setting, set_setting

router = Router()
PRIORITY = 55

AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, user_id INTEGER NOT NULL,
    kind TEXT NOT NULL, action TEXT NOT NULL, detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit(created);
"""
db.executescript(AUDIT_SCHEMA)

# এই কমান্ডগুলোর আর্গুমেন্টে গোপন তথ্য থাকতে পারে — লগে শুধু কমান্ডের নাম যায়
REDACT_ARGS = {"smssetup", "smsstatus", "confirm", "setkey", "cloudbackup", "cloudrestore"}
# প্রথমবার চালালে নিশ্চিতকরণ কোড লাগবে (clear_all_data/restore-এর নিজস্ব নিশ্চিতকরণ আগে থেকেই আছে)
SENSITIVE_COMMANDS = {"admin_add", "admin_remove", "admin_permissions", "smssetup", "cloudrestore"}
CONFIRM_TTL = 120
AUDITED_CALLBACK_PREFIXES = ("ms:", "aag:", "wipe:", "adm:", "tg:", "ap:", "oc:")

_pending: dict = {}  # user_id -> (code, original_text, expires_at)


# ------------------------------------------------------------------ pure helpers
def record(user_id: int, kind: str, action: str, detail: str = "") -> None:
    """Admin কাজ লগ করে; লগ ব্যর্থ হলেও মূল কাজ আটকায় না।"""
    try:
        db.execute("INSERT INTO admin_audit(created,user_id,kind,action,detail) VALUES(?,?,?,?,?)",
                   (time.time(), int(user_id), kind, action[:80], (detail or "")[:200]))
    except Exception:
        logging.exception("admin_audit write failed")


def recent(limit: int = 20) -> list:
    limit = max(1, min(int(limit), 100))
    return db.execute("SELECT created,user_id,kind,action,detail FROM admin_audit ORDER BY id DESC LIMIT ?",
                      (limit,)).fetchall()


def format_rows(rows: list) -> str:
    if not rows:
        return "এখনো কোনো Admin কাজ লগ হয়নি।"
    lines = []
    for created, uid, kind, action, detail in rows:
        stamp = datetime.fromtimestamp(created, config.tz).strftime("%d-%m %H:%M")
        owner = "👑" if is_owner(uid) else "🛡"
        lines.append(f"{stamp} {owner}{uid} [{kind}] {action}" + (f" — {detail}" if detail else ""))
    return "\n".join(lines)


def confirm_enabled() -> bool:
    return (get_setting("security_confirm", "1") or "1") == "1"


def parse_command(text: str) -> tuple:
    """'/cmd@bot arg' -> ('cmd', 'arg'); কমান্ড না হলে ('', '')।"""
    text = (text or "").strip()
    if not text.startswith("/"):
        return "", ""
    head, _, args = text.partition(" ")
    return head[1:].split("@", 1)[0].lower(), args.strip()


def start_confirmation(user_id: int, original_text: str, now=None) -> str:
    code = f"{secrets.randbelow(900000) + 100000}"
    _pending[user_id] = (code, original_text, (now or time.time()) + CONFIRM_TTL)
    return code


def take_confirmation(user_id: int, code: str, now=None):
    """সঠিক ও মেয়াদের মধ্যে হলে মূল কমান্ডের লেখা ফেরত দেয় (একবারই); নইলে None।"""
    entry = _pending.get(user_id)
    if not entry:
        return None
    saved_code, text, expires = entry
    if (now or time.time()) > expires:
        _pending.pop(user_id, None)
        return None
    if not secrets.compare_digest(saved_code, (code or "").strip()):
        return None
    _pending.pop(user_id, None)
    return text


# ------------------------------------------------------------------ middleware
class AuditConfirmMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        uid = getattr(user, "id", None)
        if uid is None or uid not in ADMIN_IDS:
            return await handler(event, data)
        text = getattr(event, "text", None)
        if text:
            chat = getattr(event, "chat", None)
            if getattr(chat, "type", "private") != "private":
                return await handler(event, data)
            cmd, args = parse_command(text)
            if cmd == "confirm":
                original = take_confirmation(uid, args)
                if not original:
                    await event.answer("❌ কোড ভুল বা মেয়াদ শেষ। কমান্ডটি আবার দিয়ে নতুন কোড নিন।")
                    return None
                ocmd, oargs = parse_command(original)
                record(uid, "command", ocmd, "[গোপন]" if ocmd in REDACT_ARGS else oargs)
                replay = event.model_copy(update={"text": original, "entities": None})
                return await handler(replay, data)
            if cmd:
                if cmd in SENSITIVE_COMMANDS and confirm_enabled():
                    code = start_confirmation(uid, text)
                    record(uid, "confirm", cmd, "অপেক্ষমাণ")
                    await event.answer(
                        "⚠️ এটি গুরুত্বপূর্ণ পরিবর্তন। নিশ্চিত করতে ২ মিনিটের মধ্যে পাঠান:\n"
                        f"/confirm {code}\n(বাতিল করতে কিছু করতে হবে না।)")
                    return None
                record(uid, "command", cmd, "[গোপন]" if cmd in REDACT_ARGS else args)
        else:
            payload = getattr(event, "data", None)
            if payload and payload.startswith(AUDITED_CALLBACK_PREFIXES):
                record(uid, "button", payload[:60])
        return await handler(event, data)


# ------------------------------------------------------------------ commands
@router.message(Command("adminlog"))
async def adminlog(message: Message, command: CommandObject):
    if not is_owner(message.from_user.id if message.from_user else None) or message.chat.type != "private":
        return
    arg = (command.args or "").strip()
    limit = int(arg) if arg.isdigit() else 20
    await message.answer(("🧾 Admin Activity Log (সর্বশেষ)\n" + format_rows(recent(limit)))[:4000])


@router.message(Command("security_confirm"))
async def security_confirm(message: Message, command: CommandObject):
    if not is_owner(message.from_user.id if message.from_user else None) or message.chat.type != "private":
        return
    arg = (command.args or "").strip().lower()
    if arg not in {"on", "off"}:
        state = "চালু" if confirm_enabled() else "বন্ধ"
        return await message.answer(f"গুরুত্বপূর্ণ কমান্ডের নিশ্চিতকরণ এখন: {state}\nব্যবহার: /security_confirm on|off")
    set_setting("security_confirm", "1" if arg == "on" else "0")
    record(message.from_user.id, "setting", "security_confirm", arg)
    await message.answer("✅ নিশ্চিতকরণ " + ("চালু" if arg == "on" else "বন্ধ") + " হয়েছে।")
