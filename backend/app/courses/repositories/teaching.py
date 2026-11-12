"""Trusted Course Mode scope carried by the server through chat admission."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.core.exceptions import AppError
from app.chat.schemas import ResumeTurn
from app.assessments.repositories.course_outcomes import course_feedback
from app.courses.curriculum import Contract
from app.courses.repositories.generation import verify_sources
from app.courses.repositories.tables import activity, assessment_executions, attempts, attempt_sessions, courses, coverage, executions, objectives, sessions, sources
from app.rag.repositories.tables import chunks


class CourseSend(Contract):
    client_turn_id: UUID
    execution_id: UUID
    progress_version: int = Field(strict=True, ge=1)
    conversation_revision: int = Field(strict=True, ge=1)
    content: Annotated[str, Field(min_length=1, max_length=4000)]
    retry: bool = False
    course_references: tuple[UUID, ...] = Field(default=(), max_length=5)
    attachment_ids: tuple[UUID, ...] = Field(default=(), max_length=4)


class CourseResume(ResumeTurn):
    execution_id: UUID
    progress_version: int = Field(strict=True, ge=1)


@dataclass(frozen=True)
class CourseModeScope:
    owner: str
    course_id: str
    conversation_id: str
    attempt_id: str
    execution_id: str | None = None
    progress_version: int | None = None
    allow_review: bool = False

    def owns(self, owner, conversation_id):
        return owner == self.owner and conversation_id == self.conversation_id


current_course_mode = ContextVar('course_mode', default=None)


@contextmanager
def course_mode(scope):
    token = current_course_mode.set(scope)
    try:
        yield
    finally:
        current_course_mode.reset(token)


def latest_closed_execution(owner, course, attempt):
    previous = executions.alias('previous_course_execution')
    return select(previous.c.id).filter_by(
        learner_id=owner, course_id=course, attempt_id=attempt,
    ).where(previous.c.ended_at.is_not(None)).order_by(previous.c.ended_at.desc(), previous.c.id.desc()).limit(1)


def authorize_turn(session, scope):
    later = attempts.alias('later_course_attempt')
    eligible = (executions.c.status == 'in_progress') & (attempts.c.revision == executions.c.revision)
    if scope.allow_review:
        active = executions.alias('active_course_execution')
        eligible |= and_(
            executions.c.status == 'completed',
            executions.c.id == latest_closed_execution(scope.owner, scope.course_id, scope.attempt_id).scalar_subquery(),
            ~select(active.c.id).filter_by(learner_id=scope.owner, course_id=scope.course_id,
                                           attempt_id=scope.attempt_id, status='in_progress').exists(),
        )
    row = session.execute(select(executions, attempt_sessions.c.guidance).join(attempt_sessions, and_(
        *(attempt_sessions.c[key] == executions.c[key] for key in ('learner_id', 'course_id', 'attempt_id', 'session_id')),
    )).join(attempts, and_(
        attempts.c.learner_id == executions.c.learner_id, attempts.c.course_id == executions.c.course_id,
        attempts.c.id == executions.c.attempt_id, attempts.c.revision == attempt_sessions.c.revision,
    )).join(courses, and_(
        courses.c.learner_id == attempts.c.learner_id, courses.c.id == attempts.c.course_id,
    )).where(
        attempts.c.conversation_id == scope.conversation_id,
        courses.c.archived_at.is_(None),
        executions.c.learner_id == scope.owner, executions.c.course_id == scope.course_id,
        executions.c.attempt_id == scope.attempt_id, executions.c.id == scope.execution_id,
        eligible, attempts.c.status.in_(('in_progress', 'completed')),
        attempts.c.progress_version == scope.progress_version,
        ~select(later.c.id).where(
            later.c.learner_id == attempts.c.learner_id, later.c.course_id == attempts.c.course_id,
            later.c.number > attempts.c.number,
        ).exists(),
    )).mappings().first()
    if not row:
        raise AppError('COURSE_REVISION_CONFLICT', 'The selected lesson changed. Refresh Course Mode.', 409)
    return row


def record_presentation(session, owner, turn, message_id, observations):
    binding = session.execute(select(executions).where(
        executions.c.learner_id == owner, executions.c.id == turn['course_execution_id'],
        executions.c.attempt_id == turn['course_attempt_id'],
    )).mappings().first()
    if binding:
        stamp = datetime.now(timezone.utc)
        scope = {key: binding[key] for key in ('learner_id', 'course_id', 'attempt_id', 'revision')}
        session.execute(activity.insert().values(
            **scope, id=str(uuid4()), session_id=binding['session_id'], execution_id=binding['id'],
            kind='presented', message_id=message_id, occurred_at=stamp,
        ))
        if observations:
            from app.chat.repositories.tables import messages
            user_message = session.execute(select(messages.c.id, messages.c.content).filter_by(
                learner_id=owner, conversation_id=turn['conversation_id'], sequence=turn['user_sequence'],
                course_attempt_id=binding['attempt_id'],
            )).first()
            rows = []
            for item in observations:
                practiced = item['kind'] == 'practiced'
                if practiced and (not user_message or item['quote'] not in user_message.content):
                    continue
                rows.append(scope | dict(
                    message_id=user_message.id if practiced else message_id,
                    objective_id=item['objective_id'], kind=item['kind'], execution_id=binding['id'],
                    quote=item['quote'], observed_at=stamp,
                ))
            if rows:
                session.execute(insert(coverage).on_conflict_do_nothing(), rows)


class CourseTeaching:
    def __init__(self, session_factory):
        self.sessions = session_factory

    def resolve(self, owner, course_id, attempt_id, body=None):
        with self.sessions() as db:
            conversation = db.scalar(select(attempts.c.conversation_id).select_from(courses).join(attempts, and_(
                courses.c.learner_id == attempts.c.learner_id, courses.c.id == attempts.c.course_id,
            )).where(courses.c.id == course_id, courses.c.learner_id == owner, attempts.c.id == attempt_id))
            if not conversation:
                raise AppError('COURSE_ATTEMPT_NOT_FOUND', 'Course attempt not found.', 404)
        return CourseModeScope(owner, course_id, conversation, attempt_id,
                               str(body.execution_id) if body else None, body.progress_version if body else None,
                               allow_review=isinstance(body, (CourseSend, CourseResume)))

    def background_scope(self, owner, conversation_id):
        with self.sessions() as db:
            attempt = db.execute(select(attempts.c.id, attempts.c.course_id).filter_by(
                learner_id=owner, conversation_id=conversation_id,
            )).first()
            if not attempt:
                raise AppError('COURSE_ATTEMPT_NOT_FOUND', 'Course attempt not found.', 404)
            return CourseModeScope(owner, attempt.course_id, conversation_id, attempt.id)

    def capsule(self, scope, question=''):
        with self.sessions() as db:
            execution = authorize_turn(db, scope)
            revision = dict(learner_id=scope.owner, course_id=scope.course_id, revision=execution['revision'])
            lesson = db.execute(select(sessions.c.title, sessions.c.kind).filter_by(
                **revision, id=execution['session_id'],
            )).one()
            reviewing = execution['status'] == 'completed'
            operation = select(assessment_executions.c.operation_id).filter_by(
                learner_id=scope.owner, course_id=scope.course_id, attempt_id=scope.attempt_id,
                execution_id=execution['id'],
            ).scalar_subquery()
            feedback = course_feedback(db, scope.owner, operation)
            if lesson.kind == 'assessment_only' and not feedback:
                raise AppError('COURSE_ASSESSMENT_REQUIRED', 'Open this lesson’s assessment to study it.', 409)
            outcomes = [dict(row) for row in db.execute(select(objectives.c.id, objectives.c.outcome).filter_by(
                **revision, session_id=execution['session_id'],
            ).order_by(objectives.c.position).limit(8)).mappings()]
            for item in outcomes:
                item['current_lesson'] = True
            import re
            terms = list(dict.fromkeys(word for word in re.findall(r'[^\W\d_]{5,}', question.lower())))[:8]
            if terms:
                outcomes.extend(dict(row) for row in db.execute(select(
                    objectives.c.id, objectives.c.outcome,
                ).filter_by(**revision).where(
                    objectives.c.session_id != execution['session_id'],
                    or_(*(objectives.c.outcome.icontains(term, autoescape=True) for term in terms)),
                ).order_by(objectives.c.session_id, objectives.c.position).limit(4)).mappings())
            missed = select(activity.c.id).where(
                activity.c.learner_id == attempt_sessions.c.learner_id,
                activity.c.course_id == attempt_sessions.c.course_id,
                activity.c.attempt_id == attempt_sessions.c.attempt_id,
                activity.c.session_id == attempt_sessions.c.session_id,
                activity.c.kind == 'missed',
            ).exists()
            dispositions = db.execute(select(sessions.c.title, attempt_sessions.c.status, missed.label('missed'))
                                      .join(attempt_sessions, and_(
                sessions.c.learner_id == attempt_sessions.c.learner_id,
                sessions.c.course_id == attempt_sessions.c.course_id,
                sessions.c.revision == attempt_sessions.c.revision,
                sessions.c.id == attempt_sessions.c.session_id,
            )).where(
                attempt_sessions.c.learner_id == scope.owner, attempt_sessions.c.course_id == scope.course_id,
                attempt_sessions.c.attempt_id == scope.attempt_id,
                or_(attempt_sessions.c.status == 'skipped',
                    missed & attempt_sessions.c.status.in_(('not_started', 'studying'))),
            ).order_by(attempt_sessions.c.updated_at.desc()).limit(8)).all()
            evidence = [dict(row) for row in db.execute(select(
                sources.c.title, sources.c.document_id, sources.c.version_id, sources.c.generation_id,
                chunks.c.content,
            ).select_from(sources).outerjoin(chunks, and_(
                chunks.c.id == sources.c.chunk_id, chunks.c.learner_id == sources.c.learner_id,
                chunks.c.generation_id == sources.c.generation_id, chunks.c.document_id == sources.c.document_id,
            )).where(
                sources.c.learner_id == scope.owner, sources.c.course_id == scope.course_id,
                sources.c.revision == execution['revision'], sources.c.session_id == execution['session_id'],
            ).order_by(sources.c.document_id, sources.c.chunk_id).limit(5)).mappings()]
            expected = list({row['document_id']: {
                key: row[key] for key in ('document_id', 'version_id', 'generation_id')
            } for row in evidence}.values())
            verify_sources(db, scope.owner, expected)
            if any(not row['content'] for row in evidence):
                raise AppError('COURSE_SOURCE_UNAVAILABLE', 'The lesson’s Library material is no longer readable.', 409)
        return dict(lesson=lesson.title, guidance=execution['guidance'], reviewing=reviewing, assessment_feedback=feedback,
                    outcomes=[dict(key=f'o{index}', id=item['id'], outcome=item['outcome'][:240],
                                                   current_lesson=item.get('current_lesson', False))
                                                for index, item in enumerate(outcomes, 1)],
                    skipped=[row.title for row in dispositions if row.status == 'skipped'],
                    missed=[row.title for row in dispositions if row.missed and row.status != 'skipped'],
                    library_document_ids=[item['document_id'] for item in expected], pinned_sources=expected)


def validated_observations(capsule, candidates, user_text, response_text):
    objective_ids = {item['key']: item['id'] for item in capsule['outcomes']}
    return [
        dict(objective_id=objective_ids[item['objective']], kind=item['kind'], quote=item['quote'])
        for item in candidates[:12]
        if item['objective'] in objective_ids
        and item['quote'] in (response_text if item['kind'] == 'presented' else user_text)
    ]
