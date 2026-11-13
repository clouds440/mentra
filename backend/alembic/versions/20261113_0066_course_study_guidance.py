"""Set course-wide teaching defaults and record opted-in lesson adjustments."""

from alembic import op
import sqlalchemy as sa

revision = '20261113_0066'
down_revision = '20261112_0065'
branch_labels = depends_on = None


def upgrade():
    op.add_column('course', sa.Column('study_guidance', sa.Text(), nullable=False, server_default='balanced'))
    op.add_column('course', sa.Column('adaptive_guidance', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    op.create_check_constraint(
        op.f('ck_course_course_study_guidance'), 'course',
        "study_guidance IN ('balanced','more_guidance','more_challenge')",
    )
    op.add_column('course_attempt_session', sa.Column('guidance_source', sa.Text(), nullable=False, server_default='default'))
    op.add_column('course_attempt_session', sa.Column('adapted_at', sa.DateTime(timezone=True)))
    op.create_check_constraint(
        op.f('ck_course_attempt_session_course_attempt_session_guidance_source'), 'course_attempt_session',
        "guidance_source IN ('default','manual','adaptive')",
    )
    op.execute("UPDATE course_attempt_session SET guidance_source = 'manual' WHERE guidance <> 'balanced'")


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM course WHERE study_guidance <> 'balanced' OR adaptive_guidance) "
                           "OR EXISTS (SELECT 1 FROM course_attempt_session WHERE adapted_at IS NOT NULL)")):
        raise RuntimeError('Preserve course-wide guidance and adaptation history before rollback.')
    op.drop_constraint(op.f('ck_course_attempt_session_course_attempt_session_guidance_source'), 'course_attempt_session', type_='check')
    op.drop_column('course_attempt_session', 'adapted_at')
    op.drop_column('course_attempt_session', 'guidance_source')
    op.drop_constraint(op.f('ck_course_course_study_guidance'), 'course', type_='check')
    op.drop_column('course', 'adaptive_guidance')
    op.drop_column('course', 'study_guidance')
