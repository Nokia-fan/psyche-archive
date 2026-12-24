"""Resolve locally evidenced uses of quoted forms and comparisons."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
import re


_DELIMITERS = {"“": "”", "‘": "’", "「": "」", "『": "』", "《": "》", "〈": "〉", '"': '"'}
_SENTENCE_END = re.compile(r"[。！？!?；;\n]")
_CLAUSE_END = re.compile(r"[，,。！？!?；;：:\n“”‘’「」『』《》〈〉\"]")
_PHRASE = r"[\u3400-\u9fffA-Za-z0-9·]{1,22}"
_NAMES = r"叫做|叫作|叫成|叫|喊作|称作|称为|戏称(?:为)?|代称为|起名(?:为)?|名叫|名为|取名(?:为)?|绰号(?:是|叫)"
_INTRO_CUE = r"叫做|叫作|喊作|称作|称为|戏称为|代称为|取名为|起名为"
_INTRODUCED_NAME = re.compile(
    rf"(?:^|把|将|管)(?P<referent>{_PHRASE}?)(?:的)?(?P<cue>{_NAMES})\s*$"
)
_NAME_WITHOUT_SUBJECT = re.compile(rf"(?:{_NAMES})\s*$")
_UNQUOTED_INTRODUCTION = re.compile(
    rf"(?:把|将|管)(?:自己[\u3400-\u9fff]{{1,6}}?的(?=第[一二三四五六七八九十]|[这那][一两三])|)(?P<referent>{_PHRASE}?)(?:{_INTRO_CUE}|叫)(?P<form>{_PHRASE}?)(?=的(?:时候|当口)|时$|$)"
    rf"|(?:称|叫)(?P<called>{_PHRASE}?)(?:为|(?<=[他她它]))(?P<alias>{_PHRASE}?)(?=的(?:时候|当口)|时$|$)"
    rf"|(?P<recorded>{_PHRASE}?)(?:在[^，。]{{1,8}}(?:上|里|中))?(?:登记|简写|标注|记作|记载|标记|列)(?:为|作)(?P<entry>{_PHRASE})$"
)
_UNQUOTED_DEFINITION = re.compile(
    rf"^(?P<qualifier>这里(?:所说|所称|所写)?的|文中(?:所说|所称|所写)?的|所谓)?(?P<form>{_PHRASE}?)"
    rf"(?P<cue>指的是|指代|是指|专指|特指|指)(?P<referent>{_PHRASE})(?=[，,。！？!?；;\n]|$)"
)
_AFTER_BOUND_NAME = re.compile(
    r"^(?:$|[\s，。！？、；：,.!?;:]|今天|昨天|明天|现在|后来|随后|仍|正在|已经|便|就|也|还|又|已|将|曾|要|"
    r"开口|说|问|喊|想|走|跑|跳|坐|站|停|飞|唱|哭|笑|在|被|把|从|往|向|对|和|跟|来|去|到|的|封|关|修|坏|坏了)"
)
_DISCOURSE_BOUNDARY = re.compile(r"\n+|另(?:一|有一)(?:篇|部|本|个故事|位讲述者)|换(?:了?个|一位)(?:讲述者|叙述者)|另据")
_BARE_PRONOUNS = {"我", "你", "他", "她", "它", "他们", "她们", "它们", "这里", "那里", "这个", "那个"}
_IDENTITY_LEFT = r"说的|写的|提到的|所谓(?:的)?|这里的|文中的|(?:[这那][句段行篇]|引文|台词|录音)(?:中|里)的"
_IDENTITY = re.compile(
    rf"(?:{_IDENTITY_LEFT})(?P<form>{_PHRASE}?)(?:不过是|其实是|才是|就是|原来是|只是|是)(?P<referent>{_PHRASE})$"
)
_MARKED_IDENTITY = re.compile(
    rf"^(?P<form>{_PHRASE}?)(?:不过是|其实是|就是|原来是|只是)(?P<referent>{_PHRASE})$"
)
_FIGURE_IDENTITY = re.compile(
    rf"^(?:(?:我|他|她)?(?:总)?(?:以为|觉得|说|眼里)|(?:[\u3400-\u9fff]{{2,5}}?)(?:觉得|认为|说))?"
    rf"(?P<referent>{_PHRASE}?)是(?P<modifier>(?:[我你他她它](?:们)?|(?:这|那)(?:[一段两天年夜时会边带间片条程路])[\u3400-\u9fff]{{0,7}})的)(?P<form>{_PHRASE})$"
)
_REVERSE_IDENTITY = re.compile(
    rf"^(?P<referent>{_PHRASE}?)(?:才是|才叫作|才叫|就是所谓的|便是所谓的)(?P<form>{_PHRASE})$"
)
_FORM_LABEL = re.compile(rf"(?:上面|上|里|中)(?:写(?:着|了)|是|印(?:着|了)|刻(?:着|了))(?P<form>{_PHRASE}?)(?:[一二两三四五六七八九十几]+个字)$")
_LABELED_OBJECT = re.compile(rf"(?:写有|刻有|印有|贴着)(?P<form>{_PHRASE}?)(?=的(?:[\u3400-\u9fff]{{0,4}})(?:招牌|门牌|封面|标签|牌匾|展签|封套))")
_NAMING_OBJECT = re.compile(rf"(?:为|给)(?P<referent>{_PHRASE}?)(?:起名|命名|取名)(?:时|的时候|之初)?")
_PLACED_ITEM = re.compile(rf"(?:把|将)(?P<referent>{_PHRASE}?)(?:编|写|印|刻|标|列|记|贴)(?:在|到|入|进){_PHRASE}$")
_ABBREVIATION = re.compile(rf"^(?:简称|简写为|缩写为|戏称为|记作)(?P<form>{_PHRASE})$")
_NEGATED_SUBJECT = re.compile(rf"^(?:(?:所谓|文中所说)的?)?(?P<form>{_PHRASE}?)(?:并非|并不是|不是|并不叫){_PHRASE}$")
_AFFIRMED_FORM = re.compile(rf"^(?:而是|而叫作|而叫做|而叫)(?P<referent>{_PHRASE})$")
_DEFINITION_ANAPHOR = re.compile(
    rf"^(?:这个(?:名字|称呼|名号|说法|词|叫法|用语|代号|术语)|[他她它]指(?:的|代的)?|那是|这是)"
    rf"(?:(?:专)?指(?:的是)?|代表|就是|其实是|原来是|是)?(?P<referent>{_PHRASE})$"
)
_DEF_ANTECEDENT = re.compile(
    rf"(?:闪过|听见|出现(?:了)?|写着|写了|印着|代号为|响起|看见|遇到|看到|有时(?:会)?有)(?P<form>{_PHRASE})$"
    rf"|(?:的)(?P<topic>{_PHRASE}?)(?=(?:一[分秒刻]|半[分秒刻]|已经|正在|总是|总会|从来|准备|不会|不能))"
)
_ANAPHOR_CONTEXT = re.compile(r"(?:住|站|坐|躺|走|跑|来了|来了个|来了位|走来)[着了]?(?P<referent>(?:[一两那这][名位个只条头匹对座艘封张辆])[^，。！？；：]{1,32})$")
_HUMAN_ROLE = re.compile(r"(?:姑娘|女孩|男孩|孩子|老人|少年|男子|女子|青年|先生|女士|奶奶|爷爷|教师|工人|师傅|医生|员工|父亲|母亲)$")
_PROTAGONIST = re.compile(rf"^(?P<referent>{_PHRASE}?(?:{_HUMAN_ROLE.pattern[:-1]}))(?=当天|这一日|每天|每日|常常|沿着|正|会在|刚|已经|总)")
_RELATIVE = re.compile(r"的(?P<head>[\u3400-\u9fffA-Za-z0-9·]{1,12})$")
_PLACE_NAME = re.compile(
    rf"(?P<referent>(?:[东南西北中][街路]|[一二三四五六七八九十]+号)(?P<form>{_PHRASE}?"
    r"(?:书屋|书店|旅社|客栈|商店|饭店|诊所|展馆|餐馆|车站|工坊|书院|学堂|剧院)))"
    r"(?=(?:[，。！？；：]|今日|昨[日天]|今[日天]|月底|将要|将|前|旁|门口|的)|$)"
)
_LOCAL_TIME = re.compile(r"(?:昨天|前天|当天|今[日天]|明[日天]|刚才|过后|此时|这时|当晚|随即|后来|随后)")
_RELATION_PART = r"[^，,。！？!?；;：:\n“”‘’「」『』《》〈〉\"]{1,44}?"
_WRAPPED = rf"[“‘「『《〈\"]?(?P<form>{_PHRASE}?)[”’」』》〉\"]?"
_TITLE = rf"[《〈](?P<form>{_PHRASE})[》〉]"
_TOPIC_CONTEXT = r"(?:(?:这里|那里|文中|文里|[这那](?:一)?(?:栏|行|段|页|张|本|篇|块|句|项)|公告中|名单上)的)?"
_AFTER_FORM = r"(?:\s*[,，]\s*|\s*)"
_CLOSING_CLAUSE = r"(?=\s*(?:[，,。！？!?；;\n]|$))"
_ADDITIONAL_NAME = re.compile(
    rf"[^\S\r\n]*[,，][^\S\r\n]*(?:也|又|还)(?:叫(?:作|做)?|称(?:为|作)?|喊作)[他她它]"
    rf"(?:为)?[^\S\r\n]*{_WRAPPED}{_CLOSING_CLAUSE}"
)
_EXPLICIT_RELATIONS = tuple((re.compile(pattern), usage) for pattern, usage in (
    (rf"(?:说起|提起|提到|谈到|讲到|说到|这里说的|所指的)\s*{_WRAPPED}{_AFTER_FORM}(?:专指|是指|指的是|所指是|指代|指|代表|其实是|就是)(?P<referent>{_RELATION_PART}){_CLOSING_CLAUSE}", "definition"),
    (rf"(?:^|(?<=[，,。！？!?；;：:\n]))(?P<referent>{_RELATION_PART}?)(?:在[^，。]{{1,16}})?(?:标作|登记为|记作|录为)\s*[“‘「『](?P<form>{_PHRASE})[”’」』]{_CLOSING_CLAUSE}", "name"),
    (rf"(?P<referent>{_RELATION_PART}?)(?:的)(?:名字|名称|绰号|外号|别名)(?:叫(?:作|做)?|是|为)\s*{_WRAPPED}{_CLOSING_CLAUSE}", "name"),
    (rf"{_WRAPPED}{_AFTER_FORM}(?:是|就是|原来是)(?P<referent>{_RELATION_PART})(?:取|定|起|登记)(?:下)?的(?:名字|名号|代号|刊名|姓名|称呼|别名){_CLOSING_CLAUSE}", "name"),
    (rf"(?:这|那)(?:一)?(?:台|套|个|座|间|件|具|组|批)[^，。]{{0,18}}?被(?:简称|称作|称为|标作|叫作)\s*{_WRAPPED}的(?P<referent>{_RELATION_PART}){_CLOSING_CLAUSE}", "name"),
    (rf"(?:用|以)\s*{_WRAPPED}\s*(?:来)?(?:称呼|标记|标注|指代|代指|识别|命名)(?P<referent>{_RELATION_PART}){_CLOSING_CLAUSE}", "name"),
    (rf"(?:把|将|给|为|管)(?P<referent>{_RELATION_PART})(?:叫作|叫做|叫|取名(?:为)?|起名(?:为)?|命名为|称为|称作|标作|标为|挂牌为|登记为|写作|记作|录为|题作|题为)\s*{_WRAPPED}(?:二字)?{_CLOSING_CLAUSE}", "name"),
    (rf"{_WRAPPED}{_AFTER_FORM}(?:是|就是|原来是)(?:为了[^，。]{{1,16}}?而)?(?:替|给|为)(?P<referent>{_RELATION_PART})(?:取|定|起)(?:的|下的)(?:名字|名号|代号|称呼|别名){_CLOSING_CLAUSE}", "name"),
    (rf"{_TOPIC_CONTEXT}{_WRAPPED}{_AFTER_FORM}(?:是|也是|还是|就是|其实是|原来是)(?P<referent>{_RELATION_PART})的(?:代号|绰号|外号|简称|俗称|别称|名字|全名|编号|称呼|题名|艺名|厂牌|型号|展名){_CLOSING_CLAUSE}", "name"),
    (rf"{_TITLE}{_AFTER_FORM}(?:是|就是|其实是|原来是)(?P<referent>[这那一两][篇段首部册卷场支则集张份件]{_RELATION_PART}){_CLOSING_CLAUSE}", "work_title"),
    (rf"{_TITLE}(?:这|那)(?:件|张|块|套)(?:名牌|标牌|标签|展签|卡片|牌子)(?:挂|贴|放|摆|置)在(?P<referent>{_RELATION_PART})(?:上[面方]|下[面方]|边上|旁边|旁){_CLOSING_CLAUSE}", "inscribed_name"),
    (rf"(?:{_IDENTITY_LEFT}){_WRAPPED}{_AFTER_FORM}(?:不过是|其实是|才是|就是|原来是|只是|是|专指|指的(?:就是|才是|是))(?P<referent>{_RELATION_PART}){_CLOSING_CLAUSE}", "definition"),
    (rf"[“‘「『](?P<form>{_PHRASE})[”’」』]{_AFTER_FORM}(?:专指|特指|指的是|指代|是指|代表|其实是|就是|原来是)(?P<referent>{_RELATION_PART}){_CLOSING_CLAUSE}", "definition"),
))
_CLASS_HEAD = (
    r"主办方|组织者|展品|代号|招牌|商标|项目|游戏|方言|土话|外号|绰号|昵称|角色|名字|称呼|节目|设备|"
    r"机器|机械|写法|用语|术语|软件|装置|零件|物品|材料|工具|档案|记录|流程|动作|标记|区域|房间|人物|"
    r"小组|团队|实验|植物|动物|现象|过程|乐器|药材|容器|童话|寓言|小说|剧本|诗|绘本|故事"
)
_FOLLOWING_DEFINITION = re.compile(
    rf"\s*(?:指的是|指代|是指|专指|特指|指|代表|就是|其实是|原来是)(?P<definition>{_PHRASE})(?=[，,。！？!?；;\n]|$)"
    rf"|\s*(?:是|作为)(?P<category>(?:一种|一类|一个|一台|一件|一项|一个角色|这台|那台)?{_CLASS_HEAD})"
)
_DIRECT_BEFORE = re.compile(r"(?:说|说道|问|问道|回答|答|答道|喊|喊道|嚷|嘀咕|低语|劝|叫道|告诉[^，。]{1,6})\s*(?:[：:]\s*)?$")
_DIRECT_AFTER = re.compile(r"^\s*[，,]?\s*(?:他|她|它|他们|她们|它们|我)[^，。！？]{0,6}(?:说|问|答|喊)[，。！？：:]")
_WORK_BEFORE = re.compile(
    r"(?:(?P<source>书|诗|绘本|电影|短片|剧本|童话|寓言|故事|舞台|戏|展板|插图|报道|原文|文中|歌词|碑文|日记|信里)"
    r"(?:里|中|上)?(?:的|写(?:着|道)|提到|记着|画着|说道|说|是|中说|中的|名为)?|"
    r"(?P<role>台词|对白|引文|原句|标题)|引用|朗读|读到|念道|背诵|演出|排练|改编|讲述)\s*(?:[：:]\s*)?$"
)
_WORK_AFTER = re.compile(r"^\s*(?:是|来自|摘自|出自)(?:[^，。！？]{0,8})?(?P<role>台词|原句|引文|书中|戏里|故事里)")
_TITLE_CATEGORY_AFTER = re.compile(r"^\s*(?:是|属于)(?P<role>(?:一类|一种)?(?:小说|童话|电影|诗歌|散文|剧本|绘本|录音|短片|故事|音乐|纪录片|广播节目))(?=[，。！？；\n]|$)")
_MARKED_AS_SIMILE = re.compile(
    r"(?:就像|好比|犹如|仿佛|宛如|如同|近似于|酷似|乍一看像|乍看像|比作|像是|像)"
    r"(?P<vehicle>[^，,。！？!?；;：:\n“”‘’「」『』《》〈〉\"]{2,32})"
)
_SIMILE_CUE_AT_END = re.compile(r"(?:就像|好比|犹如|仿佛|宛如|如同|近似于|酷似|乍一看像|乍看像|比作|像是|像)\s*$")
_SIMILE_PREFIX = re.compile(r"^(?:(?:把|将)|(?P<subject>[^，。！？；：\n]{1,20})(?:看起来|看上去|显得))")
_PREDICATE = re.compile(r"(?:说道|开口|想了想|答应|唱歌|跳舞|告诉|商量|哈哈|说话|叫|问|喊|答|递|写|把|将|与|和|用|在|给|让|走|跑|站|说)")


@dataclass(frozen=True)
class Reference:
    form_span: tuple[int, int]
    referent_span: tuple[int, int] | None
    usage: str
    evidence_span: tuple[int, int]
    quote_span: tuple[int, int] | None = None
    source_span: tuple[int, int] | None = None

    def as_dict(self, text):
        start, end = self.form_span
        evidence_start, evidence_end = self.evidence_span
        referent_start, referent_end = self.referent_span or (None, None)
        result = {
            "form": text[start:end], "start": start, "end": end,
            "referent": text[referent_start:referent_end] if self.referent_span else None,
            "referent_start": referent_start, "referent_end": referent_end,
            "usage": self.usage,
            "evidence": text[evidence_start:evidence_end],
            "evidence_start": evidence_start, "evidence_end": evidence_end,
        }
        if self.source_span:
            source_start, source_end = self.source_span
            result.update(source_role=text[source_start:source_end], source_start=source_start, source_end=source_end)
        return result


def _quote_pairs(text):
    stack = []
    pairs = []
    for index, char in enumerate(text):
        if stack and _DELIMITERS[stack[-1][1]] == char:
            start, opener = stack.pop()
            if index > start + 1 and text[start + 1:index].strip():
                pairs.append((start, index + 1, opener))
        elif char in _DELIMITERS:
            stack.append((index, char))
    return sorted(pairs)


def _local_phrase(text, boundary, stop):
    previous = boundary[bisect_left(boundary, stop) - 1] + 1
    return previous, text[previous:stop]


def _quoted_use(text, start, end, opener, clause_ends):
    before_start, before = _local_phrase(text, clause_ends, start)
    # A colon immediately introducing the quotation belongs to the same frame.
    if not before.strip() and before_start and text[before_start - 1] in "：:":
        before_start, before = _local_phrase(text, clause_ends, before_start - 1)
    after = text[end:end + 60]
    preceding = _INTRODUCED_NAME.search(before)
    following = _FOLLOWING_DEFINITION.match(after)
    if opener in {"《", "〈"}:
        if match := _WORK_BEFORE.search(before):
            return "work_title", _source_role(before_start, match)
        return "work_title", _source_role(end, _TITLE_CATEGORY_AFTER.match(after))
    speech_punctuation = bool(_SENTENCE_END.search(text, start + 1, end - 1))
    if preceding and not (preceding.group("cue") == "叫" and speech_punctuation):
        referent = preceding.group("referent")
        if referent not in _BARE_PRONOUNS and not _PREDICATE.search(referent.lstrip("我你他她它这那")):
            start_ref, end_ref = preceding.span("referent")
            return "name", (before_start + start_ref, before_start + end_ref)
    if following:
        key = following.lastgroup
        start_ref, end_ref = following.span(key)
        return "definition" if key == "definition" else "name", (end + start_ref, end + end_ref)
    if match := _SIMILE_CUE_AT_END.search(before):
        return "simile", _simile_target(before[:match.start()], before_start)
    if match := _WORK_BEFORE.search(before):
        return "embedded_quote", _source_role(before_start, match)
    if match := _WORK_AFTER.match(after):
        return "embedded_quote", _source_role(end, match)
    if _DIRECT_BEFORE.search(before) or _DIRECT_AFTER.match(after):
        return "direct_speech", None
    if _NAME_WITHOUT_SUBJECT.search(before):
        return "name", None
    return "unresolved_quote", None


def _source_role(offset, match):
    if match is None or match.lastgroup is None:
        return None
    start, end = match.span(match.lastgroup)
    return offset + start, offset + end


def _simile_target(prefix, offset):
    prefix = prefix.rstrip()
    frame = _SIMILE_PREFIX.fullmatch(prefix)
    if frame and frame.group("subject"):
        prefix = frame.group("subject")
    elif prefix.endswith("就"):
        prefix = prefix[:-1]
    if not _nominal(prefix):
        return None
    return offset, offset + len(prefix)


def _nominal(value):
    if not re.fullmatch(_PHRASE, value) or value in _BARE_PRONOUNS:
        return False
    relative = _RELATIVE.search(value)
    head = relative.group("head") if relative else value
    return not _PREDICATE.search(head.lstrip("我你他她它这那"))


def _span(match, key, offset):
    start, end = match.span(key)
    return offset + start, offset + end


def _antecedent(clauses, index, pronoun):
    """Use an immediately preceding introduced person of compatible wording."""
    if pronoun not in {"他", "她"}:
        return None
    offset, _, previous = clauses[index - 1]
    intro = _ANAPHOR_CONTEXT.search(previous)
    if intro and _HUMAN_ROLE.search(intro.group("referent")):
        return _span(intro, "referent", offset)
    if intro := _PROTAGONIST.match(previous):
        return _span(intro, "referent", offset)
    if not _nominal(previous) or not _HUMAN_ROLE.search(previous):
        return None
    return offset, offset + len(previous)


def _unquoted_references(clauses, add):
    for index, (start, right, clause) in enumerate(clauses):
        previous_start, _, previous = clauses[index - 1] if index else (0, 0, "")
        following_start, _, following = clauses[index + 1] if index + 1 < len(clauses) else (0, 0, "")
        if match := _UNQUOTED_INTRODUCTION.search(clause):
            ref_key, form_key = {
                "form": ("referent", "form"), "alias": ("called", "alias"), "entry": ("recorded", "entry"),
            }[match.lastgroup]
            value = match.group(ref_key)
            referent = (_span(match, ref_key, start) if _nominal(value) else
                        _antecedent(clauses, index, value) if index else None)
            add(_span(match, form_key, start), referent, "name", start, right)
            continue
        if match := _UNQUOTED_DEFINITION.fullmatch(clause):
            if _nominal(match.group("form")) and (match.group("cue") != "指" or match.group("qualifier")):
                add(_span(match, "form", start), _span(match, "referent", start), "definition", start, right)
                continue
        if match := _IDENTITY.search(clause) or _MARKED_IDENTITY.fullmatch(clause):
            if _nominal(match.group("form")):
                add(_span(match, "form", start), _span(match, "referent", start), "definition", start, right)
                continue
        if match := _REVERSE_IDENTITY.fullmatch(clause):
            if _nominal(match.group("referent")):
                add(_span(match, "form", start), _span(match, "referent", start), "definition", start, right)
                continue
        if match := _FIGURE_IDENTITY.fullmatch(clause):
            if _nominal(match.group("referent")):
                add(_span(match, "form", start), _span(match, "referent", start), "metaphorical_predicate", start, right)
                continue
        if match := _FORM_LABEL.search(clause):
            entity = _NAMING_OBJECT.search(following)
            referent = _span(entity, "referent", following_start) if entity else None
            add(_span(match, "form", start), referent, "inscribed_name", start, right)
            continue
        if match := _LABELED_OBJECT.search(clause):
            add(_span(match, "form", start), None, "inscribed_name", start, right)
            continue
        if match := _ABBREVIATION.fullmatch(clause):
            prior = _PLACED_ITEM.search(previous)
            referent = _span(prior, "referent", previous_start) if prior else None
            add(_span(match, "form", start), referent, "name", start, right)
            continue
        if (match := _AFFIRMED_FORM.fullmatch(clause)) and (prior := _NEGATED_SUBJECT.fullmatch(previous)):
            if _nominal(prior.group("form")) and _nominal(match.group("referent")):
                add(_span(prior, "form", previous_start), _span(match, "referent", start), "definition", start, right)
            continue
        if (match := _DEFINITION_ANAPHOR.fullmatch(clause)) and (prior := _DEF_ANTECEDENT.search(previous)):
            if _nominal(prior.group(prior.lastgroup)):
                add(_span(prior, prior.lastgroup, previous_start), _span(match, "referent", start),
                    "definition", start, right)


def _explicit_references(text, quotes, add):
    quote_forms = {(left + 1, right - 1): (left, right) for left, right, _ in quotes}
    resolved = set()
    for pattern, usage in _EXPLICIT_RELATIONS:
        for match in pattern.finditer(text):
            form = match.span("form")
            if form in resolved or (form not in quote_forms and any(left < form[0] < right for left, right, _ in quotes)):
                continue
            if match.group("form") in _BARE_PRONOUNS or match.group("referent") in _BARE_PRONOUNS:
                continue
            # A title printed on a label or registered for a specified work
            # has an explicitly identified object in this sentence.
            actual_usage = usage
            if usage == "name" and form in quote_forms and text[form[0] - 1] in {"《", "〈"}:
                actual_usage = "work_title"
            add(form, match.span("referent"), actual_usage, match.start(), match.end(), quote_span=quote_forms.get(form))
            resolved.add(form)
    return resolved


def contextual_references(text):
    sentence_ends = [-1, *(m.start() for m in _SENTENCE_END.finditer(text)), len(text)]
    clause_ends = [-1, *(m.start() for m in _CLAUSE_END.finditer(text))]
    refs = []

    def add(form, referent, usage, left, right, quote_span=None, source_span=None):
        # The evidence covers the whole quoting construction, including
        # punctuation inside speech. All offsets use the original article.
        left, right = min(left, form[0]), max(right, form[1])
        related = referent if usage != "bound_name" else None
        for span in (related, source_span):
            if span:
                left = min(left, span[0])
                right = max(right, span[1])
        evidence_start = sentence_ends[bisect_left(sentence_ends, left) - 1] + 1
        evidence_end = min(len(text), sentence_ends[bisect_left(sentence_ends, right)] + 1)
        refs.append(Reference(form, referent, usage, (evidence_start, evidence_end), quote_span, source_span))

    pairs = _quote_pairs(text)
    resolved = _explicit_references(text, pairs, add)
    quote_forms = {(left + 1, right - 1): (left, right) for left, right, _ in pairs}
    # The adjacent clause explicitly reuses the object of an earlier naming.
    # Carry its anchored occurrence across, even though the forms differ.
    for ref in tuple(refs):
        if ref.usage != "name" or ref.referent_span is None or ref.referent_span[1] > ref.form_span[0]:
            continue
        end = (ref.quote_span or ref.form_span)[1]
        while match := _ADDITIONAL_NAME.match(text, end):
            form = match.span("form")
            if form in resolved or text[slice(*form)] in _BARE_PRONOUNS:
                break
            add(form, ref.referent_span, "name", ref.form_span[0], match.end(), quote_span=quote_forms.get(form))
            resolved.add(form)
            end = match.end()
    for start, end, opener in pairs:
        if (start + 1, end - 1) in resolved:
            continue
        usage, referent = _quoted_use(text, start, end, opener, clause_ends)
        source_span = referent if usage in {"work_title", "embedded_quote"} else None
        add((start + 1, end - 1), referent if source_span is None else None, usage, start, end,
            quote_span=(start, end), source_span=source_span)

    for match in _MARKED_AS_SIMILE.finditer(text):
        start, end = match.span("vehicle")
        if match.group().startswith("像") and text[max(0, match.start() - 1):match.start()] in {"图", "肖", "印", "现", "摄", "录"}:
            continue
        offset, prefix = _local_phrase(text, clause_ends, match.start())
        referent = _simile_target(prefix, offset)
        if referent or not match.group().startswith("像") or prefix.endswith(("就", "看起来", "看上去")):
            add((start, end), referent, "simile", match.start(), end)

    clauses = [(left + 1, right, text[left + 1:right])
               for left, right in zip(clause_ends, [*clause_ends[1:], len(text)])]
    before_legacy = len(refs)
    _unquoted_references(clauses, add)
    refs[before_legacy:] = [ref for ref in refs[before_legacy:] if not any(
        left < ref.form_span[1] and ref.form_span[0] < right for left, right in resolved
    )]
    for match in _PLACE_NAME.finditer(text):
        add(match.span("form"), match.span("referent"), "named_place", match.start(), match.end())

    _same_paragraph_bindings(text, refs, pairs, clause_ends, add)
    return sorted(refs, key=lambda item: item.form_span)


def _same_paragraph_bindings(text, refs, pairs, clause_ends, add):
    """Carry unambiguous local definitions into clause-initial mentions."""
    paragraph_ends = [-1, *(m.start() for m in _DISCOURSE_BOUNDARY.finditer(text))]
    quotes = [(start, end) for start, end, _ in pairs]
    by_form = {}
    for ref in sorted(refs, key=lambda item: item.form_span):
        if ref.usage not in {"name", "definition", "inscribed_name", "work_title"}:
            continue
        start, end = ref.form_span
        form = text[start:end]
        scope = bisect_right(paragraph_ends, start)
        if len(form) < 2 or any(left <= start and end <= right and (left + 1, right - 1) != (start, end)
                                for left, right in quotes):
            continue
        by_form.setdefault((scope, form), []).append(ref)

    for (scope, form), bindings in by_form.items():
        right = paragraph_ends[scope] if scope < len(paragraph_ends) else len(text)
        for index, binding in enumerate(bindings):
            if binding.referent_span is None:
                continue
            end = min(right, bindings[index + 1].evidence_span[0]) if index + 1 < len(bindings) else right
            for left in clause_ends[bisect_left(clause_ends, binding.evidence_span[1] - 1):bisect_left(clause_ends, end)]:
                start = left + 1
                if prefix := _LOCAL_TIME.match(text, start):
                    start = prefix.end()
                if not text.startswith(form, start) or any(a <= start < b for a, b in quotes):
                    continue
                if start + len(form) <= end and _AFTER_BOUND_NAME.match(text[start + len(form):start + len(form) + 8]):
                    add((start, start + len(form)), binding.referent_span, "bound_name", start, start + len(form))

    for index, ref in enumerate(refs):
        if ref.usage not in {"unresolved_quote", "inscribed_name", "work_title"} or ref.referent_span is not None:
            continue
        start, end = ref.form_span
        if any(left < start and end < right and (left, right) != ref.quote_span for left, right in quotes):
            continue
        scope = bisect_right(paragraph_ends, start)
        bindings = [binding for binding in by_form.get((scope, text[start:end]), ()) if binding != ref]
        if not bindings or any(binding.referent_span is None for binding in bindings):
            continue
        anchors = {binding.referent_span for binding in bindings}
        if len(anchors) == 1:
            usage = "bound_name" if ref.usage == "unresolved_quote" else ref.usage
            refs[index] = replace(ref, referent_span=anchors.pop(), usage=usage)
