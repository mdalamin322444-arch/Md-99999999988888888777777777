"""V20.4 — তিন স্তরের অ্যাক্সেস নীতি (Owner / Admin / User)।

এই ফাইলে aiogram লাগে না; শুধু ডাটাবেস। তাই সহজে টেস্ট হয়।

তিনটি স্তর:
  👑 Owner  — সব পারে। "Owner গোপন সেটিংস" থেকে ঠিক করে কোন কাজ/বিভাগ/সেটিং অ্যাডমিনের কাছ থেকে লুকানো থাকবে।
  🛡 Admin  — শুধু সেটাই দেখে ও করে যা (১) Owner লক করেননি এবং (২) Owner তাকে দিয়েছেন (আগের ap: অনুমতি)।
  👤 User   — সাধারণ সদস্য; Owner চাইলে প্রতিটি ইউজার-ফিচার আলাদা বন্ধ করতে পারেন।

লক তিন ধরনের (সব ডাটাবেসের settings টেবিলে, তাই /backup ও /restore-এ ঢোকে):
  • বিভাগ-লক  : পুরো বিভাগ (যেমন "shop") সব অ্যাডমিনের কাছ থেকে লুকানো
  • কাজ-লক    : একটি নির্দিষ্ট কাজ/বোতাম (যেমন "/shop_approve") সব অ্যাডমিনের কাছ থেকে লুকানো
  • সেটিং-লক  : একটি নির্দিষ্ট সেটিং (যেমন "react_percent") সব অ্যাডমিনের কাছ থেকে লুকানো
লক করলে Owner-এর কিছুই বদলায় না। পুরোনো per-admin অনুমতি (admin_permissions) অক্ষত থাকে।
"""
from db import get_json, set_json

SECTION_LOCK_KEY = "owner_locked_sections"
TASK_LOCK_KEY = "owner_locked_tasks"
KEY_LOCK_KEY = "owner_locked_keys"
USER_OFF_KEY = "user_features_off"

# কখনো অ্যাডমিনকে দেওয়া যায় না (আগের নিয়মই; admins.OWNER_ONLY_SECTIONS-এর অনুলিপি নয়, সেখান থেকে পড়া হয়)
_cache: dict = {}


def _load(key: str) -> set:
    if key not in _cache:
        raw = get_json(key, [])
        _cache[key] = {str(x) for x in raw} if isinstance(raw, list) else set()
    return _cache[key]


def _save(key: str, values: set) -> None:
    _cache[key] = set(values)
    set_json(key, sorted(values))


def reload() -> None:
    """ডাটাবেস বদলে গেলে (restore) ক্যাশ খালি করে।"""
    _cache.clear()


def locked_sections() -> set:
    return set(_load(SECTION_LOCK_KEY))


def locked_tasks() -> set:
    return set(_load(TASK_LOCK_KEY))


def locked_keys() -> set:
    return set(_load(KEY_LOCK_KEY))


def is_section_locked(section: str) -> bool:
    return section in _load(SECTION_LOCK_KEY)


def is_task_locked(task: str) -> bool:
    return bool(task) and task in _load(TASK_LOCK_KEY)


def is_key_locked(key: str) -> bool:
    return key in _load(KEY_LOCK_KEY)


# ---------------------------------------------------------------- লক বদলানো (শুধু Owner; ডাকার আগে Owner যাচাই করুন)
def lockable_sections() -> list:
    """Owner অ্যাডমিনের কাছ থেকে লুকাতে পারেন এমন বিভাগ (কঠিন Owner-only বিভাগ আগে থেকেই বন্ধ, তাই বাদ)।"""
    import botset
    from admins import OWNER_ONLY_SECTIONS, VALID_SECTIONS
    return [(k, label) for k, label in botset.SECTIONS if k in VALID_SECTIONS and k not in OWNER_ONLY_SECTIONS]


def set_section_lock(section: str, locked: bool) -> bool:
    if section not in dict(lockable_sections()):
        return False
    cur = locked_sections()
    cur.add(section) if locked else cur.discard(section)
    _save(SECTION_LOCK_KEY, cur)
    return True


def set_task_lock(task: str, locked: bool) -> bool:
    if not task or len(task) > 80:
        return False
    cur = locked_tasks()
    cur.add(task) if locked else cur.discard(task)
    _save(TASK_LOCK_KEY, cur)
    return True


def set_key_lock(key: str, locked: bool) -> bool:
    import botset
    if key not in botset.BY_KEY:
        return False
    cur = locked_keys()
    cur.add(key) if locked else cur.discard(key)
    _save(KEY_LOCK_KEY, cur)
    sync_owner_keys()
    return True


def clear_all_locks() -> None:
    for k in (SECTION_LOCK_KEY, TASK_LOCK_KEY, KEY_LOCK_KEY):
        _save(k, set())
    sync_owner_keys()


_BASE_KEYS: set | None = None


def sync_owner_keys() -> None:
    """admins.OWNER_ONLY_SETTING_KEYS (একই set অবজেক্ট, সব মডিউল এটাই পড়ে) = মূল তালিকা + Owner-এর লক-করা সেটিং।"""
    global _BASE_KEYS
    import admins
    if _BASE_KEYS is None:
        _BASE_KEYS = set(admins.OWNER_ONLY_SETTING_KEYS)
    admins.OWNER_ONLY_SETTING_KEYS.clear()
    admins.OWNER_ONLY_SETTING_KEYS.update(_BASE_KEYS | locked_keys())


def lock_summary() -> dict:
    return {"sections": sorted(locked_sections()), "tasks": sorted(locked_tasks()), "keys": sorted(locked_keys())}


# ---------------------------------------------------------------- ইউজার-ফিচার সুইচ
# key: (বোতামের লেখা, যে কমান্ডগুলো এই ফিচারের অংশ — বন্ধ হলে সাধারণ ইউজারের জন্য আটকে যায়)
USER_FEATURES = {
    "profile": ("👤 আমার প্রোফাইল", ()),
    "orders": ("📦 আমার অর্ডার", ("order_history",)),
    "shop": ("🛒 শপ ও প্রিসেট কেনা", ("max", "preset_search", "txid", "download", "password", "coupon_apply",
                                       "wishlist", "recommend", "invoice")),
    "points": ("🏆 পয়েন্ট ও VIP", ()),
    "support": ("🎫 সাপোর্ট টিকিট ও রিভিউ", ("support", "review")),
    "ai": ("🤖 AI-কে প্রশ্ন", ("ask", "regen")),
    "search": ("🔎 কন্টেন্ট খোঁজা", ("search", "find")),
    "faq": ("❓ FAQ ও নিয়ম", ("faq", "rules")),
    "feedback": ("💬 মতামত পাঠানো", ("feedback", "suggest")),
    "referral": ("🎁 রেফারেল ও প্রমোশন", ("referral", "promotions")),
    "language": ("🌐 ভাষা বদল", ("lang",)),
    "notify": ("🔔 নোটিফিকেশন সুইচ", ()),
}
COMMAND_FEATURE = {cmd: feat for feat, (_, cmds) in USER_FEATURES.items() for cmd in cmds}


def user_features_off() -> set:
    return {x for x in _load(USER_OFF_KEY) if x in USER_FEATURES}


def user_feature_on(feature: str) -> bool:
    return feature not in _load(USER_OFF_KEY)


def set_user_feature(feature: str, on: bool) -> bool:
    if feature not in USER_FEATURES:
        return False
    cur = set(_load(USER_OFF_KEY))
    cur.discard(feature) if on else cur.add(feature)
    _save(USER_OFF_KEY, cur)
    return True


def feature_for_command(command: str):
    return COMMAND_FEATURE.get((command or "").lstrip("/").split("@", 1)[0].lower())
