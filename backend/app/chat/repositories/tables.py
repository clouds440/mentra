from sqlalchemy import Table, Column, Text, BigInteger, Integer, Boolean, DateTime, Uuid, ForeignKey, ForeignKeyConstraint, UniqueConstraint, CheckConstraint, Index, func, literal_column
from sqlalchemy.dialects.postgresql import JSONB
from app.db.metadata import metadata
from app.auth.repositories.tables import learner  # noqa: F401 - Register the referenced learner table.


def owner(primary_key=False):
    return Column('learner_id', Uuid(as_uuid=False), ForeignKey('learner.id'), nullable=False, primary_key=primary_key)


conversations = Table('chat_conversation', metadata,
    Column('id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('title', Text, nullable=False), Column('selection', JSONB, nullable=False),
    Column('revision', BigInteger, nullable=False), Column('message_count', BigInteger, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False), Column('updated_at', DateTime(timezone=True), nullable=False),
    Column('deleted_at', DateTime(timezone=True)),
    Column('course_managed', Boolean, nullable=False, server_default='false'),
    Column('archived_at', DateTime(timezone=True)), Column('pinned_at', DateTime(timezone=True)),
    Column('pending_action', Text), Column('pending_action_id', Uuid(as_uuid=False)),
    UniqueConstraint('learner_id', 'id'),
    CheckConstraint('revision >= 1 AND message_count >= 0', name='chat_revision'),
    CheckConstraint("(pending_action IS NULL) = (pending_action_id IS NULL) AND (pending_action IS NULL OR pending_action IN ('archive','unarchive','delete')) AND (archived_at IS NULL OR pinned_at IS NULL)", name='chat_organization_state'),
    Index('idx_chat_recent', 'learner_id', 'updated_at', 'id'),
    Index('idx_chat_archive', 'learner_id', 'archived_at', 'id',
          postgresql_where=literal_column('deleted_at IS NULL AND archived_at IS NOT NULL')),
    Index('idx_chat_pinned', 'learner_id', 'pinned_at', 'id',
          postgresql_where=literal_column('deleted_at IS NULL AND pinned_at IS NOT NULL')))

messages = Table('chat_message', metadata,
    Column('id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('course_attempt_id', Uuid(as_uuid=False)),
    Column('conversation_id', Uuid(as_uuid=False), nullable=False), Column('sequence', BigInteger, nullable=False),
    Column('role', Text, nullable=False), Column('content', Text, nullable=False),
    Column('metadata', JSONB, nullable=False), Column('created_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(['learner_id', 'conversation_id'], ['chat_conversation.learner_id', 'chat_conversation.id'], ondelete='CASCADE'),
    UniqueConstraint('conversation_id', 'sequence'), CheckConstraint('sequence > 0', name='chat_sequence'),
    CheckConstraint("role IN ('user', 'assistant', 'tool')", name='chat_role'),
    Index('idx_chat_messages_owner', 'learner_id', 'conversation_id', 'sequence'),
    Index('idx_chat_course_messages', 'learner_id', 'conversation_id', 'course_attempt_id', 'sequence',
          postgresql_where=literal_column('course_attempt_id IS NOT NULL')))

turns = Table('chat_turn', metadata,
    Column('course_attempt_id', Uuid(as_uuid=False)),
    Column('course_execution_id', Uuid(as_uuid=False)),
    Column('response_outcome', JSONB(none_as_null=True)), Column('orchestration_policy', Text),
    Column('recovery_state', JSONB(none_as_null=True)),
    Column('log_context', JSONB, nullable=True),
    Column('id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('conversation_id', Uuid(as_uuid=False), nullable=False), Column('request_hash', Text, nullable=False),
    Column('user_sequence', BigInteger, nullable=False), Column('assistant_sequence', BigInteger),
    Column('state', Text, nullable=False), Column('error', Text), Column('attempt', Integer, nullable=False),
    Column('lease_until', DateTime(timezone=True)), Column('selection', JSONB, nullable=False),
    Column('resume_until', DateTime(timezone=True)), Column('resume_instruction', Text),
    Column('resume_operation_id', Uuid(as_uuid=False)), Column('resume_request_hash', Text),
    Column('created_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(['learner_id', 'conversation_id'], ['chat_conversation.learner_id', 'chat_conversation.id'], ondelete='CASCADE'),
    CheckConstraint("state IN ('RUNNING','SUCCEEDED','FAILED')", name='chat_turn_state'),
    UniqueConstraint('learner_id', 'id'),
    Column('attachment_ids', JSONB, nullable=False, server_default='[]'),
    Index('idx_chat_turn_active', 'learner_id', 'conversation_id', 'state'),
    Index('idx_chat_course_turns', 'learner_id', 'conversation_id', 'course_attempt_id', 'user_sequence',
          postgresql_where=literal_column('course_attempt_id IS NOT NULL')))
Index('idx_chat_resume_expiry', turns.c.resume_until)

sync_state = Table('chat_sync_state', metadata, owner(True),
    Column('revision', BigInteger, nullable=False), Column('floor', BigInteger, nullable=False),
    CheckConstraint('revision >= 0 AND floor >= 0 AND floor <= revision', name='chat_sync_revision'))

changes = Table('chat_change', metadata, owner(True), Column('revision', BigInteger, primary_key=True),
    Column('conversation_id', Uuid(as_uuid=False), nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False),
    CheckConstraint('revision > 0', name='chat_change_revision'))

TABLES = (conversations, messages, turns, sync_state, changes)
management_jobs = Table('chat_management_job', metadata,
    Column('id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('action', Text, nullable=False), Column('request_hash', Text, nullable=False),
    Column('items', JSONB, nullable=False), Column('completed_ids', JSONB, nullable=False, server_default='[]'),
    Column('failed_items', JSONB, nullable=False, server_default='[]'),
    Column('state', Text, nullable=False, server_default='queued'),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('updated_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("action IN ('archive','unarchive','delete') AND state IN ('queued','running','completed')", name='chat_management_state'),
    CheckConstraint('jsonb_array_length(items) BETWEEN 1 AND 100', name='chat_management_size'),
    Index('idx_chat_management_claim', 'state', 'created_at'))
TABLES = (*TABLES, management_jobs)
summaries = Table('chat_summary', metadata,
    Column('conversation_id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('content', Text, nullable=False), Column('through_sequence', BigInteger, nullable=False),
    Column('revision', BigInteger, nullable=False), Column('lease_token', Uuid(as_uuid=False)),
    Column('lease_until', DateTime(timezone=True)),
    ForeignKeyConstraint(['learner_id', 'conversation_id'], ['chat_conversation.learner_id', 'chat_conversation.id'], ondelete='CASCADE'),
    CheckConstraint('through_sequence >= 0 AND revision >= 0', name='chat_summary_revision'))
TABLES = (*TABLES, summaries)
summary_jobs = Table('chat_summary_job', metadata,
    Column('conversation_id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('target_sequence', BigInteger, nullable=False),
    Column('queued_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('available_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column('lease_token', Uuid(as_uuid=False)), Column('lease_until', DateTime(timezone=True)),
    Column('attempts', BigInteger, nullable=False, server_default='0'),
    Column('failed', Boolean, nullable=False, server_default='false'), Column('error_code', Text),
    ForeignKeyConstraint(['learner_id', 'conversation_id'], ['chat_conversation.learner_id', 'chat_conversation.id'], ondelete='CASCADE'),
    CheckConstraint('target_sequence > 0 AND attempts >= 0 AND ((lease_token IS NULL) = (lease_until IS NULL))', name='chat_summary_job_bounds'),
    Index('idx_chat_summary_job_claim', 'failed', 'available_at', 'lease_until'))
TABLES = (*TABLES, summary_jobs)
activity = Table('chat_activity', metadata,
    Column('learner_id', Uuid(as_uuid=False), nullable=False),
    Column('turn_id', Uuid(as_uuid=False), primary_key=True),
    ForeignKeyConstraint(['learner_id', 'turn_id'], ['chat_turn.learner_id', 'chat_turn.id'], ondelete='CASCADE'),
    Column('attempt', Integer, primary_key=True), Column('sequence', Integer, primary_key=True),
    Column('created_at', DateTime(timezone=True), nullable=False), Column('payload', JSONB, nullable=False),
    CheckConstraint('attempt > 0 AND sequence > 0 AND sequence <= 256', name='chat_activity_sequence'),
    Index('idx_chat_activity_retention', 'learner_id', 'created_at'))
TABLES = (*TABLES, activity)
attachments = Table('chat_attachment', metadata,
    Column('id', Uuid(as_uuid=False), primary_key=True), owner(),
    Column('conversation_id', Uuid(as_uuid=False)), Column('filename', Text, nullable=False),
    Column('file_id', Uuid(as_uuid=False), nullable=False), Column('media_type', Text, nullable=False), Column('extraction', JSONB),
    Column('library_result', JSONB), Column('extraction_error', Text),
    Column('size_bytes', BigInteger, nullable=False), Column('created_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(['learner_id', 'conversation_id'], ['chat_conversation.learner_id', 'chat_conversation.id'], ondelete='CASCADE'),
    ForeignKeyConstraint(['learner_id', 'file_id'], ['file_asset.learner_id', 'file_asset.id']),
    UniqueConstraint('learner_id','id',name='uq_chat_attachment_owner_id'),
    CheckConstraint('size_bytes > 0 AND size_bytes <= 26214400', name='chat_attachment_size'),
    Index('idx_chat_attachment_owner', 'learner_id', 'conversation_id'))
TABLES = (*TABLES, attachments)
messages.append_constraint(Index('idx_chat_history_fts', func.to_tsvector(literal_column("'simple'"), messages.c.content), postgresql_using='gin'))
Index('idx_chat_history_trgm', messages.c.content, postgresql_using='gin', postgresql_ops={'content': 'public.gin_trgm_ops'})
