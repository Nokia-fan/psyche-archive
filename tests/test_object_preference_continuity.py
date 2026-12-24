"""Canonical object value on the ordinary local reading path."""

import unittest
from unittest.mock import patch

from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche.object_preference import appraise
from tests import test_experiential_continuity as fixtures


class ObjectPreferenceContinuityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ContinuityTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.persona()
        self.k = self.fixture.k
        self.session = self.fixture.session

    def offer(self, name, object_id, *, family="provider", content="植物需要水。"):
        path = self.fixture.root / name
        path.write_text(content, encoding="utf-8")
        return self.k.continuity.encounter(
            self.session, kind="file", location=str(path), topic_names=["植物"],
            family=family, source_id="shelf:" + name, preference_object=object_id,
        )

    def read(self, resource):
        result = self.k.advance(self.session)
        self.assertEqual(result["action"], "inquiry_contact")
        self.assertEqual(result["resource"], resource)
        return result["receipt_id"]

    def observe(self, resource, receipt, **feelings):
        return self.k.continuity.observe_object_experience(self.session, resource, receipt, **feelings)

    def ranked(self):
        state = self.k.state(self.session)
        need, = [n for n in state["needs"] if n["mode"] == "inquiry"]
        return self.k.continuity.choose(state, need)

    def recollect(self, resource, receipt, strength=.6):
        # Isolate the upstream appraisal stimulus while preserving verification,
        # causal timestamps, transactional recording and the ordinary tools.
        frame = {
            'kind': 'reading_recollection', 'concern_id': 'fixture-concern',
            'signature': [receipt], 'source_ids': [], 'evidence_refs': [receipt],
            'thought': {'topic': '植物', 'resource_id': resource, 'receipt_id': receipt},
            'impulse': {'pleasure': strength, 'discomfort': 0., 'arousal': .25},
        }
        with patch.object(self.k.relational_affect, '_reflection_candidates', return_value=[frame]):
            result = self.k.relational_affect.reflect_pending(self.session)
        self.assertTrue(result['reflection']['object_appraisal']['recorded'])
        return result['reflection']['id']

    def independent_read(self, filename="independent.txt", text="植物的茎能运输水分。"):
        resource = self.offer(filename, "article:" + filename, family="independent", content=text)
        return self.read(resource)

    def test_receipt_is_required_and_unreported_feeling_is_unknown(self):
        first = self.offer("first.txt", "article:one")
        receipt = self.read(first)
        other = self.offer("other.txt", "article:two")
        self.assertFalse(appraise(self.k.state(self.session), "article:one")["known"])
        self.assertFalse(self.observe(other, receipt, pleasure=.8))
        self.assertFalse(self.observe(first, "nonexistent", pleasure=.8))
        self.assertTrue(self.observe(first, receipt, pleasure=.8, source_id="observed-feeling"))
        self.assertFalse(self.observe(first, receipt, discomfort=1))
        appraisal = appraise(self.k.state(self.session), "article:one")
        self.assertEqual(appraisal["direct"], .8)
        self.assertFalse(appraise(self.k.state(self.session), "article:two")["known"])

    def test_object_follows_mirror_and_reverses_after_new_opposed_experience(self):
        first = self.offer("first.txt", "article:one")
        first_receipt = self.read(first)
        self.assertTrue(self.observe(first, first_receipt, pleasure=1))
        alternate = self.offer("alternate.txt", "article:two", family="mirror")
        mirror = self.offer("mirror.txt", "article:one", family="mirror")
        self.assertEqual(self.ranked()["subject"], mirror)
        mirror_receipt = self.read(mirror)
        self.assertTrue(self.observe(mirror, mirror_receipt, discomfort=1))
        self.assertEqual(self.ranked()["subject"], alternate)
        self.assertLess(appraise(self.k.state(self.session), "article:one")["direct"], 0)
        self.read(alternate)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertFalse(self.k.advance(self.session)["handled"])

    def test_same_content_mirrors_share_one_revisit(self):
        first = self.offer("first.txt", "article:one", family="original")
        first_receipt = self.read(first)
        self.recollect(first, first_receipt)
        mirror = self.offer("mirror.txt", "article:one", family="mirror")
        self.read(mirror)
        plain = self.k.advance(self.session)
        self.assertIn(plain["resource"], (first, mirror))
        self.assertTrue(plain["object_revisit"])
        self.assertNotIn("reading_followup", plain)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.independent_read()
        revisit = self.k.advance(self.session)
        self.assertEqual(revisit["action"], "inquiry_contact")
        self.assertEqual(revisit["resource"], first)
        self.assertTrue(revisit["object_revisit"])
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertFalse(self.k.advance(self.session)["handled"])

    def test_one_real_revisit_only_under_same_question_even_after_restart(self):
        resource = self.offer("first.txt", "article:one", content="植物需要水。水量随物种变化。")
        original = self.read(resource)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        appraisal = self.recollect(resource, original)
        plain = self.k.advance(self.session)
        self.assertTrue(plain["object_revisit"])
        self.assertNotIn("reading_followup", plain)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        interruption = self.independent_read()
        path = self.fixture.root / "first.txt"
        path.write_text("植物需要水。雨季的水量还会变化。", encoding="utf-8")
        revisit = self.k.advance(self.session)
        self.assertEqual(revisit["action"], "inquiry_contact")
        self.assertTrue(revisit["object_revisit"])
        self.assertNotEqual(revisit["receipt_id"], original)
        self.assertEqual(revisit["new_observations"], 0)
        verification = revisit["reading_followup"]
        self.assertEqual(verification["interruption"]["receipt_id"], interruption)
        self.assertEqual(verification["appraisal_id"], appraisal)
        self.assertEqual(verification["question"]["anchor"], "植物需要水。")
        self.assertEqual(verification["answer"]["status"], "context_located")
        self.assertEqual(revisit["new_source_observations"], 1)
        snippet, = verification["new_source_observations"]
        self.assertEqual(snippet["quote"], "雨季的水量还会变化。")
        self.assertEqual(snippet["status"], "observed_uninterpreted")
        self.assertEqual(snippet["receipt_id"], revisit["receipt_id"])
        self.assertNotIn(snippet["quote"], [item["quote"] for item in self.fixture.need()["knowledge"].values()])
        self.k = LocalCognitiveKernel(self.fixture.orch)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertFalse(self.k.advance(self.session)["handled"])
        self.assertEqual(len(appraise(self.k.state(self.session), "article:one")["evidence"]["direct"]), 1)

    def test_same_interruption_is_spent_after_competing_legacy_sources(self):
        first = self.offer("first.txt", None, content="植物需要水。")
        first_receipt = self.read(first)
        second = self.offer("second.txt", None, content="植物的根会生长。")
        second_receipt = self.read(second)
        self.recollect(first, first_receipt, strength=.3)
        self.recollect(second, second_receipt, strength=.8)
        later = self.independent_read()
        self.assertEqual(len(self.ranked()["candidates"]), 2)
        selected = self.k.advance(self.session)
        self.assertEqual(selected["resource"], second)
        self.assertEqual(selected["reading_followup"]["interruption"]["receipt_id"], later)
        self.assertEqual(selected["reading_followup"]["answer"]["status"], "anchor_only")
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertFalse(self.k.advance(self.session)["handled"])

    def test_later_independent_activity_can_prompt_a_different_unused_anchor(self):
        source = self.offer("first.txt", None, content="植物需要水。植物会生长。")
        self.recollect(source, self.read(source))
        anchors = set()
        for index in range(2):
            interruption = self.independent_read(f"activity-{index}.txt", f"植物观察记录{index}。")
            step = self.k.advance(self.session)
            self.assertEqual(step["resource"], source)
            returned = step["reading_followup"]
            self.assertEqual(returned["interruption"]["receipt_id"], interruption)
            anchors.add(returned["question"]["anchor"])
            self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertEqual(anchors, {"植物需要水。", "植物会生长。"})
        self.independent_read("another.txt", "植物观察完毕。")
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")

    def test_existing_direct_preference_can_still_choose_one_simple_reread(self):
        resource = self.offer("first.txt", "article:one")
        original = self.read(resource)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertTrue(self.observe(resource, original, pleasure=.9))
        revisit = self.k.advance(self.session)
        self.assertTrue(revisit["object_revisit"])
        self.assertNotIn("reading_followup", revisit)
        self.assertNotEqual(revisit["receipt_id"], original)
        self.assertEqual(revisit["new_observations"], 0)
        self.k = LocalCognitiveKernel(self.fixture.orch)
        self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")
        self.assertFalse(self.k.advance(self.session)["handled"])

    def test_closure_and_disabled_file_access_block_both_return_routes(self):
        resource = self.offer("first.txt", "article:one")
        receipt = self.read(resource)
        self.recollect(resource, receipt)
        self.independent_read()
        open_state = self.k.state(self.session)
        self.assertIn("reading_followup", self.ranked()["selected"])
        state = self.k.state(self.session)
        state["dialogue"] = {"closed": True}
        self.k.save(self.session, state, "closed_dialogue_fixture", {})
        self.assertEqual(self.ranked()["operation"], "inquiry_wait")
        self.k.save(self.session, open_state, "reopened_dialogue_fixture", {})
        self.fixture.orch.tools.config.allow_filesystem = False
        self.assertEqual(self.ranked()["operation"], "inquiry_wait")

    def test_authored_work_counts_after_real_readback(self):
        resource = self.offer("first.txt", None)
        receipt = self.read(resource)
        self.recollect(resource, receipt)
        work = self.k.work.offer(self.session, "写一条独立记录", "test-independent-work",
                                kind="requested", literal="观察云层。")
        self.assertEqual(self.ranked()["operation"], "inquiry_wait")
        actions = []
        for _ in range(16):
            step = self.k.advance(self.session)
            actions.append(step.get("action"))
            if step.get("reading_followup"):
                break
        self.assertIn("write_file", actions)
        self.assertIn("read_file", actions)
        verification = step["reading_followup"]
        self.assertEqual(verification["resource_id"], resource)
        self.assertEqual(verification["interruption"]["kind"], "verified_work")
        self.assertEqual(verification["interruption"]["work_id"], work["need_id"])

    def test_receipt_success_and_content_resolution_are_separate(self):
        for changed, expected in ((None, "unavailable"), ("植物没有这里记得的那句。", "anchor_not_found")):
            with self.subTest(changed=changed):
                resource = self.offer(f"original-{expected}.txt", f"article:{expected}",
                                      content=f"植物是本次记录对象「{expected}」。")
                original = self.read(resource)
                self.recollect(resource, original, strength=.9)
                self.independent_read(f"independent-{expected}.txt", f"植物的形态记录「{expected}」。")
                path = self.fixture.root / f"original-{expected}.txt"
                if changed is None:
                    path.unlink()
                else:
                    path.write_text(changed, "utf-8")
                revisit = self.k.advance(self.session)
                self.assertEqual(revisit["resource"], resource)
                self.assertEqual(revisit["success"], changed is not None)
                self.assertEqual(revisit["reading_followup"]["answer"]["status"], expected)
                self.assertFalse(revisit["reading_followup"]["answer"]["content_answered"])
                self.assertEqual(self.k.advance(self.session)["action"], "inquiry_wait")

    def test_bound_production_ranks_the_object_term_once(self):
        self.k.prepare_session(self.session)
        with self.k.db._get_connection() as conn:
            conn.execute("UPDATE session_bindings SET channel='qq',bot_account='test-bot' "
                         "WHERE internal_session_id=?", (self.session,))
        self.k.desire.ensure(self.session)
        first = self.offer("first.txt", "article:one")
        self.assertTrue(self.observe(first, self.read(first), pleasure=.8))
        rival = self.offer("rival.txt", "article:two", family="mirror")
        mirror = self.offer("mirror.txt", "article:one", family="mirror")
        state = self.k.state(self.session)
        _, choice = self.k.select(state, session=self.session)
        self.assertEqual(choice["subject"], mirror)
        investment = choice["preverbal"]["investment"]
        compared = {item["subject"]: item["candidates"][0]["investment"]
                    for item in choice["preverbal"]["alternatives"] if item["kind"] == "read"}
        self.assertAlmostEqual(investment["object_investment"], .35 * .8)
        self.assertAlmostEqual(investment["instrumental_investment"], compared[rival])
        self.assertAlmostEqual(compared[mirror] - compared[rival], .35 * .8)
        self.assertIsNone(self.k.select(state, session=self.session, external_only=True))

    def test_liked_object_does_not_reopen_a_withdrawn_inquiry(self):
        resource = self.offer("first.txt", "article:one")
        self.assertTrue(self.observe(resource, self.read(resource), pleasure=1))
        state = self.k.state(self.session)
        interest, = [r for r in state["relations"] if r["predicate"] == "interested_in"]
        interest["status"] = "superseded"
        self.k.save(self.session, state, "interest_withdrawn_fixture", {})
        self.assertFalse(self.k.advance(self.session)["handled"])
        self.assertEqual(self.fixture.need()["wait_reason"], "interest_no_longer_supported")
        self.assertFalse(self.k.advance(self.session)["handled"])
