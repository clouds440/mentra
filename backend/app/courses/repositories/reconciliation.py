"""Refresh qualification displays without adding work to assessment grading."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, case, select, update

from app.assessments.repositories.course_outcomes import course_outcome
from app.courses.repositories.tables import assessment_executions, executions, revisions, sessions as lessons
from app.db.owner_transactions import OwnerTransactions


class CourseAssessmentReconciliation:
    def __init__(self, sessions, *, clock=lambda: datetime.now(timezone.utc)):
        self.sessions = sessions
        self.transactions = OwnerTransactions(sessions)
        self.clock = clock

    def run_once(self):
        link = assessment_executions
        now = self.clock()
        with self.sessions() as db:
            candidates = db.execute(select(link.c.learner_id, link.c.execution_id)
                                    .where(link.c.reconcile_at <= now)
                                    .order_by(link.c.reconcile_at, link.c.learner_id, link.c.execution_id)
                                    .limit(16)).all()

        processed = False
        for owner, execution_id in candidates:
            with self.transactions.try_write(owner) as tx:
                if tx is None:
                    continue
                db = tx._session
                key = (link.c.learner_id == owner, link.c.execution_id == execution_id)
                threshold = case((lessons.c.assessment_requirement == 'required', revisions.c.passing_percent))
                row = db.execute(select(link.c.operation_id, link.c.target_ids, threshold.label('passing_percent'))
                                 .join(executions, and_(executions.c.learner_id == link.c.learner_id,
                                                       executions.c.id == link.c.execution_id))
                                 .join(revisions, and_(revisions.c.learner_id == executions.c.learner_id,
                                                       revisions.c.course_id == executions.c.course_id,
                                                       revisions.c.revision == executions.c.revision))
                                 .join(lessons, and_(lessons.c.learner_id == executions.c.learner_id,
                                                     lessons.c.course_id == executions.c.course_id,
                                                     lessons.c.revision == executions.c.revision,
                                                     lessons.c.id == executions.c.session_id))
                                 .where(*key, link.c.reconcile_at <= now)).first()
                if row is None:
                    continue
                outcome = course_outcome(db, owner, row.operation_id, row.target_ids, row.passing_percent, lock=True)
                db.execute(update(link).where(*key).values(qualification=outcome['qualification'],
                                                          reconcile_at=now + timedelta(seconds=45)))
                processed = True
        return processed
