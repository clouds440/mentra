"""Read only assessment-owned facts for a previously bound generation operation."""

from sqlalchemy import select, true

from .tables import assessments, attempts, generation_jobs


def course_feedback(session, owner, operation):
    """Return only finalized, learner-visible feedback for the exact bound assessment."""
    latest = select(attempts.c.state, attempts.c.scoring, attempts.c.grades).where(
        attempts.c.learner_id == owner, attempts.c.assessment_id == assessments.c.id, attempts.c.state != 'draft',
    ).order_by(attempts.c.attempt_number.desc()).limit(1).correlate(assessments).lateral()
    result = session.execute(select(assessments.c.title, assessments.c.questions, latest.c.scoring, latest.c.grades)
                             .select_from(assessments).join(latest, true()).where(
        assessments.c.learner_id == owner, assessments.c.operation_id == operation, latest.c.state == 'graded',
    )).first()
    if not result or not result.scoring or not result.scoring.get('max_score') or 'adjusted_score' not in result.scoring:
        return None
    by_id = {str(grade['question_id']): grade for grade in result.grades or []}
    items = []
    for index, question in enumerate(result.questions[:10], 1):
        grade = by_id.get(str(question['id']))
        if grade and question.get('validation', {}).get('state') != 'invalidated':
            items.append(dict(number=index, prompt=question.get('prompt', '')[:240], score=grade.get('score'),
                              marks=question.get('marks'), feedback=grade.get('feedback', '')[:360]))
    under_review = any(question.get('validation', {}).get('state') == 'invalidated' for question in result.questions)
    return dict(title=result.title, earned=None if under_review else result.scoring['adjusted_score'],
                possible=None if under_review else result.scoring['max_score'], under_review=under_review,
                questions=items, total_questions=len(result.questions))


def course_outcome(session, owner, operation, targets, passing_percent, *, lock=False):
    job = session.execute(select(generation_jobs.c.id, generation_jobs.c.state).where(
        generation_jobs.c.learner_id == owner, generation_jobs.c.operation_id == operation,
    )).first()
    result = dict(job_id=job.id if job else None, generation_state=job.state if job else None,
                  assessment_id=None, qualified=False, qualification='pending')
    assessment_query = select(assessments.c.id, assessments.c.revision, assessments.c.questions).where(
        assessments.c.learner_id == owner, assessments.c.operation_id == operation,
    )
    if lock:
        assessment_query = assessment_query.with_for_update(read=True)
    assessment = session.execute(assessment_query).first()
    if not assessment:
        if job and job.state in ('failed', 'stopped', 'completed'):
            result['qualification'] = 'review'
        if job and job.state == 'completed':
            result.update(job_id=None, replacement_required=True)
        return result
    result['assessment_id'] = assessment.id
    valid_questions = [item for item in assessment.questions if item.get('validation', {}).get('state') != 'invalidated']
    if len(valid_questions) != len(assessment.questions) or not targets:
        return dict(result, qualification='review')
    covered = {identifier for item in valid_questions for identifier in item.get('concept_ids', ())}
    if not set(targets) <= covered:
        return dict(result, qualification='review')
    grade_query = select(
        attempts.c.id, attempts.c.grade_revision, attempts.c.scoring, attempts.c.grades,
    ).where(
        attempts.c.learner_id == owner, attempts.c.assessment_id == assessment.id, attempts.c.state == 'graded',
    ).order_by(attempts.c.attempt_number.desc()).limit(1)
    if lock:
        grade_query = grade_query.with_for_update(read=True)
    grade = session.execute(grade_query).first()
    if not grade or not grade.scoring or grade.scoring.get('max_score', 0) <= 0:
        return result
    if {str(item['question_id']) for item in (grade.grades or [])} != {str(item['id']) for item in valid_questions}:
        return result
    percent = grade.scoring['adjusted_score'] * 100 / grade.scoring['max_score']
    qualified = passing_percent is None or percent >= passing_percent
    return dict(result, qualified=qualified, qualification='qualified' if qualified else 'review', percent=percent,
                assessment_attempt_id=grade.id, grade_revision=grade.grade_revision,
                scoring_policy=grade.scoring.get('policy'))
