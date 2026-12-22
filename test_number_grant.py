import unittest

import testsupport  # noqa: F401
import admins


class NumberGrantTests(unittest.TestCase):
    def test_only_owner_grant_opens_one_number(self):
        uid, owner = 987654, admins.OWNER_ID if hasattr(admins, "OWNER_ID") else None
        from owner_lock import OWNER_ID
        admins.ADMIN_IDS.add(uid)
        try:
            self.assertFalse(admins.has_key_permission(uid, "nagad_number"))
            self.assertFalse(admins.has_section_permission(uid, "pay"))
            self.assertFalse(admins.set_key_permission(uid, "nagad_number", True, uid))
            self.assertTrue(admins.set_key_permission(uid, "nagad_number", True, OWNER_ID))
            self.assertTrue(admins.has_key_permission(uid, "nagad_number"))
            self.assertTrue(admins.has_section_permission(uid, "pay"))
            self.assertFalse(admins.has_key_permission(uid, "bkash_number"))
            self.assertFalse(admins.has_section_permission(uid, "whatsapp"))
            admins.set_key_permission(uid, "nagad_number", False, OWNER_ID)
            self.assertFalse(admins.has_section_permission(uid, "pay"))
        finally:
            admins.ADMIN_IDS.discard(uid)
