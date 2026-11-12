"""Owner-fenced archive, restore and course deletion."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import Field
from sqlalchemy import delete, select, update

from app.chat.repositories.tables import conversations, turns
from app.core.exceptions import AppError
from app.courses.curriculum import Contract
from app.courses.repositories.tables import attempts, courses, generation_jobs, revisions
from app.db.owner_transactions import OwnerTransactions


class CourseLifecycleCommand(Contract):
    action: Literal['archive', 'restore', 'delete']
    expected_version: int = Field(strict=True, ge=1)
    confirmation: Annotated[str, Field(max_length=200)] | None = None


class CourseLifecycle:
    def __init__(self, sessions_factory, chat, notifications):
        self.transactions = OwnerTransactions(sessions_factory)
        self.chat, self.notifications = chat, notifications

    def change(self, owner, course_id, command):
        with self.transactions.write(owner) as tx:
            db = tx._session
            course = db.execute(select(courses).filter_by(learner_id=owner, id=course_id)).mappings().first()
            if not course:
                raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
            if command.expected_version != course['lifecycle_version']:
                raise AppError('COURSE_REVISION_CONFLICT', 'The course changed. Refresh before trying again.', 409)
            now = datetime.now(timezone.utc)
            chat_ids = {course['conversation_id'], *db.scalars(select(attempts.c.conversation_id).filter_by(
                learner_id=owner, course_id=course_id,
            ))}
            if command.action in ('archive', 'delete') and db.scalar(select(turns.c.id).filter_by(
                learner_id=owner, state='RUNNING',
            ).where(turns.c.lease_until > now, turns.c.conversation_id.in_(chat_ids)).limit(1)):
                raise AppError('COURSE_RESPONSE_ACTIVE', 'Wait for the current teaching response to finish.', 409)
            if command.action != 'delete':
                archived_at = (course['archived_at'] or now) if command.action == 'archive' else None
                version = course['lifecycle_version'] + 1
                db.execute(update(courses).filter_by(learner_id=owner, id=course_id)
                           .values(archived_at=archived_at, lifecycle_version=version))
                if archived_at:
                    self.notifications.remove_target(tx, 'course', course_id)
                return dict(archived_at=archived_at, lifecycle_version=version)
            title = db.scalar(select(revisions.c.title).filter_by(
                learner_id=owner, course_id=course_id, revision=course['current_revision'],
            ))
            if command.confirmation != title:
                raise AppError('COURSE_DELETE_CONFIRM', 'Enter the exact course title to delete it.', 422)
            for row in db.execute(select(conversations).filter_by(learner_id=owner)
                                  .where(conversations.c.id.in_(chat_ids), conversations.c.deleted_at.is_(None))
                                  .order_by(conversations.c.id).with_for_update()).mappings():
                self.chat._edit_in_session(db, owner, row, None, remove=True)
            self.notifications.remove_target(tx, 'course', course_id)
            db.execute(update(generation_jobs).where(
                generation_jobs.c.learner_id == owner, generation_jobs.c.state == 'published',
                generation_jobs.c.result['course_id'].astext == course_id,
            ).values(state='cancelled', result=None, checkpoint=None, source_snapshot=[]))
            db.execute(delete(courses).filter_by(learner_id=owner, id=course_id))
            return dict(deleted=True)
