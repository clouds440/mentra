"""Durable course outline jobs and published Library provenance."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261112_0053'
down_revision = '20261112_0052'
branch_labels = depends_on = None


def upgrade():
    op.create_table('course_source',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('chunk_id', sa.Text(), nullable=False),
        sa.Column('document_id', sa.Text(), nullable=False),
        sa.Column('version_id', sa.Text(), nullable=False),
        sa.Column('generation_id', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'revision', 'session_id'], ['course_session.learner_id', 'course_session.course_id', 'course_session.revision', 'course_session.id'], name=op.f('fk_course_source_learner_id_course_session'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'course_id', 'revision', 'session_id', 'chunk_id', name=op.f('pk_course_source'))
    )
    op.create_table('course_generation_job',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('request', postgresql.JSONB(), nullable=False),
        sa.Column('source_snapshot', postgresql.JSONB(), nullable=False),
        sa.Column('checkpoint', postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column('result', postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('error_code', sa.Text(), nullable=True),
        sa.Column('lease_id', sa.Uuid(as_uuid=False), nullable=True),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('available_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.CheckConstraint("(state = 'running') = (lease_id IS NOT NULL AND lease_until IS NOT NULL)", name=op.f('ck_course_generation_job_course_generation_lease')),
        sa.CheckConstraint("state IN ('queued','running','review','failed','cancelled','published')", name=op.f('ck_course_generation_job_course_generation_state')),
        sa.ForeignKeyConstraint(['learner_id'], ['learner.id'], name=op.f('fk_course_generation_job_learner_id_learner')),
        sa.PrimaryKeyConstraint('learner_id', 'id', name=op.f('pk_course_generation_job'))
    )
    op.create_index('idx_course_generation_due', 'course_generation_job', ['state', 'available_at', 'lease_until'], unique=False)
    op.create_index('idx_course_generation_expiry', 'course_generation_job', ['expires_at'], unique=False)
    op.create_index('idx_course_generation_owner_active', 'course_generation_job', ['learner_id'], unique=True, postgresql_where=sa.text("state IN ('queued', 'running')"))
    op.create_index('idx_course_generation_owner_recent', 'course_generation_job', ['learner_id', 'created_at', 'id'], unique=False)


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_source)')):
        raise RuntimeError('Preserve published course provenance before rollback.')
    op.drop_table('course_generation_job')
    op.drop_table('course_source')
