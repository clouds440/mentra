import os
import unittest
from uuid import uuid4

from app.chat.repositories.postgres import ChatRepository
from app.chat.schemas import SendTurn
from app.chat.service import ConversationService
from app.chat.repositories.tables import summary_jobs
from sqlalchemy import select
from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.teaching import CourseSend, CourseTeaching, course_mode, validated_observations
from app.courses.repositories.progression import CourseProgression, SessionCommand, StartAttempt
from app.courses.repositories.curriculum import CourseCurriculumRepository
from test_course_curriculum import outline
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseModeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    async def test_teaching_uses_durable_scoped_chat_and_records_presentation(self):
        owner = learner_id('alice')
        progression = CourseProgression(self.db.sessions)
        teaching = CourseTeaching(self.db.sessions)
        chat = ChatRepository(self.db.sessions)
        service = ConversationService(chat)
        self.addAsyncCleanup(service.close)
        published = CourseCurriculumRepository(self.db.sessions).publish_initial(
            owner, uuid4(), Curriculum.model_validate(outline()),
        )
        attempt = progression.start(owner, published.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        attempt_id = attempt['attempt_id']
        lesson = progression.get(owner, published.course_id)['lessons'][0]['session_id']
        started = progression.action(owner, published.course_id, attempt_id, lesson, SessionCommand(
            operation_id=uuid4(), expected_version=1, action='start',
        ))
        command = CourseSend(client_turn_id=uuid4(), execution_id=started['execution_id'],
                             progress_version=started['version'], conversation_revision=1,
                             content='Teach me the first lesson.')
        scope = teaching.resolve(owner, published.course_id, attempt_id, command)
        capsule = teaching.capsule(scope)
        turn = SendTurn(conversation_id=scope.conversation_id, client_turn_id=command.client_turn_id,
                        expected_revision=command.conversation_revision, content=command.content)

        async def teach(messages, _, history_scope):
            self.assertEqual(history_scope['course_attempt_id'], attempt_id)
            self.assertEqual(messages[-1][1], 'Teach me the first lesson.')
            text = 'Start by recognizing the isolated form of each letter.'
            observations = validated_observations(capsule, [
                dict(objective='o1', kind='presented', quote='the isolated form of each letter'),
                dict(objective='o1', kind='practiced', quote='a phrase absent from the student message'),
            ], messages[-1][1], text)
            return dict(role='assistant', content=text, _course_observations=observations)

        with self.assertRaises(AppError):
            chat.begin_turn(owner, turn)
        with course_mode(scope):
            result = await service.send(owner, turn, teach, with_scope=True)
            self.assertEqual(result['turn']['state'], 'SUCCEEDED')
            self.assertEqual([message['role'] for message in result['items']], ['user', 'assistant'])
        self.assertEqual(progression.get(owner, published.course_id)['activity'][0]['kind'], 'presented')
        self.assertEqual(progression.get(owner, published.course_id)['lessons'][0]['status'], 'studying')
        coverage = progression.get(owner, published.course_id)['lessons'][0]
        self.assertEqual(coverage['presented_objectives'], 1)
        self.assertNotIn('practiced_objectives', coverage)
        with self.db.sessions() as db:
            self.assertTrue(db.scalar(select(summary_jobs.c.conversation_id).where(
                summary_jobs.c.conversation_id == scope.conversation_id,
            )))
        with self.assertRaises(AppError):
            teaching.resolve(learner_id('bob'), published.course_id, attempt_id)
