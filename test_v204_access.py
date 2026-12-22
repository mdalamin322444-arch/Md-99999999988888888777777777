"""V20.4: Owner / Admin / User তিন স্তরের সেটিংস, Owner-লক (বিভাগ/কাজ/সেটিং), ইউজার-ফিচার সুইচ।"""
import os
os.environ.setdefault("DB_PATH", ":memory:")
os.environ.setdefault("BOT_TOKEN", "123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
os.environ.setdefault("ADMIN_ID", "1")
import testsupport  # noqa: F401
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import access_policy as ap
import botset
import menu_manage as mm
import menu_settings as ms
import owner_console as oc
import admins
from admins import add_admin, has_section_permission, has_task_permission, remove_admin, OWNER_ONLY_SETTING_KEYS
from config import config
from db import db
from permissions import PermissionMiddleware, UserFeatureMiddleware

OWNER = int(config.admin_id)
SUB = 804001
USER = 804999


def run(c):
    return asyncio.run(c)


def q(data, uid=OWNER):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, username="u", full_name="U"), answer=AsyncMock(),
                           message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()))


def idx_of(value):
    return next(i for i, a in enumerate(ms.ACTIONS) if a[3] == value)


def datas(markup):
    return [b.callback_data for r in markup.inline_keyboard for b in r]


class Base(unittest.TestCase):
    def setUp(self):
        ap.clear_all_locks()
        for k in list(ap.USER_FEATURES):
            ap.set_user_feature(k, True)
        add_admin(SUB, OWNER)
        db.execute("DELETE FROM admin_permissions WHERE user_id=?", (SUB,))

    def tearDown(self):
        remove_admin(SUB)
        ap.clear_all_locks()
        for k in list(ap.USER_FEATURES):
            ap.set_user_feature(k, True)


class LockPolicyTests(Base):
    def test_section_lock_hides_from_admin_not_owner_and_unlock_restores(self):
        self.assertTrue(has_section_permission(SUB, "shop"))
        self.assertTrue(ap.set_section_lock("shop", True))
        self.assertFalse(has_section_permission(SUB, "shop"))
        self.assertTrue(has_section_permission(OWNER, "shop"))
        self.assertTrue(has_section_permission(SUB, "targets"))  # অন্য বিভাগ অক্ষত
        ap.set_section_lock("shop", False)
        self.assertTrue(has_section_permission(SUB, "shop"))

    def test_task_lock_blocks_admin_only(self):
        ap.set_task_lock("/shop_approve", True)
        self.assertFalse(has_task_permission(SUB, "/shop_approve"))
        self.assertTrue(has_task_permission(SUB, "/shop_reject"))
        self.assertTrue(has_task_permission(OWNER, "/shop_approve"))

    def test_task_lock_overrides_per_admin_grant(self):
        admins.set_task_permission(SUB, "/shop_approve", True, OWNER)
        ap.set_task_lock("/shop_approve", True)
        self.assertFalse(has_task_permission(SUB, "/shop_approve"))

    def test_hard_owner_sections_cannot_be_changed(self):
        for sec in ("backup", "pay", "sms", "data", "admins", "security"):
            self.assertFalse(ap.set_section_lock(sec, True), sec)
            self.assertNotIn(sec, dict(ap.lockable_sections()))
        self.assertFalse(ap.set_section_lock("nonsense", True))

    def test_key_lock_updates_shared_owner_only_set_and_reverts(self):
        self.assertNotIn("react_percent", OWNER_ONLY_SETTING_KEYS)
        self.assertTrue(ap.set_key_lock("react_percent", True))
        self.assertIn("react_percent", OWNER_ONLY_SETTING_KEYS)
        self.assertIn("gemini_key", OWNER_ONLY_SETTING_KEYS)  # মূল তালিকা অক্ষত
        ap.set_key_lock("react_percent", False)
        self.assertNotIn("react_percent", OWNER_ONLY_SETTING_KEYS)
        self.assertIn("gemini_key", OWNER_ONLY_SETTING_KEYS)
        self.assertFalse(ap.set_key_lock("no_such_key", True))

    def test_reset_clears_all_but_keeps_base_owner_keys(self):
        ap.set_section_lock("shop", True); ap.set_task_lock("/shop_orders", True); ap.set_key_lock("react_percent", True)
        ap.clear_all_locks()
        self.assertEqual(ap.lock_summary(), {"sections": [], "tasks": [], "keys": []})
        self.assertIn("gemini_key", OWNER_ONLY_SETTING_KEYS)

    def test_locks_persist_in_database_and_reload(self):
        ap.set_task_lock("/shop_orders", True)
        ap.reload()
        self.assertTrue(ap.is_task_locked("/shop_orders"))

    def test_existing_default_rules_unchanged(self):
        self.assertFalse(has_section_permission(SUB, "ai"))
        self.assertTrue(has_section_permission(SUB, "shop"))
        self.assertFalse(has_section_permission(SUB, "backup"))


class MiddlewareTests(Base):
    def ev(self, text=None, data=None, uid=SUB):
        return SimpleNamespace(from_user=SimpleNamespace(id=uid), text=text, data=data, answer=AsyncMock())

    def test_locked_command_blocked_unlocked_allowed(self):
        mw = PermissionMiddleware(); handler = AsyncMock(return_value="ran")
        ap.set_task_lock("/shop_approve", True)
        e = self.ev(text="/shop_approve 3")
        self.assertIsNone(run(mw(handler, e, {})))
        e.answer.assert_awaited()
        self.assertEqual(run(mw(handler, self.ev(text="/shop_reject 3"), {})), "ran")

    def test_locked_section_blocks_its_commands_and_menu_button(self):
        mw = PermissionMiddleware(); handler = AsyncMock(return_value="ran")
        ap.set_section_lock("shop", True)
        self.assertIsNone(run(mw(handler, self.ev(text="/shop_orders"), {})))
        self.assertIsNone(run(mw(handler, self.ev(data="ms:s:shop"), {})))
        self.assertEqual(run(mw(handler, self.ev(text="/shop_orders", uid=OWNER), {})), "ran")

    def test_locked_setting_callback_blocked_for_admin_even_if_forged(self):
        mw = PermissionMiddleware(); handler = AsyncMock(return_value="ran")
        ap.set_key_lock("react_percent", True)
        for act in ("t", "c", "i", "d"):
            e = self.ev(data=f"ms:{act}:react_percent")
            self.assertIsNone(run(mw(handler, e, {})), act)
        self.assertEqual(run(mw(handler, self.ev(data="ms:i:react_percent", uid=OWNER), {})), "ran")
        self.assertEqual(run(mw(handler, self.ev(data="ms:i:react_emojis"), {})), "ran")

    def test_user_feature_off_blocks_plain_user_but_not_admin_or_owner(self):
        mw = UserFeatureMiddleware(); handler = AsyncMock(return_value="ran")
        ap.set_user_feature("ai", False)
        blocked = self.ev(text="/ask hello", uid=USER)
        self.assertIsNone(run(mw(handler, blocked, {})))
        blocked.answer.assert_awaited()
        self.assertEqual(run(mw(handler, self.ev(text="/ask hello", uid=SUB), {})), "ran")
        self.assertEqual(run(mw(handler, self.ev(text="/ask hello", uid=OWNER), {})), "ran")
        self.assertEqual(run(mw(handler, self.ev(text="/faq", uid=USER), {})), "ran")  # অন্য ফিচার অক্ষত
        self.assertEqual(run(mw(handler, self.ev(text="hello ask", uid=USER), {})), "ran")  # কমান্ড নয়

    def test_feature_command_map_covers_real_user_commands(self):
        for cmd in ("ask", "regen", "support", "feedback", "faq", "rules", "referral", "lang", "download", "search", "order_history"):
            self.assertIsNotNone(ap.feature_for_command(cmd), cmd)
        self.assertEqual(ap.feature_for_command("/ASK@mybot"), "ai")
        self.assertIsNone(ap.feature_for_command("start"))  # /start কখনো আটকায় না


class VisibilityTests(Base):
    def test_admin_menu_hides_locked_section_and_task_owner_sees_all(self):
        ap.set_section_lock("shop", True)
        text, kb = ms.home_view(False, SUB)
        self.assertNotIn("ms:s:shop", datas(kb))
        self.assertIn("ms:s:targets", datas(kb))
        self.assertIn("ms:s:shop", datas(ms.home_view(True, OWNER)[1]))
        ap.set_section_lock("shop", False)
        ap.set_task_lock("/shop_approve", True)
        i = idx_of("/shop_approve")
        self.assertNotIn(f"ms:x:{i}", datas(ms.section_view("shop", owner=False, user_id=SUB)[1]))
        self.assertIn(f"ms:x:{i}", datas(ms.section_view("shop", owner=True, user_id=OWNER)[1]))

    def test_locked_setting_hidden_from_admin_section_view(self):
        ap.set_key_lock("react_percent", True)
        self.assertNotIn("ms:i:react_percent", datas(ms.section_view("react", owner=False, user_id=SUB)[1]))
        self.assertIn("ms:i:react_percent", datas(ms.section_view("react", owner=True, user_id=OWNER)[1]))

    def test_everything_reachable_from_one_menu_settings_home(self):
        owner = datas(ms.home_view(True, OWNER)[1])
        self.assertIn("oc:home", owner)
        self.assertIn("us:home", owner)
        sub = datas(ms.home_view(False, SUB)[1])
        self.assertIn("us:home", sub)
        self.assertNotIn("oc:home", sub)  # অ্যাডমিন Owner-অংশ দেখে না


class HubTests(Base):
    def test_hub_by_level(self):
        owner = [d for r in oc.hub_view(OWNER)[1] for _, d in r]
        admin = [d for r in oc.hub_view(SUB)[1] for _, d in r]
        user = [d for r in oc.hub_view(USER)[1] for _, d in r]
        self.assertEqual(owner, ["oc:home", "ms:home", "us:home"])
        self.assertEqual(admin, ["ms:home", "us:home"])
        self.assertEqual(user, ["us:home"])

    def test_non_owner_cannot_use_owner_console(self):
        for uid in (SUB, USER):
            c = q("oc:sec:shop:0", uid)
            run(oc.owner_click(c))
            self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
            self.assertFalse(ap.is_section_locked("shop"))
        c = q("oc:rsty", SUB)
        ap.set_task_lock("/shop_orders", True)
        run(oc.owner_click(c))
        self.assertTrue(ap.is_task_locked("/shop_orders"))

    def test_owner_home_links_to_all_old_managers(self):
        d = [d for r in oc.owner_home_view()[1] for _, d in r]
        for needed in ("ap:l:0", "tg:l:group:0", "tg:l:channel:0", "tg:add", "oc:ls", "oc:ks", "oc:uf", "ms:s:ai", "ms:s:pay", "ms:s:backup", "ms:owner", "ms:home"):
            self.assertIn(needed, d)


class OwnerFlowTests(Base):
    def click(self, data, uid=OWNER):
        c = q(data, uid)
        run(oc.owner_click(c))
        return c

    def test_toggle_section_task_key_via_buttons(self):
        self.click("oc:sec:shop:0")
        self.assertTrue(ap.is_section_locked("shop"))
        self.click("oc:sec:shop:0")
        self.assertFalse(ap.is_section_locked("shop"))
        i = idx_of("/shop_approve")
        self.click(f"oc:lk:{i}:0")
        self.assertTrue(ap.is_task_locked("/shop_approve"))
        self.click(f"oc:lk:{i}:0")
        self.assertFalse(ap.is_task_locked("/shop_approve"))
        self.click("oc:kk:react_percent:react:0")
        self.assertTrue(ap.is_key_locked("react_percent"))

    def test_lock_all_and_unlock_all_in_section(self):
        self.click("oc:lall:shop:1")
        for _, a in mm.tasks_of("shop"):
            self.assertTrue(ap.is_task_locked(a[3]), a[3])
        self.click("oc:lall:shop:0")
        for _, a in mm.tasks_of("shop"):
            self.assertFalse(ap.is_task_locked(a[3]), a[3])

    def test_hard_owner_and_base_keys_not_lockable_by_button(self):
        c = self.click("oc:sec:backup:0")
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        c = self.click("oc:kk:gemini_key:ai:0")
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        self.assertFalse(ap.is_key_locked("gemini_key"))
        c = self.click("oc:kk:react_percent:shop:0")  # ভুল বিভাগ
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        self.assertFalse(ap.is_key_locked("react_percent"))

    def test_user_feature_switches_and_reset(self):
        self.click("oc:ufx:ai")
        self.assertFalse(ap.user_feature_on("ai"))
        self.click("oc:ufall:0")
        self.assertEqual(ap.user_features_off(), set(ap.USER_FEATURES))
        self.click("oc:ufall:1")
        self.assertEqual(ap.user_features_off(), set())
        ap.set_task_lock("/shop_orders", True); ap.set_user_feature("ai", False)
        self.click("oc:rsty")
        self.assertFalse(ap.is_task_locked("/shop_orders"))
        self.assertFalse(ap.user_feature_on("ai"))  # রিসেট শুধু অ্যাডমিন-লক খোলে

    def test_summary_lists_locks(self):
        ap.set_task_lock("/shop_orders", True)
        self.assertIn("/shop_orders", oc.summary_text())

    def test_owner_lock_command(self):
        def run_cmd(args, uid=OWNER):
            msg = SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock())
            run(oc.owner_lock_cmd(msg, SimpleNamespace(args=args)))
            return msg
        run_cmd("section shop on")
        self.assertTrue(ap.is_section_locked("shop"))
        run_cmd("task /shop_orders on")
        self.assertTrue(ap.is_task_locked("/shop_orders"))
        run_cmd("key react_percent on")
        self.assertTrue(ap.is_key_locked("react_percent"))
        run_cmd("section shop off")
        self.assertFalse(ap.is_section_locked("shop"))
        m = run_cmd("section backup on")
        self.assertIn("❌", m.answer.await_args.args[0])
        run_cmd("section shop on", uid=SUB)
        self.assertFalse(ap.is_section_locked("shop"))


class ViewIntegrityTests(Base):
    def test_all_callback_data_within_telegram_limit(self):
        views = [oc.owner_home_view(), oc.lock_sections_view(), oc.key_sections_view(), oc.user_features_view(), oc.user_home_view(OWNER)]
        for sec, _ in ap.lockable_sections():
            pages = max(1, -(-len(oc._tasks_of(sec)) // oc.PAGE))
            views += [oc.lock_tasks_view(sec, p) for p in range(pages)]
            kp = max(1, -(-len(oc._setting_items(sec)) // oc.PAGE))
            views += [oc.key_list_view(sec, p) for p in range(kp)]
        for text, rows in views:
            self.assertLess(len(text), 4000)
            for row in rows:
                for label, data in row:
                    self.assertLessEqual(len(data.encode()), 64, data)

    def test_every_lockable_task_and_setting_is_reachable(self):
        for sec, _ in ap.lockable_sections():
            seen = set()
            for p in range(max(1, -(-len(oc._tasks_of(sec)) // oc.PAGE))):
                seen |= {d for r in oc.lock_tasks_view(sec, p)[1] for _, d in r if d.startswith("oc:lk:")}
            self.assertEqual(len(seen), len(oc._tasks_of(sec)), sec)
            keys = set()
            for p in range(max(1, -(-len(oc._setting_items(sec)) // oc.PAGE))):
                keys |= {d.split(":")[2] for r in oc.key_list_view(sec, p)[1] for _, d in r if d.startswith("oc:kk:")}
            expected = {s.key for s in oc._setting_items(sec)} - oc._base_owner_keys()
            self.assertEqual(keys, expected, sec)


class PerAdminKeyTests(Base):
    def click(self, data, uid=OWNER):
        c = q(data, uid)
        run(oc.admin_key_click(c))
        return c

    def test_owner_sets_key_for_one_admin_only(self):
        other = 804002
        add_admin(other, OWNER)
        try:
            self.assertTrue(admins.has_key_permission(SUB, "react_percent"))
            self.click(f"ap:st:{SUB}:react_percent:react:0")
            self.assertFalse(admins.has_key_permission(SUB, "react_percent"))
            self.assertTrue(admins.has_key_permission(other, "react_percent"))   # অন্যজন অক্ষত
            self.assertTrue(admins.has_key_permission(OWNER, "react_percent"))
            self.assertNotIn("ms:i:react_percent", datas(ms.section_view("react", owner=False, user_id=SUB)[1]))
            self.assertIn("ms:i:react_percent", datas(ms.section_view("react", owner=False, user_id=other)[1]))
            self.click(f"ap:st:{SUB}:react_percent:react:0")
            self.assertTrue(admins.has_key_permission(SUB, "react_percent"))
        finally:
            remove_admin(other)

    def test_middleware_blocks_forged_button_for_denied_key(self):
        admins.set_key_permission(SUB, "react_percent", False, OWNER)
        mw = PermissionMiddleware(); handler = AsyncMock(return_value="ran")
        e = SimpleNamespace(from_user=SimpleNamespace(id=SUB), text=None, data="ms:i:react_percent", answer=AsyncMock())
        self.assertIsNone(run(mw(handler, e, {})))

    def test_non_owner_and_hard_keys_rejected_and_rows_dont_pollute(self):
        c = self.click(f"ap:st:{SUB}:react_percent:react:0", uid=SUB)
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        self.assertTrue(admins.has_key_permission(SUB, "react_percent"))
        c = self.click(f"ap:st:{SUB}:gemini_key:ai:0")
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        admins.set_key_permission(SUB, "react_percent", False, OWNER)
        self.assertNotIn("key:react_percent", admins.permission_overrides(SUB))

    def test_reset_restores_and_views_fit(self):
        admins.set_key_permission(SUB, "react_percent", False, OWNER)
        run(mm.permissions_click(q(f"ap:r:{SUB}")))
        self.assertTrue(admins.has_key_permission(SUB, "react_percent"))
        self.assertIn(f"ap:ss:{SUB}", [d for r in mm.permissions_view(SUB)[1] for _, d in r])
        for sec, _ in ap.lockable_sections():
            pages = max(1, -(-len([s for s in oc._setting_items(sec) if s.key not in OWNER_ONLY_SETTING_KEYS]) // oc.PAGE))
            for p in range(pages):
                for _, rows in [oc.admin_key_list_view(SUB, sec, p)]:
                    for row in rows:
                        for _, d in row:
                            self.assertLessEqual(len(d.encode()), 64, d)


class OwnerPartSealedTests(Base):
    def test_sub_admin_and_user_cannot_reach_owner_console_by_any_route(self):
        mw = PermissionMiddleware(); handler = AsyncMock(return_value="ran")
        for data in ("oc:home", "oc:rsty", "ap:l:0", f"ap:st:{SUB}:react_percent:react:0"):
            e = SimpleNamespace(from_user=SimpleNamespace(id=SUB), text=None, data=data, answer=AsyncMock())
            self.assertIsNone(run(mw(handler, e, {})), data)
        for text in ("/owner", "/ownerlock section shop on"):
            e = SimpleNamespace(from_user=SimpleNamespace(id=SUB), text=text, data=None, answer=AsyncMock())
            self.assertIsNone(run(mw(handler, e, {})), text)
        e = SimpleNamespace(from_user=SimpleNamespace(id=OWNER), text=None, data="oc:home", answer=AsyncMock())
        self.assertEqual(run(mw(handler, e, {})), "ran")
        for uid in (SUB, USER):  # হ্যান্ডলারও নিজে ঠেকায়
            for data in ("oc:home", "oc:ufx:ai"):
                c = q(data, uid); run(oc.owner_click(c))
                self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        self.assertTrue(ap.user_feature_on("ai"))
        m = SimpleNamespace(from_user=SimpleNamespace(id=SUB), answer=AsyncMock())
        run(oc.owner_cmd(m)); self.assertIn("⛔", m.answer.await_args.args[0])


class FilterSafetyTests(unittest.TestCase):
    def test_callback_handlers_do_not_use_message_only_chat_filter(self):
        import re
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "owner_console.py"), encoding="utf-8").read()
        for deco in re.findall(r"@router\.callback_query\(([^\n]*)\)", src):
            self.assertNotRegex(deco, r"\bPRIVATE\b(?!_CB)", deco)


class UserSettingsTests(Base):
    def setUp(self):
        super().setUp()
        db.execute("DELETE FROM shop_profiles WHERE user_id=?", (USER,))

    def test_user_home_hides_disabled_features_admin_sees_them_marked(self):
        ap.set_user_feature("ai", False)
        user = [d for r in oc.user_home_view(USER)[1] for _, d in r]
        self.assertNotIn("us:ai", user)
        self.assertIn("us:orders", user)
        sub_rows = oc.user_home_view(SUB)[1]
        self.assertIn("us:ai", [d for r in sub_rows for _, d in r])
        self.assertTrue(any(l.startswith("⛔") for r in sub_rows for l, d in r if d == "us:ai"))

    def test_all_features_on_gives_every_button(self):
        d = [d for r in oc.user_home_view(USER)[1] for _, d in r]
        self.assertEqual(set(d), {"us:profile", "us:orders", "us:points", "us:shop", "us:support", "us:ai", "us:search", "us:faq",
                                  "us:feedback", "us:referral", "us:lang", "us:notify"})

    def test_notify_toggle_creates_profile_and_flips(self):
        self.assertFalse(oc.toggle_notify(USER, "x", "X"))  # ডিফল্ট চালু ছিল → বন্ধ
        self.assertTrue(oc.toggle_notify(USER))
        self.assertIn("Telegram ID", oc.profile_text(USER))

    def test_texts_handle_user_without_data(self):
        self.assertIn("অর্ডার নেই", oc.orders_text(USER + 1))
        self.assertIn("পয়েন্ট", oc.points_text(USER + 1))

    def test_click_blocked_when_feature_off_for_plain_user_only(self):
        ap.set_user_feature("orders", False)
        c = q("us:orders", USER)
        run(oc.user_click(c))
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        c.message.answer.assert_not_awaited()
        c2 = q("us:orders", SUB)
        run(oc.user_click(c2))
        c2.message.answer.assert_awaited()

    def test_user_click_flows(self):
        for data in ("us:profile", "us:orders", "us:points", "us:shop", "us:support", "us:ai", "us:search", "us:faq", "us:feedback", "us:lang", "us:notify"):
            c = q(data, USER)
            run(oc.user_click(c))
            c.message.answer.assert_awaited()
        c = q("us:referral", USER)
        bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="mybot")))
        run(oc.user_click(c, bot))
        self.assertIn("mybot", c.message.answer.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
