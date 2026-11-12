"""Use a bounded read-only learner view for authoring and teaching."""

from app.core.config import settings
from app.core.logging import workflow_logger
from app.learner.prompt_context import compact
from app.learner.schemas import LearnerContextRequest


def course_learner_context(learner, owner, query, *, budget=1200):
    if learner is None or not settings.learner_personalization_enabled:
        return None
    try:
        packet = learner.get_relevant_context(LearnerContextRequest(
            learner_id=owner, query=query[:4000], max_concepts=5, include_related=False,
        ))
        return compact(packet, budget=budget)
    except Exception as error:
        # Personalization may degrade during learner maintenance. Source scope
        # and course progression are still enforced separately.
        workflow_logger.event('course.learner_context_unavailable', error_type=type(error).__name__)
        return None
