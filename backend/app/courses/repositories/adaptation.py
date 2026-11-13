"""Conservative teaching adjustments from recent independent course results."""

from datetime import timedelta

from sqlalchemy import func, select

from app.assessments.repositories.score_summary import assessment_score_rows
from app.assessments.repositories.tables import assessments
from app.courses.repositories.tables import assessment_executions, attempt_sessions


def needs_reinforcement(db, scope, prerequisites, now):
    if len(prerequisites) < 2:
        return False
    last = db.scalar(select(func.max(attempt_sessions.c.adapted_at)).filter_by(**scope))
    if last and now < last + timedelta(hours=48):
        return False
    since = max(now - timedelta(days=30), last) if last else now - timedelta(days=30)
    bindings = select(
        assessment_executions.c.operation_id, assessment_executions.c.session_id, assessment_executions.c.created_at,
    ).filter_by(**scope).where(assessment_executions.c.session_id.in_(prerequisites)).subquery()
    grades = assessment_score_rows(
        scope['learner_id'], assessments.c.operation_id.in_(select(bindings.c.operation_id)), independent_since=since,
    ).subquery()
    latest = select(
        bindings.c.session_id, grades.c.earned, grades.c.possible, bindings.c.created_at,
        func.row_number().over(partition_by=bindings.c.session_id, order_by=(
            bindings.c.created_at.desc(), bindings.c.operation_id.desc(),
        )).label('recency'),
    ).join(grades, grades.c.operation_id == bindings.c.operation_id).subquery()
    recent = db.execute(select(latest.c.earned, latest.c.possible).where(latest.c.recency == 1)
                        .order_by(latest.c.created_at.desc(), latest.c.session_id).limit(2)).all()
    return len(recent) == 2 and all(row.earned < row.possible * .65 for row in recent)
