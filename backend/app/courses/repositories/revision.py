"""Scoped outline edits and optional rebinding of an idle current attempt."""

from datetime import datetime, timezone
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator
from sqlalchemy import and_, case, literal, or_, select, update

from app.assessments.repositories.tables import assessments, attempts as assessment_attempts, generation_jobs
from app.chat.repositories.tables import turns
from app.core.exceptions import AppError
from app.courses.curriculum import Contract, Title
from app.courses.repositories.generation import verify_sources
from app.courses.repositories.tables import (
    activity, assessment_executions, attempt_sessions, attempts, courses, dependencies, executions, modules, objectives,
    operations, revisions, schedule_settings, sessions, sources,
)
from app.db.owner_transactions import OwnerTransactions


class RevisionCommand(Contract):
    operation_id: UUID
    revision: int = Field(strict=True, ge=1)
    confirm: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None


class RevisePolicy(RevisionCommand):
    policy: Literal['linear', 'linear_passing', 'nonlinear']
    allow_waivers: bool = False
    passing_percent: float | None = Field(default=None, strict=True, gt=0, le=100, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_threshold(self):
        if (self.policy == 'linear_passing') != (self.passing_percent is not None):
            raise ValueError('Enter a passing percentage only for a course that requires passing.')
        return self


class ObjectiveEdit(Contract):
    key: UUID | None = None
    outcome: Annotated[str, Field(min_length=1, max_length=600)]
    assessment_target: bool = False


class ReviseModule(RevisionCommand):
    title: Title | None = None
    move: Literal['earlier', 'later'] | None = None


class ReviseLesson(RevisionCommand):
    title: Title | None = None
    move: Literal['earlier', 'later'] | None = None
    effort_minutes: int | None = Field(default=None, strict=True, ge=1, le=480)
    objectives: tuple[ObjectiveEdit, ...] | None = Field(default=None, min_length=1, max_length=20)
    apply_to_current: bool = False

    @model_validator(mode='after')
    def validate_change(self):
        if self.title is None and self.effort_minutes is None and not self.move and self.objectives is None:
            raise ValueError('Provide a lesson change.')
        if self.apply_to_current and (self.move or self.objectives is not None):
            raise ValueError('Changes to lesson order or objectives apply to future attempts.')
        return self


def revision_fingerprint(digest, session_id, command):
    return sha256(f"{digest}:{session_id}:{command.model_dump_json(exclude={'confirm'})}".encode()).hexdigest()


class CourseRevisions:
    def __init__(self, sessions_factory):
        self.sessions = sessions_factory
        self.transactions = OwnerTransactions(sessions_factory)

    @staticmethod
    def prepare(db, owner, course_id, session_id, command):
        course = db.execute(select(courses.c.current_revision, courses.c.archived_at).filter_by(
            learner_id=owner, id=course_id,
        )).first()
        if not course:
            raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
        if course.archived_at:
            raise AppError('COURSE_ARCHIVED', 'Restore the course before editing it.', 409)
        scope = dict(learner_id=owner, course_id=course_id, revision=command.revision)
        base = db.execute(select(revisions).filter_by(**scope)).mappings().first()
        if not base:
            raise AppError('COURSE_REVISION_CONFLICT', 'This revision is unavailable.', 409)
        fingerprint = revision_fingerprint(base['digest'], session_id, command)
        prior = db.execute(select(revisions.c.course_id, revisions.c.revision, revisions.c.digest).filter_by(
            learner_id=owner, publication_id=str(command.operation_id),
        )).first()
        if prior:
            if prior.course_id == course_id and prior.digest == fingerprint:
                if not getattr(command, 'apply_to_current', False) and command.confirm == fingerprint:
                    return scope, base, dict(revision=prior.revision, applied=True, digest=fingerprint)
                receipt = db.scalar(select(operations.c.result).filter_by(
                    learner_id=owner, course_id=course_id, id=str(command.operation_id), fingerprint=fingerprint,
                ))
                if receipt and receipt['digest'] == command.confirm:
                    return scope, base, receipt
            raise AppError('COURSE_OPERATION_CONFLICT', 'This revision operation already belongs to a different change.', 409)
        if course.current_revision != command.revision:
            raise AppError('COURSE_REVISION_CONFLICT', 'The outline changed. Preview the latest revision.', 409)
        if isinstance(command, RevisePolicy):
            before = {key: base[key] for key in ('policy', 'passing_percent', 'allow_waivers')}
            after = dict(policy=command.policy, passing_percent=command.passing_percent, allow_waivers=command.allow_waivers)
            if before == after:
                raise AppError('COURSE_CHANGE_EMPTY', 'Choose a different progression rule.', 422)
            if command.policy == 'linear_passing' and not db.scalar(select(sessions.c.id).filter_by(
                **scope, assessment_requirement='required',
            ).limit(1)):
                raise AppError('COURSE_POLICY_ASSESSMENT_REQUIRED', 'A passing policy needs a required assessment.', 422)
            if command.policy != 'nonlinear':
                CourseRevisions.validate_order(db, scope)
            return scope, base, dict(before=before, after=after, digest=fingerprint, revision=command.revision, applied=False)

        if isinstance(command, ReviseModule):
            module = db.execute(select(modules.c.title, modules.c.position).filter_by(**scope, id=session_id)).first()
            if not module:
                raise AppError('COURSE_MODULE_NOT_FOUND', 'Module not found.', 404)
            title = command.title or module.title
            if title == module.title and not command.move:
                raise AppError('COURSE_CHANGE_EMPTY', 'Enter a different title or position.', 422)
            result = dict(before={'title': module.title}, after={'title': title}, digest=fingerprint,
                          revision=command.revision, applied=False)
            if command.move:
                position = module.position + (-1 if command.move == 'earlier' else 1)
                neighbour = db.execute(select(modules.c.id, modules.c.title).filter_by(**scope, position=position)).first()
                if not neighbour:
                    raise AppError('COURSE_MOVE_BOUNDARY', 'This module is already at the edge of the outline.', 422)
                result.update(positions={session_id: position, neighbour.id: module.position}, adjacent_module=neighbour.title)
                if base['policy'] != 'nonlinear':
                    CourseRevisions.validate_order(db, scope, module_positions=result['positions'])
            return scope, base, result

        lesson = db.execute(select(sessions.c.title, sessions.c.effort_minutes, sessions.c.module_id,
                                   sessions.c.position, sessions.c.assessment_requirement).filter_by(**scope, id=session_id)).mappings().first()
        if not lesson:
            raise AppError('COURSE_SESSION_NOT_FOUND', 'Lesson not found.', 404)
        before = {key: lesson[key] for key in ('title', 'effort_minutes')}
        after = dict(title=command.title or lesson['title'], effort_minutes=command.effort_minutes or lesson['effort_minutes'])
        preview = dict(before=before, after=after, digest=fingerprint, revision=command.revision, applied=False)
        if command.objectives is not None:
            previous = list(db.execute(select(
                objectives.c.id, objectives.c.outcome, objectives.c.assessment_target,
            ).filter_by(**scope, session_id=session_id).order_by(objectives.c.position)).mappings())
            proposed = [dict(id=str(item.key) if item.key else None, outcome=item.outcome,
                             assessment_target=item.assessment_target) for item in command.objectives]
            known = {item['id'] for item in previous}
            keys = [item['id'] for item in proposed if item['id']]
            if len(keys) != len(set(keys)) or not set(keys) <= known:
                raise AppError('COURSE_OBJECTIVE_INVALID', 'Use distinct objectives from this lesson.', 422)
            if len({item['outcome'].casefold() for item in proposed}) != len(proposed):
                raise AppError('COURSE_OBJECTIVE_INVALID', 'Give each objective a distinct outcome.', 422)
            if any(item['assessment_target'] for item in proposed) != (lesson['assessment_requirement'] != 'none'):
                raise AppError('COURSE_OBJECTIVE_INVALID', 'Keep an assessment target for every configured checkpoint.', 422)
            if proposed != previous:
                if db.scalar(select(sources.c.session_id).filter_by(**scope, session_id=session_id).limit(1)):
                    raise AppError('COURSE_SOURCE_REVIEW_REQUIRED', 'Review Library grounding before replacing these objectives.', 409)
                preview['objectives'] = proposed
                preview['previous_objectives'] = [dict(item) for item in previous]
        if after == before and not command.move and 'objectives' not in preview:
            raise AppError('COURSE_CHANGE_EMPTY', 'Enter a different title, duration, or objective.', 422)
        if command.move:
            adjacent = lesson['position'] + (-1 if command.move == 'earlier' else 1)
            neighbour = db.execute(select(sessions.c.id, sessions.c.title).filter_by(
                **scope, module_id=lesson['module_id'], position=adjacent,
            )).first()
            if neighbour is None:
                raise AppError('COURSE_MOVE_BOUNDARY', 'This lesson is already at the edge of its module.', 422)
            positions = {session_id: adjacent, neighbour.id: lesson['position']}
            if base['policy'] != 'nonlinear':
                CourseRevisions.validate_order(db, scope, positions)
            preview['positions'] = positions
            preview['adjacent_lesson'] = neighbour.title
        if command.apply_to_current:
            attempt, schedule_version = CourseRevisions.rebind_candidate(db, scope, session_id)
            preview['attempt_id'] = attempt.id
            preview['digest'] = sha256(
                f'{fingerprint}:{attempt.id}:{attempt.progress_version}:{schedule_version}'.encode(),
            ).hexdigest()
        return scope, base, preview

    @staticmethod
    def validate_order(db, scope, positions=None, module_positions=None):
        positions = positions or {}
        module_positions = module_positions or {}
        order = {row.id: (module_positions.get(row.module_id, row.module_position), positions.get(row.id, row.position))
                 for row in db.execute(
            select(sessions.c.id, sessions.c.module_id, modules.c.position.label('module_position'), sessions.c.position)
            .join(modules, and_(modules.c.learner_id == sessions.c.learner_id,
                                modules.c.course_id == sessions.c.course_id, modules.c.revision == sessions.c.revision,
                                modules.c.id == sessions.c.module_id))
            .where(*(sessions.c[key] == value for key, value in scope.items())),
        )}
        edges = db.execute(select(dependencies.c.prerequisite_id, dependencies.c.dependent_id)
                           .filter_by(**scope, kind='mandatory'))
        if any(order[prerequisite] >= order[dependent] for prerequisite, dependent in edges):
            raise AppError('COURSE_ORDER_PREREQUISITE', 'This order puts a required prerequisite after its lesson.', 409)

    @staticmethod
    def rebind_candidate(db, scope, session_id):
        binding = {key: scope[key] for key in ('learner_id', 'course_id')}
        attempt = db.execute(select(
            attempts.c.id, attempts.c.progress_version, attempts.c.conversation_id,
        ).filter_by(**scope, status='in_progress')).first()
        if not attempt:
            raise AppError('COURSE_REBIND_UNAVAILABLE', 'There is no active attempt using this outline.', 409)
        attempt_scope = binding | {'attempt_id': attempt.id}
        if db.scalar(select(attempt_sessions.c.status).filter_by(**attempt_scope, session_id=session_id)) != 'not_started':
            raise AppError('COURSE_REBIND_UNAVAILABLE', 'This lesson has already been started or resolved.', 409)
        if db.scalar(select(executions.c.id).filter_by(**attempt_scope, status='in_progress').limit(1)) or db.scalar(
            select(turns.c.id).filter_by(
                learner_id=scope['learner_id'], conversation_id=attempt.conversation_id, state='RUNNING',
            ).where(turns.c.lease_until > datetime.now(timezone.utc)).limit(1),
        ):
            raise AppError('COURSE_REBIND_UNAVAILABLE', 'Finish the active lesson before applying this change.', 409)
        link = assessment_executions
        pending = select(link.c.execution_id).outerjoin(generation_jobs, and_(
            generation_jobs.c.learner_id == link.c.learner_id, generation_jobs.c.operation_id == link.c.operation_id,
        )).outerjoin(assessments, and_(
            assessments.c.learner_id == link.c.learner_id, assessments.c.operation_id == link.c.operation_id,
        )).outerjoin(assessment_attempts, and_(
            assessment_attempts.c.learner_id == assessments.c.learner_id,
            assessment_attempts.c.assessment_id == assessments.c.id,
        )).where(
            *(link.c[key] == value for key, value in attempt_scope.items()),
            or_(generation_jobs.c.state.in_(('queued', 'running')), assessment_attempts.c.state.in_(('submitted', 'grading'))),
        )
        if db.scalar(pending.limit(1)):
            raise AppError('COURSE_REBIND_UNAVAILABLE', 'Wait for the current assessment to finish.', 409)
        schedule_version = db.scalar(select(schedule_settings.c.revision).filter_by(**binding)) or 0
        return attempt, schedule_version

    def preview(self, owner, course_id, session_id, command):
        with self.sessions() as db:
            return self.prepare(db, owner, course_id, session_id, command)[2]

    def apply(self, owner, course_id, session_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            scope, base, preview = self.prepare(db, owner, course_id, session_id, command)
            if preview['applied']:
                return preview
            if not command.confirm or preview['digest'] != command.confirm:
                raise AppError('COURSE_REVISION_CONFLICT', 'Review the current change before applying it.', 409)
            references = [dict(row) for row in db.execute(select(
                sources.c.document_id, sources.c.version_id, sources.c.generation_id,
            ).filter_by(**scope).distinct().order_by(sources.c.document_id)).mappings()]
            verify_sources(db, owner, references, lock=True)
            revision = scope['revision'] + 1
            values = {key: base[key] for key in ('learner_id', 'course_id', 'title', 'goal', 'policy',
                                                'passing_percent', 'allow_waivers', 'format_version')}
            fingerprint = revision_fingerprint(base['digest'], session_id, command)
            if isinstance(command, RevisePolicy):
                values.update(preview['after'])
            if getattr(command, 'apply_to_current', False) and db.scalar(select(operations.c.id).filter_by(
                learner_id=owner, course_id=course_id, id=str(command.operation_id),
            )):
                raise AppError('COURSE_OPERATION_CONFLICT', 'This action ID was used for another course action.', 409)
            db.execute(revisions.insert().values(**values, revision=revision, digest=fingerprint,
                                                publication_id=str(command.operation_id)))
            for table in (modules, sessions, objectives, dependencies, sources):
                fields = list(table.c)
                changes = {'revision': literal(revision)}
                target = sessions if isinstance(command, ReviseLesson) else modules
                if table is target and isinstance(command, (ReviseLesson, ReviseModule)):
                    changes.update({key: case((table.c.id == session_id, value), else_=table.c[key])
                                    for key, value in preview['after'].items()})
                    if 'positions' in preview:
                        changes['position'] = case(
                            *((table.c.id == identifier, position) for identifier, position in preview['positions'].items()),
                            else_=table.c.position,
                        )
                copy = select(*(changes.get(column.name, column) for column in fields)).filter_by(**scope)
                if table is objectives and 'objectives' in preview:
                    copy = copy.where(objectives.c.session_id != session_id)
                db.execute(table.insert().from_select([column.name for column in fields], copy))
                if table is objectives and 'objectives' in preview:
                    previous = {item['id']: item['outcome'] for item in preview['previous_objectives']}
                    db.execute(objectives.insert(), [
                        scope | dict(revision=revision, session_id=session_id, position=position,
                                     outcome=item['outcome'], assessment_target=item['assessment_target'],
                                     id=item['id'] if previous.get(item['id']) == item['outcome'] else str(uuid4()))
                        for position, item in enumerate(preview['objectives'])
                    ])
            db.execute(update(courses).filter_by(learner_id=owner, id=course_id).values(current_revision=revision))
            result = dict(preview, revision=revision, applied=True)
            if getattr(command, 'apply_to_current', False):
                attempt_id = preview['attempt_id']
                binding = dict(learner_id=owner, course_id=course_id)
                db.execute(update(attempts).filter_by(**binding, id=attempt_id)
                           .values(revision=revision, progress_version=attempts.c.progress_version + 1))
                db.execute(update(attempt_sessions).filter_by(**binding, attempt_id=attempt_id).values(revision=revision))
                now = datetime.now(timezone.utc)
                db.execute(activity.insert().values(
                    **binding, attempt_id=attempt_id, revision=revision, id=str(uuid4()), session_id=session_id,
                    kind='outline_updated', reason=f"revision {scope['revision']} to {revision}", occurred_at=now,
                ))
                db.execute(operations.insert().values(
                    **binding, id=str(command.operation_id), fingerprint=fingerprint, result=result, created_at=now,
                ))
            return result
