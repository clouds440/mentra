"""Source-independent outline contract shared by generation and publication."""

from collections import defaultdict, deque
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')]
Title = Annotated[str, Field(min_length=1, max_length=200)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, frozen=True)


class Objective(Contract):
    key: Key
    outcome: Annotated[str, Field(min_length=1, max_length=600)]


class AssessmentRequirement(Contract):
    objective_keys: tuple[Key, ...] = Field(min_length=1, max_length=20)
    required: bool = False


class Session(Contract):
    key: Key
    title: Title
    effort_minutes: int = Field(strict=True, ge=1, le=480)
    kind: Literal['teaching', 'assessment_only'] = 'teaching'
    objectives: tuple[Objective, ...] = Field(min_length=1, max_length=20)
    assessment: AssessmentRequirement | None = None

    @model_validator(mode='after')
    def check_objectives(self):
        keys = {objective.key for objective in self.objectives}
        if len(keys) != len(self.objectives):
            raise ValueError('Objective keys must be unique within a session.')
        if len({objective.outcome.casefold() for objective in self.objectives}) != len(keys):
            raise ValueError('Objective outcomes must be distinct within a session.')
        if self.kind == 'assessment_only' and not (self.assessment and self.assessment.required):
            raise ValueError('An assessment-only session needs a required assessment.')
        if self.assessment:
            targets = set(self.assessment.objective_keys)
            if len(targets) != len(self.assessment.objective_keys) or not targets <= keys:
                raise ValueError('Assessment targets must be distinct objectives in this session.')
        return self


class Module(Contract):
    key: Key
    title: Title
    sessions: tuple[Session, ...] = Field(min_length=1, max_length=50)


class Dependency(Contract):
    prerequisite: Key
    dependent: Key
    kind: Literal['mandatory', 'advisory'] = 'mandatory'


class Curriculum(Contract):
    format_version: Literal[1] = 1
    title: Title
    goal: Annotated[str, Field(min_length=1, max_length=1000)]
    policy: Literal['linear', 'linear_passing', 'nonlinear'] = 'linear'
    passing_percent: float | None = Field(default=None, strict=True, gt=0, le=100, allow_inf_nan=False)
    modules: tuple[Module, ...] = Field(min_length=1, max_length=30)
    dependencies: tuple[Dependency, ...] = Field(default=(), max_length=800)

    @model_validator(mode='after')
    def check_curriculum(self):
        if (self.policy == 'linear_passing') != (self.passing_percent is not None):
            raise ValueError('A passing percentage is required only for the linear passing policy.')
        if len({module.key for module in self.modules}) != len(self.modules):
            raise ValueError('Module keys must be unique.')
        sessions = [session for module in self.modules for session in module.sessions]
        if len(sessions) > 200 or sum(len(session.objectives) for session in sessions) > 1000:
            raise ValueError('Split the course into a smaller outline for review.')
        ordered = [session.key for session in sessions]
        keys = set(ordered)
        if len(keys) != len(ordered):
            raise ValueError('Session keys must be unique across the outline.')
        if self.policy == 'linear_passing' and not any(
            session.assessment and session.assessment.required for session in sessions
        ):
            raise ValueError('A linear passing course needs a required assessment.')

        declared = set()
        mandatory = set()
        for edge in self.dependencies:
            pair = (edge.prerequisite, edge.dependent)
            if edge.prerequisite not in keys or edge.dependent not in keys:
                raise ValueError('Every dependency must refer to two sessions in the outline.')
            if edge.prerequisite == edge.dependent or pair in declared:
                raise ValueError('Dependencies cannot be repeated or point to the same session.')
            declared.add(pair)
            if edge.kind == 'mandatory':
                mandatory.add(pair)
        if self.policy != 'nonlinear':
            mandatory.update(zip(ordered, ordered[1:]))

        successors = defaultdict(list)
        incoming = dict.fromkeys(ordered, 0)
        for prerequisite, dependent in mandatory:
            successors[prerequisite].append(dependent)
            incoming[dependent] += 1
        ready = deque(key for key in ordered if incoming[key] == 0)
        visited = 0
        while ready:
            visited += 1
            for dependent in successors[ready.popleft()]:
                incoming[dependent] -= 1
                if incoming[dependent] == 0:
                    ready.append(dependent)
        if visited != len(ordered):
            raise ValueError('Mandatory dependencies conflict with each other or the progression order.')
        return self

    def canonical_digest(self) -> str:
        payload = self.model_dump(mode='json')
        payload['dependencies'].sort(key=lambda edge: (edge['prerequisite'], edge['dependent']))
        for module in payload['modules']:
            for session in module['sessions']:
                if session['assessment']:
                    session['assessment']['objective_keys'].sort()
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        return sha256(encoded.encode('utf-8')).hexdigest()
