from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field,model_validator
from typing import Literal
from uuid import UUID
from app.student_profile.dependencies import require_onboarded_identity
from app.learner.schemas import LearnerContextRequest, LearnerContextPacket, StudyRecommendation, VerificationCandidate, LearningProgressRequest, LearningProgressPage
from app.learner.schemas import ProgressExplanation

def private_response(response: Response): response.headers['Cache-Control'] = 'no-store'
router = APIRouter(prefix='/learning', tags=['learning'], dependencies=[Depends(private_response)])


@router.get('/stats')
def self_directed_stats(request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.learning_stats_reader.self_directed(identity.learner_id)


@router.get('/signals')
async def signals(request: Request,context_id: str|None=Query(None,max_length=100),
        query: str=Query('',max_length=200),limit: int=Query(20,ge=1,le=50),offset: int=Query(0,ge=0,le=100000),
        status: Literal['active','pending','all']='active',
        identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.get_learning_signals,identity.learner_id,
        context_ids=[context_id] if context_id else None,query=query,limit=limit,offset=offset,status=status)


@router.delete('/signals/{identifier}',status_code=204)
async def withdraw_signal(identifier: UUID,request: Request,identity=Depends(require_onboarded_identity)):
    await run_in_threadpool(request.app.state.learner_service.withdraw_learning_signal,identity.learner_id,str(identifier))


@router.post('/signal-captures/{turn_id}/retry')
async def retry_signal_capture(turn_id: UUID,request: Request,identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.retry_learning_signal_capture,identity.learner_id,str(turn_id))


@router.get('/signal-captures')
async def failed_signal_captures(request:Request,identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.get_failed_signal_captures,identity.learner_id)


class ReviewSignal(BaseModel):
    model_config=ConfigDict(extra='forbid')
    context_id: str=Field(min_length=1,max_length=100)
    concept_id: str|None=Field(default=None,min_length=1,max_length=100)
    new_label: str|None=Field(default=None,min_length=1,max_length=200)
    source_revision: str=Field(min_length=1,max_length=100)
    @model_validator(mode='after')
    def target(self):
        if bool(self.concept_id)==bool(self.new_label and self.new_label.strip()):
            raise ValueError('Choose an existing skill or name one new skill')
        if self.new_label:self.new_label=self.new_label.strip()
        return self


@router.post('/signals/{identifier}/review')
async def review_signal(identifier: UUID,body: ReviewSignal,request: Request,identity=Depends(require_onboarded_identity)):
    if body.new_label:
        return await request.app.state.learner_service.review_new_learning_signal(identity.learner_id,
            str(identifier),body.context_id,body.new_label,body.source_revision)
    return await run_in_threadpool(request.app.state.learner_service.review_learning_signal,identity.learner_id,
        str(identifier),body.context_id,body.concept_id,body.source_revision)


@router.get('/topics')
async def topics(request: Request, query: str = Query('', max_length=200),
                 context_id: str | None = Query(None, max_length=100), all_contexts: bool = False,
                 limit: int = Query(10, ge=1, le=50), offset: int = Query(0, ge=0, le=100000),
                 identity=Depends(require_onboarded_identity)):
    def read():
        with request.app.state.learner_service.read_scope() as engine:
            return engine.get_learning_topics(LearningProgressRequest(learner_id=identity.learner_id,
                context_ids=[context_id] if context_id else None, all_contexts=all_contexts, query=query, limit=limit, offset=offset))
    return await run_in_threadpool(read)


@router.get('/topics/{identifier}/subskills')
async def subskills(identifier: str, request: Request, query: str = Query('', max_length=200),
                    context_id: str | None = Query(None, max_length=100), all_contexts: bool = False,
                    limit: int = Query(10, ge=1, le=50), offset: int = Query(0, ge=0, le=100000),
                    identity=Depends(require_onboarded_identity)):
    def read():
        with request.app.state.learner_service.read_scope() as engine:
            return engine.get_topic_subskills(LearningProgressRequest(learner_id=identity.learner_id,
                context_ids=[context_id] if context_id else None, all_contexts=all_contexts, query=query, limit=limit, offset=offset), identifier)
    return await run_in_threadpool(read)


class OrganizeTopics(BaseModel):
    model_config = ConfigDict(extra='forbid')
    context_id: str = Field(min_length=1, max_length=100)


class RenameTopic(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    expected_revision: int = Field(ge=1)


class MoveSkill(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target_topic_id: UUID
    client_request_id: UUID
    expected_revision: int = Field(ge=1)
    undo: bool = False


@router.patch('/topics/{identifier}')
async def rename_topic(identifier: UUID, body: RenameTopic, request: Request, identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.rename_learning_topic,
        identity.learner_id, str(identifier), body.name, body.expected_revision)


@router.post('/topics/{identifier}/subskills/{skill_id}/move')
async def move_skill(identifier: UUID, skill_id: UUID, body: MoveSkill, request: Request,
                     identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.move_topic_subskill,
        identity.learner_id, str(identifier), str(skill_id), str(body.target_topic_id),
        str(body.client_request_id), body.expected_revision, undo=body.undo)


@router.post('/topics/organize')
async def organize_topics(body: OrganizeTopics, request: Request, identity=Depends(require_onboarded_identity)):
    admission = getattr(request.app.state, 'work_admission', None)
    if admission:
        async with admission.async_reserve('model', identity.learner_id, capacity=16, owner_capacity=2, seconds=180):
            return await request.app.state.learner_service.organize_learning_topics(identity.learner_id, body.context_id, preview=True)
    return await request.app.state.learner_service.organize_learning_topics(identity.learner_id, body.context_id, preview=True)


@router.post('/topics/organize/{identifier}/apply')
async def apply_organization(identifier: int, request: Request, identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.apply_topic_organization, identity.learner_id, identifier)


@router.post('/topics/organize/{identifier}/undo')
async def undo_organization(identifier: int, request: Request, identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.apply_topic_organization, identity.learner_id, identifier, undo=True)

class LearningOverview(BaseModel):
    learner: LearnerContextPacket
    recommendations: list[StudyRecommendation]
    verification: list[VerificationCandidate]


def read_overview(engine, owner, context_id=None, *, all_contexts=False):
    ids = [context_id] if context_id else None
    if ids:
        engine.get_context_summaries(owner, ids)
    targets = engine.get_study_targets(owner, ids, supported_verification=True, **({"all_contexts": True} if all_contexts else {}))
    return LearningOverview(
        learner=engine.get_relevant_context(LearnerContextRequest(learner_id=owner,
            query='current learning progress', context_ids=ids, max_concepts=12, include_related=False)),
        recommendations=targets['recommendations'], verification=targets['verification'])


@router.get('/page')
async def progress_page(request: Request, context_id: str | None = Query(None, min_length=1, max_length=100), all_contexts: bool = False,
                        identity=Depends(require_onboarded_identity)):
    def read():
        with request.app.state.learner_service.read_scope() as engine:
            owner = identity.learner_id
            return dict(overview=read_overview(engine, owner, context_id, all_contexts=all_contexts),
                contexts=sorted(engine.get_context_summaries(owner), key=lambda value: value.context_id),
                candidates=engine.get_pending_concepts(owner),
                understanding=engine.get_learning_progress(LearningProgressRequest(learner_id=owner,
                    context_ids=[context_id] if context_id else None, all_contexts=all_contexts, limit=10)))
    return await run_in_threadpool(read)

class ConceptReview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['confirm', 'discard']

@router.get('/concept-candidates')
async def pending_concepts(request: Request, identity=Depends(require_onboarded_identity)):
    return await run_in_threadpool(request.app.state.learner_service.get_pending_concepts, identity.learner_id)

@router.post('/concept-candidates/{identifier}')
async def review_concept(identifier: UUID, body: ConceptReview, request: Request, identity=Depends(require_onboarded_identity)):
    result = await run_in_threadpool(request.app.state.learner_service.review_owned_candidate,
        identity.learner_id, str(identifier), discard=body.decision=='discard')
    return dict(status='discarded' if result is None else 'confirmed', concept_id=result.id if result else None)

@router.get('', response_model=LearningOverview)
async def overview(request: Request, context_id: str | None = Query(None, min_length=1, max_length=100), identity=Depends(require_onboarded_identity)):
    def read():
        with request.app.state.learner_service.read_scope() as engine:
            return read_overview(engine, identity.learner_id, context_id)
    return await run_in_threadpool(read)


@router.get('/understanding', response_model=LearningProgressPage)
async def understanding(request: Request, query: str = Query('', max_length=200),
                        context_id: str | None = Query(None, min_length=1, max_length=100),
                        limit: int = Query(10, ge=1, le=50), offset: int = Query(0, ge=0, le=100000),
                        identity=Depends(require_onboarded_identity)):
    def read():
        with request.app.state.learner_service.read_scope() as engine:
            return engine.get_learning_progress(LearningProgressRequest(learner_id=identity.learner_id,
                query=query, context_ids=[context_id] if context_id else None, limit=limit, offset=offset))
    return await run_in_threadpool(read)


@router.get('/understanding/{identifier}', response_model=ProgressExplanation)
async def explanation(identifier: UUID, request: Request,
        context_id: str | None = Query(None, min_length=1, max_length=100),
        identity=Depends(require_onboarded_identity)):
    def read():
        value = request.app.state.learner_service.get_progress_explanation(identity.learner_id, str(identifier), context_id)
        references = [(str(item.assessment_id), str(item.attempt_id), item.grade_revision)
            for item in value.recent_evidence if item.assessment_id and item.attempt_id]
        available = request.app.state.assessment_service.repository.available_evidence_sources(identity.learner_id, references)
        return value.model_copy(update={'recent_evidence': [item.model_copy(update={'source_available':
            (str(item.assessment_id), str(item.attempt_id), item.grade_revision) in available}) for item in value.recent_evidence]})
    return await run_in_threadpool(read)
