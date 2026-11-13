"""Use an ordinary durable chat and summary per course attempt."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0060'
down_revision = '20261112_0059'
branch_labels = depends_on = None


def upgrade():
    op.add_column('course_attempt', sa.Column('conversation_id', sa.Uuid(as_uuid=False), nullable=False))
    op.create_unique_constraint(op.f('uq_course_attempt_conversation_id'), 'course_attempt', ['conversation_id'])
    op.create_foreign_key('fk_course_attempt_chat', 'course_attempt', 'chat_conversation',
                          ['learner_id', 'conversation_id'], ['learner_id', 'id'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_attempt)')):
        raise RuntimeError('Preserve course attempt chats before rollback.')
    op.drop_constraint('fk_course_attempt_chat', 'course_attempt', type_='foreignkey')
    op.drop_constraint(op.f('uq_course_attempt_conversation_id'), 'course_attempt', type_='unique')
    op.drop_column('course_attempt', 'conversation_id')
