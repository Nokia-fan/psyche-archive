from contextlib import closing
import sqlite3
import unittest

from psyche.article_genre import ArticleGenreMemory, _document


def _mappings(text):
    with closing(sqlite3.connect(":memory:")) as db:
        return ArticleGenreMemory(db, semantic_encoder=None).assess(text)["reference_mappings"]


class ArticleReferenceTests(unittest.TestCase):
    def test_same_form_can_name_different_things_and_repeat_within_a_paragraph(self):
        text = (
            "大家把东岸那座浮桥叫作青龙。青龙今天封桥检修。"
            "\n\n青龙还在原处。这里的青龙指渡船。青龙今天停在码头。"
        )
        mappings = _mappings(text)
        self.assertEqual([(m["form"], m["usage"], m["referent"]) for m in mappings], [
            ("青龙", "name", "东岸那座浮桥"),
            ("青龙", "bound_name", "东岸那座浮桥"),
            ("青龙", "definition", "渡船"),
            ("青龙", "bound_name", "渡船"),
        ])
        for mapping in mappings:
            for key, prefix in (("form", ""), ("referent", "referent_"), ("evidence", "evidence_")):
                self.assertEqual(mapping[key], text[mapping[prefix + "start"]:mapping[prefix + "end"]])
        self.assertEqual(mappings[-1]["evidence"], "青龙今天停在码头。")

    def test_quote_frame_compares_speech_book_and_simile_occurrences(self):
        mappings = _mappings("木偶说：“月亮！”绘本里写着：“月亮说道：‘我来了。’”灯光宛如“月亮”。")
        self.assertEqual([(m["form"], m["usage"], m["referent"]) for m in mappings], [
            ("月亮！", "direct_speech", None),
            ("月亮说道：‘我来了。’", "embedded_quote", None),
            ("我来了。", "direct_speech", None),
            ("月亮", "simile", "灯光"),
        ])
        self.assertEqual(mappings[1]["source_role"], "绘本")

    def test_a_name_does_not_erase_an_actor_enacting_fantasy(self):
        text = "影子叫作“魔法”。魔法走进了院子。后来影子开口，请月亮帮忙。"
        document = _document(text)
        self.assertIn("inanimate_agency", document.spans)
        self.assertNotIn("impossible_premise", document.spans)
        self.assertEqual([r.usage for r in document.reference_mappings], ["name", "bound_name"])
        self.assertEqual(document.reference_mappings[0].as_dict(text)["referent"], "影子")

    def test_switch_controls_the_features_and_public_evidence(self):
        text = "柜台上摆着儿童剧本《公主变成了小鸟》。我看了半天才走到门口。"
        old = _document(text, reference_mapping=False)
        new = _document(text, reference_mapping=True)
        self.assertIn("impossible_premise", old.spans)
        self.assertNotIn("impossible_premise", new.spans)
        self.assertIn("quoted_or_staged_material", new.spans)
        with closing(sqlite3.connect(":memory:")) as db:
            disabled = ArticleGenreMemory(db, semantic_encoder=None, reference_mapping=False)
            self.assertEqual(disabled.assess(text)["reference_mappings"], [])
        self.assertIsNone(_mappings(text)[0]["referent"])
        self.assertEqual(_mappings(text)[0]["source_role"], "剧本")

    def test_reverse_and_contrastive_definitions_are_source_grounded(self):
        text = (
            "值班员把新泵称为沉钟。"
            "文中所说的金鱼并非动物，而是抽水机。"
            "库房角落的气阀才是冰花。"
        )
        self.assertEqual([(r["form"], r["referent"]) for r in _mappings(text)],
                         [("沉钟", "新泵"), ("金鱼", "抽水机"), ("冰花", "库房角落的气阀")])

    def test_reference_to_object_can_support_grounded_actions(self):
        literal = ("电站把贴有条形码的新泵叫作妖精，旧泵的检修记录先录入台账。"
                   "昨天下午电工带着备件赶到，按原表核对工单再把泵送回库房。")
        document = _document(literal)
        self.assertIn("mapping_grounded_activity", document.spans)
        self.assertNotIn("impossible_premise", document.spans)
        enacted = "搬运工叫它妖精。那天泵刚换下，柜台后的石头开口问起备件的去向。"
        self.assertIn("inanimate_agency", _document(enacted).spans)
        self.assertNotIn("mapping_grounded_activity", _document(enacted).spans)

    def test_quotes_and_commas_do_not_break_a_complete_naming_relation(self):
        text = (
            "档案里多次出现「沙燕」。馆员谈到『沙燕』，指的是东线的通信车。"
            "他们用浅月称呼站房里备用的电台。小窗是楼顶气象仪的代号。"
            "节目单把午间五分钟的音乐节目登记为《回旋》。"
        )
        mappings = _mappings(text)
        self.assertEqual([(m["form"], m["usage"], m["referent"]) for m in mappings], [
            ("沙燕", "bound_name", "东线的通信车"),
            ("沙燕", "definition", "东线的通信车"),
            ("浅月", "name", "站房里备用的电台"),
            ("小窗", "name", "楼顶气象仪"),
            ("回旋", "work_title", "午间五分钟的音乐节目"),
        ])
        self.assertEqual(mappings[1]["evidence"], "馆员谈到『沙燕』，指的是东线的通信车。")
        for mapping in mappings:
            self.assertEqual(mapping["referent"], text[mapping["referent_start"]:mapping["referent_end"]])

    def test_title_categories_and_competing_bindings_remain_distinct(self):
        text = (
            "《河岸》是小说。《夕照》是一段周三下午采集的实地录音。"
            "昨晚报表上写着「浅月」二字。浅月是备用电台的名字。"
            "这一栏的浅月也是旧显示屏的代号。"
        )
        bare_title, titled_work, unresolved, first, second = _mappings(text)
        self.assertEqual((bare_title["referent"], bare_title["source_role"]), (None, "小说"))
        self.assertEqual(titled_work["referent"], "一段周三下午采集的实地录音")
        self.assertIsNone(unresolved["referent"])
        self.assertEqual(first["referent"], "备用电台")
        self.assertEqual(second["referent"], "旧显示屏")


if __name__ == "__main__":
    unittest.main()
