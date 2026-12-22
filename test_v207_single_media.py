"""V20.7: একক ছবি/ভিডিও Preview — নিজে ক্যাপশন লেখা, 🤖 AI ক্যাপশন, মোছা, বাতিল ও পাঠানো।"""
import testsupport  # noqa: F401

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import publisher

UID = 4242


def video_msg(caption=None, group=None):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=UID), chat=SimpleNamespace(id=UID), caption=caption,
        video=SimpleNamespace(file_id="VID1"), photo=None, media_group_id=group)


def photo_msg(caption=None):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=UID), chat=SimpleNamespace(id=UID), caption=caption,
        video=None, photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="BIG")],
        media_group_id=None)


def make_bot():
    bot = AsyncMock()
    bot.send_video.return_value = SimpleNamespace(message_id=900)
    bot.send_photo.return_value = SimpleNamespace(message_id=901)
    return bot


def cb(data):
    msg = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), edit_caption=AsyncMock(),
                          delete=AsyncMock())
    msg.answer.return_value = SimpleNamespace(delete=AsyncMock())
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=UID), answer=AsyncMock(), message=msg)


class SingleMediaTests(unittest.TestCase):
    def setUp(self):
        publisher._album_ready.clear()
        publisher._album_wait_caption.clear()
        publisher._album_wait_schedule.clear()
        publisher._ai_busy.clear()

    def test_filter_only_plain_single_media(self):
        f = publisher._single_media_filter
        self.assertTrue(f(video_msg()))
        self.assertTrue(f(photo_msg("hi")))
        self.assertFalse(f(video_msg("/preset_preview 3")))   # অন্য কমান্ড ছোঁয় না
        self.assertFalse(f(video_msg(group="g1")))            # অ্যালবাম আলাদা পথে
        self.assertFalse(f(SimpleNamespace(from_user=SimpleNamespace(id=UID), video=None, photo=None,
                                           media_group_id=None, caption=None)))

    def test_video_shows_preview_without_ai(self):
        bot = make_bot()
        with patch.object(publisher, "generate_post_caption", new=AsyncMock(return_value="AI")) as ai:
            asyncio.run(publisher.stage_single_media(video_msg(), bot))
        ai.assert_not_awaited()                                # বোতাম না চাপলে AI চলবে না
        bot.send_video.assert_awaited_once()
        self.assertIsNone(bot.send_video.await_args.kwargs["caption"])
        self.assertEqual(publisher._album_ready[UID]["preview_id"], 900)

    def test_own_caption_kept_and_photo_uses_largest(self):
        bot = make_bot()
        asyncio.run(publisher.stage_single_media(photo_msg("আমার ক্যাপশন"), bot))
        self.assertEqual(bot.send_photo.await_args.args[1], "BIG")
        self.assertEqual(publisher._album_ready[UID]["caption"], "আমার ক্যাপশন")

    def test_ai_button_writes_and_updates_preview(self):
        bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("পুরনো"), bot))
        q = cb("alb:ai")
        with patch.object(publisher, "generate_post_caption", new=AsyncMock(return_value="নতুন AI ক্যাপশন")) as ai:
            asyncio.run(publisher.album_approval(q, bot))
        ai.assert_awaited_once_with("ভিডিও")
        self.assertEqual(publisher._album_ready[UID]["caption"], "নতুন AI ক্যাপশন")
        self.assertEqual(bot.edit_message_caption.await_args.kwargs["caption"], "নতুন AI ক্যাপশন")

    def test_ai_failure_keeps_caption(self):
        bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("আমারটা"), bot))
        q = cb("alb:ai")
        with patch.object(publisher, "generate_post_caption", new=AsyncMock(return_value="")):
            asyncio.run(publisher.album_approval(q, bot))
        self.assertEqual(publisher._album_ready[UID]["caption"], "আমারটা")

    def test_edit_by_typing_and_clear(self):
        bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("আগের"), bot))
        asyncio.run(publisher.album_approval(cb("alb:caption"), bot))
        self.assertIn(UID, publisher._album_wait_caption)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=UID), text="কাটাকুটি করা নতুন লেখা", answer=AsyncMock())
        asyncio.run(publisher.save_album_caption(msg, bot))
        self.assertEqual(publisher._album_ready[UID]["caption"], "কাটাকুটি করা নতুন লেখা")
        asyncio.run(publisher.album_approval(cb("alb:clear"), bot))
        self.assertEqual(publisher._album_ready[UID]["caption"], "")

    def test_cancel_discards_and_updates_media_message(self):
        bot = make_bot()
        asyncio.run(publisher.stage_single_media(video_msg("x"), bot))
        q = cb("alb:cancel")
        q.message.edit_text.side_effect = publisher.TelegramAPIError("no text") if isinstance(
            publisher.TelegramAPIError, type) and issubclass(publisher.TelegramAPIError, Exception) else Exception("x")
        asyncio.run(publisher.album_approval(q, bot))
        self.assertNotIn(UID, publisher._album_ready)

    def test_send_single_video_with_caption(self):
        bot = make_bot()
        with patch.object(publisher, "footer_text", return_value=""), \
                patch.object(publisher.post_buttons, "markup", new=AsyncMock(return_value=None)), \
                patch.object(publisher, "botset_react_posts", return_value=False):
            asyncio.run(publisher._send_album_to(bot, -100, [{"type": "video", "file_id": "V"}], "ক্যাপশন"))
        bot.send_video.assert_awaited_once()
        self.assertEqual(bot.send_video.await_args.kwargs["caption"], "ক্যাপশন")
        bot.send_media_group.assert_not_awaited()

    def test_album_still_uses_media_group(self):
        bot = make_bot()
        bot.send_media_group.return_value = []
        items = [{"type": "photo", "file_id": "a"}, {"type": "video", "file_id": "b"}]
        with patch.object(publisher, "footer_text", return_value=""), \
                patch.object(publisher.post_buttons, "markup", new=AsyncMock(return_value=None)), \
                patch.object(publisher, "botset_react_posts", return_value=False):
            asyncio.run(publisher._send_album_to(bot, -100, items, "c"))
        bot.send_media_group.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
