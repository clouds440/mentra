"""Course archive metadata and lifecycle version fence."""

from alembic import op
import sqlalchemy as sa

revision = '20261112_0058'
down_revision = '20261112_0057'
branch_labels = depends_on = None


def upgrade():
    op.add_column('course', sa.Column('archived_at', sa.DateTime(timezone=True)))
    op.add_column('course', sa.Column('lifecycle_version', sa.BigInteger(), nullable=False, server_default='1'))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM course WHERE archived_at IS NOT NULL)')):
        raise RuntimeError('Preserve archived course status before rollback.')
    op.drop_column('course', 'lifecycle_version')
    op.drop_column('course', 'archived_at')
