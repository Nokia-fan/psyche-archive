"""Select a working context without rewriting or deleting durable records."""
import json
import re


def json_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str).encode('utf-8'))


def _terms(text):
    words = set(re.findall(r'[a-z0-9_]{2,}', text.casefold()))
    for span in re.findall(r'[\u3400-\u9fff]+', text):
        words.update(span[i:i + 2] for i in range(len(span) - 1))
    return words


def select_records(records, query, *, max_items, max_bytes, recent_fallback=True):
    """Local lexical relevance then recency; full semantic recall is separate."""
    cues = _terms(query)
    ranked = []
    for position, record in enumerate(records):
        terms = _terms(json.dumps(record, ensure_ascii=False, default=str))
        score = len(cues & terms) / max(1, len(cues))
        if score or recent_fallback:
            ranked.append((score, position, record))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = []
    for _, _, record in ranked:
        if len(selected) >= max_items:
            break
        if json_bytes(selected + [record]) <= max_bytes:
            selected.append(record)
    return selected


def excerpt(text, limit):
    text = str(text or '')
    return text if len(text) <= limit else text[:limit] + f'… [excerpt; full_chars={len(text)}]'


def context_metrics(turn_input):
    return {'json_bytes': json_bytes(turn_input),
            'field_bytes': {key: json_bytes(value) for key, value in turn_input.items()},
            'ongoing_field_bytes': {key: json_bytes(value) for key, value in
                                    turn_input.get('ongoing_context', {}).items()},
            'unit': 'serialized UTF-8 bytes, not provider tokens'}
