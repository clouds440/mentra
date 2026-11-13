"""Course calendar occurrences and reminder settings."""
from alembic import op
import sqlalchemy as sa

revision = '20261112_0057'
down_revision = '20261112_0056'
branch_labels = depends_on = None


def upgrade():
    op.create_table('course_schedule',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('timezone', sa.Text(), nullable=False),
        sa.Column('reminders', sa.Boolean(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('enabled_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['learner_id', 'course_id'], ['course.learner_id', 'course.id'], name=op.f('fk_course_schedule_learner_id_course'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'course_id', name=op.f('pk_course_schedule'))
    )
    op.create_table('course_occurrence',
        sa.Column('id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('attempt_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('session_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('phase', sa.Text(), nullable=False),
        sa.Column('next_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('missed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("phase IN ('due','close','first','second','done')", name=op.f('ck_course_occurrence_course_occurrence_phase')),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'attempt_id', 'session_id'], ['course_attempt_session.learner_id', 'course_attempt_session.course_id', 'course_attempt_session.attempt_id', 'course_attempt_session.session_id'], name=op.f('fk_course_occurrence_learner_id_course_attempt_session'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_course_occurrence'))
    )
    op.create_index('idx_course_occurrence_due', 'course_occurrence', ['next_at', 'id'], unique=False, postgresql_where=sa.text('closed_at IS NULL AND next_at IS NOT NULL'))
    op.create_index('idx_course_occurrence_open', 'course_occurrence', ['learner_id', 'course_id', 'attempt_id', 'session_id'], unique=True, postgresql_where=sa.text('closed_at IS NULL'))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_occurrence)')):
        raise RuntimeError('Preserve the course schedule before rollback.')
    op.drop_table('course_occurrence')
    op.drop_table('course_schedule')
