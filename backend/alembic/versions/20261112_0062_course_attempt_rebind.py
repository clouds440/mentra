"""Keep an attempt activity record for an accepted outline rebind."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0062'
down_revision = '20261112_0061'
branch_labels = depends_on = None

KINDS = "'started','revisited','repeated','completed','skipped','waived','missed','presented'"
CHECK = 'ck_course_activity_course_activity_kind'


def upgrade():
    op.drop_constraint(op.f(CHECK), 'course_activity', type_='check')
    op.create_check_constraint(op.f(CHECK), 'course_activity', f"kind IN ({KINDS},'outline_updated')")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM course_activity WHERE kind = 'outline_updated')")):
        raise RuntimeError('Preserve course outline history before rollback.')
    op.drop_constraint(op.f(CHECK), 'course_activity', type_='check')
    op.create_check_constraint(op.f(CHECK), 'course_activity', f"kind IN ({KINDS})")
