"""Send three daily missed-lesson follow-ups."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0065'
down_revision = '20261112_0064'
branch_labels = depends_on = None

CHECK = 'ck_course_occurrence_course_occurrence_phase'


def upgrade():
    op.drop_constraint(op.f(CHECK), 'course_occurrence', type_='check')
    op.create_check_constraint(op.f(CHECK), 'course_occurrence', "phase IN ('due','close','first','second','third','done')")
    # Keep any already scheduled day-three delivery as the third reminder.
    op.execute("UPDATE course_occurrence SET phase = 'third' WHERE phase = 'second'")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM course_occurrence WHERE phase IN ('second','third'))")):
        raise RuntimeError('Preserve pending missed-lesson reminders before rollback.')
    op.drop_constraint(op.f(CHECK), 'course_occurrence', type_='check')
    op.create_check_constraint(op.f(CHECK), 'course_occurrence', "phase IN ('due','close','first','second','done')")
