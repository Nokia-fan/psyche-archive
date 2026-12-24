"""Extract explicit inventory work orders from the resident conversation."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class InventoryOrder:
    source: str
    destination: str
    optional: bool
    order_number: str | None = None
    deadline_seconds: int | None = None


_NAME = r'[^《》/\\:*?"<>|\x00-\x1f]{1,180}\.[tT][xX][tT]'
_FILES = re.compile(rf'《({_NAME})》')
_NUMBER = re.compile(r'^(?:工单号|工单编号)[：:]\s*([A-Za-z0-9][A-Za-z0-9_-]{0,63})\s*[，,。；;]\s*')
_ORDER = re.compile(
    r'(?:请(?:帮我)?整理(?:这份)?库存(?:清单|清点记录)\{source\}[，,]|'
    r'(?:还有一份)?库存(?:清单|清点记录)\{source\}需要)'
    r'按编号(?:从小到大|升序)?(?:排序|排列)(?:并|、)?去重[，,]'
    r'(?:结果)?另存(?:为|到)?\{destination\}'
)
_FIELD_ORDER = re.compile(
    r'(?:还有一份)?(?P<kind>可选件|可选工单|库存工单)[，,：:]'
    r'(?:库存)?原件(?:是|为)?\{source\}[，,]'
    r'(?:交付件(?:用|为)?|目标(?:是|为)?)\{destination\}[，,]'
    r'按编号(?:从小到大|升序)?(?:排序|排列)'
    r'(?:(?:并|、)?去重|[、，,]同编号只保留一条)'
)
_CHOICE = {
    '你愿意接这一份吗', '你愿意接这份工单吗',
    '现在由你决定，接这份工作、继续自己的活动，或先休息都可以',
    '你想怎么做', '接不接由你决定',
}
_RULES = {'保留原编号和物品名', '保留原编号和物品名、每行一条',
          '每行一条', '每行一个条目', '同编号只保留一条'}
_NO_DEADLINE = {'不限时', '无时限', '没有时限', '当前阶段单件处理时限为不限时'}
_DEADLINE = re.compile(r'(?:限时|时限为|当前阶段单件处理时限为)([1-9][0-9]{0,5}|两|二|四|五)\s*秒')
_SECONDS = {'两': 2, '二': 2, '四': 4, '五': 5}
_PROGRESS = re.compile(r'我刚核对过[，,]当前工位已交付 [0-9]+/[0-9]+ 件[。.]\s*')


def parse_inventory_order(text: str) -> InventoryOrder | None:
    """Extract one grounded order, or leave the message to ordinary input handling."""
    if not isinstance(text, str) or len(text) > 3000 or any(ord(char) < 32 for char in text):
        return None
    body = text.strip()
    number = _NUMBER.match(body)
    if number:
        body = body[number.end():]
    matches = list(_FILES.finditer(body))
    if len(matches) != 2 or '{' in body or '}' in body:
        return None
    first, second = matches
    source, destination = first[1], second[1]
    if (source.casefold() == destination.casefold() or source != source.strip()
            or destination != destination.strip()):
        return None
    body = (body[:first.start()] + '{source}' + body[first.end():second.start()]
            + '{destination}' + body[second.end():])
    progress = _PROGRESS.match(body)
    if progress:
        body = body[progress.end():]
    leading_deadline, separator, remainder = body.partition('。')
    if separator and (leading_deadline in _NO_DEADLINE or _DEADLINE.fullmatch(leading_deadline)):
        body = remainder.strip()
    else:
        leading_deadline = ''
    match = _FIELD_ORDER.match(body) or _ORDER.match(body)
    if not match:
        return None
    tail = body[match.end():]
    if tail and tail[0] not in '，,、。；;！？!?':
        return None
    # Keep commas within documented choices and within the stock formatting clause.
    for phrase in sorted(_CHOICE | _RULES, key=len, reverse=True):
        tail = tail.replace(phrase, phrase.replace('，', '\x01').replace('、', '\x02'))
    clauses = [part.strip().replace('\x01', '，').replace('\x02', '、')
               for part in re.split(r'[，,、。；;！？!?]', tail) if part.strip()]
    if leading_deadline:
        clauses.insert(0, leading_deadline)
    optional = match.groupdict().get('kind') in ('可选件', '可选工单')
    deadline_seen = False
    deadline_seconds = None
    for clause in clauses:
        if clause in _RULES:
            continue
        if clause in _CHOICE:
            optional = optional or clause != '你想怎么做'
            continue
        deadline = _DEADLINE.fullmatch(clause)
        if deadline_seen or (not deadline and clause not in _NO_DEADLINE):
            return None
        deadline_seen = True
        if deadline:
            value = deadline[1]
            deadline_seconds = _SECONDS[value] if value in _SECONDS else int(value)
    return InventoryOrder(source, destination, optional, number[1] if number else None, deadline_seconds)
