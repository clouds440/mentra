"""Use a bounded read-only learner view for authoring and teaching."""

from app.core.config import settings
from app.core.logging import workflow_logger
from app.learner.prompt_context import compact
from app.learner.schemas import LearnerContextRequest


def study_priorities(skills):
    """Classify the small, relevant skill set already admitted to the prompt."""
    priorities = []
    for index, skill in enumerate(skills[:5], 1):
        if (skill.get('relevance') or 0) < .5:
            continue
        confidence = skill.get('confidence') or 0
        independent = skill.get('independent_items') or 0
        mastery = skill.get('mastery')
        if mastery is None or independent < 3 or confidence < .65 or skill.get('verification'):
            action = 'diagnose'
        elif mastery < .55:
            action = 'reinforce'
        elif mastery >= .8 and independent >= 4 and confidence >= .75 and (skill.get('recall') or 0) >= .65:
            action = 'verify_then_transfer'
        else:
            action = 'diagnose'
        priorities.append(dict(skill_position=index, action=action))
    return priorities[:2]


def course_learner_context(learner, owner, query, *, budget=1200):
    if learner is None or not settings.learner_personalization_enabled:
        return None
    try:
        packet = learner.get_relevant_context(LearnerContextRequest(
            learner_id=owner, query=query[:4000], max_concepts=5, include_related=False,
        ))
        # Reserve part of the existing capsule for course-specific guidance.
        context = compact(packet, budget=budget - 160)
        context['study_priorities'] = study_priorities(context['skills'])
        return context
    except Exception as error:
        # Personalization may degrade during learner maintenance. Source scope
        # and course progression are still enforced separately.
        workflow_logger.event('course.learner_context_unavailable', error_type=type(error).__name__)
        return None
