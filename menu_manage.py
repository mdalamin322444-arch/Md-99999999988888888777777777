"""V20.3 — বোতাম-ভিত্তিক ম্যানেজার (পুরোনো কমান্ড অক্ষত):

1) গ্রুপ/চ্যানেল ম্যানেজার (`tg:`): গ্রুপ ও চ্যানেল আলাদা তালিকা, প্রতি পেজে ৫টি, সংখ্যার কোনো সীমা নেই।
   প্রতিটির আলাদা পেজে: চালু/বন্ধ, Promo/Reply/Reaction/Moderation, পোস্টের ধরন, কার্যক্রম রিপোর্ট, মুছুন (নিশ্চিতকরণসহ)।
2) অ্যাডমিন Permission এডিটর (`ap:`, শুধু Owner): প্রতিটি সহ-অ্যাডমিনের জন্য বিভাগ ধরে চালু/বন্ধ, সব চালু/সব বন্ধ, ডিফল্টে ফেরানো।
"""
import logging
import time
from datetime import datetime

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

import botset
from admins import (ADMIN_IDS, OWNER_ONLY_SECTIONS, VALID_SECTIONS, extra_admins, has_section_permission,
                    has_task_permission, is_owner, remove_admin, set_section_permission, set_task_permission)
from db import db

PRIORITY = 6
db.executescript("""CREATE TABLE IF NOT EXISTS removed_chats(
    chat_id INTEGER PRIMARY KEY, title TEXT, username TEXT DEFAULT '', chat_type TEXT, invite_link TEXT DEFAULT '', removed REAL);""")
router = Router()
ADMIN = F.from_user.id.in_(ADMIN_IDS)
PAGE_SIZE = 5
FLAGS = (("promo_on", "Promo"), ("reply_on", "Reply"), ("reaction_on", "Reaction"), ("moderation_on", "Moderation"))
POST_TYPES = (("text", "টেক্সট"), ("photo", "ছবি"), ("video", "ভিডিও"), ("document", "ফাইল"), ("audio", "অডিও"), ("animation", "GIF"))


# ------------------------------------------------------------------ pure helpers (rows = [[(text, data), ...], ...])
def paginate(items: list, page: int, size: int = PAGE_SIZE) -> tuple:
    pages = max(1, -(-len(items) // size))
    page = min(max(int(page), 0), pages - 1)
    return items[page * size:(page + 1) * size], page, pages


def kind_of(chat_type: str) -> str:
    return "channel" if chat_type == "channel" else "group"


def _chats(kind: str) -> list:
    rows = db.execute("SELECT chat_id,title,chat_type,enabled FROM managed_chats ORDER BY added_at DESC").fetchall()
    return [r for r in rows if kind_of(r[2]) == kind]


def list_view(kind: str, page: int = 0) -> tuple:
    kind = "channel" if kind == "channel" else "group"
    title = "📡 চ্যানেল" if kind == "channel" else "👥 গ্রুপ"
    chats = _chats(kind)
    shown, page, pages = paginate(chats, page)
    text = f"{title} ম্যানেজার — মোট {len(chats)}টি (পেজ {page + 1}/{pages})\nকোনো একটি চেপে তার আলাদা সেটিং খুলুন।"
    if not chats:
        text += "\n\nএখনো কিছু যোগ করা হয়নি। নিচের ➕ বোতামে চেপে যোগ করুন।"
    rows = [[(f"{'✅' if en else '⛔'} {t or cid}"[:40], f"tg:v:{cid}")] for cid, t, _, en in shown]
    nav = []
    if page > 0:
        nav.append(("⬅️ আগের ৫টি", f"tg:l:{kind}:{page - 1}"))
    if page < pages - 1:
        nav.append(("পরের ৫টি ➡️", f"tg:l:{kind}:{page + 1}"))
    if nav:
        rows.append(nav)
    other = "channel" if kind == "group" else "group"
    rows.append([("➕ যোগ করুন", "tg:add"), ("📡 চ্যানেল তালিকা" if other == "channel" else "👥 গ্রুপ তালিকা", f"tg:l:{other}:0")])
    rows.append([("♻️ সদ্য সরানো (আবার যোগ)", "tg:rm:0")])
    rows.append([("⬅️ মেনু সেটিংস", "ms:s:targets")])
    return text, rows


def detail_view(cid: int) -> tuple:
    row = db.execute("SELECT chat_id,title,chat_type,username,enabled,promo_on,reply_on,reaction_on,moderation_on,post_types "
                     "FROM managed_chats WHERE chat_id=?", (int(cid),)).fetchone()
    if not row:
        return "❌ এই চ্যাট আর তালিকায় নেই।", [[("⬅️ তালিকা", "tg:l:group:0")]]
    cid, title, ctype, username, enabled, *flags, post_types = row
    kind = kind_of(ctype)
    allowed = {x for x in (post_types or "text,photo,video,document").split(",") if x}
    text = (f"{'📡' if kind == 'channel' else '👥'} {title}\nID: {cid}" + (f" · @{username}" if username else "")
            + f"\nঅবস্থা: {'✅ চালু' if enabled else '⛔ বন্ধ'}\nচাপ দিলে বদলায়:")
    rows = [[(f"{'✅ চালু' if enabled else '⛔ বন্ধ'} — চাপলে উল্টে যাবে", f"tg:e:{cid}")]]
    flag_btns = [(f"{'✅' if v else '⛔'} {label}", f"tg:f:{cid}:{col}") for (col, label), v in zip(FLAGS, flags)]
    rows += [flag_btns[:2], flag_btns[2:]]
    type_btns = [(f"{'✅' if code in allowed else '⛔'} {label}", f"tg:p:{cid}:{code}") for code, label in POST_TYPES]
    rows += [type_btns[i:i + 3] for i in range(0, len(type_btns), 3)]
    rows.append([("📊 কার্যক্রম রিপোর্ট", f"tg:a:{cid}"), ("🗑 মুছুন", f"tg:d:{cid}")])
    rows.append([("⬅️ তালিকা", f"tg:l:{kind}:0")])
    return text, rows


def toggle_enabled(cid: int) -> None:
    db.execute("UPDATE managed_chats SET enabled=1-enabled WHERE chat_id=?", (int(cid),))
    _log(cid, "toggle_enabled")


def toggle_flag(cid: int, col: str) -> bool:
    if col not in {c for c, _ in FLAGS}:
        return False
    return bool(db.execute(f"UPDATE managed_chats SET {col}=1-{col} WHERE chat_id=?", (int(cid),)).rowcount)


def toggle_post_type(cid: int, code: str) -> bool:
    """ধরন চালু/বন্ধ; অন্তত একটি ধরন চালু রাখতে হয় (নইলে false)।"""
    if code not in {c for c, _ in POST_TYPES}:
        return False
    row = db.execute("SELECT post_types FROM managed_chats WHERE chat_id=?", (int(cid),)).fetchone()
    if not row:
        return False
    current = {x for x in (row[0] or "text,photo,video,document").split(",") if x}
    current = current - {code} if code in current else current | {code}
    if not current:
        return False
    db.execute("UPDATE managed_chats SET post_types=? WHERE chat_id=?", (",".join(sorted(current)), int(cid)))
    _log(cid, "post_types", ",".join(sorted(current)))
    return True


def activity_text(cid: int, limit: int = 8) -> str:
    rows = db.execute("SELECT action,status,details,created FROM target_activity WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                      (int(cid), limit)).fetchall()
    if not rows:
        return "এখনো কোনো কার্যক্রম নেই।"
    return "\n".join(f"{datetime.fromtimestamp(t).strftime('%d-%m %H:%M')} · {a} · {s}" + (f" · {d[:50]}" if d else "")
                     for a, s, d, t in rows)


def delete_chat(cid: int) -> bool:
    row = db.execute("SELECT chat_id,title,username,chat_type,invite_link FROM managed_chats WHERE chat_id=?", (int(cid),)).fetchone()
    ok = bool(db.execute("DELETE FROM managed_chats WHERE chat_id=?", (int(cid),)).rowcount)
    if ok:
        if row:  # আবার ফিরিয়ে আনার জন্য কপি রাখা হয়
            db.execute("INSERT OR REPLACE INTO removed_chats(chat_id,title,username,chat_type,invite_link,removed) VALUES(?,?,?,?,?,?)",
                       (*row, time.time()))
        _log(cid, "remove")
    return ok


def removed_view(page: int = 0) -> tuple:
    rows = db.execute("SELECT chat_id,title,chat_type FROM removed_chats ORDER BY removed DESC").fetchall()
    shown, page, pages = paginate(rows, page)
    text = f"♻️ সদ্য সরানো গ্রুপ/চ্যানেল — {len(rows)}টি (পেজ {page + 1}/{pages})\nচাপলে আবার তালিকায় ফিরে আসবে (আগের শিডিউল ফিরবে না)।"
    if not rows:
        text += "\n\nকিছু সরানো নেই।"
    btns = [[(f"♻️ {'📡' if kind_of(ct) == 'channel' else '👥'} {t or cid}"[:40], f"tg:rs:{cid}")] for cid, t, ct in shown]
    nav = []
    if page > 0:
        nav.append(("⬅️ আগের ৫টি", f"tg:rm:{page - 1}"))
    if page < pages - 1:
        nav.append(("পরের ৫টি ➡️", f"tg:rm:{page + 1}"))
    if nav:
        btns.append(nav)
    btns.append([("⬅️ গ্রুপ তালিকা", "tg:l:group:0"), ("📡 চ্যানেল তালিকা", "tg:l:channel:0")])
    return text, btns


def restore_chat(cid: int) -> bool:
    row = db.execute("SELECT chat_id,title,username,chat_type,invite_link FROM removed_chats WHERE chat_id=?", (int(cid),)).fetchone()
    if not row:
        return False
    db.execute("INSERT OR IGNORE INTO managed_chats(chat_id,title,username,chat_type,invite_link,added_at) VALUES(?,?,?,?,?,?)",
               (*row, time.time()))
    db.execute("DELETE FROM removed_chats WHERE chat_id=?", (int(cid),))
    _log(cid, "restore")
    return True


def _log(cid: int, action: str, details: str = "") -> None:
    try:
        db.execute("INSERT INTO target_activity(chat_id,action,status,details,created) VALUES(?,?,?,?,?)",
                   (int(cid), action, "ok", details[:500], time.time()))
    except Exception:
        logging.exception("target activity log")


# ---- Admin permission editor
def editable_sections() -> list:
    return [(k, label) for k, label in botset.SECTIONS if k in VALID_SECTIONS and k not in OWNER_ONLY_SECTIONS]


def admins_view(page: int = 0) -> tuple:
    admins = extra_admins()
    shown, page, pages = paginate(admins, page)
    text = f"🔐 অ্যাডমিনের অনুমতি — সহ-অ্যাডমিন {len(admins)} জন (পেজ {page + 1}/{pages})\nকাউকে চেপে বিভাগ ধরে অনুমতি দিন/কাটুন।"
    if not admins:
        text += "\n\nএখনো কোনো সহ-অ্যাডমিন নেই। আগে অ্যাডমিন যোগ করুন।"
    rows = [[(f"🛡 {uid}", f"ap:v:{uid}")] for uid in shown]
    nav = []
    if page > 0:
        nav.append(("⬅️ আগের ৫টি", f"ap:l:{page - 1}"))
    if page < pages - 1:
        nav.append(("পরের ৫টি ➡️", f"ap:l:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([("➕ নতুন অ্যাডমিন যোগ", "ap:add")])
    rows.append([("⬅️ মেনু সেটিংস", "ms:s:admins")])
    return text, rows


def permissions_view(uid: int) -> tuple:
    secs = editable_sections()
    text = (f"🛡 অ্যাডমিন {uid}-এর অনুমতি\n✅ = ব্যবহার করতে পারবে · ⛔ = পারবে না\n"
            "(ব্যাকআপ, পেমেন্ট নম্বর, SMS, ডেটা, অ্যাডমিন ম্যানেজার, নিরাপত্তা সব সময় শুধু Owner-এর।)")
    btns = [(f"{'✅' if has_section_permission(uid, k) else '⛔'} {label}", f"ap:t:{uid}:{k}") for k, label in secs]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    rows.append([("🧩 কাজ ধরে অনুমতি", f"ap:ks:{uid}"), ("🔑 সেটিং ধরে অনুমতি", f"ap:ss:{uid}")])
    rows.append([("✅ সব চালু", f"ap:all:{uid}:1"), ("⛔ সব বন্ধ", f"ap:all:{uid}:0")])
    rows.append([("↩️ ডিফল্টে ফেরান", f"ap:r:{uid}"), ("🗑 অ্যাডমিন সরান", f"ap:x:{uid}")])
    rows.append([("⬅️ অ্যাডমিন তালিকা", "ap:l:0")])
    return text, rows


TASK_PAGE = 8


def tasks_of(sec: str) -> list:
    """বিভাগের কাজ [(ACTIONS-ইনডেক্স, action)] — শুধু যা সহ-অ্যাডমিনকে দেওয়া যায় (Owner-only কমান্ড বাদ, একই কাজ একবার)।"""
    from menu_settings import ACTIONS
    from permissions import OWNER_ONLY_COMMANDS
    seen, out = set(), []
    for i, a in enumerate(ACTIONS):
        if a[0] != sec or a[2] not in ("cmd", "ask", "cb") or not a[3] or a[3] in seen:
            continue
        if a[3].startswith("/") and a[3][1:] in OWNER_ONLY_COMMANDS:
            continue
        seen.add(a[3])
        out.append((i, a))
    return out


def task_sections_view(uid: int) -> tuple:
    text = (f"🧩 অ্যাডমিন {uid} — কাজ ধরে অনুমতি\nবিভাগ বেছে নিন; ভেতরে প্রতিটি কাজ আলাদা চালু/বন্ধ করতে পারবেন।\n"
            "(বিভাগ নিজে বন্ধ থাকলে ভেতরের কাজও চলে না।)")
    btns = []
    for k, label in editable_sections():
        n = len(tasks_of(k))
        if n:
            off = sum(1 for _, a in tasks_of(k) if not has_task_permission(uid, a[3]))
            btns.append((f"{'✅' if has_section_permission(uid, k) else '⛔'} {label} ({n - off}/{n})"[:48], f"ap:k:{uid}:{k}:0"))
    rows = [[b] for b in btns]
    rows.append([("⬅️ অনুমতি", f"ap:v:{uid}")])
    return text, rows


def tasks_view(uid: int, sec: str, page: int = 0) -> tuple:
    tasks = tasks_of(sec)
    shown, page, pages = paginate(tasks, page, TASK_PAGE)
    title = dict(botset.SECTIONS).get(sec, sec)
    text = (f"🧩 {title} — অ্যাডমিন {uid} (পেজ {page + 1}/{pages})\n✅ = করতে পারবে · ⛔ = পারবে না\nচাপলে উল্টে যায়।")
    rows = [[(f"{'✅' if has_task_permission(uid, a[3]) else '⛔'} {a[1]}"[:48], f"ap:kt:{uid}:{i}:{page}")] for i, a in shown]
    nav = []
    if page > 0:
        nav.append(("⬅️ আগের", f"ap:k:{uid}:{sec}:{page - 1}"))
    if page < pages - 1:
        nav.append(("পরের ➡️", f"ap:k:{uid}:{sec}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([("✅ বিভাগের সব কাজ চালু", f"ap:kall:{uid}:{sec}:1"), ("⛔ সব বন্ধ", f"ap:kall:{uid}:{sec}:0")])
    rows.append([("⬅️ বিভাগ তালিকা", f"ap:ks:{uid}")])
    return text, rows


def _markup(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


async def _show(query: CallbackQuery, view: tuple) -> None:
    text, rows = view
    try:
        await query.message.edit_text(text, reply_markup=_markup(rows))
    except Exception as exc:  # একই লেখা/পুরোনো মেসেজ হলে নতুন করে পাঠাই
        if "not modified" not in str(exc).lower():
            await query.message.answer(text, reply_markup=_markup(rows))


# ------------------------------------------------------------------ handlers
@router.callback_query(F.data.startswith("tg:"), ADMIN)
async def targets_click(query: CallbackQuery):
    uid = query.from_user.id
    if not has_section_permission(uid, "targets"):
        return await query.answer("⛔ এই বিভাগের অনুমতি আপনার নেই।", show_alert=True)
    bits = query.data.split(":")
    act = bits[1] if len(bits) > 1 else ""
    try:
        if act == "l":
            await query.answer()
            return await _show(query, list_view(bits[2], int(bits[3])))
        if act == "add":
            await query.answer()
            import menu_settings
            idx = next((i for i, a in enumerate(menu_settings.ACTIONS) if a[3] == "/target_add"), None)
            return await query.message.answer("➕ যোগ করতে পাবলিক @username বা https://t.me/... লিংক পাঠান।",
                                              reply_markup=_markup([[("➕ লিংক দিয়ে যোগ করুন", f"ms:x:{idx}")]]) if idx is not None else None)
        if act == "rm":
            await query.answer()
            return await _show(query, removed_view(int(bits[2])))
        cid = int(bits[2])
        if act == "rs":
            ok = restore_chat(cid)
            await query.answer("আবার যোগ হয়েছে" if ok else "❌ পাওয়া যায়নি", show_alert=not ok)
            return await _show(query, detail_view(cid) if ok else removed_view(0))
        if act == "v":
            await query.answer()
        elif act == "e":
            toggle_enabled(cid); await query.answer("বদলানো হয়েছে")
        elif act == "f":
            ok = toggle_flag(cid, bits[3]); await query.answer("বদলানো হয়েছে" if ok else "❌", show_alert=not ok)
        elif act == "p":
            ok = toggle_post_type(cid, bits[3])
            await query.answer("বদলানো হয়েছে" if ok else "অন্তত একটি ধরন চালু রাখতে হবে।", show_alert=not ok)
        elif act == "a":
            await query.answer()
            return await query.message.answer("📊 কার্যক্রম (সর্বশেষ ৮টি)\n" + activity_text(cid))
        elif act == "d":
            await query.answer()
            return await _show(query, ("⚠️ নিশ্চিত যে এটি তালিকা থেকে মুছবেন? (শিডিউলগুলো আর পাঠানো হবে না)",
                                       [[("🗑 হ্যাঁ, মুছুন", f"tg:dy:{cid}"), ("❌ না", f"tg:v:{cid}")]]))
        elif act == "dy":
            gone = delete_chat(cid)
            await query.answer("মুছে ফেলা হয়েছে" if gone else "❌ আগেই মুছে গেছে")
            return await _show(query, list_view("group", 0))
        await _show(query, detail_view(cid))
    except (ValueError, IndexError):
        await query.answer("❌ ভুল অনুরোধ", show_alert=True)


@router.callback_query(F.data.startswith("ap:"), ADMIN)
async def permissions_click(query: CallbackQuery):
    uid = query.from_user.id
    if not is_owner(uid):
        return await query.answer("⛔ এটি শুধু Owner-এর জন্য।", show_alert=True)
    bits = query.data.split(":")
    act = bits[1] if len(bits) > 1 else ""
    try:
        if act == "l":
            await query.answer()
            return await _show(query, admins_view(int(bits[2])))
        if act == "add":
            await query.answer()
            import menu_settings
            idx = next((i for i, a in enumerate(menu_settings.ACTIONS) if a[3] == "/admin_add"), None)
            return await query.message.answer("➕ নতুন অ্যাডমিন যোগ করতে নিচের বোতামে চেপে তাঁর Telegram ইউজার আইডি পাঠান (তিনি বটে /myid লিখলে আইডি পাবেন)। যোগ হওয়ার সাথে সাথে ডিফল্ট অনুমতি পাবেন; পরে এখান থেকেই বদলাতে পারবেন।",
                                              reply_markup=_markup([[("➕ আইডি দিয়ে যোগ করুন", f"ms:x:{idx}")]]) if idx is not None else None)
        target = int(bits[2])
        if target not in ADMIN_IDS or is_owner(target):
            return await query.answer("❌ এটি সহ-অ্যাডমিন নয়।", show_alert=True)
        if act == "v":
            await query.answer()
        elif act == "t":
            sec = bits[3]
            if sec not in dict(editable_sections()):
                return await query.answer("❌ এই বিভাগ বদলানো যায় না।", show_alert=True)
            set_section_permission(target, sec, not has_section_permission(target, sec), uid)
            await query.answer("বদলানো হয়েছে")
        elif act == "all":
            for k, _ in editable_sections():
                set_section_permission(target, k, bits[3] == "1", uid)
            await query.answer("সব চালু করা হয়েছে" if bits[3] == "1" else "সব বন্ধ করা হয়েছে")
        elif act == "ks":
            await query.answer()
            return await _show(query, task_sections_view(target))
        elif act == "k":
            await query.answer()
            sec = bits[3]
            if sec not in dict(editable_sections()):
                return await query.answer("❌ এই বিভাগ বদলানো যায় না।", show_alert=True)
            return await _show(query, tasks_view(target, sec, int(bits[4])))
        elif act == "kt":
            from menu_settings import ACTIONS
            sec_i = int(bits[3])
            task = ACTIONS[sec_i][3]
            sec = ACTIONS[sec_i][0]
            if sec not in dict(editable_sections()) or task not in {a[3] for _, a in tasks_of(sec)}:
                return await query.answer("❌ এই কাজ বদলানো যায় না।", show_alert=True)
            set_task_permission(target, task, not has_task_permission(target, task), uid)
            await query.answer("বদলানো হয়েছে")
            return await _show(query, tasks_view(target, sec, int(bits[4])))
        elif act == "kall":
            sec = bits[3]
            if sec not in dict(editable_sections()):
                return await query.answer("❌ এই বিভাগ বদলানো যায় না।", show_alert=True)
            for _, a in tasks_of(sec):
                set_task_permission(target, a[3], bits[4] == "1", uid)
            await query.answer("বদলানো হয়েছে")
            return await _show(query, tasks_view(target, sec, 0))
        elif act == "r":
            db.execute("DELETE FROM admin_permissions WHERE user_id=?", (target,))
            await query.answer("ডিফল্টে ফেরানো হয়েছে")
        elif act == "x":
            await query.answer()
            return await _show(query, (f"⚠️ অ্যাডমিন {target}-কে সরাবেন? তাঁর সব অনুমতি মুছে যাবে; পরে আবার যোগ করা যাবে।",
                                       [[("🗑 হ্যাঁ, সরান", f"ap:xy:{target}"), ("❌ না", f"ap:v:{target}")]]))
        elif act == "xy":
            gone = remove_admin(target)
            await query.answer("অ্যাডমিন সরানো হয়েছে" if gone else "❌ সরানো যায়নি", show_alert=not gone)
            return await _show(query, admins_view(0))
        await _show(query, permissions_view(target))
    except (ValueError, IndexError):
        await query.answer("❌ ভুল অনুরোধ", show_alert=True)
