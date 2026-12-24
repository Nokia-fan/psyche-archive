import sqlite3
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.blackbox_cognition import Subject
from tools.native_kernel_web import RequestError, Workbench
from psyche.article_genre import ArticleGenreMemory
from psyche.article_reading import LESSONS, article_memory, author_feedback


ARTICLE = "午休前她把走廊两扇窗关好，和老师在登记本上核对了钥匙的数目。下午交接班时，两个人又一起数了一遍。"


class ArticleReadingTest(unittest.TestCase):
    def test_scoped_classroom_name_through_workbench(self):
        with TemporaryDirectory() as folder:
            bench = Workbench(Path(folder))
            try:
                def lookup(form, **scope):
                    return bench.request("/api/article/resolve", {"form": form, **scope})
                genre = lookup("fairy tale")["concept_id"]
                character = lookup("fairy")["concept_id"]
                self.assertTrue(genre and character and genre != character)
                response = bench.request("/api/article/name", {"form": "fairy", "concept_id": genre, "context": "读书会简称"})
                self.assertEqual(response["concept_id"], genre)
                asked = bench.request("/api/article/ask", {"text": ARTICLE, "form": "fairy", "context": "读书会简称"})
                self.assertEqual(asked["assessment"], bench.request("/api/article/assess", {"text": ARTICLE})["facets"]["fairy_tale"])
                self.assertEqual(lookup("fairy", context="人物名册")["concept_id"], character)
                choices = bench.request("/api/article/concepts", {})["concepts"]
                self.assertIn(genre, [c["id"] for c in choices])
            finally:
                bench.close()

    def test_course_upgrade_preserves_existing_revisions_and_reader_feedback(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        old = ArticleGenreMemory(db, semantic_encoder=None)
        course = json.loads(LESSONS.read_text(encoding="utf-8"))
        for item in course:
            if item["lesson"] <= 6:
                old.teach("course/" + item["id"], item["text"], {"fairy_tale": item["fairy_tale"],
                                                                 "popular_science": item["popular_science"]})
        author_feedback(old, ARTICLE, {"fairy_tale": False})
        db.execute("CREATE TABLE article_reading_courses (course TEXT PRIMARY KEY)")
        db.execute("INSERT INTO article_reading_courses VALUES ('literal-genre-zh-v1')")
        article_memory(db)
        article_memory(db)
        self.assertEqual(db.execute("SELECT count(*) FROM article_genre_lessons").fetchone()[0], len(course) + 1)

    def test_kernel_reopens_lesson_and_keeps_context(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            subject = Subject(path)
            try:
                initial = subject.k.assess_article(ARTICLE)
                subject.k.teach_article(ARTICLE, {"fairy_tale": False})
                learned = subject.k.assess_article(ARTICLE)
                self.assertEqual(initial["taught_samples"] + 1, learned["taught_samples"])
            finally:
                subject.close()
            subject = Subject(path)
            try:
                self.assertEqual(subject.k.assess_article(ARTICLE), learned)
                indirect = subject.k.assess_article(ARTICLE, context="ironic_remark")
                self.assertTrue(all(f["verdict"] == "unknown" for f in indirect["facets"].values()))
            finally:
                subject.close()

    def test_workbench_corrections_survive_new_experiment(self):
        with TemporaryDirectory() as folder:
            bench = Workbench(Path(folder))
            try:
                with self.assertRaises(RequestError):
                    bench.request("/api/article/teach", {"text": ARTICLE, "labels": None})
                for labels in ({"fairy_tale": True}, {"popular_science": False}, {"fairy_tale": False}):
                    reply = bench.request("/api/article/teach", {"text": ARTICLE, "labels": labels})
                original = bench.request("/api/article/assess", {"text": ARTICLE})
                bench.new()
                self.assertEqual(original, bench.request("/api/article/assess", {"text": ARTICLE}))
                db = sqlite3.connect(Path(folder) / "article-learning.sqlite")
                try:
                    rows = db.execute("SELECT fairy_tale, popular_science FROM article_genre_lessons "
                                      "WHERE lesson_id=? ORDER BY revision", (reply["source_id"],)).fetchall()
                finally:
                    db.close()
                self.assertEqual(rows, [(1, None), (1, 0), (0, 0)])
            finally:
                bench.close()
