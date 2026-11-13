from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.chat.repositories.management import ChatManagement
from app.chat.repositories.postgres import ChatRepository
from app.chat.repositories.tables import conversations
from app.chat.schemas import BulkChatAction, SendTurn
from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.curriculum import CourseCurriculumRepository, snapshot_rows
from app.courses.repositories.tables import attempts, courses, dependencies, executions, objectives, revisions, sessions
from test_course_curriculum import outline
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


class SnapshotNormalizationTests(unittest.TestCase):
    def test_local_keys_are_resolved_to_mentra_ids(self):
        curriculum = Curriculum.model_validate(outline())
        snapshot = dict(snapshot_rows(curriculum))
        independent = dict(snapshot_rows(curriculum))
        self.assertNotEqual(snapshot[sessions][0]['id'], independent[sessions][0]['id'])
        self.assertEqual(snapshot[objectives][0]['session_id'], snapshot[sessions][0]['id'])
        self.assertEqual(snapshot[dependencies][0]['prerequisite_id'], snapshot[sessions][0]['id'])
        self.assertEqual(snapshot[dependencies][0]['dependent_id'], snapshot[sessions][1]['id'])


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CoursePublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.repository = CourseCurriculumRepository(self.db.sessions)
        self.owner = learner_id('alice')
        self.other = learner_id('bob')
        self.curriculum = Curriculum.model_validate(outline())

    def test_concurrent_publication_replays_once_and_rejects_different_input(self):
        operation = uuid4()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, replay = pool.map(
                lambda _: self.repository.publish_initial(self.owner, operation, self.curriculum), range(2)
            )
        self.assertEqual(first, replay)
        with self.db.sessions() as session:
            self.assertEqual(session.scalar(select(courses.c.current_revision).where(
                courses.c.id == first.course_id, courses.c.learner_id == self.owner,
            )), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(revisions).where(
                revisions.c.course_id == first.course_id, revisions.c.learner_id == self.owner,
            )), 1)
            self.assertTrue(session.scalar(select(conversations.c.course_managed).where(
                conversations.c.id == first.conversation_id, conversations.c.learner_id == self.owner,
            )))
        different = Curriculum.model_validate(outline() | {'goal': 'Different goal'})
        with self.assertRaises(AppError) as conflict:
            self.repository.publish_initial(self.owner, operation, different)
        self.assertEqual(conflict.exception.code, 'COURSE_PUBLICATION_CONFLICT')

    def test_dependency_cannot_reference_another_owners_session(self):
        operation = uuid4()
        first = self.repository.publish_initial(self.owner, operation, self.curriculum)
        second = self.repository.publish_initial(self.other, operation, self.curriculum)
        self.assertNotEqual(first.course_id, second.course_id)
        with self.db.sessions() as session:
            dependent = session.scalars(select(sessions.c.id).where(
                sessions.c.learner_id == self.owner, sessions.c.course_id == first.course_id,
            )).first()
            prerequisite = session.scalars(select(sessions.c.id).where(
                sessions.c.learner_id == self.other, sessions.c.course_id == second.course_id,
            )).first()
        with self.assertRaises(IntegrityError):
            with self.db.sessions.begin() as session:
                session.execute(dependencies.insert().values(
                    learner_id=self.owner, course_id=first.course_id, revision=1,
                    dependent_id=dependent, prerequisite_id=prerequisite, kind='mandatory',
                ))

    def test_only_one_current_attempt_and_live_execution(self):
        published = self.repository.publish_initial(self.owner, uuid4(), self.curriculum)
        scope = dict(learner_id=self.owner, course_id=published.course_id, revision=1)
        attempt_id = str(uuid4())
        with self.db.sessions.begin() as session:
            session.execute(attempts.insert().values(**scope, id=attempt_id, number=1, status='in_progress',
                                                    conversation_id=published.conversation_id))
            target = session.scalars(select(sessions.c.id).where(
                sessions.c.learner_id == self.owner, sessions.c.course_id == published.course_id,
            )).first()
            session.execute(executions.insert().values(
                **scope, id=str(uuid4()), attempt_id=attempt_id, session_id=target,
                kind='initial', status='in_progress',
            ))
        other_chat = self.repository.publish_initial(self.owner, uuid4(), self.curriculum).conversation_id
        with self.assertRaises(IntegrityError):
            with self.db.sessions.begin() as session:
                session.execute(attempts.insert().values(**scope, id=str(uuid4()), number=2, status='paused',
                                                        conversation_id=other_chat))
        with self.assertRaises(IntegrityError):
            with self.db.sessions.begin() as session:
                session.execute(executions.insert().values(
                    **scope, id=str(uuid4()), attempt_id=attempt_id, session_id=target,
                    kind='revisit', status='in_progress',
                ))

    def test_course_conversation_cannot_be_opened_or_changed_by_ordinary_chat(self):
        published = self.repository.publish_initial(self.owner, uuid4(), self.curriculum)
        chat = ChatRepository(self.db.sessions)
        conversation_id = published.conversation_id
        self.assertNotIn(conversation_id, {row['id'] for row in chat.recent(self.owner)['items']})
        reset = chat.sync(self.owner, active=conversation_id)
        self.assertNotIn(conversation_id, {row['id'] for row in reset['conversations']})
        self.assertNotIn('active', reset)
        send = SendTurn(conversation_id=conversation_id, client_turn_id=uuid4(),
                        expected_revision=1, content='Attempt an ordinary send')
        bulk = BulkChatAction(client_request_id=uuid4(), action='delete',
                              items=[{'conversation_id': conversation_id, 'expected_revision': 1}])
        calls = (
            lambda: chat.history(self.owner, conversation_id),
            lambda: chat.begin_turn(self.owner, send),
            lambda: chat.edit(self.owner, conversation_id, 1, remove=True),
            lambda: ChatManagement(chat).enqueue(self.owner, bulk),
        )
        for call in calls:
            with self.assertRaises(AppError) as error:
                call()
            self.assertEqual(error.exception.code, 'CHAT_NOT_FOUND')
