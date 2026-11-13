"""Course attempt state, study facts and command receipts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261112_0054'
down_revision = '20261112_0053'
branch_labels = depends_on = None


def upgrade():
    op.create_table('course_attempt_session',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('attempt_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('session_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('not_started','studying','completed','skipped','waived')", name=op.f('ck_course_attempt_session_course_attempt_session_status')),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'attempt_id'], ['course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'], name=op.f('fk_course_attempt_session_learner_id_course_attempt'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'revision', 'session_id'], ['course_session.learner_id', 'course_session.course_id', 'course_session.revision', 'course_session.id'], name=op.f('fk_course_attempt_session_learner_id_course_session'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'course_id', 'attempt_id', 'session_id', name=op.f('pk_course_attempt_session'))
    )
    op.create_index('idx_course_attempt_session_revision', 'course_attempt_session', ['learner_id', 'course_id', 'revision', 'session_id'], unique=False)
    op.create_table('course_activity',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('attempt_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('session_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('execution_id', sa.Uuid(as_uuid=False), nullable=True),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('started','revisited','repeated','completed','skipped','waived','missed')", name=op.f('ck_course_activity_course_activity_kind')),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'attempt_id'], ['course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'], name=op.f('fk_course_activity_learner_id_course_attempt'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'revision', 'session_id'], ['course_session.learner_id', 'course_session.course_id', 'course_session.revision', 'course_session.id'], name=op.f('fk_course_activity_learner_id_course_session'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'id', name=op.f('pk_course_activity'))
    )
    op.create_index('idx_course_activity_attempt', 'course_activity', ['learner_id', 'course_id', 'attempt_id', 'occurred_at', 'id'], unique=False)
    op.create_index('idx_course_activity_session', 'course_activity', ['learner_id', 'course_id', 'revision', 'session_id'], unique=False)
    op.create_table('course_operation',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('fingerprint', sa.Text(), nullable=False),
        sa.Column('result', postgresql.JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['learner_id', 'course_id'], ['course.learner_id', 'course.id'], name=op.f('fk_course_operation_learner_id_course'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'course_id', 'id', name=op.f('pk_course_operation'))
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_attempt_session)')):
        raise RuntimeError('Preserve course progress before rollback.')
    op.drop_table('course_operation')
    op.drop_table('course_activity')
    op.drop_table('course_attempt_session')
