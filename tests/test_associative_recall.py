import unittest

from psyche.associative_recall import associative_recall


def state_fixture():
    return {
        "terms": {
            "t_button": {"kind": "object", "label": "蓝纽扣", "world": "w1", "source": "s1"},
            "t_boat": {"kind": "object", "label": "纸船", "world": "w1", "source": "s2"},
            "t_other": {"kind": "object", "label": "蓝纽扣", "world": "w2", "source": "s3"},
            "t_scarf": {"kind": "object", "label": "青绿的围巾", "world": "w1", "source": "s5"},
            "t_closet": {"kind": "object", "label": "衣柜", "world": "w1", "source": "s6"},
            "t_english": {"kind": "object", "label": "ultramarine-threaded keepsake", "world": "w1", "source": "s8"},
        },
        "atoms": {
            "+a1": {"roles": {"speaker": ["speaker", "lu"], "object": "t_button"}},
            "+a2": {"roles": {"speaker": ["speaker", "lu"], "object": "t_boat"}},
            "+a3": {"roles": {"speaker": ["speaker", "other"], "object": "t_other"}},
            "+a5": {"world": "w1", "roles": {"object": "t_scarf", "location": "t_closet"}},
            "+a6": {"world": "w1", "roles": {"object": "t_closet"}},
            "+a7": {"world": "w1", "roles": {"object": "t_scarf", "location": "t_closet"}},
        },
        "memories": {
            "m1": {"cues": ["t_button"], "quote": "蓝纽扣在纸船里。", "quote_source": "s1",
                   "sources": ["s1"], "traces": [[100, 1.0], [200, .5]], "world": "w1", "head": "+a1", "body": []},
            "m2": {"cues": ["t_boat"], "quote": "我把纸船放在桌上。", "quote_source": "s2",
                   "sources": ["s2"], "traces": [[150, .5]], "world": "w1", "head": "+a2", "body": []},
            "m3": {"cues": ["t_other"], "quote": "另一个世界里的蓝纽扣。", "quote_source": "s3",
                   "sources": ["s3"], "traces": [[180, 1.0]], "world": "w2", "head": "+a3", "body": []},
            "m4": {"cues": ["t_button"], "quote": "我把它放在抽屉里。", "quote_source": "s4",
                   "sources": ["s4"], "traces": [[210, .4]], "world": "w1", "head": "+a1", "body": []},
            "m5": {"cues": ["t_scarf"], "quote": "青绿的围巾挂在门边。", "quote_source": "s5",
                   "sources": ["s5"], "traces": [[210, .4]], "world": "w1", "head": "+a5", "body": []},
            "m6": {"cues": ["t_closet"], "quote": "后来把它放进衣柜。", "quote_source": "s6",
                   "sources": ["s6"], "traces": [[220, .3]], "world": "w1", "head": "+a6", "body": []},
            "m7": {"cues": ["t_scarf"], "quote": "围巾放在窗边。", "quote_source": "s7",
                   "sources": ["s7"], "traces": [[215, .2]], "world": "w1", "head": "+a7", "body": []},
            "m8": {"cues": ["t_english"], "quote": "The ultramarine-threaded keepsake was on the shelf.", "quote_source": "s8",
                   "sources": ["s8"], "traces": [[215, .2]], "world": "w1", "head": "+a6", "body": []},
            "m9": {"cues": ["t_scarf"], "quote": "只属于另一位说话人的围巾记录。", "quote_source": "s9",
                   "sources": ["s1", "s9"], "traces": [[230, .2]], "world": "w1", "head": "+a7", "body": []},
        },
        "disputed": {},
    }


def social_fixture():
    return {"assertions": [
        {"status": "active", "mode": "reported", "source_id": "s1", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s2", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s3", "attribution": "other"},
        {"status": "active", "mode": "reported", "source_id": "s4", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s5", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s6", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s7", "attribution": "other"},
        {"status": "active", "mode": "reported", "source_id": "s8", "attribution": "lu"},
        {"status": "active", "mode": "reported", "source_id": "s9", "attribution": "other"},
    ]}


class AssociativeRecallTests(unittest.TestCase):
    def test_elapsed_time_and_repeated_experience_change_exact_label_ranking(self):
        state = state_fixture()
        base = state["memories"]["m1"]
        state["memories"] = {
            "older": dict(base, traces=[[0, 1.]]),
            "recent": dict(base, traces=[[3600, 1.]]),
        }
        def scores():
            return {hit["memory_id"]: hit["score"] for hit in
                    associative_recall(state, query="蓝纽扣", now=3600, world="w1")}
        before = scores()
        self.assertGreater(before["recent"], before["older"])
        state["memories"]["older"]["traces"].append([20, 1.])
        self.assertGreater(scores()["older"], before["recent"])
    def test_structured_term_match_preserves_memory_quote_and_source(self):
        hits = associative_recall(state_fixture(), query="蓝纽扣", now=250, world="w1")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["memory_id"], "m1")
        self.assertEqual(hits[0]["source_id"], "s1")
        self.assertEqual(hits[0]["quote"], "蓝纽扣在纸船里。")
        self.assertEqual(hits[0]["matched_cues"][0]["term_id"], "t_button")

    def test_attribute_only_match_is_weak_candidate_in_long_chinese_question(self):
        hits = associative_recall(state_fixture(), query="我刚才提到的那个蓝色东西到底放在哪里了？", now=250, world="w1")
        self.assertTrue(hits)
        button = next(h for h in hits if h["memory_id"] == "m1")
        match = next(c for c in button["matched_cues"] if c["term_id"] == "t_button")
        self.assertEqual(match["match"], "lexical_candidate")
        self.assertLess(match["strength"], .58)

    def test_distant_attribute_word_and_shared_referent_recall_other_experience(self):
        hits = associative_recall(state_fixture(), query="绿色的东西后来放在哪里了？", now=250, world="w1")
        self.assertTrue(hits)
        scarf_hits = [h for h in hits if h["memory_id"] in ("m5", "m6")]
        self.assertEqual({h["memory_id"] for h in scarf_hits}, {"m5", "m6"})
        self.assertTrue(all(h["matched_cues"][0]["match"] in ("lexical_candidate", "propagated_candidate") for h in scarf_hits))
        closet = next(h for h in scarf_hits if h["memory_id"] == "m6")
        self.assertTrue(any(step["kind"] == "grounded_relation" for step in closet["path"]))

    def test_partial_long_chinese_and_single_hanzi_are_weak_candidates(self):
        long_query = "你还记得那条青绿丝绒围巾后来放在哪里吗？"
        hits = associative_recall(state_fixture(), query=long_query, now=250, world="w1")
        scarf = next(h for h in hits if h["memory_id"] == "m5")
        self.assertEqual(scarf["matched_cues"][0]["match"], "lexical_candidate")
        one_char = associative_recall(state_fixture(), query="绿", now=250, world="w1")
        green = next(h for h in one_char if h["memory_id"] == "m5")
        self.assertEqual(green["matched_cues"][0]["match"], "lexical_candidate")

    def test_long_english_cue_matches_long_term_label(self):
        hits = associative_recall(state_fixture(), query="Do you recall the ultramarine-threaded keepsake?", now=250, world="w1")
        self.assertIn("m8", [h["memory_id"] for h in hits])
        hit = next(h for h in hits if h["memory_id"] == "m8")
        self.assertEqual(hit["matched_cues"][0]["match"], "lexical_candidate")

    def test_speaker_scope_filters_propagation_and_shared_sources_before_traversal(self):
        hits = associative_recall(state_fixture(), social_fixture(), query="绿", now=250, world="w1", speaker="lu")
        self.assertNotIn("m7", [h["memory_id"] for h in hits])
        self.assertNotIn("m9", [h["memory_id"] for h in hits])
        for hit in hits:
            self.assertNotIn("s7", hit["source_refs"])
            self.assertTrue(all("s7" not in row["source_refs"] for row in hit["shared_term_memories"]))

    def test_world_and_speaker_are_hard_scope_boundaries(self):
        self.assertFalse(associative_recall(state_fixture(), social_fixture(), query="蓝纽扣", now=250, world="w1", speaker="other"))
        hits = associative_recall(state_fixture(), social_fixture(), query="蓝纽扣", now=250, world="w2", speaker="other")
        self.assertEqual([h["memory_id"] for h in hits], ["m3"])

    def test_conflicted_memory_is_not_presented_as_recalled_fact(self):
        state = state_fixture()
        state["disputed"]["a1"] = ["m1", "opposing"]
        hits = associative_recall(state, query="蓝纽扣", now=250, world="w1")
        self.assertNotIn("m1", [h["memory_id"] for h in hits])

    def test_no_unrelated_lexical_negative_control(self):
        hits = associative_recall(state_fixture(), query="木星轨道上有一只鲸鱼吗？", now=250, world="w1")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
