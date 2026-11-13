"""Owned persistence for canonical curriculum snapshots."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import insert, select, update

from app.chat.repositories.tables import conversations
from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.tables import courses, dependencies, modules, objectives, revisions, sessions, sources
from app.db.owner_transactions import OwnerTransactions
from app.rag.schemas import ChatSelection


@dataclass(frozen=True)
class PublishedCurriculum:
    course_id: str
    revision: int
    digest: str
    conversation_id: str


def snapshot_rows(curriculum: Curriculum):
    """Allocate Mentra IDs before opening the publication transaction."""
    module_rows, session_rows, objective_rows = [], [], []
    session_ids = {}
    for module_position, module in enumerate(curriculum.modules):
        module_id = str(uuid4())
        module_rows.append(dict(id=module_id, position=module_position, title=module.title))
        for session_position, session in enumerate(module.sessions):
            session_id = str(uuid4())
            session_ids[session.key] = session_id
            assessment = session.assessment
            requirement = 'none'
            targets = set()
            if assessment:
                requirement = 'required' if assessment.required else 'optional'
                targets.update(assessment.objective_keys)
            session_rows.append(dict(
                id=session_id, module_id=module_id, position=session_position, title=session.title,
                kind=session.kind, effort_minutes=session.effort_minutes, assessment_requirement=requirement,
            ))
            for position, objective in enumerate(session.objectives):
                objective_rows.append(dict(
                    id=str(uuid4()), session_id=session_id, position=position, outcome=objective.outcome,
                    assessment_target=objective.key in targets,
                ))
    dependency_rows = [
        dict(dependent_id=session_ids[edge.dependent], prerequisite_id=session_ids[edge.prerequisite], kind=edge.kind)
        for edge in curriculum.dependencies
    ]
    return (
        (modules, module_rows), (sessions, session_rows), (objectives, objective_rows),
        (dependencies, dependency_rows),
    )


def source_rows(curriculum, lesson_rows, provenance):
    session_ids = dict(zip((s.key for m in curriculum.modules for s in m.sessions),
                           (row['id'] for row in lesson_rows), strict=True))
    return [
        dict(session_id=session_ids[item['session_key']], chunk_id=item['chunk_id'], document_id=item['document_id'],
             version_id=item['version_id'], generation_id=item['generation_id'], title=item['title'])
        for item in provenance
    ]


class CourseCurriculumRepository:
    def __init__(self, session_factory):
        self.transactions = OwnerTransactions(session_factory)

    def publish_initial(self, owner: str, operation_id: UUID, curriculum: Curriculum) -> PublishedCurriculum:
        """Persist a validated initial snapshot; replay returns its original revision."""
        with self.transactions.write(owner) as tx:
            return self.publish_in_transaction(tx, operation_id, curriculum)

    def publish_in_transaction(self, tx, operation_id: UUID, curriculum: Curriculum, *, provenance=()) -> PublishedCurriculum:
        owner, connection = tx.owner, tx._session
        publication_id = str(operation_id)
        digest = curriculum.canonical_digest()
        course_id = str(uuid4())
        conversation_id = str(uuid4())
        scope = dict(learner_id=owner, course_id=course_id, revision=1)

        existing = connection.execute(select(
                revisions.c.course_id, revisions.c.revision, revisions.c.digest, courses.c.conversation_id,
            ).join(courses, (courses.c.id == revisions.c.course_id)
                   & (courses.c.learner_id == revisions.c.learner_id)).where(
                revisions.c.learner_id == owner, revisions.c.publication_id == publication_id,
            )).first()
        if existing:
            if existing.digest != digest:
                raise AppError('COURSE_PUBLICATION_CONFLICT', 'This publication ID has already been used.', 409)
            return PublishedCurriculum(existing.course_id, existing.revision, existing.digest, existing.conversation_id)

        stamp = datetime.now(timezone.utc)
        connection.execute(insert(conversations).values(
                id=conversation_id, learner_id=owner, title=curriculum.title, course_managed=True,
                selection=ChatSelection().model_dump(mode='json'), revision=1, message_count=0,
                created_at=stamp, updated_at=stamp,
            ))
        connection.execute(insert(courses).values(id=course_id, learner_id=owner, conversation_id=conversation_id))
        self.write_snapshot(connection, scope, publication_id, curriculum, provenance=provenance)
        return PublishedCurriculum(course_id, 1, digest, conversation_id)

    @staticmethod
    def replacement_base(connection, owner, course_id, expected_revision):
        current = connection.execute(select(
            courses.c.current_revision, courses.c.archived_at, revisions.c.title, revisions.c.goal,
            revisions.c.policy, revisions.c.passing_percent, revisions.c.allow_waivers,
        ).join(revisions, (revisions.c.learner_id == courses.c.learner_id) &
               (revisions.c.course_id == courses.c.id) & (revisions.c.revision == courses.c.current_revision))
          .where(courses.c.learner_id == owner, courses.c.id == course_id)).first()
        if current is None:
            raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
        if current.archived_at or current.current_revision != expected_revision:
            raise AppError('COURSE_REVISION_CONFLICT', 'The course changed. Start a new replacement draft from its current outline.', 409)
        return current

    def replace_in_transaction(self, tx, operation_id, target, curriculum, *, provenance=()):
        connection = tx._session
        course_id = str(target.course_id)
        base = self.replacement_base(connection, tx.owner, course_id, target.expected_revision)
        # Preserve the catalog identity and display title. Attempts retain their own pinned graph.
        curriculum = curriculum.model_copy(update={'title': base.title})
        revision = target.expected_revision + 1
        scope = dict(learner_id=tx.owner, course_id=course_id, revision=revision)
        graph = None
        if target.module_id or target.session_id:
            from app.courses.repositories.replacement import merge_replacement
            curriculum, graph = merge_replacement(connection, scope | {'revision': target.expected_revision}, base,
                                                  target, curriculum, provenance)
        self.write_snapshot(connection, scope, str(operation_id), curriculum, provenance=provenance,
                            allow_waivers=base.allow_waivers, graph=graph)
        return revision

    @staticmethod
    def write_snapshot(connection, scope, publication_id, curriculum, *, provenance, allow_waivers=False, graph=None):
        if graph is None:
            graph = snapshot_rows(curriculum)
            graph = (*graph, (sources, source_rows(curriculum, graph[1][1], provenance)))
        connection.execute(insert(revisions).values(
            **scope, publication_id=publication_id, digest=curriculum.canonical_digest(),
            format_version=curriculum.format_version, title=curriculum.title, goal=curriculum.goal,
            policy=curriculum.policy, passing_percent=curriculum.passing_percent, allow_waivers=allow_waivers,
        ))
        for table, rows in graph:
            if rows:
                connection.execute(insert(table), [scope | row for row in rows])
        connection.execute(update(courses).where(
            courses.c.learner_id == scope['learner_id'], courses.c.id == scope['course_id'],
        ).values(current_revision=scope['revision']))
