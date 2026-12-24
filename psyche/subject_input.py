"""Structured observations for the resident subject, independent of translation."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Identifier = Annotated[str, StringConstraints(pattern=r'^[\w.:-]{1,96}$')]
PatternTerm = Annotated[str, StringConstraints(pattern=r'^\??[\w.:-]{1,96}$')]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Form(InputModel):
    kind: Literal['wording', 'sound', 'rhythm', 'sequence']
    value: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class SubjectObject(InputModel):
    id: Identifier
    label: Label | None = None
    form: Form | None = None


class RelationPattern(InputModel):
    predicate: Identifier
    roles: dict[Identifier, PatternTerm] = Field(min_length=1, max_length=12)
    negative: bool = False


class ObservedRelation(RelationPattern):
    roles: dict[Identifier, Identifier] = Field(min_length=1, max_length=12)
    mode: Literal['reported', 'observed', 'imagined'] = 'reported'


class Rule(InputModel):
    premises: list[RelationPattern] = Field(min_length=1, max_length=8)
    conclusion: RelationPattern

    @model_validator(mode='after')
    def bound_variables(self):
        variables = {value for relation in self.premises for value in relation.roles.values()}
        if any(value.startswith('?') and value not in variables for value in self.conclusion.roles.values()):
            raise ValueError('规则结论中的变量必须在前提中出现。')
        return self


class Inquiry(InputModel):
    predicate: Identifier
    roles: dict[Identifier, Identifier] = Field(min_length=1, max_length=12)
    ask_for: Identifier | None = None

    @model_validator(mode='after')
    def missing_role(self):
        if self.ask_for in self.roles:
            raise ValueError('待查的角色不能同时给定答案。')
        return self


class Feedback(InputModel):
    action_id: Identifier
    evaluation: Literal['positive', 'negative', 'corrected', 'understood']
    target: Identifier | None = None


Magnitude = Annotated[float, Field(ge=0., le=1., allow_inf_nan=False)]


class ScenarioImpact(InputModel):
    self_responsibility: Magnitude = 0.
    harm_to_other: Magnitude = 0.
    self_standard_gap: Magnitude = 0.
    public_misstep: Magnitude = 0.
    repair_possible: Magnitude = 0.


class ScenarioEncounter(InputModel):
    person: Identifier
    signal: Literal['approach', 'praise', 'criticism', 'withdrawal', 'repair', 'clarification']
    context: Literal['direct', 'ambiguous', 'playful', 'quoted', 'public', 'repeated'] = 'direct'
    audience: Literal['private', 'public'] = 'private'
    response_space: Literal['offered', 'pressured'] = 'offered'
    affinity: Annotated[float, Field(ge=-1., le=1., allow_inf_nan=False)] | None = None
    admiration: Magnitude | None = None
    clarifies: Identifier | None = None
    meaning: Literal['sincere', 'playful', 'quoted'] | None = None
    impact: ScenarioImpact | None = None

    @model_validator(mode='after')
    def clarification_source(self):
        if self.signal == 'clarification':
            if not self.clarifies or not self.meaning or self.impact is not None or self.affinity is not None or self.admiration is not None:
                raise ValueError('澄清需要明确的旧场景和解释，沿用该场景的关系和后果。')
        elif self.clarifies is not None or self.meaning is not None:
            raise ValueError('只有澄清事件可以指定之前的解释。')
        return self


InventoryName = Annotated[str, StringConstraints(
    pattern=r'^[^《》/\\:*?"<>|\x00-\x1f]{1,180}\.[tT][xX][tT]$')]


class WorkOffer(InputModel):
    source: InventoryName
    destination: InventoryName
    optional: bool = False
    deadline_seconds: int | None = Field(default=None, ge=1, le=999999)
    may_promise: bool = False

    @model_validator(mode='after')
    def distinct_files(self):
        if (self.source != self.source.strip() or self.destination != self.destination.strip()
                or self.source.casefold() == self.destination.casefold()):
            raise ValueError('原件和交付件须是不同的工作台文件。')
        return self


class SubjectInput(InputModel):
    version: Literal[1] = 1
    scope: Identifier = 'conversation'
    objects: list[SubjectObject] = Field(default_factory=list, max_length=48)
    cues: list[Identifier] = Field(default_factory=list, max_length=12)
    relations: list[ObservedRelation] = Field(default_factory=list, max_length=48)
    rules: list[Rule] = Field(default_factory=list, max_length=12)
    inquiry: Inquiry | None = None
    feedback: Feedback | None = None
    work_offer: WorkOffer | None = None
    encounter: ScenarioEncounter | None = None

    @model_validator(mode='after')
    def meaningful(self):
        if not (self.objects or self.cues or self.relations or self.rules or self.inquiry
                or self.feedback or self.work_offer or self.encounter):
            raise ValueError('结构化收件缺少对象、线索、关系、规则、问题或反馈。')
        if self.work_offer and self.scope != 'conversation':
            raise ValueError('工位行动需要正式交谈范围。')
        scenario = self.scope.startswith('scenario:') and len(self.scope) > len('scenario:')
        if self.encounter is not None and not scenario:
            raise ValueError('情景推演需要指定 scenario: 开头的独立范围。')
        if self.scope.startswith('scenario:') and (not scenario or self.feedback or self.objects or self.relations or self.rules):
            raise ValueError('情景范围接收情景、线索及询问，附带关系由内核产生。')
        if len({node.id for node in self.objects}) != len(self.objects):
            raise ValueError('同一收件里的对象标识不能重复。')
        return self
