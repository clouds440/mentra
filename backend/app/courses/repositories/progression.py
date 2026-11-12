"""Versioned attempt commands and study facts owned by Courses."""

from datetime import datetime, timezone
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import and_, cast, func, literal, select, update

from app.core.config import settings
from app.core.exceptions import AppError
from app.chat.repositories.tables import conversations, turns
from app.courses.repositories.assessment import qualifying_outcome
from app.courses.repositories.adaptation import needs_reinforcement
from app.courses.curriculum import Contract
from app.courses.repositories.reading import CourseReader, same_revision
from app.courses.repositories.scheduling import close_planned_lesson
from app.courses.repositories.teaching import latest_closed_execution
from app.courses.repositories.tables import activity, assessment_executions, attempts, attempt_sessions, courses, coverage, dependencies, executions, modules, objectives, occurrences, operations, revisions, sessions
from app.db.owner_transactions import OwnerTransactions
from app.rag.schemas import ChatSelection

ACTIVE = ('in_progress', 'paused')
STUDIED = ('completed', 'waived')


class StartAttempt(Contract):
    operation_id: UUID
    revision: int = Field(strict=True, ge=1)


class SessionCommand(Contract):
    operation_id: UUID
    expected_version: int = Field(strict=True, ge=1)
    action: Literal['start', 'complete', 'skip', 'revisit', 'repeat', 'waive']
    reason: Annotated[str, Field(max_length=300)] | None = None


class LessonGuidance(Contract):
    operation_id: UUID
    expected_version: int = Field(strict=True, ge=1)
    guidance: Literal['balanced', 'more_guidance', 'more_challenge']


class CourseGuidance(LessonGuidance):
    adaptive: bool | None = None


class CourseProgression:
    def __init__(self, sessions_factory, *, clock=lambda: datetime.now(timezone.utc)):
        self.sessions_factory = sessions_factory
        self.transactions = OwnerTransactions(sessions_factory)
        self.clock = clock

    @staticmethod
    def receipt(tx, course_id, command, scope):
        identity = dict(learner_id=tx.owner, course_id=course_id, id=str(command.operation_id))
        fingerprint = sha256((scope + ':' + command.model_dump_json()).encode()).hexdigest()
        row = tx._session.execute(select(operations.c.fingerprint, operations.c.result).filter_by(**identity)).first()
        if row and row.fingerprint != fingerprint:
            raise AppError('COURSE_OPERATION_CONFLICT', 'This action ID was used for another course action.', 409)
        return identity | dict(fingerprint=fingerprint), row.result if row else None

    @staticmethod
    def attempt(session, owner, course_id, attempt_id):
        row = session.execute(select(attempts).where(
            attempts.c.learner_id == owner, attempts.c.course_id == course_id, attempts.c.id == attempt_id,
        )).mappings().first()
        if not row:
            raise AppError('COURSE_ATTEMPT_NOT_FOUND', 'Course attempt not found.', 404)
        return row

    def start(self, owner, course_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            course = db.execute(CourseReader.current(owner).where(courses.c.id == course_id)).mappings().first()
            if not course:
                raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
            if course['archived_at']:
                raise AppError('COURSE_ARCHIVED', 'Restore the course before starting another attempt.', 409)
            receipt, replay = self.receipt(tx, course_id, command, 'start')
            if replay:
                return replay
            if course['revision'] != command.revision:
                raise AppError('COURSE_REVISION_CONFLICT', 'The course outline changed. Review it first.', 409)
            scope = dict(learner_id=owner, course_id=course_id)
            if db.scalar(select(attempts.c.id).filter_by(**scope).where(attempts.c.status.in_(ACTIVE))):
                raise AppError('COURSE_ATTEMPT_ACTIVE', 'Resume the current attempt before starting another.', 409)
            if db.scalar(select(executions.c.id).filter_by(**scope, status='in_progress').limit(1)):
                raise AppError('COURSE_SESSION_ACTIVE', 'Finish the current lesson before starting another attempt.', 409)
            number = (db.scalar(select(func.max(attempts.c.number)).filter_by(**scope)) or 0) + 1
            attempt_id = str(uuid4())
            now = self.clock()
            if number == 1:
                conversation = db.scalar(select(courses.c.conversation_id).filter_by(learner_id=owner, id=course_id))
            else:
                conversation = str(uuid4())
                db.execute(conversations.insert().values(
                    id=conversation, learner_id=owner, title=course['title'], course_managed=True,
                    selection=ChatSelection().model_dump(mode='json'), revision=1, message_count=0,
                    created_at=now, updated_at=now,
                ))
            db.execute(attempts.insert().values(**scope, id=attempt_id, revision=command.revision, conversation_id=conversation,
                                               number=number, status='in_progress', started_at=now))
            rows = select(
                sessions.c.learner_id, sessions.c.course_id, cast(attempt_id, attempts.c.id.type),
                sessions.c.id, sessions.c.revision, literal('not_started'), literal(now),
            ).filter_by(**scope, revision=command.revision)
            db.execute(attempt_sessions.insert().from_select(
                ['learner_id', 'course_id', 'attempt_id', 'session_id', 'revision', 'status', 'updated_at'], rows,
            ))
            result = dict(attempt_id=attempt_id, revision=command.revision, version=1, number=number, status='in_progress')
            db.execute(operations.insert().values(**receipt, result=result, created_at=now))
            return result

    def get(self, owner, course_id, attempt_id=None, *, include_stats=False):
        with self.sessions_factory() as db:
            scope = dict(learner_id=owner, course_id=course_id)
            course = db.execute(CourseReader.current(owner).where(courses.c.id == course_id)).mappings().first()
            if course is None:
                raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
            history = [dict(row) for row in db.execute(select(
                attempts.c.id, attempts.c.revision, attempts.c.number, attempts.c.status, attempts.c.progress_version,
                attempts.c.started_at, attempts.c.ended_at, revisions.c.policy, revisions.c.allow_waivers,
            ).join(revisions, same_revision(attempts, revisions)).where(
                attempts.c.learner_id == owner, attempts.c.course_id == course_id,
            ).order_by(attempts.c.number.desc()).limit(20)).mappings()]
            current = next((row for row in history if row['status'] in ACTIVE), history[0] if history else None)
            if attempt_id:
                attempt = dict(self.attempt(db, owner, course_id, attempt_id))
                attempt.pop('learner_id')
                attempt.update(db.execute(select(revisions.c.policy, revisions.c.allow_waivers)
                                          .filter_by(**scope, revision=attempt['revision'])).mappings().one())
            else:
                attempt = current
            if not attempt:
                return dict(course=dict(course), attempt=None, history=history, lessons=[], activity=[],
                            guidance_adaptation_available=settings.courses_adaptive_guidance_enabled)
            scope['attempt_id'] = attempt['id']
            missed = select(occurrences.c.session_id, func.max(occurrences.c.missed_at).label('last_missed_at'),
                            func.count().label('missed_count')).filter_by(**scope).where(
                                occurrences.c.missed_at.is_not(None),
                            ).group_by(occurrences.c.session_id).subquery()
            mandatory = select(func.array_agg(dependencies.c.prerequisite_id)).where(
                same_revision(attempt_sessions, dependencies),
                dependencies.c.dependent_id == attempt_sessions.c.session_id, dependencies.c.kind == 'mandatory',
            ).scalar_subquery()
            rows = [dict(row) for row in db.execute(select(
                attempt_sessions.c.session_id, attempt_sessions.c.status, attempt_sessions.c.guidance,
                attempt_sessions.c.guidance_source, sessions.c.title,
                sessions.c.assessment_requirement, sessions.c.kind, modules.c.id.label('module_id'),
                modules.c.title.label('module_title'),
                occurrences.c.due_on, occurrences.c.missed_at, missed.c.last_missed_at, missed.c.missed_count,
                mandatory.label('prerequisites'),
            ).join(sessions, and_(
                same_revision(attempt_sessions, sessions), attempt_sessions.c.session_id == sessions.c.id,
            )).join(modules, and_(same_revision(sessions, modules), sessions.c.module_id == modules.c.id)).outerjoin(
                occurrences, and_(occurrences.c.closed_at.is_(None), *(
                    occurrences.c[key] == attempt_sessions.c[key]
                    for key in ('learner_id', 'course_id', 'attempt_id', 'session_id')
                )),
            ).outerjoin(missed, missed.c.session_id == attempt_sessions.c.session_id).where(
                attempt_sessions.c.learner_id == owner, attempt_sessions.c.course_id == course_id,
                attempt_sessions.c.attempt_id == attempt['id'],
            ).order_by(modules.c.position, sessions.c.position)).mappings()]
            current_execution = executions.c.status == 'in_progress'
            visible_execution = current_execution
            if history and history[0]['id'] == attempt['id'] and not course['archived_at']:
                visible_execution |= and_(
                    executions.c.id == latest_closed_execution(owner, course_id, attempt['id']).scalar_subquery(),
                    executions.c.status == 'completed',
                )
            discussion = db.execute(select(
                executions.c.id, executions.c.session_id, executions.c.kind, executions.c.status,
            ).filter_by(**scope).where(visible_execution).order_by(current_execution.desc()).limit(1)).mappings().first()
            active_execution = discussion if discussion and discussion['status'] == 'in_progress' else None
            review_execution = discussion if discussion and discussion['status'] == 'completed' else None
            timeline = [dict(row) for row in db.execute(select(
                activity.c.id, activity.c.session_id, activity.c.kind, activity.c.reason, activity.c.occurred_at,
            ).filter_by(**scope).order_by(activity.c.occurred_at.desc(), activity.c.id.desc()).limit(20)).mappings()]
            by_lesson = {row['session_id']: row for row in rows}
            resolved = (*STUDIED, 'skipped') if attempt['policy'] == 'linear' else STUDIED
            for index, row in enumerate(rows):
                required = row.pop('prerequisites') or []
                if index and attempt['policy'] != 'nonlinear':
                    required = list(dict.fromkeys([rows[index - 1]['session_id'], *required]))
                if row['status'] in ('not_started', 'skipped'):
                    row['blocked_by'] = [identifier for identifier in required if by_lesson[identifier]['status'] not in resolved]
            for row in db.execute(select(
                objectives.c.session_id, coverage.c.kind, func.count(coverage.c.objective_id.distinct()).label('objectives'),
                func.bool_or(executions.c.session_id != objectives.c.session_id).label('elsewhere'),
            ).select_from(coverage).join(objectives, and_(same_revision(coverage, objectives), objectives.c.id == coverage.c.objective_id))
                .join(executions, and_(executions.c.id == coverage.c.execution_id,
                                      executions.c.learner_id == coverage.c.learner_id))
                .where(coverage.c.learner_id == owner, coverage.c.course_id == course_id, coverage.c.attempt_id == attempt['id'])
                .group_by(objectives.c.session_id, coverage.c.kind)).mappings():
                if row['session_id'] in by_lesson:
                    target = by_lesson[row['session_id']]
                    target[row['kind'] + '_objectives'] = row['objectives']
                    target['covered_elsewhere'] = target.get('covered_elsewhere', False) or row['elsewhere']
            for row in db.execute(select(
                assessment_executions.c.session_id,
                func.bool_or(assessment_executions.c.qualification == 'qualified').label('qualified'),
                func.bool_or(func.coalesce(assessment_executions.c.qualification, 'pending') == 'pending').label('pending'),
            ).filter_by(**scope).where(assessment_executions.c.intent.is_not(None))
                .group_by(assessment_executions.c.session_id)).mappings():
                if row['session_id'] in by_lesson:
                    by_lesson[row['session_id']]['assessment_qualification'] = (
                        'qualified' if row['qualified'] else 'pending' if row['pending'] else 'review'
                    )
            stats = None
            if include_stats:
                began = db.scalar(select(func.min(attempts.c.started_at)).filter_by(learner_id=owner, course_id=course_id))
                stats = CourseReader.study_summary(db, owner, course_id=course_id, attempt_id=attempt['id']) | dict(
                    days_since_start=max(0, (self.clock() - began).days) if began else 0,
                )
        return dict(course=dict(course), attempt=attempt, history=history, lessons=rows, activity=timeline,
                    execution=dict(active_execution) if active_execution else None, stats=stats,
                    review_execution=dict(review_execution) if review_execution else None,
                    guidance_adaptation_available=settings.courses_adaptive_guidance_enabled)

    def set_course_guidance(self, owner, course_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            course = db.execute(select(courses.c.archived_at, courses.c.lifecycle_version, courses.c.adaptive_guidance).filter_by(
                learner_id=owner, id=course_id,
            )).first()
            if not course:
                raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
            receipt, replay = self.receipt(tx, course_id, command, 'course-guidance')
            if replay:
                return replay
            if course.archived_at or course.lifecycle_version != command.expected_version:
                raise AppError('COURSE_REVISION_CONFLICT', 'Refresh the active course before changing its guidance.', 409)
            if command.adaptive and not settings.courses_adaptive_guidance_enabled:
                raise AppError('COURSE_ADAPTATION_DISABLED', 'Automatic guidance is currently unavailable.', 409)
            adaptive = course.adaptive_guidance if command.adaptive is None else command.adaptive
            result = dict(study_guidance=command.guidance, adaptive_guidance=adaptive,
                          lifecycle_version=course.lifecycle_version + 1)
            db.execute(update(courses).filter_by(learner_id=owner, id=course_id).values(**result))
            db.execute(operations.insert().values(**receipt, result=result, created_at=self.clock()))
            return result

    def assessment_status(self, owner, course_id, attempt_id, session_id, execution_id):
        with self.sessions_factory() as db:
            attempt = self.attempt(db, owner, course_id, attempt_id)
            revision = dict(learner_id=owner, course_id=course_id, revision=attempt['revision'])
            requirement = db.scalar(select(sessions.c.assessment_requirement).filter_by(**revision, id=session_id))
            if requirement is None:
                raise AppError('COURSE_SESSION_NOT_FOUND', 'This lesson does not belong to the attempt.', 404)
            percent = db.scalar(select(revisions.c.passing_percent).filter_by(**revision)) if requirement == 'required' else None
            return qualifying_outcome(db, owner, course_id, attempt_id, session_id, percent, execution_id=execution_id)

    def set_guidance(self, owner, course_id, attempt_id, session_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            attempt = self.attempt(db, owner, course_id, attempt_id)
            receipt, replay = self.receipt(tx, course_id, command, f'guidance:{attempt_id}:{session_id}')
            if replay:
                return replay
            if attempt['progress_version'] != command.expected_version:
                raise AppError('COURSE_REVISION_CONFLICT', 'Refresh to see the current lesson.', 409)
            scope = dict(learner_id=owner, course_id=course_id, attempt_id=attempt_id, session_id=session_id)
            later = db.scalar(select(attempts.c.id).filter_by(learner_id=owner, course_id=course_id)
                              .where(attempts.c.number > attempt['number']).limit(1))
            archived = db.scalar(select(courses.c.archived_at).filter_by(learner_id=owner, id=course_id))
            kind = db.scalar(select(sessions.c.kind).filter_by(
                learner_id=owner, course_id=course_id, revision=attempt['revision'], id=session_id,
            ))
            execution = db.scalar(select(executions.c.id).filter_by(**scope, status='in_progress').limit(1))
            if later or archived or kind != 'teaching' or not execution:
                raise AppError('COURSE_GUIDANCE_UNAVAILABLE', 'Open an active teaching lesson before changing guidance.', 409)
            version = attempt['progress_version'] + 1
            db.execute(update(attempt_sessions).filter_by(**scope).values(guidance=command.guidance, guidance_source='manual'))
            db.execute(update(attempts).filter_by(learner_id=owner, course_id=course_id, id=attempt_id)
                       .values(progress_version=version))
            result = dict(session_id=session_id, guidance=command.guidance, version=version)
            db.execute(operations.insert().values(**receipt, result=result, created_at=self.clock()))
            return result

    def action(self, owner, course_id, attempt_id, session_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            attempt = self.attempt(db, owner, course_id, attempt_id)
            course = db.execute(select(courses.c.archived_at, courses.c.study_guidance, courses.c.adaptive_guidance)
                                .filter_by(learner_id=owner, id=course_id)).one()
            if course.archived_at:
                raise AppError('COURSE_ARCHIVED', 'Restore the course before studying it.', 409)
            receipt, replay = self.receipt(tx, course_id, command, f'{attempt_id}:{session_id}')
            if replay:
                return replay
            if attempt['status'] not in ('in_progress', 'completed') or attempt['progress_version'] != command.expected_version:
                raise AppError('COURSE_REVISION_CONFLICT', 'The attempt changed. Refresh its progress.', 409)
            if db.scalar(select(attempts.c.id).where(
                attempts.c.learner_id == owner, attempts.c.course_id == course_id, attempts.c.number > attempt['number'],
            ).limit(1)):
                raise AppError('COURSE_REVISION_CONFLICT', 'Historical attempts are read-only.', 409)
            scope = dict(learner_id=owner, course_id=course_id, attempt_id=attempt_id)
            plan_scope = dict(learner_id=owner, course_id=course_id, revision=attempt['revision'])
            planned = db.execute(select(attempt_sessions).filter_by(**scope, session_id=session_id)).mappings().first()
            if not planned or planned['revision'] != attempt['revision']:
                raise AppError('COURSE_SESSION_NOT_FOUND', 'This lesson does not belong to the attempt.', 404)
            lesson = db.execute(select(sessions).filter_by(**plan_scope, id=session_id)).mappings().one()
            policy = db.execute(select(revisions.c.policy, revisions.c.passing_percent, revisions.c.allow_waivers)
                                .filter_by(**plan_scope)).one()
            live = db.execute(select(executions).filter_by(**scope, status='in_progress')).mappings().first()
            action = command.action
            now = self.clock()
            status = planned['status']
            execution_id = live['id'] if live and live['session_id'] == session_id else None
            guidance = {}
            if action in ('start', 'revisit', 'repeat'):
                if live:
                    raise AppError('COURSE_SESSION_ACTIVE', 'Finish or skip the current lesson first.', 409)
                if db.scalar(select(turns.c.id).where(
                    turns.c.learner_id == owner, turns.c.conversation_id == attempt['conversation_id'],
                    turns.c.course_attempt_id == attempt_id, turns.c.state == 'RUNNING', turns.c.lease_until > now,
                ).limit(1)):
                    raise AppError('COURSE_RESPONSE_ACTIVE', 'Wait for the current lesson discussion to finish.', 409)
                if action == 'start' and (status in STUDIED or attempt['status'] != 'in_progress'):
                    raise AppError('COURSE_SESSION_RESOLVED', 'Choose revisit or repeat for this lesson.', 409)
                if action != 'start' and status not in ('completed', 'skipped', 'waived'):
                    raise AppError('COURSE_SESSION_UNSTUDIED', 'Start this lesson first.', 409)
                prerequisites = self.require_prerequisites(db, plan_scope, attempt_id, lesson, policy.policy, policy.passing_percent)
                if lesson['kind'] == 'teaching' and planned['guidance_source'] != 'manual':
                    guidance = dict(guidance=course.study_guidance, guidance_source='default')
                    if (action == 'start' and course.study_guidance == 'balanced' and course.adaptive_guidance
                            and settings.courses_adaptive_guidance_enabled
                            and needs_reinforcement(db, scope, prerequisites, now)):
                        guidance = dict(guidance='more_guidance', guidance_source='adaptive', adapted_at=now)
                execution_id = str(uuid4())
                db.execute(executions.insert().values(
                    **scope, revision=attempt['revision'], id=execution_id, session_id=session_id,
                    kind={'start': 'initial', 'revisit': 'revisit', 'repeat': 'repeat'}[action],
                    status='in_progress', started_at=now,
                ))
                if status not in STUDIED:
                    status = 'studying'
                event = {'start': 'started', 'revisit': 'revisited', 'repeat': 'repeated'}[action]
            elif action == 'waive':
                if not policy.allow_waivers or status != 'skipped' or attempt['status'] != 'in_progress':
                    raise AppError('COURSE_WAIVER_UNAVAILABLE', 'This skipped lesson cannot be waived under the current attempt rules.', 409)
                if live:
                    raise AppError('COURSE_SESSION_ACTIVE', 'Finish or skip the current lesson first.', 409)
                if not command.reason:
                    raise AppError('COURSE_WAIVER_REASON', 'Enter a reason to waive the skipped lesson.', 422)
                status = event = 'waived'
            else:
                if live and not execution_id:
                    raise AppError('COURSE_SESSION_ACTIVE', 'Finish or skip the current lesson first.', 409)
                if action == 'complete' and not execution_id:
                    raise AppError('COURSE_SESSION_NOT_STARTED', 'Start this lesson before completing it.', 409)
                if action == 'complete' and status != 'completed':
                    threshold = policy.passing_percent if lesson['assessment_requirement'] == 'required' else None
                    outcome = qualifying_outcome(db, owner, course_id, attempt_id, session_id, threshold,
                                                 execution_id=execution_id, lock=True)
                    if not outcome or not outcome['qualified']:
                        raise AppError('COURSE_ASSESSMENT_REQUIRED', 'Complete the final assessment before finishing this lesson.', 409)
                if action == 'skip' and status in STUDIED and not execution_id:
                    raise AppError('COURSE_SESSION_RESOLVED', 'This lesson is already resolved.', 409)
                if execution_id:
                    if db.scalar(select(turns.c.id).where(
                        turns.c.learner_id == owner, turns.c.course_execution_id == execution_id,
                        turns.c.state == 'RUNNING', turns.c.lease_until > now,
                    ).limit(1)):
                        raise AppError('COURSE_RESPONSE_ACTIVE', 'Wait for the current teaching response to finish.', 409)
                    db.execute(update(executions).filter_by(**scope, id=execution_id).values(
                        status='completed' if action == 'complete' else 'ended', ended_at=now,
                    ))
                if status not in STUDIED:
                    close_planned_lesson(db, scope | {'session_id': session_id}, now, attempt['revision'], status)
                    status = 'completed' if action == 'complete' else 'skipped'
                if action == 'complete':
                    status = 'completed'
                event = 'completed' if action == 'complete' else 'skipped'
            db.execute(update(attempt_sessions).filter_by(**scope, session_id=session_id)
                       .values(status=status, updated_at=now, **guidance))
            db.execute(activity.insert().values(
                **scope, id=str(uuid4()), revision=attempt['revision'], session_id=session_id, execution_id=execution_id,
                kind=event, reason=command.reason if action in ('skip', 'waive') else None, occurred_at=now,
            ))
            version = attempt['progress_version'] + 1
            attempt_values = dict(progress_version=version)
            resolved = ('completed', 'waived', 'skipped') if policy.policy == 'linear' else STUDIED
            unresolved = db.scalar(select(attempt_sessions.c.session_id).filter_by(**scope).where(
                attempt_sessions.c.status.not_in(resolved),
            ).limit(1))
            if not unresolved and attempt['status'] == 'in_progress':
                attempt_values.update(status='completed', ended_at=now)
            db.execute(update(attempts).filter_by(learner_id=owner, course_id=course_id, id=attempt_id).values(**attempt_values))
            result = dict(session_id=session_id, status=status, execution_id=execution_id, version=version,
                          attempt_status=attempt_values.get('status', attempt['status']))
            db.execute(operations.insert().values(**receipt, result=result, created_at=now))
            return result

    @staticmethod
    def require_prerequisites(db, scope, attempt_id, lesson, policy, passing_percent):
        required = set(db.scalars(select(dependencies.c.prerequisite_id).filter_by(
            **scope, dependent_id=lesson['id'], kind='mandatory',
        )))
        if policy != 'nonlinear':
            order = db.execute(select(sessions.c.id, modules.c.position, sessions.c.position).join(
                modules, and_(same_revision(sessions, modules), sessions.c.module_id == modules.c.id),
            ).where(
                sessions.c.learner_id == scope['learner_id'], sessions.c.course_id == scope['course_id'],
                sessions.c.revision == scope['revision'],
            ).order_by(modules.c.position, sessions.c.position)).all()
            index = next(index for index, item in enumerate(order) if item.id == lesson['id'])
            if index:
                required.add(order[index-1].id)
        if not required:
            return required
        statuses = dict(db.execute(select(attempt_sessions.c.session_id, attempt_sessions.c.status).filter_by(
            **scope, attempt_id=attempt_id,
        ).where(attempt_sessions.c.session_id.in_(required))).all())
        allowed = (*STUDIED, 'skipped') if policy == 'linear' else STUDIED
        if any(statuses.get(identifier) not in allowed for identifier in required):
            raise AppError('COURSE_PREREQUISITE_REQUIRED', 'Resolve the prerequisite lessons before starting this one.', 409)
        # A withdrawn qualification also blocks new access beyond its direct dependent.
        if policy != 'nonlinear':
            required.update(item.id for item in order[:index])
        edges = db.execute(select(dependencies.c.prerequisite_id, dependencies.c.dependent_id)
                           .filter_by(**scope, kind='mandatory')).all()
        prerequisites = {}
        for prerequisite, dependent in edges:
            prerequisites.setdefault(dependent, set()).add(prerequisite)
        pending = list(required)
        while pending:
            for identifier in prerequisites.get(pending.pop(), ()):
                if identifier not in required:
                    required.add(identifier)
                    pending.append(identifier)
        assessed = db.scalars(select(sessions.c.id).filter_by(**scope, assessment_requirement='required').where(
            sessions.c.id.in_(required),
            sessions.c.id.in_(select(attempt_sessions.c.session_id).filter_by(**scope, attempt_id=attempt_id, status='completed')),
        )).all()
        for identifier in assessed:
            outcome = qualifying_outcome(db, scope['learner_id'], scope['course_id'], attempt_id, identifier,
                                         passing_percent, lock=True)
            if not outcome or not outcome['qualified']:
                raise AppError('COURSE_PREREQUISITE_REQUIRED', 'A prerequisite assessment needs review or another attempt.', 409)
        return required
