"""Evidence-backed lesson objective observations."""
from alembic import op
import sqlalchemy as sa

revision = '20261112_0059'
down_revision = '20261112_0058'
branch_labels = depends_on = None


def upgrade():
    op.create_table('course_coverage',
        sa.Column('learner_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('course_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('attempt_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('message_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('objective_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('execution_id', sa.Uuid(as_uuid=False), nullable=False),
        sa.Column('quote', sa.Text(), nullable=False),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('presented','practiced')", name=op.f('ck_course_coverage_course_coverage_kind')),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'attempt_id'], ['course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'], name=op.f('fk_course_coverage_learner_id_course_attempt'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['learner_id', 'course_id', 'revision', 'objective_id'], ['course_objective.learner_id', 'course_objective.course_id', 'course_objective.revision', 'course_objective.id'], name=op.f('fk_course_coverage_learner_id_course_objective'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('learner_id', 'course_id', 'revision', 'attempt_id', 'message_id', 'objective_id', 'kind', name=op.f('pk_course_coverage'))
    )
    op.create_index('idx_course_coverage_objective', 'course_coverage', ['learner_id', 'course_id', 'revision', 'objective_id'], unique=False)


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_coverage)')):
        raise RuntimeError('Preserve course coverage before rollback.')
    op.drop_table('course_coverage')
