"""Allow explicit waivers under revisioned course progression rules."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0063'
down_revision = '20261112_0062'
branch_labels = depends_on = None


def upgrade():
    op.add_column('course_revision', sa.Column('allow_waivers', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM course_revision WHERE allow_waivers)')):
        raise RuntimeError('Preserve course waiver policies before rollback.')
    op.drop_column('course_revision', 'allow_waivers')
