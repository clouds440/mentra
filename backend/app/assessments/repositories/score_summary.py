"""Aggregate the latest valid submitted result for each in-scope assessment."""

from sqlalchemy import cast, func, select, true
from sqlalchemy.dialects.postgresql import JSONPATH

from .tables import assessments, attempts


def assessment_score_rows(owner, *scope, independent_since=None):
    latest = select(attempts.c.scoring, attempts.c.state, attempts.c.assistance, attempts.c.submitted_at).where(
        attempts.c.learner_id == owner, attempts.c.assessment_id == assessments.c.id,
        attempts.c.state != 'draft',
    ).order_by(attempts.c.attempt_number.desc()).limit(1).correlate(assessments).lateral()
    earned = latest.c.scoring['adjusted_score'].as_float()
    possible = latest.c.scoring['max_score'].as_float()
    scores = select(assessments.c.operation_id, earned.label('earned'), possible.label('possible')).select_from(
        assessments,
    ).join(latest, true()).where(
        assessments.c.learner_id == owner, *scope,
        latest.c.state == 'graded', possible > 0, earned >= 0, earned <= possible,
        ~func.jsonb_path_exists(assessments.c.questions, cast('$[*] ? (@.validation.state == "invalidated")', JSONPATH)),
    )
    if independent_since is not None:
        scores = scores.where(latest.c.assistance == 'independent', latest.c.submitted_at >= independent_since)
    return scores


def assessment_score_summary(session, owner, *scope):
    scores = assessment_score_rows(owner, *scope).subquery()
    count, earned_points, possible_points = session.execute(select(
        func.count(), func.sum(scores.c.earned), func.sum(scores.c.possible),
    )).one()
    return dict(tests_graded=count, test_accuracy=round(100 * earned_points / possible_points, 1) if possible_points else None)
