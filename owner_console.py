"""V20.4 — তিন ভাগে সেটিংস: 👑 Owner গোপন সেটিংস · 🛡 Admin সেটিংস · 👤 User সেটিংস।

/settings (সবার জন্য, ইনবক্সে) এখন একটি হাব খোলে; কে কী দেখবে সেটা তার স্তর অনুযায়ী:
  Owner  → Owner গোপন সেটিংস + Admin সেটিংস + User সেটিংস
  Admin  → Admin সেটিংস (Owner যা দিয়েছেন ও লক করেননি) + User সেটিংস
  User   → শুধু User সেটিংস (Owner যে ফিচার চালু রেখেছেন)

Owner গোপন সেটিংস (`oc:`, শুধু Owner) থেকে:
  • কোন কাজ/বিভাগ/সেটিং অ্যাডমিনকে দেবেন না — এক চাপে লক/খোলা (access_policy)
  • অ্যাডমিন যোগ/সরানো ও প্রতিজনের অনুমতি (আগের `ap:` এডিটর)
  • নতুন গ্রুপ/চ্যানেল যোগ, তালিকা, সরানো (আগের `tg:` ম্যানেজার)
  • সাধারণ ইউজার কোন ফিচার ব্যবহার করতে পারবে তার সুইচ
  • পেমেন্ট/SMS/ব্যাকআপ/ডেটা/AI গোপন সেটিংসে শর্টকাট

পুরোনো কমান্ড ও মেনু আগের মতোই চলে; এটি তার ওপর একটি নতুন স্তর যোগ করে।
"""
import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import access_policy as ap
import botset
from admins import ADMIN_IDS, OWNER_ONLY_SECTIONS, OWNER_ONLY_SETTING_KEYS, extra_admins, is_owner
from db import db

PRIORITY = 1  # পুরোনো /settings হ্যান্ডলারের (menu_settings, PRIORITY 5) আগে বসে
router = Router()
PRIVATE = F.chat.type == "private"  # মেসেজের জন্য
PRIVATE_CB = F.message.chat.type == "private"  # CallbackQuery-তে .chat নেই; চ্যাট থাকে message-এর ভেতরে
PAGE = 8


# ---------------------------------------------------------------- ছোট সাহায্যকারী
def _markup(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t[:60], callback_data=d) for t, d in row] for row in rows])


async def _show(query: CallbackQuery, view: tuple) -> None:
    text, rows = view
    try:
        await query.message.edit_text(text, reply_markup=_markup(rows))
    except Exception as exc:  # একই লেখা/পুরোনো মেসেজ হলে নতুন করে পাঠাই
        if "not modified" not in str(exc).lower():
            await query.message.answer(text, reply_markup=_markup(rows))


def _paginate(items: list, page: int, size: int = PAGE) -> tuple:
    pages = max(1, -(-len(items) // size))
    page = min(max(int(page), 0), pages - 1)
    return items[page * size:(page + 1) * size], page, pages


def _nav(prefix: str, page: int, pages: int) -> list:
    nav = []
    if page > 0:
        nav.append(("⬅️ আগের", f"{prefix}:{page - 1}"))
    if page < pages - 1:
        nav.append(("পরের ➡️", f"{prefix}:{page + 1}"))
    return nav


def _is_admin(uid) -> bool:
    return uid is not None and int(uid) in ADMIN_IDS


# ================================================================ হাব (/settings)
def hub_view(uid: int) -> tuple:
    rows = []
    if is_owner(uid):
        rows.append([("👑 Owner গোপন সেটিংস", "oc:home")])
    if _is_admin(uid):
        rows.append([("🛡 Admin সেটিংস", "ms:home")])
    rows.append([("👤 User সেটিংস", "us:home")])
    if is_owner(uid):
        text = ("⚙️ সেটিংস — আপনি Owner\n\n"
                "👑 Owner গোপন সেটিংস — শুধু আপনি দেখেন: কোন কাজ অ্যাডমিনকে দেবেন/দেবেন না, অ্যাডমিন, গ্রুপ-চ্যানেল, ইউজার-ফিচার।\n"
                "🛡 Admin সেটিংস — অ্যাডমিনরা যা দেখে (আপনি সবটাই দেখেন)।\n"
                "👤 User সেটিংস — সাধারণ সদস্য যা ব্যবহার করে।")
    elif _is_admin(uid):
        text = ("⚙️ সেটিংস — আপনি অ্যাডমিন\n\n"
                "🛡 Admin সেটিংস — Owner আপনাকে যে কাজ ও সেটিং দিয়েছেন শুধু সেগুলো।\n"
                "👤 User সেটিংস — আপনার নিজের ব্যক্তিগত সেটিংস।")
    else:
        text = "⚙️ আপনার সেটিংস\nশুধু নিজের অ্যাকাউন্ট, অর্ডার ও পছন্দ এখানে দেখা ও বদলানো যায়।"
    return text, rows


@router.message(Command("settings", "menu_settings"), PRIVATE)
async def open_hub(message: Message):
    try:  # মেনু-সেটিংসের লেখা-ইনপুট অপেক্ষা থাকলে বাতিল (আগের /settings যেমন করত)
        import menu_settings
        menu_settings._clear_waiting(message.from_user.id)
    except Exception:
        logging.debug("waiting state clear skipped", exc_info=True)
    uid = message.from_user.id
    if _is_admin(uid):  # অ্যাডমিন/Owner: সব এক জায়গায় — মেনু সেটিংসের হোম (ভেতরে Owner ও User বোতাম আছে)
        import menu_settings
        text, markup = menu_settings.home_view(is_owner(uid), uid)
        return await message.answer(text, reply_markup=markup)
    text, rows = hub_view(uid)
    await message.answer(text, reply_markup=_markup(rows))


@router.callback_query(F.data == "hub:home")
async def hub_click(query: CallbackQuery):
    await query.answer()
    uid = query.from_user.id
    if _is_admin(uid):
        import menu_settings
        text, markup = menu_settings.home_view(is_owner(uid), uid)
        return await _show(query, (text, [[(b.text, b.callback_data) for b in r] for r in markup.inline_keyboard]))
    await _show(query, hub_view(uid))


# ================================================================ 👑 Owner গোপন সেটিংস
def owner_home_view() -> tuple:
    s = ap.lock_summary()
    off = ap.user_features_off()
    text = ("👑 Owner গোপন সেটিংস\n"
            "এই অংশ শুধু আপনি (Owner) দেখেন; অ্যাডমিন বা ইউজার এর অস্তিত্বও দেখে না।\n\n"
            f"🔒 অ্যাডমিনের কাছ থেকে লুকানো: {len(s['sections'])}টি বিভাগ · {len(s['tasks'])}টি কাজ · {len(s['keys'])}টি সেটিং\n"
            f"👤 ইউজারের জন্য বন্ধ ফিচার: {len(off)}টি\n"
            f"🛡 সহ-অ্যাডমিন: {len(extra_admins())} জন")
    rows = [
        [("🔒 কোন কাজ অ্যাডমিনকে দেবেন না", "oc:ls")],
        [("🔑 কোন সেটিং অ্যাডমিন দেখবে না", "oc:ks")],
        [("👑 অ্যাডমিন যোগ/সরান ও প্রতিজনের অনুমতি", "ap:l:0")],
        [("👥 গ্রুপ তালিকা", "tg:l:group:0"), ("📡 চ্যানেল তালিকা", "tg:l:channel:0")],
        [("➕ নতুন গ্রুপ/চ্যানেল যোগ করুন", "tg:add")],
        [("📞 নম্বর বদলানোর অনুমতি (বিকাশ/নগদ/WhatsApp)", "oc:num")],
        [("👤 ইউজার কোন ফিচার পাবে", "oc:uf")],
        [("🤖 AI সেটিংস (কী, মডেল, বিশেষজ্ঞ)", "ms:s:ai"), ("🧪 ZIP AI সুইচ", "ms:owner")],
        [("📱 WhatsApp নম্বর", "ms:s:whatsapp")],
        [("💳 বিকাশ/নগদ", "ms:s:pay"), ("📲 অটো-পেমেন্ট SMS", "ms:s:sms")],
        [("💾 ব্যাকআপ", "ms:s:backup"), ("📊 রিপোর্ট ও ডেটা", "ms:s:data")],
        [("📋 লকের সারাংশ", "oc:sum"), ("↩️ সব লক রিসেট", "oc:rst")],
        [("⬅️ মেনু সেটিংস", "ms:home")],
    ]
    return text, rows


# ---------------------------------------------------------------- কাজ-লক
def lock_sections_view() -> tuple:
    text = ("🔒 কোন কাজ অ্যাডমিনকে দেবেন না\n"
            "বিভাগ বেছে নিন। ভেতরে প্রতিটি কাজ আলাদা লক করা যায়, বা পুরো বিভাগ লুকানো যায়।\n"
            "🔒 = শুধু Owner · 🔓 = অ্যাডমিন (আপনার দেওয়া অনুমতি থাকলে) পারবে\n"
            "(ব্যাকআপ, পেমেন্ট নম্বর, SMS, ডেটা, অ্যাডমিন ম্যানেজার, নিরাপত্তা সব সময় শুধু Owner-এর।)")
    rows = []
    for key, label in ap.lockable_sections():
        tasks = _tasks_of(key)
        locked = sum(1 for _, a in tasks if ap.is_task_locked(a[3]))
        mark = "🔒" if ap.is_section_locked(key) else "🔓"
        rows.append([(f"{mark} {label} ({locked}/{len(tasks)} কাজ লক)"[:60], f"oc:lt:{key}:0")])
    rows.append([("⬅️ Owner সেটিংস", "oc:home")])
    return text, rows


def _tasks_of(sec: str) -> list:
    import menu_manage
    return menu_manage.tasks_of(sec)


def lock_tasks_view(sec: str, page: int = 0) -> tuple:
    title = dict(botset.SECTIONS).get(sec, sec)
    tasks = _tasks_of(sec)
    shown, page, pages = _paginate(tasks, page)
    sec_locked = ap.is_section_locked(sec)
    text = (f"🔒 {title} (পেজ {page + 1}/{pages})\n"
            f"পুরো বিভাগ: {'🔒 অ্যাডমিনের কাছ থেকে লুকানো' if sec_locked else '🔓 অ্যাডমিনের জন্য খোলা'}\n"
            "চাপলে লক/খোলা উল্টে যায়।")
    rows = [[(("🔓 পুরো বিভাগ খুলুন" if sec_locked else "🔒 পুরো বিভাগ লুকান"), f"oc:sec:{sec}:{page}")]]
    for i, a in shown:
        mark = "🔒" if ap.is_task_locked(a[3]) else "🔓"
        rows.append([(f"{mark} {a[1]}"[:60], f"oc:lk:{i}:{page}")])
    nav = _nav(f"oc:lt:{sec}", page, pages)
    if nav:
        rows.append(nav)
    rows.append([("🔒 এই বিভাগের সব কাজ লক", f"oc:lall:{sec}:1"), ("🔓 সব খুলুন", f"oc:lall:{sec}:0")])
    rows.append([("⬅️ বিভাগ তালিকা", "oc:ls")])
    return text, rows


# ---------------------------------------------------------------- সেটিং-লক
def key_sections_view() -> tuple:
    text = ("🔑 কোন সেটিং অ্যাডমিন দেখবে না\n"
            "বিভাগ বেছে সেটিং লক করুন। লক করা সেটিং অ্যাডমিনের মেনুতে দেখা যায় না, বদলানোও যায় না।")
    rows = []
    for key, label in ap.lockable_sections():
        items = _setting_items(key)
        if not items:
            continue
        locked = sum(1 for it in items if ap.is_key_locked(it.key))
        rows.append([(f"{label} ({locked}/{len(items)} লক)"[:60], f"oc:kl:{key}:0")])
    rows.append([("⬅️ Owner সেটিংস", "oc:home")])
    return text, rows


def _setting_items(sec: str) -> list:
    return [s for s in botset.SETTINGS if s.section == sec]


def _base_owner_keys() -> set:
    return set(ap._BASE_KEYS or ())


def key_list_view(sec: str, page: int = 0) -> tuple:
    title = dict(botset.SECTIONS).get(sec, sec)
    items = _setting_items(sec)
    shown, page, pages = _paginate(items, page)
    text = f"🔑 {title} (পেজ {page + 1}/{pages})\n🔒 = শুধু Owner · 🔓 = অ্যাডমিন (অনুমতি থাকলে) পারবে"
    base = _base_owner_keys()
    rows = []
    for it in shown:
        if it.key in base:
            rows.append([(f"🔒 {it.label} — সব সময় Owner"[:60], "ms:noop")])
        else:
            rows.append([(f"{'🔒' if ap.is_key_locked(it.key) else '🔓'} {it.label}"[:60], f"oc:kk:{it.key}:{sec}:{page}")])
    nav = _nav(f"oc:kl:{sec}", page, pages)
    if nav:
        rows.append(nav)
    rows.append([("⬅️ বিভাগ তালিকা", "oc:ks")])
    return text, rows


# ---------------------------------------------------------------- ইউজার-ফিচার সুইচ
def user_features_view() -> tuple:
    text = ("👤 ইউজার কোন ফিচার পাবে\n✅ = সাধারণ ইউজার ব্যবহার করতে পারবে · ⛔ = বন্ধ\n"
            "বন্ধ করলে সংশ্লিষ্ট কমান্ড ও User সেটিংসের বোতাম ইউজারের কাছে কাজ করে না। Owner ও অ্যাডমিনের কিছু বদলায় না।")
    rows = [[(f"{'✅' if ap.user_feature_on(k) else '⛔'} {label}", f"oc:ufx:{k}")] for k, (label, _) in ap.USER_FEATURES.items()]
    rows.append([("✅ সব চালু", "oc:ufall:1"), ("⛔ সব বন্ধ", "oc:ufall:0")])
    rows.append([("⬅️ Owner সেটিংস", "oc:home")])
    return text, rows


# ---------------------------------------------------------------- নম্বর বদলানোর অনুমতি
def number_admins_view() -> tuple:
    rows = [[(f"🛡 অ্যাডমিন {aid}", f"oc:nu:{aid}")] for aid in extra_admins()]
    rows.append([("⬅️ Owner সেটিংস", "oc:home")])
    text = "📞 কাকে নম্বর বদলাতে দেবেন?\nআপনি সব সময় পারেন। অ্যাডমিন পারবে শুধু আপনি চালু করলে।"
    if len(rows) == 1:
        text += "\n\nএখনো কোনো সহ-অ্যাডমিন নেই।"
    return text, rows


def number_keys_view(target: int) -> tuple:
    from admins import grantable_settings, has_key_permission
    rows = [[(f"{'✅' if has_key_permission(target, s.key) else '⛔'} {s.label}", f"oc:nt:{target}:{s.key}")]
            for s in grantable_settings()]
    rows.append([("⬅️ অ্যাডমিন তালিকা", "oc:num")])
    return f"📞 অ্যাডমিন {target}\n✅ = বদলাতে পারবে · ⛔ = পারবে না (চাপলে উল্টে যাবে)", rows


# ---------------------------------------------------------------- সারাংশ
def summary_text() -> str:
    s = ap.lock_summary()
    labels = dict(botset.SECTIONS)
    lines = ["📋 লকের সারাংশ (অ্যাডমিনের কাছ থেকে লুকানো)"]
    lines.append("• বিভাগ: " + (", ".join(labels.get(x, x) for x in s["sections"]) or "কিছু না"))
    lines.append("• কাজ: " + (", ".join(s["tasks"]) or "কিছু না"))
    lines.append("• সেটিং: " + (", ".join(s["keys"]) or "কিছু না"))
    off = ap.user_features_off()
    lines.append("• ইউজারের জন্য বন্ধ: " + (", ".join(ap.USER_FEATURES[k][0] for k in ap.USER_FEATURES if k in off) or "কিছু না"))
    hard = ", ".join(labels.get(k, k) for k, _ in botset.SECTIONS if k in OWNER_ONLY_SECTIONS)
    lines.append("• সব সময় শুধু Owner: " + hard)
    return "\n".join(lines)


async def _refresh_admin_menus(bot) -> None:
    """লক বদলালে প্রতিটি অ্যাডমিনের Telegram '/' কমান্ড-মেনু নতুন নিয়মে বসে।"""
    if bot is None:
        return
    try:
        import commands
        for aid in extra_admins():
            await commands.apply_admin_scope(bot, aid)
    except Exception:
        logging.warning("অ্যাডমিন কমান্ড-মেনু হালনাগাদ করা যায়নি", exc_info=True)


@router.callback_query(F.data.startswith("oc:"))
async def owner_click(query: CallbackQuery, bot=None):
    uid = query.from_user.id
    if not is_owner(uid):
        return await query.answer("⛔ এটি শুধু Owner-এর জন্য।", show_alert=True)
    bits = query.data.split(":")
    act = bits[1] if len(bits) > 1 else ""
    try:
        if act == "home":
            await query.answer()
            return await _show(query, owner_home_view())
        if act == "ls":
            await query.answer()
            return await _show(query, lock_sections_view())
        if act == "lt":
            await query.answer()
            return await _show(query, lock_tasks_view(bits[2], int(bits[3])))
        if act == "sec":
            ok = ap.set_section_lock(bits[2], not ap.is_section_locked(bits[2]))
            await query.answer("বদলানো হয়েছে" if ok else "❌ এই বিভাগ বদলানো যায় না", show_alert=not ok)
            await _refresh_admin_menus(bot)
            return await _show(query, lock_tasks_view(bits[2], int(bits[3])))
        if act == "lk":
            from menu_settings import ACTIONS
            i, page = int(bits[2]), int(bits[3])
            sec, task = ACTIONS[i][0], ACTIONS[i][3]
            if sec not in dict(ap.lockable_sections()) or task not in {a[3] for _, a in _tasks_of(sec)}:
                return await query.answer("❌ এই কাজ বদলানো যায় না।", show_alert=True)
            ap.set_task_lock(task, not ap.is_task_locked(task))
            await query.answer("বদলানো হয়েছে")
            return await _show(query, lock_tasks_view(sec, page))
        if act == "lall":
            sec, lock = bits[2], bits[3] == "1"
            if sec not in dict(ap.lockable_sections()):
                return await query.answer("❌ এই বিভাগ বদলানো যায় না।", show_alert=True)
            for _, a in _tasks_of(sec):
                ap.set_task_lock(a[3], lock)
            await query.answer("সব কাজ লক করা হয়েছে" if lock else "সব কাজ খোলা হয়েছে")
            return await _show(query, lock_tasks_view(sec, 0))
        if act == "ks":
            await query.answer()
            return await _show(query, key_sections_view())
        if act == "kl":
            await query.answer()
            return await _show(query, key_list_view(bits[2], int(bits[3])))
        if act == "kk":
            key, sec, page = bits[2], bits[3], int(bits[4])
            if key in _base_owner_keys() or botset.BY_KEY.get(key) is None or botset.BY_KEY[key].section != sec \
                    or sec not in dict(ap.lockable_sections()):
                return await query.answer("❌ এই সেটিং বদলানো যায় না।", show_alert=True)
            ap.set_key_lock(key, not ap.is_key_locked(key))
            await query.answer("বদলানো হয়েছে")
            return await _show(query, key_list_view(sec, page))
        if act == "num":
            await query.answer()
            return await _show(query, number_admins_view())
        if act in ("nu", "nt"):
            from admins import grantable_settings, has_key_permission, set_key_permission
            target = int(bits[2])
            if target not in ADMIN_IDS or is_owner(target):
                return await query.answer("❌ এটি সহ-অ্যাডমিন নয়।", show_alert=True)
            if act == "nt":
                if bits[3] not in {s.key for s in grantable_settings()}:
                    return await query.answer("❌ ভুল অনুরোধ", show_alert=True)
                set_key_permission(target, bits[3], not has_key_permission(target, bits[3]), uid)
            await query.answer()
            return await _show(query, number_keys_view(target))
        if act == "uf":
            await query.answer()
            return await _show(query, user_features_view())
        if act == "ufx":
            ok = ap.set_user_feature(bits[2], not ap.user_feature_on(bits[2]))
            await query.answer("বদলানো হয়েছে" if ok else "❌", show_alert=not ok)
            return await _show(query, user_features_view())
        if act == "ufall":
            for k in ap.USER_FEATURES:
                ap.set_user_feature(k, bits[2] == "1")
            await query.answer("সব চালু" if bits[2] == "1" else "সব বন্ধ")
            return await _show(query, user_features_view())
        if act == "sum":
            await query.answer()
            return await query.message.answer(summary_text()[:4000])
        if act == "rst":
            await query.answer()
            return await _show(query, ("⚠️ অ্যাডমিনের জন্য করা সব লক (বিভাগ, কাজ, সেটিং) খুলে ফেলবেন? ইউজার-ফিচার ও প্রতিজনের অনুমতি বদলাবে না।",
                                       [[("↩️ হ্যাঁ, রিসেট", "oc:rsty"), ("❌ না", "oc:home")]]))
        if act == "rsty":
            ap.clear_all_locks()
            await query.answer("সব লক খুলে দেওয়া হয়েছে")
            await _refresh_admin_menus(bot)
            return await _show(query, owner_home_view())
        await query.answer()
    except (ValueError, IndexError):
        await query.answer("❌ ভুল অনুরোধ", show_alert=True)


# ---------------------------------------------------------------- টাইপ করে লক (বোতাম ছাড়াও)
@router.message(Command("owner"), PRIVATE)
async def owner_cmd(message: Message):
    if not is_owner(message.from_user.id):
        return await message.answer("⛔ এই কমান্ডটি শুধু Owner ব্যবহার করতে পারবেন।")
    text, rows = owner_home_view()
    await message.answer(text, reply_markup=_markup(rows))


@router.message(Command("ownerlock"), PRIVATE)
async def owner_lock_cmd(message: Message, command: CommandObject, bot=None):
    if not is_owner(message.from_user.id):
        return await message.answer("⛔ এই কমান্ডটি শুধু Owner ব্যবহার করতে পারবেন।")
    parts = (command.args or "").split()
    usage = ("ব্যবহার: /ownerlock section|task|key নাম on|off\n"
             "উদাহরণ:\n/ownerlock section shop on  → শপ বিভাগ অ্যাডমিন থেকে লুকানো\n"
             "/ownerlock task /shop_approve on  → শুধু এই কাজ লুকানো\n"
             "/ownerlock key react_percent off  → আবার অ্যাডমিনের জন্য খোলা")
    if len(parts) != 3 or parts[0] not in {"section", "task", "key"} or parts[2].lower() not in {"on", "off"}:
        return await message.answer(usage)
    kind, name, lock = parts[0], parts[1], parts[2].lower() == "on"
    ok = {"section": ap.set_section_lock, "task": ap.set_task_lock, "key": ap.set_key_lock}[kind](name, lock)
    if not ok:
        return await message.answer("❌ নামটি যাচাই করুন (কঠিন Owner-only বিভাগ বদলানো যায় না)।")
    await message.answer(f"✅ {kind} {name}: " + ("🔒 শুধু Owner" if lock else "🔓 অ্যাডমিনের জন্য খোলা"))
    await _refresh_admin_menus(bot)


# ================================================================ 👤 User সেটিংস
def _feature_row(uid: int):
    """[(feature, বোতামের লেখা, callback)] — যে ফিচার ইউজারকে দেখানো যাবে।"""
    items = (("profile", "us:profile"), ("orders", "us:orders"), ("points", "us:points"), ("shop", "us:shop"),
             ("support", "us:support"), ("ai", "us:ai"), ("search", "us:search"), ("faq", "us:faq"),
             ("feedback", "us:feedback"), ("referral", "us:referral"), ("language", "us:lang"), ("notify", "us:notify"))
    privileged = _is_admin(uid)
    out = []
    for feat, data in items:
        on = ap.user_feature_on(feat)
        if on or privileged:
            label = ap.USER_FEATURES[feat][0]
            out.append((feat, label if on else f"⛔ {label}", data))
    return out


def user_home_view(uid: int) -> tuple:
    feats = _feature_row(uid)
    text = "👤 User সেটিংস\nশুধু নিজের অ্যাকাউন্ট, অর্ডার ও পছন্দ এখানে দেখা ও বদলানো যায়।"
    if _is_admin(uid):
        text += "\n(⛔ চিহ্নিত ফিচার সাধারণ ইউজারদের জন্য Owner বন্ধ রেখেছেন; আপনি দেখতে পাচ্ছেন কারণ আপনি অ্যাডমিন/Owner।)"
    if not feats:
        text += "\n\nএই মুহূর্তে কোনো সুবিধা চালু নেই।"
    buttons = [(label, data) for _, label, data in feats]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if _is_admin(uid):
        rows.append([("⬅️ মেনু সেটিংস", "ms:home")])
    return text, rows


def _profile_row(uid: int):
    return db.execute("SELECT username,full_name,language,vip_level,points,total_spending,promo_enabled FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()


def profile_text(uid: int) -> str:
    row = _profile_row(uid)
    if not row:
        return f"👤 Telegram ID: {uid}\nপ্রোফাইল তথ্য এখনো তৈরি হয়নি (বটে /start দিন)।"
    return (f"👤 আমার প্রোফাইল\nনাম: {row[1] or '—'}\nUsername: @{row[0] or '—'}\nTelegram ID: {uid}\n"
            f"VIP: {row[3] or 'Regular'}\nপয়েন্ট: {row[4] or 0}")


def orders_text(uid: int) -> str:
    rows = db.execute("SELECT order_code,status,amount FROM shop_orders WHERE user_id=? ORDER BY id DESC LIMIT 15", (uid,)).fetchall()
    return "📦 আপনার অর্ডার\n" + ("\n".join(f"{r[0]} · {r[1]} · ৳{(r[2] or 0):g}" for r in rows) if rows else "এখনো কোনো অর্ডার নেই।")


def points_text(uid: int) -> str:
    row = _profile_row(uid)
    if not row:
        return "🏆 এখনো কোনো পয়েন্ট নেই। প্রথম কেনাকাটার পর পয়েন্ট জমা শুরু হবে।"
    return f"🏆 পয়েন্ট ও VIP\nVIP লেভেল: {row[3] or 'Regular'}\nপয়েন্ট: {row[4] or 0}\nমোট খরচ: ৳{(row[5] or 0):g}"


def toggle_notify(uid: int, username: str = "", full_name: str = "") -> bool:
    """প্রমোশন নোটিফিকেশন উল্টে নতুন অবস্থা (True = চালু) ফেরত দেয়।"""
    db.execute("INSERT OR IGNORE INTO shop_profiles(user_id,username,full_name,language,vip_level,promo_enabled,joined) "
               "VALUES(?,?,?,?,?,?,strftime('%s','now'))", (uid, username or "", full_name or "", "bn", "Regular", 1))
    row = db.execute("SELECT promo_enabled FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()
    new = 0 if row and row[0] else 1
    db.execute("UPDATE shop_profiles SET promo_enabled=? WHERE user_id=?", (new, uid))
    return bool(new)


HINTS = {
    "shop": "🛒 শপ ও প্রিসেট\n/max — শপ খুলুন\n/preset_search নাম — প্রিসেট খুঁজুন\n/txid — পেমেন্টের Transaction ID জমা\n/download — কেনা প্রিসেট ডাউনলোড\n/password — ZIP পাসওয়ার্ড আবার",
    "support": "🎫 সাপোর্ট\n/support — Support Ticket খুলুন\n/review — রিভিউ দিন",
    "ai": "🤖 AI Assistant\n/ask আপনার প্রশ্ন — AI উত্তর দেবে\n/regen — শেষ উত্তর আবার তৈরি",
    "search": "🔎 কন্টেন্ট খোঁজা\n/search কিওয়ার্ড — কন্টেন্ট খুঁজুন",
    "feedback": "💬 মতামত\n/feedback আপনার মতামত — সরাসরি অ্যাডমিনের কাছে যাবে।",
}


def faq_text() -> str:
    try:
        from faq import FAQ
        titles = [v.get("title", k) for k, v in FAQ.items()]
    except Exception:
        titles = []
    return "❓ FAQ ও নিয়ম\n" + ("\n".join(f"• {t}" for t in titles[:30]) if titles else "এখনো কোনো FAQ যোগ হয়নি।") + "\n\n/faq — প্রশ্নোত্তর · /rules — নিয়ম"


def _user_back() -> list:
    return [[("⬅️ User সেটিংস", "us:home")]]


@router.callback_query(F.data.startswith("us:"), PRIVATE_CB)
async def user_click(query: CallbackQuery, bot=None):
    uid = query.from_user.id
    act = query.data.split(":", 1)[1]
    if act == "home":
        await query.answer()
        return await _show(query, user_home_view(uid))
    feat = {"profile": "profile", "orders": "orders", "points": "points", "shop": "shop", "support": "support", "ai": "ai",
            "search": "search", "faq": "faq", "feedback": "feedback", "referral": "referral", "lang": "language",
            "notify": "notify"}.get(act)
    if feat is None:
        return await query.answer()
    if not ap.user_feature_on(feat) and not _is_admin(uid):
        return await query.answer("⛔ এই সুবিধাটি এখন বন্ধ আছে।", show_alert=True)
    await query.answer()
    if act == "lang":
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🇧🇩 Bangla", callback_data="ulang:bn"), InlineKeyboardButton(text="🇬🇧 English", callback_data="ulang:en")],
            [InlineKeyboardButton(text="⬅️ User সেটিংস", callback_data="us:home")]])
        return await query.message.answer("🌐 Choose your language / আপনার ভাষা বেছে নিন", reply_markup=kb)
    if act == "notify":
        on = toggle_notify(uid, query.from_user.username, getattr(query.from_user, "full_name", ""))
        text = "🔔 প্রমোশন নোটিফিকেশন " + ("চালু" if on else "বন্ধ") + " করা হয়েছে।"
    elif act == "profile":
        text = profile_text(uid)
    elif act == "orders":
        text = orders_text(uid)
    elif act == "points":
        text = points_text(uid)
    elif act == "faq":
        text = faq_text()
    elif act == "referral":
        username = ""
        try:
            username = (await bot.get_me()).username
        except Exception:
            logging.debug("get_me failed", exc_info=True)
        count = db.execute("SELECT COUNT(*) FROM shop_referrals WHERE referrer_id=?", (uid,)).fetchone()[0]
        text = ("🎁 রেফারেল\n" + (f"আপনার লিংক: https://t.me/{username}?start=ref_{uid}\n" if username else "লিংকের জন্য /referral লিখুন।\n")
                + f"আমন্ত্রণ: {count} · সফল প্রথম কেনাকাটায় ৫ পয়েন্ট।\nপ্রমোশন চালু/বন্ধ: /promotions on|off")
    else:
        text = HINTS[act]
    await query.message.answer(text, reply_markup=_markup(_user_back()))


# ================================================================ প্রতিজন অ্যাডমিনের সেটিং-অনুমতি (`ap:ss`, `ap:sk`, `ap:st`)
def admin_key_sections_view(uid: int) -> tuple:
    from admins import has_key_permission
    text = (f"🔑 অ্যাডমিন {uid} — সেটিং ধরে অনুমতি\nবিভাগ বেছে নিন; ভেতরে প্রতিটি সেটিং আলাদা চালু/বন্ধ করা যায়।\n"
            "(সবার জন্য লুকানো সেটিং আলাদাভাবে 🔑 \"কোন সেটিং অ্যাডমিন দেখবে না\" থেকে হয়।)")
    rows = []
    for key, label in ap.lockable_sections():
        items = [s for s in _setting_items(key) if s.key not in OWNER_ONLY_SETTING_KEYS]
        if items:
            on = sum(1 for s in items if has_key_permission(uid, s.key))
            rows.append([(f"{label} ({on}/{len(items)})"[:60], f"ap:sk:{uid}:{key}:0")])
    rows.append([("⬅️ অনুমতি", f"ap:v:{uid}")])
    return text, rows


def admin_key_list_view(uid: int, sec: str, page: int = 0) -> tuple:
    from admins import has_key_permission
    title = dict(botset.SECTIONS).get(sec, sec)
    items = [s for s in _setting_items(sec) if s.key not in OWNER_ONLY_SETTING_KEYS]
    shown, page, pages = _paginate(items, page)
    text = f"🔑 {title} — অ্যাডমিন {uid} (পেজ {page + 1}/{pages})\n✅ = বদলাতে পারবে · ⛔ = পারবে না (মেনুতে দেখাই যাবে না)"
    rows = [[(f"{'✅' if has_key_permission(uid, it.key) else '⛔'} {it.label}"[:60], f"ap:st:{uid}:{it.key}:{sec}:{page}")] for it in shown]
    nav = _nav(f"ap:sk:{uid}:{sec}", page, pages)
    if nav:
        rows.append(nav)
    rows.append([("⬅️ বিভাগ তালিকা", f"ap:ss:{uid}")])
    return text, rows


@router.callback_query(F.data.startswith("ap:s"))
async def admin_key_click(query: CallbackQuery):
    from admins import has_key_permission, set_key_permission
    uid = query.from_user.id
    if not is_owner(uid):
        return await query.answer("⛔ এটি শুধু Owner-এর জন্য।", show_alert=True)
    bits = query.data.split(":")
    try:
        target = int(bits[2])
        if target not in ADMIN_IDS or is_owner(target):
            return await query.answer("❌ এটি সহ-অ্যাডমিন নয়।", show_alert=True)
        if bits[1] == "ss":
            await query.answer()
            return await _show(query, admin_key_sections_view(target))
        if bits[1] == "sk":
            await query.answer()
            return await _show(query, admin_key_list_view(target, bits[3], int(bits[4])))
        if bits[1] == "st":
            key, sec, page = bits[3], bits[4], int(bits[5])
            item = botset.BY_KEY.get(key)
            if not item or item.section != sec or sec not in dict(ap.lockable_sections()) or key in OWNER_ONLY_SETTING_KEYS:
                return await query.answer("❌ এই সেটিং বদলানো যায় না।", show_alert=True)
            set_key_permission(target, key, not has_key_permission(target, key), uid)
            await query.answer("বদলানো হয়েছে")
            return await _show(query, admin_key_list_view(target, sec, page))
        await query.answer()
    except (ValueError, IndexError):
        await query.answer("❌ ভুল অনুরোধ", show_alert=True)
