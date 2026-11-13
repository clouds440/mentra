"""Attempt-scoped course transcripts and presentation links."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0055'
down_revision = '20261112_0054'
branch_labels = depends_on = None

ACTIVITY_KINDS = "'started','revisited','repeated','completed','skipped','waived','missed'"


def upgrade():
    for table in ('chat_message', 'chat_turn'):
        op.add_column(table, sa.Column('course_attempt_id', sa.Uuid(as_uuid=False)))
    op.add_column('chat_turn', sa.Column('course_execution_id', sa.Uuid(as_uuid=False)))
    op.create_index('idx_chat_course_messages', 'chat_message',
                    ['learner_id', 'conversation_id', 'course_attempt_id', 'sequence'],
                    postgresql_where=sa.text('course_attempt_id IS NOT NULL'))
    op.create_index('idx_chat_course_turns', 'chat_turn',
                    ['learner_id', 'conversation_id', 'course_attempt_id', 'user_sequence'],
                    postgresql_where=sa.text('course_attempt_id IS NOT NULL'))
    op.add_column('course_activity', sa.Column('message_id', sa.Uuid(as_uuid=False)))
    op.drop_constraint(op.f('ck_course_activity_course_activity_kind'), 'course_activity', type_='check')
    op.create_check_constraint(op.f('ck_course_activity_course_activity_kind'), 'course_activity',
                               f"kind IN ({ACTIVITY_KINDS},'presented')")


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM chat_turn WHERE course_attempt_id IS NOT NULL)')):
        raise RuntimeError('Preserve attempt transcript bindings before rollback.')
    op.drop_constraint(op.f('ck_course_activity_course_activity_kind'), 'course_activity', type_='check')
    op.create_check_constraint(op.f('ck_course_activity_course_activity_kind'), 'course_activity',
                               f'kind IN ({ACTIVITY_KINDS})')
    op.drop_column('course_activity', 'message_id')
    op.drop_index('idx_chat_course_turns', table_name='chat_turn')
    op.drop_index('idx_chat_course_messages', table_name='chat_message')
    op.drop_column('chat_turn', 'course_execution_id')
    for table in ('chat_turn', 'chat_message'):
        op.drop_column(table, 'course_attempt_id')
