"""Normalized, revision-scoped storage for published Mentra curricula."""

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint,
    Index, Integer, SmallInteger, Table, Text, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.auth.repositories.tables import learner  # noqa: F401 - Register referenced owner table.
from app.chat.repositories.tables import conversations  # noqa: F401 - Register referenced conversations.
from app.db.metadata import metadata


def identifier(name, **options):
    return Column(name, Uuid(as_uuid=False), **options)


def revision_scope():
    return (
        identifier('learner_id', primary_key=True),
        identifier('course_id', primary_key=True),
        Column('revision', Integer, primary_key=True),
    )


def revision_reference(table, *columns, source_columns=None, name=None):
    scope = ('learner_id', 'course_id', 'revision')
    return ForeignKeyConstraint(
        (*scope, *(source_columns or columns)),
        tuple(f'{table}.{name}' for name in (*scope, *columns)),
        ondelete='CASCADE', name=name,
    )


courses = Table(
    'course', metadata,
    identifier('id', primary_key=True),
    Column('learner_id', Uuid(as_uuid=False), ForeignKey('learner.id'), nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('current_revision', Integer),
    Column('archived_at', DateTime(timezone=True)),
    Column('lifecycle_version', BigInteger, nullable=False, server_default='1'),
    Column('study_guidance', Text, nullable=False, server_default='balanced'),
    Column('adaptive_guidance', Boolean, nullable=False, server_default=text('false')),
    CheckConstraint("study_guidance IN ('balanced','more_guidance','more_challenge')", name='course_study_guidance'),
    identifier('conversation_id', nullable=False),
    UniqueConstraint('learner_id', 'id'),
    UniqueConstraint('conversation_id'),
    ForeignKeyConstraint(('learner_id', 'conversation_id'), ('chat_conversation.learner_id', 'chat_conversation.id')),
    ForeignKeyConstraint(
        ('learner_id', 'id', 'current_revision'),
        ('course_revision.learner_id', 'course_revision.course_id', 'course_revision.revision'),
        name='fk_course_current_revision', use_alter=True,
    ),
    Index('idx_course_owner_created', 'learner_id', 'created_at', 'id'),
)

revisions = Table(
    'course_revision', metadata,
    *revision_scope(),
    identifier('publication_id', nullable=False),
    Column('format_version', SmallInteger, nullable=False),
    Column('title', Text, nullable=False),
    Column('goal', Text, nullable=False),
    Column('policy', Text, nullable=False),
    Column('passing_percent', Float),
    Column('allow_waivers', Boolean, nullable=False, server_default=text('false')),
    Column('digest', Text, nullable=False),
    Column('published_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(('learner_id', 'course_id'), ('course.learner_id', 'course.id'), ondelete='CASCADE'),
    UniqueConstraint('learner_id', 'publication_id'),
    CheckConstraint('revision > 0 AND format_version > 0', name='course_revision_numbers'),
    CheckConstraint(
        "(policy IN ('linear', 'nonlinear') AND passing_percent IS NULL) OR "
        "(policy = 'linear_passing' AND passing_percent IS NOT NULL AND passing_percent > 0 AND passing_percent <= 100)",
        name='course_revision_policy',
    ),
)

modules = Table(
    'course_module', metadata,
    *revision_scope(),
    identifier('id', primary_key=True),
    Column('position', Integer, nullable=False),
    Column('title', Text, nullable=False),
    revision_reference('course_revision'),
    UniqueConstraint('learner_id', 'course_id', 'revision', 'position'),
)

sessions = Table(
    'course_session', metadata,
    *revision_scope(),
    identifier('id', primary_key=True),
    identifier('module_id', nullable=False),
    Column('position', Integer, nullable=False),
    Column('title', Text, nullable=False),
    Column('kind', Text, nullable=False),
    Column('effort_minutes', Integer, nullable=False),
    Column('assessment_requirement', Text, nullable=False),
    revision_reference('course_module', 'id', source_columns=('module_id',)),
    UniqueConstraint('learner_id', 'course_id', 'revision', 'module_id', 'position'),
    CheckConstraint('effort_minutes BETWEEN 1 AND 480', name='course_session_effort'),
    CheckConstraint(
        "kind IN ('teaching', 'assessment_only') AND assessment_requirement IN ('none', 'optional', 'required') "
        "AND (kind <> 'assessment_only' OR assessment_requirement = 'required')",
        name='course_session_kind',
    ),
)

objectives = Table(
    'course_objective', metadata,
    *revision_scope(),
    identifier('id', primary_key=True),
    identifier('session_id', nullable=False),
    Column('position', Integer, nullable=False),
    Column('outcome', Text, nullable=False),
    Column('assessment_target', Boolean, nullable=False),
    revision_reference('course_session', 'id', source_columns=('session_id',)),
    UniqueConstraint('learner_id', 'course_id', 'revision', 'session_id', 'position'),
)

dependencies = Table(
    'course_dependency', metadata,
    *revision_scope(),
    identifier('dependent_id', primary_key=True),
    identifier('prerequisite_id', primary_key=True),
    Column('kind', Text, nullable=False),
    revision_reference('course_session', 'id', source_columns=('dependent_id',), name='fk_course_dependency_dependent'),
    revision_reference('course_session', 'id', source_columns=('prerequisite_id',), name='fk_course_dependency_prerequisite'),
    Index('idx_course_dependency_prerequisite', 'learner_id', 'course_id', 'revision', 'prerequisite_id'),
    CheckConstraint("dependent_id <> prerequisite_id AND kind IN ('mandatory', 'advisory')",
                    name='course_dependency_kind'),
)

attempts = Table(
    'course_attempt', metadata,
    identifier('id', primary_key=True),
    identifier('learner_id', nullable=False),
    identifier('course_id', nullable=False),
    identifier('conversation_id', nullable=False),
    Column('revision', Integer, nullable=False),
    Column('number', Integer, nullable=False),
    Column('progress_version', BigInteger, nullable=False, server_default='1'),
    Column('status', Text, nullable=False),
    Column('started_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('ended_at', DateTime(timezone=True)),
    revision_reference('course_revision'),
    ForeignKeyConstraint(('learner_id', 'conversation_id'), ('chat_conversation.learner_id', 'chat_conversation.id'),
                         name='fk_course_attempt_chat'),
    UniqueConstraint('conversation_id'),
    UniqueConstraint('learner_id', 'course_id', 'id', name='uq_course_attempt_owned_id'),
    UniqueConstraint('learner_id', 'course_id', 'number', name='uq_course_attempt_number'),
    CheckConstraint('number > 0 AND progress_version > 0', name='course_attempt_versions'),
    CheckConstraint(
        "(status IN ('in_progress', 'paused') AND ended_at IS NULL) OR "
        "(status IN ('completed', 'ended') AND ended_at IS NOT NULL)",
        name='course_attempt_status',
    ),
    Index('idx_course_attempt_current', 'learner_id', 'course_id', unique=True,
          postgresql_where=text("status IN ('in_progress', 'paused')")),
    Index('idx_course_attempt_revision', 'learner_id', 'course_id', 'revision'),
)

executions = Table(
    'course_session_execution', metadata,
    identifier('id', primary_key=True),
    identifier('learner_id', nullable=False),
    identifier('course_id', nullable=False),
    identifier('attempt_id', nullable=False),
    Column('revision', Integer, nullable=False),
    identifier('session_id', nullable=False),
    Column('kind', Text, nullable=False),
    Column('status', Text, nullable=False),
    Column('started_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('ended_at', DateTime(timezone=True)),
    UniqueConstraint('learner_id', 'course_id', 'attempt_id', 'session_id', 'id', name='uq_course_execution_binding'),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id'),
        ('course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'),
        ondelete='CASCADE',
    ),
    revision_reference('course_session', 'id', source_columns=('session_id',)),
    CheckConstraint("kind IN ('initial', 'revisit', 'repeat', 'remediation')", name='course_execution_kind'),
    CheckConstraint(
        "(status = 'in_progress' AND ended_at IS NULL) OR "
        "(status IN ('completed', 'ended') AND ended_at IS NOT NULL)",
        name='course_execution_status',
    ),
    Index('idx_course_execution_current', 'learner_id', 'course_id', 'attempt_id', unique=True,
          postgresql_where=text("status = 'in_progress'")),
    Index('idx_course_execution_history', 'learner_id', 'course_id', 'attempt_id', 'started_at', 'id'),
    Index('idx_course_execution_session', 'learner_id', 'course_id', 'revision', 'session_id'),
)

sources = Table(
    'course_source', metadata,
    *revision_scope(),
    identifier('session_id', primary_key=True),
    Column('chunk_id', Text, primary_key=True),
    Column('document_id', Text, nullable=False),
    Column('version_id', Text, nullable=False),
    Column('generation_id', Text, nullable=False),
    Column('title', Text, nullable=False),
    revision_reference('course_session', 'id', source_columns=('session_id',)),
)

generation_jobs = Table(
    'course_generation_job', metadata,
    Column('learner_id', Uuid(as_uuid=False), ForeignKey('learner.id'), primary_key=True),
    identifier('id', primary_key=True),
    Column('request', JSONB, nullable=False),
    Column('source_snapshot', JSONB, nullable=False),
    Column('checkpoint', JSONB(none_as_null=True)),
    Column('result', JSONB(none_as_null=True)),
    Column('state', Text, nullable=False),
    Column('error_code', Text),
    identifier('lease_id'),
    Column('lease_until', DateTime(timezone=True)),
    Column('available_at', DateTime(timezone=True), nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False),
    Column('expires_at', DateTime(timezone=True), nullable=False),
    Column('attempts', Integer, nullable=False, server_default='0'),
    CheckConstraint("state IN ('queued','running','review','failed','cancelled','published')", name='course_generation_state'),
    CheckConstraint("(state = 'running') = (lease_id IS NOT NULL AND lease_until IS NOT NULL)",
                    name='course_generation_lease'),
    Index('idx_course_generation_due', 'state', 'available_at', 'lease_until'),
    Index('idx_course_generation_owner_recent', 'learner_id', 'created_at', 'id'),
    Index('idx_course_generation_expiry', 'expires_at'),
    Index('idx_course_generation_owner_active', 'learner_id', unique=True,
          postgresql_where=text("state IN ('queued', 'running')")),
)

attempt_sessions = Table(
    'course_attempt_session', metadata,
    identifier('learner_id', primary_key=True),
    identifier('course_id', primary_key=True),
    identifier('attempt_id', primary_key=True),
    identifier('session_id', primary_key=True),
    Column('revision', Integer, nullable=False),
    Column('status', Text, nullable=False),
    Column('updated_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id'),
        ('course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'),
        ondelete='CASCADE',
    ),
    revision_reference('course_session', 'id', source_columns=('session_id',)),
    Column('guidance', Text, nullable=False, server_default='balanced'),
    Column('guidance_source', Text, nullable=False, server_default='default'),
    Column('adapted_at', DateTime(timezone=True)),
    CheckConstraint("guidance_source IN ('default','manual','adaptive')", name='course_attempt_session_guidance_source'),
    CheckConstraint("guidance IN ('balanced','more_guidance','more_challenge')", name='course_attempt_session_guidance'),
    CheckConstraint("status IN ('not_started','studying','completed','skipped','waived')", name='course_attempt_session_status'),
    Index('idx_course_attempt_session_revision', 'learner_id', 'course_id', 'revision', 'session_id'),
)

activity = Table(
    'course_activity', metadata,
    identifier('learner_id', primary_key=True),
    identifier('id', primary_key=True),
    identifier('course_id', nullable=False),
    identifier('attempt_id', nullable=False),
    identifier('session_id', nullable=False),
    identifier('execution_id'),
    identifier('message_id'),
    Column('revision', Integer, nullable=False),
    Column('kind', Text, nullable=False),
    Column('reason', Text),
    Column('occurred_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id'),
        ('course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'),
        ondelete='CASCADE',
    ),
    revision_reference('course_session', 'id', source_columns=('session_id',)),
    CheckConstraint("kind IN ('started','revisited','repeated','completed','skipped','waived','missed','presented','outline_updated')",
                    name='course_activity_kind'),
    Index('idx_course_activity_attempt', 'learner_id', 'course_id', 'attempt_id', 'occurred_at', 'id'),
    Index('idx_course_activity_session', 'learner_id', 'course_id', 'revision', 'session_id'),
)

operations = Table(
    'course_operation', metadata,
    identifier('learner_id', primary_key=True),
    identifier('course_id', primary_key=True),
    identifier('id', primary_key=True),
    Column('fingerprint', Text, nullable=False),
    Column('result', JSONB, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(('learner_id', 'course_id'), ('course.learner_id', 'course.id'), ondelete='CASCADE'),
)

assessment_executions = Table(
    'course_assessment_execution', metadata,
    identifier('learner_id', primary_key=True),
    identifier('execution_id', primary_key=True),
    identifier('course_id', nullable=False),
    identifier('attempt_id', nullable=False),
    identifier('session_id', nullable=False),
    identifier('operation_id', nullable=False),
    Column('target_ids', JSONB, nullable=False),
    Column('intent', JSONB(none_as_null=True)),
    Column('qualification', Text),
    Column('reconcile_at', DateTime(timezone=True)),
    Column('created_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id', 'session_id', 'execution_id'),
        ('course_session_execution.learner_id', 'course_session_execution.course_id',
         'course_session_execution.attempt_id', 'course_session_execution.session_id', 'course_session_execution.id'),
        ondelete='CASCADE',
    ),
    UniqueConstraint('learner_id', 'operation_id'),
    CheckConstraint("qualification IN ('pending', 'qualified', 'review')", name='course_assessment_qualification'),
    Index('idx_course_assessment_session', 'learner_id', 'course_id', 'attempt_id', 'session_id'),
    Index('idx_course_assessment_reconcile', 'reconcile_at', 'learner_id', 'execution_id',
          postgresql_where=text('reconcile_at IS NOT NULL')),
)

schedule_settings = Table(
    'course_schedule', metadata,
    identifier('learner_id', primary_key=True),
    identifier('course_id', primary_key=True),
    Column('timezone', Text, nullable=False),
    Column('reminders', Boolean, nullable=False),
    Column('revision', Integer, nullable=False),
    Column('enabled_at', DateTime(timezone=True)),
    ForeignKeyConstraint(('learner_id', 'course_id'), ('course.learner_id', 'course.id'), ondelete='CASCADE'),
)

occurrences = Table(
    'course_occurrence', metadata,
    identifier('id', primary_key=True),
    identifier('learner_id', nullable=False),
    identifier('course_id', nullable=False),
    identifier('attempt_id', nullable=False),
    identifier('session_id', nullable=False),
    Column('due_on', Date, nullable=False),
    Column('phase', Text, nullable=False),
    Column('next_at', DateTime(timezone=True)),
    Column('missed_at', DateTime(timezone=True)),
    Column('closed_at', DateTime(timezone=True)),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id', 'session_id'),
        ('course_attempt_session.learner_id', 'course_attempt_session.course_id',
         'course_attempt_session.attempt_id', 'course_attempt_session.session_id'),
        ondelete='CASCADE',
    ),
    CheckConstraint("phase IN ('due','close','first','second','third','done')", name='course_occurrence_phase'),
    Index('idx_course_occurrence_due', 'next_at', 'id', postgresql_where=text('closed_at IS NULL AND next_at IS NOT NULL')),
    Index('idx_course_occurrence_open', 'learner_id', 'course_id', 'attempt_id', 'session_id',
          unique=True, postgresql_where=text('closed_at IS NULL')),
)

coverage = Table(
    'course_coverage', metadata,
    *revision_scope(),
    identifier('attempt_id', primary_key=True),
    identifier('message_id', primary_key=True),
    identifier('objective_id', primary_key=True),
    Column('kind', Text, primary_key=True),
    identifier('execution_id', nullable=False),
    Column('quote', Text, nullable=False),
    Column('observed_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ('learner_id', 'course_id', 'attempt_id'),
        ('course_attempt.learner_id', 'course_attempt.course_id', 'course_attempt.id'),
        ondelete='CASCADE',
    ),
    revision_reference('course_objective', 'id', source_columns=('objective_id',)),
    CheckConstraint("kind IN ('presented','practiced')", name='course_coverage_kind'),
    Index('idx_course_coverage_objective', 'learner_id', 'course_id', 'revision', 'objective_id'),
)

TABLES = (courses, revisions, modules, sessions, objectives, dependencies, attempts, executions,
          sources, generation_jobs, attempt_sessions, activity, operations, assessment_executions,
          schedule_settings, occurrences, coverage)
