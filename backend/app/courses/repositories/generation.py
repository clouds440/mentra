"""Durable generation and review. Only a confirmed draft can publish."""

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator
from sqlalchemy import and_, delete, func, or_, select, update

from app.core.config import settings
from app.core.exceptions import AppError
from app.courses.curriculum import Contract, Curriculum, Key, Title
from app.courses.repositories.curriculum import CourseCurriculumRepository
from app.courses.repositories.tables import courses, generation_jobs as jobs, revisions
from app.langchain.prompts.course_review import VERSION as REVIEW_VERSION
from app.rag.repositories.tables import chunks, documents, generations

GENERATION_SECONDS = 150
LEASE_SECONDS = GENERATION_SECONDS + 20
MAX_ATTEMPTS = 3


class ReplacementTarget(Contract):
    course_id: UUID
    expected_revision: int = Field(strict=True, ge=1)
    module_id: UUID | None = None
    session_id: UUID | None = None

    @model_validator(mode='after')
    def one_scope(self):
        if self.module_id and self.session_id:
            raise ValueError('Choose either a module or a lesson.')
        return self


class CourseBrief(Contract):
    goal: Annotated[str, Field(min_length=5, max_length=1000)]
    session_count: int = Field(default=6, strict=True, ge=1, le=24)
    minutes_per_session: int = Field(default=25, strict=True, ge=5, le=120)
    policy: Literal['linear', 'linear_passing', 'nonlinear'] = 'linear'
    passing_percent: float | None = Field(default=None, strict=True, gt=0, le=100, allow_inf_nan=False)
    document_ids: tuple[Annotated[str, Field(min_length=1, max_length=100)], ...] = Field(default=(), max_length=20)
    replacement: ReplacementTarget | None = None

    @model_validator(mode='after')
    def validate_brief(self):
        if (self.policy == 'linear_passing') != (self.passing_percent is not None):
            raise ValueError('Enter a passing percentage for a course with a passing requirement.')
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError('Choose each Library material once.')
        if self.replacement and self.replacement.session_id and self.session_count != 1:
            raise ValueError('A lesson replacement needs exactly one lesson.')
        return self


class GenerateCourse(Contract):
    operation_id: UUID
    brief: CourseBrief


class PublishCourse(Contract):
    digest: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class SourceCitation(Contract):
    session_key: Key
    evidence_key: Key


def normalize_generated_assessment_targets(lessons):
    """Keep provider-generated quizzes inside their own lesson objectives."""
    if not isinstance(lessons, (list, tuple)):
        return lessons
    normalized = []
    for lesson in lessons:
        if isinstance(lesson, dict) and isinstance(lesson.get('assessment'), dict):
            assessment = lesson['assessment']
            objectives = lesson.get('objectives')
            if isinstance(objectives, (list, tuple)):
                keys = [item['key'] for item in objectives
                        if isinstance(item, dict) and isinstance(item.get('key'), str)]
                targets = assessment.get('objective_keys')
                if keys and isinstance(targets, (list, tuple)) and any(key not in keys for key in targets):
                    # A cumulative quiz must assess outcomes restated in its own lesson.
                    lesson = dict(lesson, assessment=dict(assessment, objective_keys=keys))
        normalized.append(lesson)
    return normalized


class GeneratedCourse(Contract):
    curriculum: Curriculum
    citations: tuple[SourceCitation, ...] = Field(default=(), max_length=120)

    @model_validator(mode='before')
    @classmethod
    def scope_generated_targets(cls, data):
        if isinstance(data, dict) and isinstance(data.get('curriculum'), dict):
            curriculum = data['curriculum']
            if isinstance(curriculum.get('modules'), (list, tuple)):
                modules = [dict(module, sessions=normalize_generated_assessment_targets(module['sessions']))
                           if isinstance(module, dict) and 'sessions' in module else module
                           for module in curriculum['modules']]
                return dict(data, curriculum=dict(curriculum, modules=modules))
        return data

    def validate_brief(self, brief: CourseBrief, evidence):
        lessons = [lesson for module in self.curriculum.modules for lesson in module.sessions]
        keys = {lesson.key for lesson in lessons}
        if (self.curriculum.policy != brief.policy
                or self.curriculum.passing_percent != brief.passing_percent
                or len(lessons) != brief.session_count
                or any(lesson.effort_minutes > brief.minutes_per_session for lesson in lessons)):
            raise AppError('COURSE_INVALID_OUTLINE', 'The outline did not match your course settings.', 422)
        if (brief.session_count <= 8 and brief.replacement and
                (brief.replacement.module_id or brief.replacement.session_id) and len(self.curriculum.modules) != 1):
            raise AppError('COURSE_INVALID_OUTLINE', 'A scoped replacement must use one module.', 422)
        pairs = {(citation.session_key, citation.evidence_key) for citation in self.citations}
        if (len(pairs) != len(self.citations)
                or any(session not in keys or reference not in evidence for session, reference in pairs)
                or bool(evidence) != bool(pairs)
                or evidence and keys != {session for session, _ in pairs}):
            raise AppError('COURSE_INVALID_OUTLINE', 'The outline did not match the selected Library evidence.', 422)


def current_sources(session, owner, identifiers, *, lock=False):
    if not identifiers:
        return []
    stmt = select(
        documents.c.id.label('document_id'), documents.c.title,
        generations.c.id.label('generation_id'), generations.c.version_id,
    ).join(generations, and_(
        generations.c.learner_id == documents.c.learner_id,
        generations.c.document_id == documents.c.id,
        generations.c.id == documents.c.active_generation_id,
    )).where(
        documents.c.learner_id == owner, documents.c.id.in_(identifiers),
        documents.c.deleted_at.is_(None), documents.c.archived.is_(False),
        generations.c.state == 'READY',
    ).order_by(documents.c.id)
    if lock:
        stmt = stmt.with_for_update(read=True, of=(documents, generations))
    rows = [dict(row) for row in session.execute(stmt).mappings()]
    if len(rows) != len(identifiers):
        raise AppError('COURSE_SOURCE_UNAVAILABLE', 'A selected Library material is unavailable or still processing.', 409)
    return rows


def verify_sources(session, owner, expected, *, lock=False):
    current = current_sources(session, owner, [source['document_id'] for source in expected], lock=lock)
    identity = lambda values: [(item['document_id'], item['generation_id'], item['version_id']) for item in values]
    if identity(current) != identity(expected):
        raise AppError('COURSE_SOURCE_CHANGED', 'A Library material changed. Start a new outline with its current version.', 409)


def find_duplicate(session, owner, *, goal, title=None):
    def normalized(column):
        return func.lower(func.regexp_replace(func.btrim(column), r'\s+', ' ', 'g'))

    goal_key = ' '.join(goal.lower().split())
    conditions = [normalized(revisions.c.goal) == goal_key, normalized(revisions.c.title) == goal_key]
    if title:
        conditions.append(normalized(revisions.c.title) == ' '.join(title.lower().split()))
    row = session.execute(select(courses.c.id, revisions.c.title, courses.c.archived_at).join(revisions, and_(
        courses.c.learner_id == revisions.c.learner_id, courses.c.id == revisions.c.course_id,
        courses.c.current_revision == revisions.c.revision,
    )).where(courses.c.learner_id == owner, or_(*conditions)).order_by(
        courses.c.archived_at.asc().nulls_first(), courses.c.created_at.desc(),
    ).limit(1)).mappings().first()
    return dict(row) if row else None


class CourseGeneration:
    def __init__(self, sessions, *, clock=lambda: datetime.now(timezone.utc), require_review=False):
        self.sessions = sessions
        self.curricula = CourseCurriculumRepository(sessions)
        self.clock = clock
        self.require_review = require_review

    def public(self, row):
        result = row['result'] or {}
        checkpoint = row['checkpoint'] or {}
        expired = row['state'] != 'published' and row['expires_at'] <= self.clock()
        return dict(id=row['id'], state='cancelled' if expired else row['state'], brief=row['request'],
                    error_code=None if expired else row['error_code'],
                    completed_modules=len(checkpoint.get('batches', [])),
                    total_modules=len(checkpoint.get('plan', {}).get('modules', [])),
                    created_at=row['created_at'], expires_at=row['expires_at'], **({} if expired else result))

    @staticmethod
    def load(session, owner, identifier):
        row = session.execute(select(jobs).where(jobs.c.learner_id == owner, jobs.c.id == identifier)).mappings().first()
        if row is None:
            raise AppError('COURSE_JOB_NOT_FOUND', 'Course generation was not found.', 404)
        return row

    @staticmethod
    def require_generation():
        if not settings.courses_generation_enabled:
            raise AppError('COURSE_GENERATION_DISABLED', 'Course generation is temporarily unavailable.', 503)

    def enqueue(self, owner, command, *, source_turn=None):
        identifier = str(command.operation_id)
        request = command.brief.model_dump(mode='json', exclude={'replacement'} if command.brief.replacement is None else None)
        with self.curricula.transactions.write(owner) as tx:
            session = tx._session
            existing = session.execute(select(jobs).where(jobs.c.learner_id == owner, jobs.c.id == identifier)).mappings().first()
            if existing:
                if existing['request'] != request:
                    raise AppError('COURSE_JOB_CONFLICT', 'This request ID was used for different course settings.', 409)
                return self.public(existing)
            self.require_generation()
            if source_turn:
                from app.chat.repositories.tables import turns
                if not session.scalar(select(turns.c.id).filter_by(
                    learner_id=owner, id=source_turn['turn_id'], conversation_id=source_turn['conversation_id'],
                    attempt=source_turn['attempt'], state='RUNNING',
                ).where(turns.c.lease_until > self.clock())):
                    raise AppError('CHAT_GENERATION_STOPPED', 'This response was stopped.', 409)
            now = self.clock()
            replacement = command.brief.replacement
            if replacement:
                base = self.curricula.replacement_base(session, owner, str(replacement.course_id), replacement.expected_revision)
                if replacement.module_id or replacement.session_id:
                    draft_policy = 'nonlinear' if base.policy == 'nonlinear' else 'linear'
                    if command.brief.policy != draft_policy or command.brief.passing_percent is not None:
                        raise AppError('COURSE_REPLACEMENT_SCOPE', 'A scoped draft uses the existing course progression rules.', 422)
                    from app.courses.repositories.replacement import selected_sessions
                    selected_sessions(session, dict(learner_id=owner, course_id=str(replacement.course_id),
                                                    revision=replacement.expected_revision), replacement)
            duplicate = None if replacement else find_duplicate(session, owner, goal=command.brief.goal)
            if duplicate:
                return dict(id=identifier, state='duplicate', brief=request, duplicate_course=duplicate,
                            created_at=now, expires_at=now, error_code=None)
            self.expire_owner(session, owner, now)
            active = session.scalar(select(jobs.c.id).where(
                jobs.c.learner_id == owner, jobs.c.state.in_(('queued', 'running')),
            ).limit(1))
            if active:
                raise AppError('COURSE_JOB_ACTIVE', 'Wait for the current outline or cancel it first.', 409)
            snapshot = current_sources(session, owner, command.brief.document_ids, lock=True)
            row = session.execute(jobs.insert().values(
                learner_id=owner, id=identifier, request=request, source_snapshot=snapshot,
                state='queued', created_at=now, available_at=now, expires_at=now + timedelta(hours=24),
            ).returning(jobs)).mappings().one()
            return self.public(row)

    def get(self, owner, identifier):
        with self.sessions() as session:
            return self.public(self.load(session, owner, identifier))

    def recent(self, owner):
        with self.sessions() as session:
            return [self.public(row) for row in session.execute(select(jobs).where(
                jobs.c.learner_id == owner, jobs.c.state != 'published', jobs.c.expires_at > self.clock(),
            ).order_by(jobs.c.created_at.desc(), jobs.c.id.desc()).limit(8)).mappings()]

    @staticmethod
    def expire_owner(session, owner, now):
        session.execute(update(jobs).where(
            jobs.c.learner_id == owner, jobs.c.expires_at <= now,
            jobs.c.state.in_(('queued', 'running', 'review', 'failed')),
        ).values(state='cancelled', lease_id=None, lease_until=None, result=None, checkpoint=None))

    def change(self, owner, identifier, action):
        if action == 'retry':
            self.require_generation()
        with self.curricula.transactions.write(owner) as tx:
            session = tx._session
            now = self.clock()
            self.expire_owner(session, owner, now)
            row = self.load(session, owner, identifier)
            state = row['state']
            if action == 'cancel' and state in ('queued', 'running', 'review', 'failed'):
                values = dict(state='cancelled', lease_id=None, lease_until=None, result=None, checkpoint=None, error_code=None)
            elif action == 'retry' and state == 'failed' and row['attempts'] < MAX_ATTEMPTS:
                if session.scalar(select(jobs.c.id).where(
                    jobs.c.learner_id == owner, jobs.c.state.in_(('queued', 'running')),
                ).limit(1)):
                    raise AppError('COURSE_JOB_ACTIVE', 'Wait for the current outline or cancel it first.', 409)
                verify_sources(session, owner, row['source_snapshot'], lock=True)
                values = dict(state='queued', available_at=now, error_code=None)
            elif (action == 'cancel' and state == 'cancelled') or (action == 'retry' and state in ('queued', 'running')):
                return self.public(row)
            else:
                raise AppError('COURSE_JOB_CONFLICT', 'This course request cannot take that action.', 409)
            return self.public(session.execute(update(jobs).where(
                jobs.c.learner_id == owner, jobs.c.id == identifier,
            ).values(**values).returning(jobs)).mappings().one())

    def claim(self):
        now = self.clock()
        due = or_(and_(jobs.c.state == 'queued', jobs.c.available_at <= now),
                  and_(jobs.c.state == 'running', jobs.c.lease_until <= now))
        with self.sessions() as session:
            candidates = session.execute(select(jobs.c.learner_id, jobs.c.id).where(
                due, jobs.c.expires_at > now,
            ).order_by(jobs.c.available_at, jobs.c.id).limit(12)).all()
        for owner, identifier in candidates:
            with self.curricula.transactions.try_write(owner) as tx:
                if not tx:
                    continue
                session = tx._session
                row = self.load(session, owner, identifier)
                values = (dict(state='running', lease_id=str(uuid4()), lease_until=now + timedelta(seconds=LEASE_SECONDS),
                               attempts=row['attempts'] + 1)
                          if row['attempts'] < MAX_ATTEMPTS else
                          dict(state='failed', lease_id=None, lease_until=None, error_code='COURSE_RETRY_LIMIT'))
                claimed = session.execute(update(jobs).where(
                    jobs.c.learner_id == owner, jobs.c.id == identifier, due, jobs.c.expires_at > now,
                ).values(**values).returning(jobs)).mappings().first()
                if claimed and claimed['state'] == 'running':
                    return dict(claimed)
        return None

    def save(self, job, **values):
        with self.curricula.transactions.write(job['learner_id']) as tx:
            now = self.clock()
            return bool(tx._session.execute(update(jobs).where(
                jobs.c.learner_id == tx.owner, jobs.c.id == job['id'], jobs.c.state == 'running',
                jobs.c.lease_id == job['lease_id'], jobs.c.lease_until > now, jobs.c.expires_at > now,
            ).values(**values)).rowcount)

    def evidence(self, job):
        owner, snapshot = job['learner_id'], job['source_snapshot']
        if not snapshot:
            return {}
        with self.sessions() as session:
            verify_sources(session, owner, snapshot)
            ordinal = chunks.c.ordinal
            size = generations.c.chunk_count
            rows = session.execute(select(
                chunks.c.id, chunks.c.document_id, chunks.c.heading_path, chunks.c.content,
            ).join(generations, and_(
                generations.c.learner_id == chunks.c.learner_id, generations.c.document_id == chunks.c.document_id,
                generations.c.id == chunks.c.generation_id,
            )).where(
                chunks.c.learner_id == owner,
                chunks.c.generation_id.in_([source['generation_id'] for source in snapshot]),
                ordinal.in_((0, func.floor(size / 4), func.floor(size / 2), func.floor((size - 1) * 3 / 4))),
            ).order_by(chunks.c.document_id, ordinal)).all()
            by_document = {}
            for row in rows:
                by_document.setdefault(row.document_id, []).append(row)
            evidence = {}
            for source in snapshot:
                passages = by_document.get(source['document_id'])
                if not passages:
                    raise AppError('COURSE_SOURCE_UNAVAILABLE', 'A selected Library material has no readable text.', 409)
                for row in passages:
                    evidence[f'e{len(evidence) + 1}'] = source | dict(
                        chunk_id=row.id, heading=row.heading_path,
                        excerpt=row.content[:max(160, 5000 // len(snapshot))],
                    )
            return evidence

    def publish(self, owner, identifier, command):
        with self.curricula.transactions.write(owner) as tx:
            session = tx._session
            row = self.load(session, owner, identifier)
            result = row['result'] or {}
            if row['state'] == 'published' and result['digest'] == command.digest:
                return self.public(row)
            if (row['state'] != 'review' or result.get('digest') != command.digest
                    or row['expires_at'] <= self.clock()):
                raise AppError('COURSE_JOB_CONFLICT', 'Review the current outline before publishing it.', 409)
            if self.require_review and result.get('quality_review') != REVIEW_VERSION:
                raise AppError('COURSE_OUTLINE_REVIEW_REQUIRED', 'Generate a fresh draft to run the current outline quality check.', 409)
            curriculum = Curriculum.model_validate(result['curriculum'])
            replacement = CourseBrief.model_validate(row['request']).replacement
            duplicate = None if replacement else find_duplicate(session, owner, goal=curriculum.goal, title=curriculum.title)
            if duplicate:
                return self.public(row) | dict(duplicate_course=duplicate)
            verify_sources(session, owner, row['source_snapshot'], lock=True)
            if replacement:
                course_id = str(replacement.course_id)
                revision = self.curricula.replace_in_transaction(
                    tx, UUID(identifier), replacement, curriculum, provenance=result['provenance'],
                )
                receipt = dict(course_id=course_id, revision=revision, digest=command.digest)
            else:
                published = self.curricula.publish_in_transaction(tx, UUID(identifier), curriculum, provenance=result['provenance'])
                receipt = dict(course_id=published.course_id, digest=published.digest)
            return self.public(session.execute(update(jobs).where(
                jobs.c.learner_id == owner, jobs.c.id == identifier,
            ).values(state='published', result=receipt, checkpoint=None, source_snapshot=[]).returning(jobs)).mappings().one())

    def prune(self):
        now = self.clock()
        with self.sessions.begin() as session:
            expired = select(jobs.c.learner_id, jobs.c.id).where(
                jobs.c.expires_at < now - timedelta(days=7), jobs.c.state != 'published',
            ).order_by(jobs.c.expires_at).limit(50).with_for_update(skip_locked=True).cte()
            session.execute(delete(jobs).where(jobs.c.learner_id == expired.c.learner_id, jobs.c.id == expired.c.id))
