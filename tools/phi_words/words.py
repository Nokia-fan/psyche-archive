"""Finite bidirectional mapping. No parser, sentence generator, or model."""

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Word:
    key: str
    label: str
    kind: str
    node: str

    def public(self):
        return dict(key=self.key, label=self.label, kind=self.kind)


@dataclass(frozen=True)
class Verb:
    key: str
    label: str
    predicate: str
    subject: str
    object: str
    left: tuple
    right: tuple
    negative: str = ''
    ask_left: str = ''
    ask_right: str = ''

    def public(self):
        return dict(key=self.key, label=self.label, negative=self.negative,
                    left=self.left, right=self.right,
                    askLeft=self.ask_left, askRight=self.ask_right)


PEOPLE = ('person',)
WORKS = ('work',)
BOOKS = ('book',)
THINGS = ('thing', 'place', 'book', 'work')
ALL = PEOPLE + THINGS
VERBS = {v.key: v for v in (
    # Works are first-party observations. The board can ask about their
    # provenance but cannot write a creator, a source, or a comparison.
    Verb('wrote', '写了', 'created_by', 'creator', 'work', PEOPLE, WORKS, ask_left='谁'),
    Verb('source', '取材于', 'derived_from', 'work', 'material', WORKS, BOOKS, ask_right='什么'),
    Verb('change', '变奏改了', 'compared_work', 'work', 'structure', WORKS, (), ask_right='哪里'),
    Verb('like', '喜欢', '喜欢', 'agent', 'target', PEOPLE, ALL, '不喜欢', '谁', '什么'),
    Verb('hear', '听过', '听过', 'agent', 'target', PEOPLE, ('work', 'thing'), '没听过', '谁', '什么'),
    Verb('read', '读过', '读过', 'agent', 'target', PEOPLE, BOOKS, '没读过', '谁', '什么'),
    Verb('learn', '想了解', '想了解', 'agent', 'target', PEOPLE, ALL, '不想了解', '谁', '什么'),
    Verb('keep', '保留', '保留', 'agent', 'target', PEOPLE, THINGS, '不保留', '谁', '什么'),
    Verb('need', '需要', '需要', 'agent', 'target', ALL, ALL, '不需要', '什么', '什么'),
    Verb('is', '是', '是', 'patient', 'value', ALL, ALL, '不是', '什么', '什么'),
    Verb('at', '在', '在', 'patient', 'location', ALL, ('place',), '不在', '什么', '哪里'),
)}

NOUNS = {
    'thing': ('音乐', '节奏', '旋律', '声音', '钢琴', '种子', '水', '阳光', '月亮',
              '地球', '星星', '地图', '时钟', '纸船', '书', '花', '树', '雨', '光'),
    'place': ('桌上', '盒子里', '窗边', '书架上', '花园里', '天空中', '水里'),
}


def fixed_words(owner, subject):
    yield Word('me', '我', 'person', owner)
    yield Word('you', '你', 'person', subject)
    for kind, labels in NOUNS.items():
        for text in labels:
            # Never merge existing concepts merely because a label looks alike.
            yield Word(text, text, kind, 'wordboard:' + text)


class InvalidSelection(ValueError):
    pass


def compile_turn(selection, words):
    """Only these five tokens cross the browser boundary. Resolve IDs here."""
    if not isinstance(selection, dict) or set(selection) != {'mode', 'left', 'verb', 'right', 'negative'}:
        raise InvalidSelection('请选择一句完整的话。')
    mode, a, key, b, negative = (selection[k] for k in ('mode', 'left', 'verb', 'right', 'negative'))
    if (mode not in ('ask', 'tell') or type(negative) is not bool
            or not all(isinstance(k, str) for k in (a, key, b)) or key not in VERBS):
        raise InvalidSelection('词语或句式不在词表中。')
    v = VERBS[key]
    if mode == 'tell' and (not v.negative or a == 'you'):
        raise InvalidSelection('请用提问了解 Φ 和她的创作。')
    if negative and mode != 'tell':
        raise InvalidSelection('只有陈述可以使用否定词。')
    roles, labels, named = {}, [], {}
    for token, role, kinds, question in ((a, v.subject, v.left, v.ask_left),
                                          (b, v.object, v.right, v.ask_right)):
        if token == '?' and question and mode == 'ask':
            labels.append(question)
            continue
        w = words.get(token)
        if not w or w.kind not in kinds:
            raise InvalidSelection('这组词无法搭配，请重新选择。')
        roles[role] = w.node
        labels.append(w.label)
        if w.kind in ('thing', 'place'):
            named[w.node] = w.label
    if not roles:
        raise InvalidSelection('请至少选定一个具体对象。')
    if mode == 'ask':
        missing = v.subject if a == '?' else v.object if b == '?' else None
        event = {'inquiry': dict(predicate=v.predicate, roles=roles, ask_for=missing)}
        suffix = '？' if missing else '吗？'
    else:
        event = {'relations': [dict(predicate=v.predicate, roles=roles,
                                    negative=negative, mode='reported')]}
        if named:
            event['objects'] = [dict(id=node, label=name) for node, name in named.items()]
        suffix = '。'
    return event, labels[0] + (v.negative if negative else v.label) + labels[1] + suffix


def describe_change(entry):
    """Only describe structure fields the subject actually supplied."""
    for form in entry.get('forms', []):
        if not isinstance(form, dict) or form.get('kind') != 'sequence':
            continue
        try:
            data = json.loads(form['value'])
            before, after = data['motif_beats'], data['variation_beats']
            if not all(type(n) is int for n in (before, after)):
                continue
            notes = []
            for diff in data['changes']:
                pos, old, new = diff['position'], diff['motif'], diff['variation']
                if type(pos) is not int:
                    continue
                changes = []
                for field, label, unit in [('beats', '时长', '拍'), ('harmonic', '谐波', '倍')]:
                    a, b = old[field], new[field]
                    if a != b and type(a) is int and type(b) is int:
                        changes.append(f'{label}从 {a} {unit}改为 {b} {unit}')
                if changes:
                    notes.append(f'第 {pos} 个音的' + '，'.join(changes))
            return f'原句 {before} 拍，变奏 {after} 拍。' + ''.join(s + '。' for s in notes)
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    return '有结构比较记录，细节无法转译。'


def translate_answer(intent, question, words):
    """Render only matching answer relations. The caller also checks the source."""
    if (not isinstance(intent, dict) or intent.get('intent') != 'answer_inquiry'
            or intent.get('inquiry') != question):
        return None
    if intent.get('stance') == 'unknown' and intent.get('relations') == []:
        return dict(state='unknown', lines=['我不知道。'])
    if intent.get('stance') != 'supported':
        return None
    verb = next((v for v in VERBS.values() if v.predicate == question['predicate']), None)
    if not verb:
        return None
    names = {word.node: word.label for word in words.values()}
    names[words['me'].node], names[words['you'].node] = '你', '我'
    objects = intent.get('objects') or {}

    def label(node):
        if node in names:
            return names[node]
        labels = objects.get(node, {}).get('labels', [])
        if labels and isinstance(labels[0], str):
            return labels[0][:96]
        return '另一段乐句' if node.startswith('work:') else '未命名的对象'

    lines = []
    for relation in intent.get('relations', ()):
        roles = relation.get('roles', {})
        if (relation.get('predicate') != verb.predicate or set(roles) != {verb.subject, verb.object}
                or any(roles.get(k) != value for k, value in question['roles'].items())
                or not all(isinstance(value, str) for value in roles.values())):
            continue
        left, right = roles[verb.subject], roles[verb.object]
        negated = bool(relation.get('negative'))
        if negated and question.get('ask_for'):
            continue
        if verb.key == 'change':
            lines.append(describe_change(objects.get(right, {})))
        else:
            predicate = (verb.negative or '没有' + verb.label) if negated else verb.label
            lines.append(label(left) + predicate + label(right) + '。')
    return dict(state='answered', lines=lines) if lines else None
