import testsupport  # noqa: F401

import asyncio
import json
import unittest
from unittest import mock

import admins
import ai_agents
import ai_brain
import ai_orchestrator
import owner_lock
from config import config

TEXT = "আমার ব্যবসার জন্য পরিকল্পনা আর একটা ক্যাপশন দাও"


def plan(*keys):
    return json.dumps({"assign": [{"agent": k, "task": "কাজ"} for k in keys]})


def run(*replies):
    fake = mock.AsyncMock(side_effect=list(replies))
    with mock.patch.object(ai_brain, "generate_text", fake):
        return asyncio.run(ai_orchestrator.build_instruction(TEXT)), fake.await_count


class OwnerLockTests(unittest.TestCase):
    def test_only_env_id_is_owner(self):
        self.assertTrue(admins.is_owner(config.admin_id))
        other = config.admin_id + 999
        admins.add_admin(other, config.admin_id)
        try:
            self.assertFalse(admins.is_owner(other))
        finally:
            admins.remove_admin(other)

    def test_owner_cannot_be_removed_or_replaced(self):
        self.assertFalse(admins.remove_admin(config.admin_id))
        original = config.admin_id
        object.__setattr__(config, "admin_id", original + 5)
        try:
            self.assertTrue(admins.is_owner(owner_lock.OWNER_ID))
            self.assertFalse(admins.is_owner(original + 5))
        finally:
            object.__setattr__(config, "admin_id", original)


class OrchestratorTests(unittest.TestCase):
    def test_single_specialist(self):
        out, calls = run(plan("writer"))
        self.assertIn("Writer AI", out)
        self.assertEqual(calls, 1)

    def test_team_is_combined(self):
        out, calls = run(plan("business", "writer"), "ব্যবসা-খসড়া", "ক্যাপশন-খসড়া")
        self.assertEqual(calls, 3)
        self.assertIn("ব্যবসা-খসড়া", out)
        self.assertIn("ক্যাপশন-খসড়া", out)

    def test_bad_plan_falls_back(self):
        out, _ = run("বুঝিনি")
        self.assertEqual(out, ai_agents.system_instruction(TEXT))

    def test_unknown_agents_ignored_and_limited(self):
        keys = ai_orchestrator._available()
        got = ai_orchestrator.parse_plan(plan("hacker", "writer", "writer", "sales", "photo", "coding"), keys)
        self.assertEqual([k for k, _ in got], ["writer", "sales", "photo"])

    def test_group_uses_one_specialist(self):
        fake = mock.AsyncMock(return_value=plan("business", "writer"))
        with mock.patch.object(ai_brain, "generate_text", fake):
            asyncio.run(ai_orchestrator.build_instruction(TEXT, "group"))
        self.assertEqual(fake.await_count, 1)

    def test_slow_ai_falls_back(self):
        async def slow(*a, **k):
            await asyncio.sleep(1)
        with mock.patch.object(ai_brain, "generate_text", slow), mock.patch.object(ai_orchestrator, "STEP_TIMEOUT", 0.01):
            out = asyncio.run(ai_orchestrator.build_instruction(TEXT))
        self.assertEqual(out, ai_agents.system_instruction(TEXT))


class MoneyFilterTests(unittest.TestCase):
    def test_owner_private_sees_figures_others_do_not(self):
        owner, answer = config.admin_id, "লাভ ৫০০ টাকা"
        self.assertEqual(ai_brain._resolve_intent(owner, owner, "হিসাব", answer), "")
        self.assertTrue(ai_brain._resolve_intent(-100, owner, "হিসাব", answer))
        self.assertTrue(ai_brain._resolve_intent(owner + 7, owner + 7, "হিসাব", answer))


if __name__ == "__main__":
    unittest.main()
