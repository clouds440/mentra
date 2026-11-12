"""Owner-scoped activity totals for study outside Course Mode."""

from sqlalchemy import and_, func, select

from app.assessments.repositories.score_summary import assessment_score_summary
from app.assessments.repositories.tables import assessments, chat_drafts, generation_jobs
from app.chat.repositories.tables import conversations, turns
from app.courses.repositories.tables import assessment_executions


class LearningStatsReader:
    def __init__(self, sessions):
        self.sessions = sessions

    def self_directed(self, owner):
        conversation_scope = and_(
            conversations.c.learner_id == owner,
            conversations.c.course_managed.is_(False),
            conversations.c.deleted_at.is_(None),
        )
        course_assessment = select(1).where(
            assessment_executions.c.learner_id == owner,
            assessment_executions.c.operation_id == assessments.c.operation_id,
        ).exists()
        # Assessments created in Course Mode can also be practice with no final
        # assessment binding. Exclude them using their recorded conversation.
        course_draft = select(1).select_from(chat_drafts).join(conversations, and_(
            conversations.c.learner_id == chat_drafts.c.learner_id,
            conversations.c.id == chat_drafts.c.conversation_id,
        )).where(
            chat_drafts.c.learner_id == owner,
            chat_drafts.c.assessment_id == assessments.c.id,
            conversations.c.course_managed.is_(True),
        ).exists()
        course_generation = select(1).select_from(generation_jobs).join(conversations, and_(
            conversations.c.learner_id == generation_jobs.c.learner_id,
            conversations.c.id == generation_jobs.c.conversation_id,
        )).where(
            generation_jobs.c.learner_id == owner,
            generation_jobs.c.operation_id == assessments.c.operation_id,
            conversations.c.course_managed.is_(True),
        ).exists()
        with self.sessions() as db:
            chats, replies, days = db.execute(select(
                func.count(turns.c.conversation_id.distinct()),
                func.count(),
                func.count(func.date(func.timezone('UTC', turns.c.created_at)).distinct()),
            ).select_from(turns).join(conversations, and_(
                conversations.c.learner_id == turns.c.learner_id,
                conversations.c.id == turns.c.conversation_id,
            )).where(
                turns.c.learner_id == owner, turns.c.state == 'SUCCEEDED',
                turns.c.course_attempt_id.is_(None), conversation_scope,
            )).one()
            scores = assessment_score_summary(db, owner, ~course_assessment, ~course_draft, ~course_generation)
        return dict(chats=chats, completed_replies=replies, chat_days=days) | scores
