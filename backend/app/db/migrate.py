"""Explicit Alembic entry point shared by deployment and isolated test fixtures."""

from pathlib import Path
from time import monotonic, sleep

from alembic.config import Config
from alembic import command
from sqlalchemy.exc import OperationalError

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def migration_config(connection=None) -> Config:
    config = Config(str(BACKEND_ROOT / 'alembic.ini'))
    config.set_main_option('script_location', str(BACKEND_ROOT / 'alembic'))
    if connection is not None:
        config.attributes['connection'] = connection
    return config


def _connect(engine, *, wait_seconds: float):
    deadline = monotonic() + wait_seconds
    while True:
        try:
            return engine.connect()
        except OperationalError:
            if monotonic() >= deadline:
                raise
            sleep(1)


def _migrate(engine=None, *, revision='head', direction='upgrade', lock_timeout: float = 300) -> None:
    wait_seconds = 0
    if engine is None:
        from app.db.database import build_engine
        from app.core.config import settings
        from sqlalchemy.pool import NullPool
        # DDL/replays have their own lock deadline, not the interactive SQL budget.
        engine = build_engine(settings.database_url, poolclass=NullPool,
            connect_args={'connect_timeout': settings.database_connect_timeout})
        if engine.url.host == 'postgres':
            # Compose can start the API before the bundled PostgreSQL accepts TCP connections.
            wait_seconds = 60
    with _connect(engine, wait_seconds=wait_seconds) as connection:
        from sqlalchemy import text
        # A blocking SELECT holds a transaction snapshot while waiting. Another
        # migration's CREATE INDEX CONCURRENTLY can wait for that snapshot and
        # deadlock with this lock request, even across isolated test schemas.
        # Keep the existing session lock, but release each failed probe's
        # transaction before waiting outside PostgreSQL.
        deadline = monotonic() + lock_timeout
        while True:
            acquired = connection.scalar(text('SELECT pg_try_advisory_lock(17483, 1)'))
            connection.commit()
            if acquired:
                break
            if monotonic() >= deadline:
                raise RuntimeError('Timed out waiting for the database migration lock.')
            sleep(0.05)
        try:
            if direction=='downgrade':
                from alembic.script import ScriptDirectory
                from alembic.migration import MigrationContext
                current=MigrationContext.configure(connection).get_current_revision()
                if current:
                    for step in ScriptDirectory.from_config(migration_config(connection)).iterate_revisions(current,revision):
                        guard=getattr(step.module,'guard_downgrade',None)
                        if guard:guard(connection)
                connection.commit()  # No snapshot may wait on concurrent-index DDL.
            getattr(command, direction)(migration_config(connection), revision)
        finally:
            connection.rollback()
            connection.execute(text('SELECT pg_advisory_unlock(17483, 1)'))
            connection.commit()


def upgrade(engine=None, *, lock_timeout: float = 300) -> None:
    _migrate(engine, lock_timeout=lock_timeout)


def downgrade(engine, revision, *, lock_timeout: float = 300) -> None:
    """Own transaction boundaries so concurrent-index DDL can autocommit safely.

    A caller-owned ``engine.begin()`` cannot encompass a concurrent-index
    migration. Share the operational migration lock and connection lifecycle.
    """
    _migrate(engine, revision=revision, direction='downgrade', lock_timeout=lock_timeout)


if __name__ == '__main__':
    from app.core.logging import configure_logging, workflow_logger
    configure_logging('migration')
    with workflow_logger.workflow('db.migrate') as execution:
        upgrade()
        execution.outcome = 'success'
