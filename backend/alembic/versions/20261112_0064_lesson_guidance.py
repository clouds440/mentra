"""Persist a learner's guidance choice on their lesson attempt."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0064'
down_revision = '20261112_0063'
branch_labels = depends_on = None

CHECK = 'ck_course_attempt_session_course_attempt_session_guidance'


def upgrade():
    op.add_column('course_attempt_session', sa.Column('guidance', sa.Text(), nullable=False, server_default='balanced'))
    op.create_check_constraint(op.f(CHECK), 'course_attempt_session', "guidance IN ('balanced','more_guidance','more_challenge')")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM course_attempt_session WHERE guidance <> 'balanced')")):
        raise RuntimeError('Preserve course guidance choices before rollback.')
    op.drop_constraint(op.f(CHECK), 'course_attempt_session', type_='check')
    op.drop_column('course_attempt_session', 'guidance')
