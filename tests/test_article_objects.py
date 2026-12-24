from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from psyche.article_genre import ArticleGenreMemory
from tests.test_article_genre import STORIES, _train


class ArticleObjectTests(unittest.TestCase):
    def test_distinct_forms_can_share_a_single_evidenced_object(self):
        article = "登记员把这枚青铜印章称为河马，也叫它老船长。老船长今天送回库房。柜台上写着「散会」。"
        with closing(sqlite3.connect(":memory:")) as conn:
            review = ArticleGenreMemory(conn, semantic_encoder=None).assess(article)
        first, second, repeated, unknown = review["reference_mappings"]
        self.assertEqual([first["form"], second["form"], repeated["form"]], ["河马", "老船长", "老船长"])
        object_id = first["object_id"]
        self.assertIsNotNone(object_id)
        self.assertEqual(second["object_id"], object_id)
        self.assertEqual(repeated["object_id"], object_id)
        self.assertIsNone(unknown["object_id"])
        self.assertEqual(list(review["referent_objects"]), [object_id])
        target = review["referent_objects"][object_id]
        self.assertEqual(article[target["anchor_start"]:target["anchor_end"]], "这枚青铜印章")
        self.assertEqual(target["article_id"], review["article_id"])
        self.assertEqual(len(target["evidence_spans"]), 2)

    def test_identical_words_at_distinct_anchors_do_not_merge(self):
        article = "大家把备用电台叫作浅月。工作人员把备用电台叫作浅月。有人提到「浅月」。"
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=None)
            source_a = memory.assess(article, article_id="source-a")
            source_b = memory.assess(article, article_id="source-b")
            self.assertEqual(source_a, memory.assess(article, article_id="source-a"))
        first, second, unknown = source_a["reference_mappings"]
        self.assertEqual(first["referent"], second["referent"])
        self.assertNotEqual(first["object_id"], second["object_id"])
        self.assertIsNone(unknown["object_id"])
        self.assertFalse(source_a["referent_objects"].keys() & source_b["referent_objects"].keys())

    def test_genre_concepts_and_contextual_aliases_survive_reopening(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "article.sqlite"
            with closing(sqlite3.connect(path)) as conn:
                memory = ArticleGenreMemory(conn, semantic_encoder=None)
                before = conn.execute("PRAGMA schema_version").fetchone()
                assessment = memory.assess("一篇文章。")
                fairy_tale = assessment["facets"]["fairy_tale"]["concept_id"]
                self.assertEqual(fairy_tale, assessment["facet_concepts"]["fairy_tale"]["id"])
                self.assertEqual(memory.resolve_genre_alias("童话")["concept_id"], fairy_tale)
                self.assertEqual(memory.resolve_genre_alias("ＦＡＩＲＹ Tale")["concept_id"], fairy_tale)
                fairy = memory.resolve_genre_alias("fairy")["concept_id"]
                self.assertEqual(memory.get_genre_concept(fairy)["kind"], "character_type")
                story = memory.resolve_genre_alias("故事")["concept_id"]
                self.assertIn(story, memory.get_genre_concept(fairy_tale)["broader_ids"])
                self.assertEqual(before, conn.execute("PRAGMA schema_version").fetchone())
                memory.define_genre_alias("fairy", fairy_tale, context="课堂简称", language="en")
                memory.define_genre_alias("课文二", fairy_tale, context={"world": "课堂"})
            with closing(sqlite3.connect(path)) as conn:
                memory = ArticleGenreMemory(conn, semantic_encoder=None)
                ambiguous = memory.resolve_genre_alias("fairy")
                self.assertEqual(ambiguous["status"], "ambiguous")
                self.assertIsNone(ambiguous["concept_id"])
                self.assertEqual({c["id"] for c in ambiguous["candidates"]}, {fairy, fairy_tale})
                self.assertEqual(memory.resolve_genre_alias("fairy", context="课堂简称")["concept_id"], fairy_tale)
                self.assertEqual(memory.resolve_genre_alias("fairy", context="人物列表")["concept_id"], fairy)
                self.assertEqual(memory.resolve_genre_alias("课文二")["status"], "context_required")
                self.assertEqual(memory.resolve_genre_alias("课文二", context={"world": "另一门课"})["status"], "unknown")
                self.assertEqual(memory.resolve_genre_alias("课文二", context={"world": "课堂"})["concept_id"], fairy_tale)

    def test_contextual_designation_calls_the_same_learned_facet(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=None)
            self.assertIsNone(memory.assess_named_facet(STORIES[0], "童话")["assessment"])
            _train(memory)
            expected = memory.assess(STORIES[0])["facets"]["fairy_tale"]
            self.assertEqual(memory.assess_named_facet(STORIES[0], "fairy tale")["assessment"], expected)
            memory.define_genre_alias("fairy", expected["concept_id"], context="课堂简称")
            self.assertIsNone(memory.assess_named_facet(STORIES[0], "fairy")["assessment"])
            self.assertIsNone(memory.assess_named_facet(STORIES[0], "fairy", designation_context="人物列表")["assessment"])
            named = memory.assess_named_facet(STORIES[0], "fairy", designation_context="课堂简称")
            self.assertEqual(named["assessment"], expected)
