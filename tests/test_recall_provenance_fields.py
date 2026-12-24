"""Recall provenance labels, IDs, scope, and proposal source validation."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from models.schemas import EventRecord, InboundEventRecord, OutboundMessageRecord
from psyche.conversation_recall import ConversationRecall, Episode, _valid_proposal
from psyche.persistence import PsycheDatabase


class RecallProvenanceFieldTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="recall-provenance-")
        self.addCleanup(self.temp.cleanup)
        self.db = PsycheDatabase(str(Path(self.temp.name) / "db" / "recall.sqlite"))
        self.addCleanup(self.db.close)

    @staticmethod
    def inbound(event_id, platform_id, sender="20000", origin="napcat", content="历史原话"):
        return InboundEventRecord(
            event_id=event_id, channel="qq", bot_account="10000", session_type="private",
            sender_id=sender, platform_message_id=platform_id, content=content, timestamp=10.0,
            raw_data={"_transport_origin": origin} if origin is not None else {},
        )

    @staticmethod
    def episode(event_id, content="历史原话"):
        return Episode(event_id=event_id, timestamp=10.0, content=content, match="archive")

    @staticmethod
    def source(event_id="event-1", session="session-20000", contact="20000"):
        return SimpleNamespace(event_id=event_id, session_id=session, source_account=contact, timestamp=20.0)

    def deliver(self, source, episodes):
        with self.db._get_connection() as conn:
            return ConversationRecall._with_delivered_reply(conn, source, episodes)

    def save_outbound(self, outbound_id, *, session="session-20000", contact="20000",
                      source_event="event-1", status="accepted", platform_id="platform-1", content="已处理"):
        self.db.save_outbound_message(OutboundMessageRecord(
            outbound_id=outbound_id, session_id=session, contact_id=contact, channel="qq",
            source_event_id=source_event, content=content, status=status,
            platform_id=platform_id, created_at=1.0, updated_at=1.0,
        ))

    def test_platform_and_local_ids_are_separate_and_scope_does_not_cross(self):
        self.db.save_inbound_event(self.inbound("event-1", "qq-in-1", origin="napcat"))
        self.db.save_inbound_event(self.inbound("event-2", "qq-in-2", sender="30000", origin="napcat"))
        self.save_outbound("out-local-match", status="accepted", platform_id="qq-out-platform")
        self.save_outbound("out-wrong-contact", contact="30000", platform_id="qq-wrong-contact")
        self.save_outbound("out-wrong-session", session="another-session", platform_id="qq-wrong-session")
        self.save_outbound("out-contact-2", session="session-30000", contact="30000",
                           source_event="event-2", platform_id="qq-out-2")

        [matched] = self.deliver(self.source(), [self.episode("event-1")])
        self.assertEqual(matched.platform_message_id, "qq-in-1")
        self.assertEqual(matched.reply_id, "out-local-match")
        self.assertEqual(matched.reply_platform_id, "qq-out-platform")
        self.assertEqual(matched.input_origin, "napcat")
        self.assertEqual(matched.reply_origin, "platform_receipt")
        self.assertEqual(matched.reply_verification, "platform_accepted")

        [matched_other_contact] = self.deliver(
            self.source(event_id="event-2", session="session-30000", contact="30000"),
            [self.episode("event-2", "另一联系人原话")])
        self.assertEqual(matched_other_contact.reply_id, "out-contact-2")
        self.assertEqual(matched_other_contact.platform_message_id, "qq-in-2")
        self.assertNotEqual(matched_other_contact.reply_id, matched.reply_id)

        prompt_text = ConversationRecall.prompt([matched])
        prompt = json.loads(prompt_text.splitlines()[-1])[0]
        self.assertEqual(prompt["delivered_reply_id"], "out-local-match")
        self.assertEqual(prompt["reply_platform_id"], "qq-out-platform")
        self.assertNotEqual(prompt["delivered_reply_id"], prompt["reply_platform_id"])

    def test_simulated_reply_is_labeled_and_not_claimed_as_real_delivery(self):
        self.db.save_inbound_event(self.inbound("event-1", "qq-in-1"))
        self.save_outbound("out-simulated", status="simulated", platform_id=None,
                           content="这只是一条模拟回复")
        [episode] = self.deliver(self.source(), [self.episode("event-1")])
        self.assertEqual(episode.reply_origin, "simulated")
        self.assertEqual(episode.reply_verification, "simulated")
        self.assertEqual(episode.reply_platform_id, "")
        reply = ConversationRecall.reply("topic", "项目", [episode])
        self.assertIn("模拟回复记录，不能证明真实发出", reply)
        self.assertNotIn("我当时发给你的回复", reply)

    def test_accepted_without_platform_id_is_unknown_and_unverified(self):
        self.db.save_inbound_event(self.inbound("event-1", "qq-in-1", origin=None))
        self.save_outbound("out-no-platform", status="accepted", platform_id=None,
                           content="回执缺平台ID")
        [episode] = self.deliver(self.source(), [self.episode("event-1")])
        self.assertEqual(episode.input_origin, "unknown")
        self.assertEqual(episode.reply_origin, "unknown")
        self.assertEqual(episode.reply_verification, "unverified")
        reply = ConversationRecall.reply("topic", "项目", [episode])
        self.assertIn("历史回复记录，送达未核验", reply)
        self.assertNotIn("我当时发给你的回复", reply)

    def test_scope_requires_private_verified_matching_qq_identity(self):
        valid = EventRecord(event_id="e1", session_id="s1", source_platform="qq",
            source_account="20000", metadata={"session_type": "private", "auth_status": "verified",
            "bot_account": "10000", "sender_id": "20000"})
        self.assertEqual(ConversationRecall.scope(valid), ("10000", "20000"))
        invalid = (
            valid.model_copy(update={"metadata": {**valid.metadata, "session_type": "group"}}),
            valid.model_copy(update={"metadata": {**valid.metadata, "auth_status": "unverified"}}),
            valid.model_copy(update={"metadata": {**valid.metadata, "sender_id": "30000"}}),
            valid.model_copy(update={"metadata": {**valid.metadata, "bot_account": ""}}),
        )
        for source in invalid:
            with self.subTest(metadata=source.metadata):
                self.assertIsNone(ConversationRecall.scope(source))

    def test_proposal_quote_must_be_from_original_text_and_links_well_formed(self):
        original = "我每周五会去石桥散步整理心情。"
        valid = {"quote": "每周五会去石桥散步", "summary": "固定散步复盘",
                 "concepts": ["散步", "复盘"],
                 "links": [{"from": "散步", "type": "related", "to": "复盘"}]}
        self.assertEqual(_valid_proposal(valid, original),
                         ("固定散步复盘", ["散步", "复盘"], [["散步", "related", "复盘"]]))

        for patch in (
            {"quote": "从未出现的原话"},
            {"links": [{"from": "散步", "type": "unknown", "to": "复盘"}]},
            {"links": [{"from": "散步", "type": "related", "to": "散步"}]},
            {"links": [{"from": "不存在", "type": "related", "to": "复盘"}]},
        ):
            candidate = {**valid, **patch}
            with self.subTest(candidate=candidate):
                self.assertIsNone(_valid_proposal(candidate, original))


if __name__ == "__main__":
    unittest.main()
