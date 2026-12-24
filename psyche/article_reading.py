"""The owner's Chinese article-reading exercise and its initial teaching sessions."""
from hashlib import sha256
import json
from pathlib import Path

from psyche.article_genre import ArticleGenreMemory


LESSONS = Path(__file__).with_name("data") / "article_genre_lessons.json"
COURSE = "literal-genre-zh-v2"


def article_memory(conn):
    memory = ArticleGenreMemory(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS article_reading_courses (course TEXT PRIMARY KEY)")
    if conn.execute("SELECT 1 FROM article_reading_courses WHERE course=?", (COURSE,)).fetchone():
        return memory
    # SQLite savepoints also work when an enclosing kernel transaction owns the connection.
    conn.execute("SAVEPOINT teach_initial_article_course")
    try:
        inserted = conn.execute("INSERT OR IGNORE INTO article_reading_courses VALUES (?)", (COURSE,)).rowcount
        if inserted:
            examples = json.loads(LESSONS.read_text(encoding="utf-8"))
            for example in sorted(examples, key=lambda item: item["lesson"]):
                labels = {facet: example[facet] for facet in ("fairy_tale", "popular_science")}
                memory.teach("course/" + example["id"], example["text"], labels)
    except Exception:
        conn.execute("ROLLBACK TO teach_initial_article_course")
        raise
    finally:
        conn.execute("RELEASE teach_initial_article_course")
    return memory


def author_feedback(memory, text, labels):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请输入文章正文")
    example_id = "reader/" + sha256(text.encode("utf-8")).hexdigest()
    memory.teach(example_id, text, labels)
    return example_id
