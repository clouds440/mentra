"""Explicit Course Mode assessments through the existing assessment service."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import and_, select, update
from starlette.concurrency import run_in_threadpool

from app.assessments.repositories.course_outcomes import course_outcome
from app.assessments.schemas import AssessmentIntent
from app.core.exceptions import AppError
from app.courses.curriculum import Contract
from app.courses.repositories.generation import verify_sources
from app.courses.repositories.teaching import authorize_turn
from app.courses.repositories.tables import assessment_executions, objectives, revisions, sessions, sources
from app.db.owner_transactions import OwnerTransactions
from app.langchain.assessment_concepts import concept_label
from app.learner.schemas import GeneratedConceptsRequest, ResolveLearningContextRequest
from app.rag.repositories.tables import documents


class CourseAssessmentRequest(Contract):
    execution_id: UUID
    progress_version: int = Field(strict=True, ge=1)


class CourseAssessments:
    def __init__(self, sessions_factory, assessment_service, learner):
        self.transactions = OwnerTransactions(sessions_factory)
        self.assessments = assessment_service
        self.learner = learner

    def reserve(self, scope):
        with self.transactions.write(scope.owner) as tx:
            db = tx._session
            execution = authorize_turn(db, scope)
            lesson_id = execution['session_id']
            filters = dict(learner_id=scope.owner, course_id=scope.course_id, revision=execution['revision'])
            lesson = db.execute(select(sessions).filter_by(**filters, id=lesson_id)).mappings().one()
            values = dict(learner_id=scope.owner, execution_id=scope.execution_id, course_id=scope.course_id,
                          attempt_id=scope.attempt_id, session_id=lesson_id)
            link = db.execute(select(assessment_executions).filter_by(**values)).mappings().first()
            references = [dict(row) for row in db.execute(select(
                sources.c.document_id, sources.c.version_id, sources.c.generation_id,
            ).filter_by(**filters, session_id=lesson_id).distinct().order_by(sources.c.document_id)).mappings()]
            verify_sources(db, scope.owner, references, lock=True)
            if link and link['intent']:
                previous = course_outcome(db, scope.owner, link['operation_id'], link['target_ids'], None)
                if not previous.get('replacement_required'):
                    return dict(intent=link['intent'])
                db.execute(update(assessment_executions).filter_by(**values).values(
                    operation_id=str(uuid4()), intent=None, target_ids=[], qualification=None, reconcile_at=None,
                ))
                link = db.execute(select(assessment_executions).filter_by(**values)).mappings().one()
            targets = select(objectives.c.outcome).filter_by(**filters, session_id=lesson_id)
            if lesson['assessment_requirement'] == 'required':
                targets = targets.where(objectives.c.assessment_target.is_(True))
            labels = list(dict.fromkeys(concept_label(row) for row in db.scalars(targets.order_by(objectives.c.position))))
            if not labels:
                raise AppError('COURSE_ASSESSMENT_UNAVAILABLE', 'This assessment has no learning objectives.', 409)
            context_ids = []
            if references:
                contexts = db.scalars(select(documents.c.context_ids).where(
                    documents.c.learner_id == scope.owner,
                    documents.c.id.in_([row['document_id'] for row in references]),
                )).all()
                context_ids = sorted(set.intersection(*(set(ids) for ids in contexts))) if contexts else []
                if not context_ids:
                    raise AppError('COURSE_SOURCE_UNAVAILABLE', 'The lesson materials need a shared Library context.', 409)
            operation = link['operation_id'] if link else str(uuid4())
            if not link:
                db.execute(assessment_executions.insert().values(
                    **values, operation_id=operation, target_ids=[], created_at=datetime.now(timezone.utc),
                ))
            title = db.scalar(select(revisions.c.title).filter_by(**filters))
            return dict(operation_id=operation, lesson=lesson['title'], title=title, labels=labels,
                        context_ids=context_ids, document_ids=[row['document_id'] for row in references])

    def store_intent(self, scope, intent):
        with self.transactions.write(scope.owner) as tx:
            authorize_turn(tx._session, scope)
            values = dict(learner_id=scope.owner, execution_id=scope.execution_id)
            existing = tx._session.execute(select(assessment_executions.c.intent).filter_by(**values)).scalar_one()
            if existing:
                return AssessmentIntent.model_validate(existing)
            tx._session.execute(update(assessment_executions).filter_by(**values).values(
                intent=intent.model_dump(mode='json'), target_ids=[str(item) for item in intent.concept_ids],
                reconcile_at=datetime.now(timezone.utc),
            ))
            return intent

    async def enqueue(self, scope):
        prepared = await run_in_threadpool(self.reserve, scope)
        if 'intent' in prepared:
            intent = AssessmentIntent.model_validate(prepared['intent'])
        else:
            context_id = prepared['context_ids'][0] if prepared['context_ids'] else (
                await run_in_threadpool(self.learner.resolve_learning_context, ResolveLearningContextRequest(
                    learner_id=scope.owner, name=prepared['title'],
                ))
            ).context_id
            labels = prepared['labels']
            ids = []
            for offset in range(0, len(labels), 5):
                bindings = await self.learner.prepare_assessment_concept_labels(GeneratedConceptsRequest(
                    learner_id=scope.owner, context_id=context_id, topic=prepared['lesson'],
                    labels=labels[offset:offset+5], permissive=True,
                ))
                ids.extend(bindings.values())
            ids = list(dict.fromkeys(ids))
            canonical = await run_in_threadpool(self.learner.canonical_concept_ids, ids)
            ids = list(dict.fromkeys(canonical.get(identifier, identifier) for identifier in ids))
            await run_in_threadpool(self.learner.link_context_concepts, scope.owner, context_id, ids)
            intent = AssessmentIntent(
                client_request_id=prepared['operation_id'], context_id=context_id, topic=prepared['lesson'],
                concept_ids=ids, count=max(3, len(ids)), purpose='verification',
                delivery='interactive', question_format='mixed', result_style='marks', grounded=bool(prepared['document_ids']),
                document_ids=prepared['document_ids'],
                instructions='Create a short final check with concrete tasks covering the stated lesson objectives. Use only the provided course scope.',
            )
            intent = await run_in_threadpool(self.store_intent, scope, intent)
        return await self.assessments.queue_generation(scope.owner, intent)


def qualifying_outcome(db, owner, course_id, attempt_id, session_id, passing_percent, *, execution_id=None, lock=False):
    statement = select(assessment_executions.c.operation_id, assessment_executions.c.target_ids).where(and_(
        assessment_executions.c.learner_id == owner, assessment_executions.c.course_id == course_id,
        assessment_executions.c.attempt_id == attempt_id, assessment_executions.c.session_id == session_id,
    ))
    if execution_id:
        statement = statement.where(assessment_executions.c.execution_id == execution_id)
    # Cached qualification only prioritizes likely matches. Every gate checks live assessment facts.
    links = db.execute(statement.order_by(
        (assessment_executions.c.qualification == 'qualified').desc().nulls_last(),
        assessment_executions.c.created_at.desc(),
    )).all()
    recent = None
    for link in links:
        outcome = course_outcome(db, owner, link.operation_id, link.target_ids, passing_percent, lock=lock)
        if outcome['qualified']:
            return outcome
        if recent is None:
            recent = outcome
    return recent
