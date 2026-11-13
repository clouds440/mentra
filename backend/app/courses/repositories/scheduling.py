"""Local-date course scheduling and deduplicated inbox reminders."""

from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from sqlalchemy import and_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.exceptions import AppError
from app.courses.curriculum import Contract
from app.courses.repositories.tables import activity, attempts, attempt_sessions, courses, occurrences, schedule_settings, sessions
from app.db.owner_transactions import OwnerTransactions
from app.history_management.events.schemas import validate_zone
from app.notifications.schemas import NotificationDraft

NEXT = {'due': 'close', 'close': 'first', 'first': 'second', 'second': 'third', 'third': 'done'}
DAYS = {'due': 0, 'close': 1, 'first': 1, 'second': 2, 'third': 3}


class CourseScheduleSettings(Contract):
    timezone: str = Field(min_length=1, max_length=100)
    reminders: bool
    expected_revision: int = Field(strict=True, ge=0)

    @field_validator('timezone')
    @classmethod
    def zone(cls, value):
        return validate_zone(value)


class PlanLesson(Contract):
    due_on: date | None
    expected_version: int = Field(strict=True, ge=1)


def phase_time(due_on, phase, zone):
    if phase == 'done':
        return None
    start = datetime.combine(due_on + timedelta(days=DAYS[phase]), time(0 if phase == 'close' else 9))
    # fold=0 chooses the first occurrence. Move a non-existent local time
    # forward to the next valid minute, including a skipped civil date.
    candidate = start
    while candidate - start <= timedelta(days=1):
        utc = candidate.replace(tzinfo=zone, fold=0).astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) == candidate:
            return utc
        candidate += timedelta(minutes=1)
    raise ValueError('The course timezone has no valid delivery instant.')


def close_planned_lesson(db, scope, now, revision, status, zone=None):
    row = db.execute(select(occurrences).filter_by(**scope, closed_at=None)).mappings().first()
    if not row:
        return
    if zone is None:
        settings = CourseScheduling.settings(db, scope['learner_id'], scope['course_id'])
        zone = ZoneInfo(CourseScheduling.public_settings(settings)['timezone'])
    missed_at = row['missed_at']
    closes = phase_time(row['due_on'], 'close', zone)
    if missed_at is None and now >= closes and row['phase'] in ('due', 'close'):
        missed_at = closes
        db.execute(activity.insert().values(
            **scope, id=str(uuid4()), revision=revision, kind='missed', occurred_at=closes,
            reason='partially_studied' if status == 'studying' else None,
        ))
    db.execute(update(occurrences).filter_by(learner_id=scope['learner_id'], id=row['id'])
               .values(closed_at=now, next_at=None, missed_at=missed_at))


class CourseScheduling:
    def __init__(self, sessions_factory, notifications, *, clock=lambda: datetime.now(timezone.utc)):
        self.sessions = sessions_factory
        self.transactions = OwnerTransactions(sessions_factory)
        self.notifications = notifications
        self.clock = clock

    @staticmethod
    def settings(db, owner, course_id):
        return db.execute(select(schedule_settings).filter_by(learner_id=owner, course_id=course_id)).mappings().first()

    def get_settings(self, owner, course_id):
        with self.sessions() as db:
            self.require_course(db, owner, course_id)
            return self.public_settings(self.settings(db, owner, course_id))

    @staticmethod
    def public_settings(row):
        return {key: row[key] for key in ('timezone', 'reminders', 'revision')} if row else dict(
            timezone='UTC', reminders=True, revision=0,
        )

    @staticmethod
    def require_course(db, owner, course_id):
        if not db.scalar(select(courses.c.id).filter_by(learner_id=owner, id=course_id)):
            raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)

    def set_settings(self, owner, course_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            self.require_course(db, owner, course_id)
            existing = self.settings(db, owner, course_id)
            current = self.public_settings(existing)
            if command.expected_revision != current['revision']:
                raise AppError('COURSE_REVISION_CONFLICT', 'The reminder settings changed. Refresh and try again.', 409)
            values = dict(timezone=command.timezone, reminders=command.reminders, revision=current['revision'] + 1,
                          enabled_at=self.clock() if command.reminders and existing and not existing['reminders']
                          else existing['enabled_at'] if existing else None)
            db.execute(insert(schedule_settings).values(learner_id=owner, course_id=course_id, **values)
                       .on_conflict_do_update(index_elements=['learner_id', 'course_id'], set_=values))
            if command.timezone != current['timezone']:
                zone = ZoneInfo(command.timezone)
                for occurrence in db.execute(select(occurrences.c.id, occurrences.c.due_on, occurrences.c.phase)
                                             .filter_by(learner_id=owner, course_id=course_id, closed_at=None)
                                             .where(occurrences.c.next_at.is_not(None))):
                    db.execute(update(occurrences).filter_by(learner_id=owner, id=occurrence.id)
                               .values(next_at=phase_time(occurrence.due_on, occurrence.phase, zone)))
            return self.public_settings(values)

    def plan(self, owner, course_id, attempt_id, session_id, command):
        with self.transactions.write(owner) as tx:
            db, now = tx._session, self.clock()
            attempt_scope = dict(learner_id=owner, course_id=course_id)
            lesson_scope = attempt_scope | dict(attempt_id=attempt_id, session_id=session_id)
            attempt = db.execute(select(attempts.c.progress_version, attempts.c.status, attempts.c.revision)
                                 .filter_by(**attempt_scope, id=attempt_id)).first()
            state = db.scalar(select(attempt_sessions.c.status).filter_by(**lesson_scope))
            if not attempt or state is None:
                raise AppError('COURSE_SESSION_NOT_FOUND', 'This lesson does not belong to the attempt.', 404)
            if db.scalar(select(courses.c.archived_at).filter_by(learner_id=owner, id=course_id)):
                raise AppError('COURSE_ARCHIVED', 'Restore the course before scheduling lessons.', 409)
            if attempt.progress_version != command.expected_version or attempt.status != 'in_progress':
                raise AppError('COURSE_REVISION_CONFLICT', 'The attempt changed. Refresh before rescheduling.', 409)
            if state not in ('not_started', 'studying'):
                raise AppError('COURSE_SESSION_RESOLVED', 'This lesson is already resolved.', 409)
            current = db.execute(select(occurrences.c.id, occurrences.c.due_on)
                                 .filter_by(**lesson_scope, closed_at=None)).first()
            if current and current.due_on == command.due_on or not current and not command.due_on:
                return dict(version=attempt.progress_version, due_on=command.due_on)
            zone = ZoneInfo(self.public_settings(self.settings(db, owner, course_id))['timezone'])
            if command.due_on:
                if not now.astimezone(zone).date() <= command.due_on <= now.astimezone(zone).date() + timedelta(days=730):
                    raise AppError('COURSE_DATE_INVALID', 'Choose a planned date within the next two years.', 422)
            if current:
                close_planned_lesson(db, lesson_scope, now, attempt.revision, state, zone)
            if command.due_on:
                db.execute(occurrences.insert().values(
                    **lesson_scope, id=str(uuid4()), due_on=command.due_on, phase='due',
                    next_at=phase_time(command.due_on, 'due', zone),
                ))
            version = attempt.progress_version + 1
            db.execute(update(attempts).filter_by(**attempt_scope, id=attempt_id).values(progress_version=version))
            return dict(version=version, due_on=command.due_on)

    def run_once(self):
        now = self.clock()
        with self.sessions() as db:
            candidates = db.execute(select(occurrences.c.learner_id, occurrences.c.course_id, occurrences.c.phase,
                                         occurrences.c.next_at).where(
                occurrences.c.closed_at.is_(None), occurrences.c.next_at <= now,
            ).distinct().order_by(occurrences.c.next_at).limit(12)).all()
        for next_job in candidates:
            if self.deliver(next_job, now):
                return True
        return False

    def deliver(self, next_job, now):
        with self.transactions.try_write(next_job.learner_id) as tx:
            if not tx:
                return False
            db, owner, course_id = tx._session, tx.owner, next_job.course_id
            settings = self.settings(db, owner, course_id)
            archived = db.scalar(select(courses.c.archived_at).filter_by(learner_id=owner, id=course_id))
            zone = ZoneInfo(self.public_settings(settings)['timezone'])
            phase = next_job.phase
            rows = db.execute(select(
                occurrences, attempt_sessions.c.status.label('lesson_status'), attempts.c.status.label('attempt_status'),
                attempt_sessions.c.revision, sessions.c.title,
            ).join(attempt_sessions, and_(*(
                occurrences.c[key] == attempt_sessions.c[key] for key in ('learner_id', 'course_id', 'attempt_id', 'session_id')
            ))).join(attempts, and_(
                occurrences.c.learner_id == attempts.c.learner_id, occurrences.c.course_id == attempts.c.course_id,
                occurrences.c.attempt_id == attempts.c.id,
            )).join(sessions, and_(
                attempt_sessions.c.learner_id == sessions.c.learner_id,
                attempt_sessions.c.course_id == sessions.c.course_id,
                attempt_sessions.c.revision == sessions.c.revision, attempt_sessions.c.session_id == sessions.c.id,
            )).where(
                occurrences.c.learner_id == owner, occurrences.c.course_id == course_id, occurrences.c.phase == phase,
                occurrences.c.closed_at.is_(None), occurrences.c.next_at == next_job.next_at,
            ).order_by(occurrences.c.id).limit(200)).mappings().all()
            eligible = []
            for row in rows:
                if row['attempt_status'] != 'in_progress' or row['lesson_status'] not in ('not_started', 'studying'):
                    db.execute(update(occurrences).filter_by(learner_id=owner, id=row['id'])
                               .values(closed_at=now, next_at=None))
                    continue
                upcoming = NEXT[phase]
                values = dict(phase=upcoming, next_at=phase_time(row['due_on'], upcoming, zone))
                if phase == 'close' and not archived:
                    values['missed_at'] = row['next_at']
                    db.execute(activity.insert().values(
                        learner_id=owner, course_id=course_id, attempt_id=row['attempt_id'], session_id=row['session_id'],
                        id=str(uuid4()), revision=row['revision'], kind='missed', occurred_at=row['next_at'],
                        reason='partially_studied' if row['lesson_status'] == 'studying' else None,
                    ))
                elif phase != 'close':
                    local_delivery_date = row['due_on'] + timedelta(days=DAYS[phase])
                    if (not archived and (phase == 'due' or row['missed_at'] is not None)
                            and now.astimezone(zone).date() == local_delivery_date
                            and self.public_settings(settings)['reminders']
                            and (not settings or not settings['enabled_at'] or row['next_at'] > settings['enabled_at'])):
                        eligible.append(row)
                db.execute(update(occurrences).filter_by(learner_id=owner, id=row['id']).values(**values))
            if eligible:
                names = ', '.join(row['title'] for row in eligible[:5])
                if len(eligible) > 5:
                    names += f' and {len(eligible) - 5} more'
                due = phase == 'due'
                self.notifications.publish(tx, NotificationDraft(
                    producer='courses', delivery_key=f"{course_id}:{phase}:{next_job.next_at.isoformat()}",
                    kind='course_due' if due else 'course_missed',
                    title='Course lessons due today' if due else 'Missed course lessons',
                    body=names[:1000], target_kind='course', target_id=course_id, due_at=next_job.next_at,
                ))
        return bool(rows)
