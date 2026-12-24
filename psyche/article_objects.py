"""Article-scoped evidence objects and a catalog of shared genre concepts."""

from collections.abc import Mapping
from hashlib import blake2b
import json

from .concept_reference import applicable, normalized


def _opaque_id(parts):
    encoded = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return blake2b(encoded, digest_size=16).hexdigest()


def article_scope(text, article_id):
    """Address one exact text revision within an optional caller-managed source."""
    if article_id is not None and (not isinstance(article_id, str) or not article_id.strip()):
        raise ValueError("article_id must be a nonempty string")
    return "article_" + _opaque_id((article_id, text))


def project_references(text, references, scope):
    objects = {}
    ids_by_anchor = {}
    mappings = []
    for ref in references:
        mapping = ref.as_dict(text)
        anchor = ref.referent_span
        mapping["object_id"] = None
        if anchor is not None:
            if anchor not in ids_by_anchor:
                object_id = "object_" + _opaque_id((scope, *anchor))
                ids_by_anchor[anchor] = object_id
                objects[object_id] = {
                    "id": object_id, "article_id": scope,
                    "anchor_start": anchor[0], "anchor_end": anchor[1], "evidence_spans": [],
                }
            mapping["object_id"] = ids_by_anchor[anchor]
            spans = objects[mapping["object_id"]]["evidence_spans"]
            span = list(ref.evidence_span)
            if span not in spans:
                spans.append(span)
        mappings.append(mapping)
    return mappings, objects


# IDs are assigned independently of all linguistic forms and facet keys.
FACET_CONCEPT_IDS = {
    "fairy_tale": "concept_72d0ac90cb9c49199b8a85e0db74ca33",
    "popular_science": "concept_7f3b71b0df4f4af6ae6d411078566036",
}
_STORY = "concept_ee634d3cc4b04184b0e260064daa9a24"
_FAIRY = "concept_db52ead29d8f419c9b893a816a58f2e5"
_CONCEPTS = {
    FACET_CONCEPT_IDS["fairy_tale"]: ("genre", (("童话", "zh"), ("fairy tale", "en")), (_STORY,)),
    FACET_CONCEPT_IDS["popular_science"]: ("genre", (("科普", "zh"), ("popular science", "en")), ()),
    _STORY: ("narrative_category", (("故事", "zh"), ("story", "en")), ()),
    _FAIRY: ("character_type", (("精灵", "zh"), ("fairy", "en")), ()),
}


def _context(value):
    if value is None:
        return {}
    if isinstance(value, str):
        value = {"condition": value}
    if not isinstance(value, Mapping) or any(
        not isinstance(key, str) or not key.strip() or not isinstance(item, str) or not item.strip()
        for key, item in value.items()
    ):
        raise ValueError("context must contain nonempty string dimensions and values")
    return dict(value)


def _designation(text, language, context):
    return {"text": text, "language": language, "context": context}


class ArticleConceptCatalog:
    """Shared concept objects with explicit, durable designation bindings."""

    def __init__(self, conn):
        self._conn = conn

    def concepts(self):
        catalog = {
            id: {
                "id": id, "kind": kind, "broader_ids": list(parents),
                "designations": [_designation(text, language, {}) for text, language in forms],
            }
            for id, (kind, forms, parents) in _CONCEPTS.items()
        }
        if self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'article_concept_designations' AND type = 'table'"
        ).fetchone():
            for id, form, language, context in self._conn.execute(
                "SELECT concept_id, form, language, context FROM article_concept_designations ORDER BY rowid"
            ):
                if id in catalog:
                    catalog[id]["designations"].append(_designation(form, language or None, json.loads(context)))
        return list(catalog.values())

    def define_alias(self, form, concept_id, *, context=None, language=None):
        if not isinstance(form, str) or not normalized(form):
            raise ValueError("alias must be a nonempty string")
        if not isinstance(concept_id, str) or concept_id not in _CONCEPTS:
            raise ValueError("unknown article concept ID")
        if language is not None and (not isinstance(language, str) or not language.strip()):
            raise ValueError("language must be a nonempty string")
        context = _context(context)
        self._conn.execute("SAVEPOINT define_article_designation")
        try:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS article_concept_designations (
                    concept_id TEXT NOT NULL,
                    form TEXT NOT NULL,
                    normalized_form TEXT NOT NULL,
                    language TEXT NOT NULL,
                    context TEXT NOT NULL,
                    UNIQUE (concept_id, normalized_form, language, context)
                )"""
            )
            self._conn.execute(
                """INSERT OR IGNORE INTO article_concept_designations
                    (concept_id, form, normalized_form, language, context) VALUES (?, ?, ?, ?, ?)""",
                (concept_id, form.strip(), normalized(form), language or "", json.dumps(context, sort_keys=True)),
            )
        except BaseException:
            self._conn.execute("ROLLBACK TO SAVEPOINT define_article_designation")
            raise
        finally:
            self._conn.execute("RELEASE SAVEPOINT define_article_designation")
        return _designation(form.strip(), language, context)

    def resolve(self, form, *, context=None):
        """Resolve eligible explicit designations, retaining competing senses."""
        if not isinstance(form, str) or not normalized(form):
            raise ValueError("alias must be a nonempty string")
        query = _context(context)
        target = normalized(form)
        matches = [
            (concept, alias["context"])
            for concept in self.concepts()
            for alias in concept["designations"]
            if normalized(alias["text"]) == target
        ]
        if query:
            qualified = [(concept, scope) for concept, scope in matches if scope and applicable(
                scope, query if "world" in scope else {key: value for key, value in query.items() if key != "world"}
            )]
            if qualified:
                scopes = [scope.keys() for _, scope in qualified]
                matches = [(concept, scope) for concept, scope in qualified if not any(
                    scope.keys() < other for other in scopes
                )]
            else:
                matches = [(concept, scope) for concept, scope in matches if not scope]
        candidates = list({concept["id"]: concept for concept, _ in matches}.values())
        concept_id = None
        if not candidates:
            status = "unknown"
        elif len(candidates) > 1:
            status = "ambiguous"
        elif not query and all(scope for _, scope in matches):
            status = "context_required"
        else:
            status = "resolved"
            concept_id = candidates[0]["id"]
        return {"status": status, "concept_id": concept_id, "candidates": candidates}
