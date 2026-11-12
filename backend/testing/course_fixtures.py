"""Course progression fixtures for tests that exercise completed work."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.assessments.repositories.tables import assessments, attempts
from app.courses.repositories.tables import assessment_executions, executions
from app.learner.engine import LearnerEngine
from app.learner.schemas import ResolveLearningContextRequest


def record_final_grade(sandbox, owner, course, attempt, lesson, *, earned=9, assistance='unknown'):
    context = LearnerEngine(sandbox.repository).resolve_learning_context(
        ResolveLearningContextRequest(learner_id=owner, name='Course progression fixture'),
    ).context_id
    key = dict(learner_id=owner, course_id=course, attempt_id=attempt, session_id=lesson)
    operation, assessment, question, target = (str(uuid4()) for _ in range(4))
    stamp = datetime.now(timezone.utc)
    with sandbox.sessions.begin() as db:
        execution = db.scalar(select(executions.c.id).filter_by(**key, status='in_progress'))
        db.execute(assessment_executions.insert().values(
            **key, execution_id=execution, operation_id=operation, target_ids=[target], created_at=stamp,
        ))
        db.execute(assessments.insert().values(
            learner_id=owner, id=assessment, context_id=context, title='Final assessment fixture',
            purpose='verification', revision=1, created_at=stamp, operation_id=operation, fingerprint='fixture',
            sources=[], questions=[dict(id=question, concept_ids=[target], validation=dict(state='valid'),
                                       prompt='Explain your reasoning.', marks=10, rubric='private fixture rubric')],
        ))
        db.execute(attempts.insert().values(
            learner_id=owner, id=str(uuid4()), assessment_id=assessment, operation_id=str(uuid4()),
            attempt_number=1, revision=1, state='graded', created_at=stamp, submitted_at=stamp,
            assistance=assistance, answers={},
            grades=[dict(question_id=question, score=earned, feedback='Give a specific example.')],
            worker_attempts=0, evidence_status='none',
            scoring=dict(adjusted_score=earned, max_score=10),
        ))
