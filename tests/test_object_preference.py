import json
import unittest

from psyche.object_preference import appraise, associate, record_experience, revoke_association


class ObjectPreferenceTests(unittest.TestCase):
    def test_unknown_and_measured_neutral_are_distinct(self):
        state = {}
        unknown = appraise(state, "untouched")
        self.assertEqual(state, {})
        self.assertEqual((unknown["known"], unknown["value"]), (False, 0.))
        self.assertTrue(record_experience(state, "known", "neutral"))
        neutral = appraise(state, "known")
        self.assertEqual((neutral["known"], neutral["value"]), (True, 0.))
        self.assertEqual(neutral["evidence"]["direct"][0]["receipt_id"], "neutral")

    def test_direct_preference_is_specific_and_receipt_is_idempotent_after_restart(self):
        state = {}
        context = {"activity": ["measured-contact"]}
        record_experience(state, "plant", "receipt-1", pleasure=.65, discomfort=.15,
                          source_id="source-1", context=context)
        context["activity"].append("changed")
        state = json.loads(json.dumps(state))
        self.assertFalse(record_experience(state, "plant", "receipt-1", discomfort=1.))
        mixed = appraise(state, "plant")
        self.assertAlmostEqual(mixed["direct"], .5)
        self.assertEqual(mixed["direct_channels"], {"pleasure": .65, "discomfort": .15})
        self.assertEqual(mixed["evidence"]["direct"][0]["context"], {"activity": ["measured-contact"]})
        self.assertFalse(appraise(state, "other-plant")["known"])

    def test_association_uses_a_liked_person_or_thing_with_attribution(self):
        state = {}
        record_experience(state, "person", "welcome", pleasure=.8, source_id="meeting")
        record_experience(state, "plant", "visit", pleasure=.9)
        associate(state, "song", "person", "heard-together")
        associate(state, "leaf", "plant", "belongs-to")
        song = appraise(state, "song")
        self.assertGreater(song["indirect"], 0.)
        self.assertEqual(song["direct"], 0.)
        evidence = song["evidence"]["indirect"]["pleasure"]
        self.assertEqual((evidence["object_id"], evidence["association_id"]), ("person", "heard-together"))
        self.assertEqual(evidence["anchor_experiences"][0]["receipt_id"], "welcome")
        self.assertGreater(appraise(state, "leaf")["value"], song["value"])
        self.assertEqual(appraise(state, "song", exclude="meeting")["value"], 0.)
        self.assertEqual(appraise(state, "song", exclude=("heard-together",))["value"], 0.)

    def test_repeat_many_targets_and_cycles_do_not_amplify(self):
        state = {}
        record_experience(state, "person", "good", pleasure=1.)
        self.assertTrue(associate(state, "song", "person", "edge"))
        before = appraise(state, "song")["indirect"]
        self.assertFalse(associate(state, "song", "person", "edge", strength=.2))
        self.assertFalse(associate(state, "song", "song", "self"))
        associate(state, "room", "song", "song-played-there")
        associate(state, "person", "room", "lives-there")
        for index in range(10):
            anchor = f"person-{index}"
            record_experience(state, anchor, "good", pleasure=1.)
            associate(state, "song", anchor, f"edge-{index}")
        self.assertEqual(appraise(state, "song")["indirect"], before)
        self.assertEqual(appraise(state, "room")["value"], 0.)

    def test_new_negative_experience_can_outweigh_an_association_then_recover(self):
        state = {}
        record_experience(state, "person", "welcome", pleasure=1.)
        associate(state, "song", "person", "heard-together")
        self.assertGreater(appraise(state, "song")["value"], 0.)
        record_experience(state, "song", "early-play", pleasure=1.)
        record_experience(state, "song", "painful-play", discomfort=1.)
        mixed = appraise(state, "song")
        self.assertLess(mixed["value"], 0.)
        self.assertGreater(mixed["indirect_channels"]["pleasure"], 0.)
        self.assertGreater(mixed["direct_channels"]["pleasure"], 0.)
        self.assertGreater(mixed["direct_channels"]["discomfort"], mixed["direct_channels"]["pleasure"])
        record_experience(state, "song", "better-play", pleasure=1.)
        self.assertGreater(appraise(state, "song")["value"], 0.)

    def test_association_tracks_new_anchor_experience(self):
        state = {}
        record_experience(state, "person", "welcome", pleasure=1.)
        associate(state, "song", "person", "heard-together", strength=.6)
        self.assertGreater(appraise(state, "song")["indirect"], 0.)
        record_experience(state, "person", "boundary", discomfort=1.)
        revised = appraise(state, "song")
        self.assertLess(revised["indirect"], 0.)
        self.assertGreater(revised["indirect_channels"]["pleasure"], 0.)
        self.assertGreater(appraise(state, "song", exclude=("boundary",))["indirect"], 0.)

    def test_indirect_keeps_distinct_strongest_evidence_per_channel(self):
        state = {}
        record_experience(state, "friend", "good", pleasure=.9, discomfort=.2)
        record_experience(state, "venue", "bad", pleasure=.1, discomfort=.8)
        associate(state, "song", "friend", "shared")
        associate(state, "song", "venue", "concert")
        result = appraise(state, "song")
        self.assertEqual(result["indirect_channels"], {"pleasure": .18 * .9, "discomfort": .18 * .8})
        self.assertAlmostEqual(result["indirect"], .018)
        self.assertEqual(result["evidence"]["indirect"]["pleasure"]["object_id"], "friend")
        self.assertEqual(result["evidence"]["indirect"]["discomfort"]["object_id"], "venue")
        only_venue = appraise(state, "song", exclude="shared")
        self.assertLess(only_venue["indirect"], 0.)
        self.assertAlmostEqual(only_venue["indirect_channels"]["pleasure"], .018)

    def test_retracted_evidence_cannot_revive_on_replay_or_restart(self):
        state = {}
        record_experience(state, "friend", "good", pleasure=1.)
        associate(state, "song", "friend", "original")
        self.assertTrue(revoke_association(state, "song", "friend", "original", revocation_id="correction"))
        state = json.loads(json.dumps(state))
        self.assertFalse(revoke_association(state, "song", "friend", "original", revocation_id="correction"))
        self.assertFalse(associate(state, "song", "friend", "original"))
        revoked = appraise(state, "song")
        self.assertEqual((revoked["known"], revoked["indirect"]), (False, 0.))
        self.assertEqual(revoked["evidence"]["revoked_associations"], [{
            "object_id": "friend", "association_id": "original", "strength": 1., "revocation_ids": ["correction"],
        }])
        self.assertAlmostEqual(appraise(state, "song", exclude="correction")["indirect"], .18)
        self.assertTrue(revoke_association(state, "song", "friend", "original", revocation_id="explicit-withdrawal"))
        self.assertEqual(appraise(state, "song", exclude="correction")["indirect"], 0.)
        self.assertTrue(associate(state, "song", "friend", "new-event", strength=.5))
        self.assertAlmostEqual(appraise(state, "song")["indirect"], .09)

    def test_invalid_values_do_not_leave_partial_state(self):
        state = {}
        with self.assertRaises(ValueError):
            record_experience(state, "plant", "receipt", pleasure=float("nan"))
        with self.assertRaises(ValueError):
            associate(state, "song", "person", "edge", strength=2.)
        self.assertEqual(state, {})


if __name__ == "__main__":
    unittest.main()
