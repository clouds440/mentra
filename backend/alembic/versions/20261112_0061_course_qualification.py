"""Keep a refreshable display of qualification for bound course assessments."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0061'
down_revision = '20261112_0060'
branch_labels = depends_on = None

TABLE = 'course_assessment_execution'


def upgrade():
    op.add_column(TABLE, sa.Column('qualification', sa.Text()))
    op.add_column(TABLE, sa.Column('reconcile_at', sa.DateTime(timezone=True)))
    op.create_check_constraint(op.f('ck_course_assessment_execution_course_assessment_qualification'), TABLE,
                               "qualification IN ('pending', 'qualified', 'review')")
    op.create_index('idx_course_assessment_reconcile', TABLE, ['reconcile_at', 'learner_id', 'execution_id'],
                    postgresql_where=sa.text('reconcile_at IS NOT NULL'))


def downgrade():
    op.drop_index('idx_course_assessment_reconcile', table_name=TABLE)
    op.drop_constraint(op.f('ck_course_assessment_execution_course_assessment_qualification'), TABLE, type_='check')
    op.drop_column(TABLE, 'reconcile_at')
    op.drop_column(TABLE, 'qualification')
