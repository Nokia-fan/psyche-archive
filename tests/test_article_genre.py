from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

import unittest

from psyche.article_genre import ArticleGenreMemory, _document, _fit_semantics, _grounded_article


STORIES = (
    "从前，石头开口说话。小野猫问：‘谁在唱歌？’后来它们商量了一路，终于找到丢失的影子。",
    "有一天，兔子对松鼠说：“别着急！”松鼠想了想，决定借仙女的魔法。第二天，它们终于找到了回家的小路。",
)
EXPLAINERS = (
    "你有没有想过，为什么隔着玻璃还能看见阳光？这是因为光线能够穿过玻璃。有些材料会吸收光线，因此看起来不透明。",
    "为什么夏天在屋里使用风扇会凉快？当空气流过皮肤，水分蒸发就会加快。换句话说，空气带走的不只是热量。",
)
NEW_EXPLAINER = "你有没有想过，为什么灯泡外面摸起来会烫手？这是因为一点点能量被转化为热量。当灯罩很薄，热量就容易传到外面。"
NEWS = (
    "本报记者近日在湾区举行的论坛接受采访。有关部门发布工程预算，负责人介绍，后续方案将在公示期结束后提交审批。",
    "据市交通局发布的消息，轨道交通施工将于下月暂停。记者采访施工单位负责人后获悉，工期可能延续至秋季。",
)


def _labels(story, science):
    return {"fairy_tale": story, "popular_science": science}


def _train(memory):
    for i, text in enumerate(STORIES):
        memory.teach(f"story-{i}", text, _labels(True, False))
    for i, text in enumerate(EXPLAINERS):
        memory.teach(f"explainer-{i}", text, _labels(False, True))


class ArticleGenreTests(unittest.TestCase):
    def test_simile_and_nickname_are_separate_from_enacted_fantasy(self):
        human = (
            '祖母把那台小机器叫作“会唱歌的箱子”，因为每次按下开关它都会放唱片。'
            '她端着饭碗走到柜台旁，递给我一张纸。她还记得多年前想抄的歌，今天把歌名抄给了我。'
        )
        imagined = (
            '祖母把一张写满歌名的纸放在柜台上。箱子开口唱歌，纸船想给朋友唱歌。'
            '过了一会儿，纸船把它带到海边，两位朋友一起送信。'
        )
        ordinary = _document(human)
        assert "figurative_language_in_human_activity" in ordinary.spans
        assert "inanimate_agency" not in ordinary.spans
        assert _grounded_article(ordinary)
        enacted = _document(imagined)
        assert "inanimate_agency" in enacted.spans
        assert not _grounded_article(enacted)

    def test_semantic_fit_balances_one_sided_teaching_counts(self):
        rows = [(_document(f"教学文章 {index}"), index < 2, (str(index),), str(index)) for index in range(12)]
        vectors = {str(index): (1.0, 0.0) if index < 2 else (0.0, 1.0) for index in range(12)}
        coefficients, bias, _ = _fit_semantics(rows, vectors)
        self.assertAlmostEqual(coefficients[0] + bias, -(coefficients[1] + bias), places=12)
        assert coefficients[0] + bias > 0.5

    def test_independent_local_episodes_support_mixed_article(self):
        story = '从前，纸船想给朋友唱歌。汤匙跳上桌子，问：“你会选哪首曲子？”'
        article = (
            story + "空气会传递振动。声波的传播速度取决于材料和温度。当温度升高时，空气中的声音通常传播得更快。"
            "两者在相同条件下也会产生不同音色。"
        )

        class Encoder:
            def encode_many(self, texts):
                vectors = []
                for text in texts:
                    if text in STORIES or ("汤匙跳上桌子" in text and len(text) < 65):
                        vectors.append((1.0, 0.0))
                    elif text == article:
                        vectors.append((0.72, 0.80))
                    else:
                        vectors.append((0.0, 1.0))
                return vectors

        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=Encoder())
            _train(memory)
            facets = memory.assess(article)["facets"]
            assert {facet["verdict"] for facet in facets.values()} == {"yes"}
            fairy = facets["fairy_tale"]
            assert fairy["score_components"]["whole_article_semantics"] < 0
            assert fairy["score_components"]["local_episode"] > 0
            for facet in facets.values():
                episode = next(item for item in facet["evidence"] if item["feature"] == "local_episode")
                assert article[episode["start"]:episode["end"]] == episode["text"]
            assert facets["fairy_tale"]["evidence"][-1]["start"] < facets["popular_science"]["evidence"][-1]["start"]

    def test_unstructured_excerpt_is_not_a_negative_fairy_tale_judgment(self):
        fragments = (
            "她仍然站在屋檐下面。落下来的雨水沿着窗玻璃往下滑。她把手缩回袖子里。",
            "一辆灰色的旧车安静地停在路边。雨点沿着窗玻璃一点一点往下滑。她把沾湿的手指缩回袖子里。",
        )
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=None)
            _train(memory)
            for fragment in fragments:
                fairy = memory.assess(fragment)["facets"]["fairy_tale"]
                assert fairy["verdict"] == "unknown"
                assert fairy["reason"] == "fragment_without_work_structure"
            # A complete setup and ending can establish the genre at a similar length.
            assert memory.assess(STORIES[1])["facets"]["fairy_tale"]["verdict"] == "yes"

    def test_semantic_signal_and_examples_are_reported_independently_of_excerpts(self):
        class Encoder:
            def encode_many(self, texts):
                return [(1.0, 0.0) if text in STORIES else (0.0, 1.0) for text in texts]

        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=Encoder())
            assert memory.assess(NEW_EXPLAINER)["facets"]["popular_science"]["reason"] == "insufficient_teaching"
            _train(memory)
            facet = memory.assess(NEW_EXPLAINER)["facets"]["popular_science"]
            assert facet["verdict"] == "yes"
            assert facet["reason"] == "learned_article_semantics"
            assert facet["score_components"]["whole_article_semantics"] > 0.3
            reference = facet["supporting_examples"][0]
            body = EXPLAINERS[int(reference["id"].split("-")[1])]
            assert reference["excerpt"] == body[:90]
            assert reference["excerpt_truncated"] == (len(body) > 90)
            assert reference["semantic_similarity"] == 1.0
            assert memory.assess("为什么屋里会热？")["facets"]["popular_science"]["verdict"] == "unknown"

    def test_later_article_spans_can_support_the_same_negative_verdict(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn, semantic_encoder=None)
            _train(memory)
            for index, news in enumerate(NEWS):
                memory.teach(f"news-{index}", news, _labels(False, False))
            body = (
                "本报记者近日获悉，有关部门将在本周四举行客运班次协调会。"
                "在整整三个小时的会议之后，附近的临时车站会推迟上客，末班车会等候最后一批乘客。"
                "次日，通讯员从另一场发布会上获悉，新的运行方案下周将会重新讨论。"
            )
            fairy = memory.assess(body)["facets"]["fairy_tale"]
            assert fairy["verdict"] == "no"
            assert fairy["score_components"]["whole_article_semantics"] is None
            assert any(item["occurrences_in_other_regions"] for item in fairy["evidence"])

    def test_partial_teaching_leaves_other_facet_unlabeled_and_can_be_completed(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn)
            for index, (story, explainer) in enumerate(zip(STORIES, EXPLAINERS)):
                memory.teach(f"story-{index}", story, {"fairy_tale": True})
                memory.teach(f"explainer-{index}", explainer, {"fairy_tale": False})
            facets = memory.assess(NEW_EXPLAINER)["facets"]
            assert facets["fairy_tale"]["verdict"] == "no"
            assert facets["popular_science"]["reason"] == "insufficient_teaching"
            _train(memory)
            memory.teach("explainer-0", EXPLAINERS[0], {"fairy_tale": False})
            assert memory.assess(NEW_EXPLAINER)["facets"]["popular_science"]["verdict"] == "yes"
            for incorrect in (None, False, {}, {"fairy_tale": 1}, {"history": True}):
                with self.assertRaises(ValueError):
                    memory.teach("invalid", NEW_EXPLAINER, incorrect)

    def test_facets_can_both_apply_or_both_be_absent(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            memory = ArticleGenreMemory(conn)
            _train(memory)
            for index, (story, explainer, news) in enumerate(zip(STORIES, EXPLAINERS, NEWS)):
                memory.teach(f"hybrid-{index}", story + explainer, _labels(True, True))
                memory.teach(f"news-{index}", news, _labels(False, False))
            hybrid = "有一天，风儿开口问：“快去哪里？”小月亮只好向精灵请求帮忙。后来，小月亮终于看见云彩。" + NEW_EXPLAINER
            news = "本报记者近日获悉，有关部门将在本周四举行客运班次协调会，据负责人介绍，临时车站的运行时间将会推迟。"
            assert {facet["verdict"] for facet in memory.assess(hybrid)["facets"].values()} == {"yes"}
            assert {facet["verdict"] for facet in memory.assess(news)["facets"].values()} == {"no"}

    def test_generalization_and_evidence_survive_restart(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        filename = Path(directory.name) / "genre.sqlite"
        conn = sqlite3.connect(filename)
        memory = ArticleGenreMemory(conn)
        assert memory.assess(NEW_EXPLAINER)["facets"]["popular_science"]["reason"] == "insufficient_teaching"
        _train(memory)
        before = memory.assess(NEW_EXPLAINER)
        assert before["facets"]["popular_science"]["verdict"] == "yes"
        assert before["facets"]["fairy_tale"]["verdict"] == "no"
        for facet in before["facets"].values():
            assert len(facet["evidence"]) >= 2
            for evidence in facet["evidence"]:
                assert evidence["text"] == NEW_EXPLAINER[evidence["start"]:evidence["end"]]
            assert facet["supporting_examples"][0]["id"].startswith("explainer-")
        conn.close()
        with closing(sqlite3.connect(filename)) as reopened:
            assert ArticleGenreMemory(reopened).assess(NEW_EXPLAINER) == before


    def test_conflicting_teaching_is_facet_specific_and_updates(self):
        with sqlite3.connect(":memory:") as conn:
            memory = ArticleGenreMemory(conn)
            _train(memory)
            memory.teach("duplicate", EXPLAINERS[0], _labels(True, True))
            facets = memory.assess(EXPLAINERS[0])["facets"]
            assert facets["fairy_tale"]["reason"] == "contradictory_teaching"
            assert {row["id"] for row in facets["fairy_tale"]["supporting_examples"]} == {"explainer-0", "duplicate"}
            assert facets["popular_science"]["verdict"] == "yes"
            memory.teach("duplicate", EXPLAINERS[0], _labels(False, True))
            assert memory.assess(EXPLAINERS[0])["facets"]["fairy_tale"]["verdict"] == "no"
            with self.assertRaisesRegex(ValueError, "different article body"):
                memory.teach("duplicate", EXPLAINERS[1], _labels(False, True))


    def test_unsupported_context_and_keyword_only_abstain(self):
        with sqlite3.connect(":memory:") as conn:
            memory = ArticleGenreMemory(conn)
            _train(memory)
            for facet in memory.assess(NEW_EXPLAINER, context="teasing")["facets"].values():
                assert facet["reason"] == "unsupported_context"
            keywords = "温度温度，振动振动，密度密度，热量热量，结构结构，浓度浓度，压力压力，气压气压。"
            assert {value["verdict"] for value in memory.assess(keywords)["facets"].values()} == {"unknown"}


    def test_teach_respects_existing_transaction(self):
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE unrelated(value)")
            conn.execute("INSERT INTO unrelated VALUES (5)")
            memory = ArticleGenreMemory(conn)
            memory.teach("story", STORIES[0], _labels(True, False))
            conn.rollback()
            assert conn.execute("SELECT COUNT(*) FROM unrelated").fetchone()[0] == 0
            assert ArticleGenreMemory(conn).assess(NEW_EXPLAINER)["taught_samples"] == 0
