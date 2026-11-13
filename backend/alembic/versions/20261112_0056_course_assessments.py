"""Explicit Course Mode assessment operations."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '20261112_0056'
down_revision = '20261112_0055'
branch_labels = depends_on = None

BINDING = ['learner_id', 'course_id', 'attempt_id', 'session_id']


def upgrade():
    op.create_unique_constraint('uq_course_execution_binding', 'course_session_execution', [*BINDING, 'id'])
    op.create_table(
        'course_assessment_execution',
        *(sa.Column(name, sa.Uuid(as_uuid=False), nullable=False) for name in (*BINDING, 'execution_id', 'operation_id')),
        sa.Column('target_ids', JSONB(), nullable=False),
        sa.Column('intent', JSONB(none_as_null=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('learner_id', 'execution_id', name=op.f('pk_course_assessment_execution')),
        sa.UniqueConstraint('learner_id', 'operation_id', name=op.f('uq_course_assessment_execution_learner_id')),
        sa.ForeignKeyConstraint(
            [*BINDING, 'execution_id'], [f'course_session_execution.{name}' for name in (*BINDING, 'id')],
            name=op.f('fk_course_assessment_execution_learner_id_course_session_execution'), ondelete='CASCADE',
        ),
    )
    op.create_index('idx_course_assessment_session', 'course_assessment_execution', BINDING)


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course_assessment_execution)')):
        raise RuntimeError('Preserve Course Mode assessment bindings before rollback.')
    op.drop_table('course_assessment_execution')
    op.drop_constraint('uq_course_execution_binding', 'course_session_execution', type_='unique')
