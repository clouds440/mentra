from datetime import datetime, timedelta, timezone
import os
import unittest
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import update

from app.assessments.repositories.generation import GenerationJobs
from app.assessments.repositories.postgres import AssessmentRepository
from app.assessments.repositories.tables import assessments, attempts
from app.core.exceptions import AppError
from app.courses.repositories.assessment import CourseAssessmentRequest, CourseAssessments
from app.courses.curriculum import Curriculum
from app.courses.repositories.teaching import CourseTeaching
from app.courses.repositories.progression import CourseProgression, SessionCommand, StartAttempt
from app.courses.repositories.curriculum import CourseCurriculumRepository
from app.courses.repositories.reconciliation import CourseAssessmentReconciliation
from app.learner.engine import LearnerEngine
from test_course_curriculum import outline
from testing.course_fixtures import record_final_grade
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseAssessmentTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    async def test_only_the_bound_exact_assessment_counts_and_invalidation_blocks_new_access(self):
        owner = learner_id('alice')
        learner = LearnerEngine(self.db.repository)
        jobs = GenerationJobs(AssessmentRepository(self.db.sessions))
        requests = []

        async def queue(user, intent):
            learner.get_practice_concepts(user, intent.context_id, list(map(str, intent.concept_ids)))
            requests.append(intent)
            return jobs.enqueue(user, intent)

        service = CourseAssessments(self.db.sessions, SimpleNamespace(queue_generation=queue), learner)
        progress = CourseProgression(self.db.sessions)
        data = outline() | dict(policy='linear_passing', passing_percent=80)
        data['modules'][0]['sessions'][0]['assessment'] = dict(objective_keys=['identify'], required=True)
        course = CourseCurriculumRepository(self.db.sessions).publish_initial(owner, uuid4(), Curriculum.model_validate(data))
        attempt = progress.start(owner, course.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        lessons = progress.get(owner, course.course_id)['lessons']
        active = progress.action(owner, course.course_id, attempt['attempt_id'], lessons[0]['session_id'],
                                 SessionCommand(operation_id=uuid4(), expected_version=1, action='start'))
        scope = CourseTeaching(self.db.sessions).resolve(owner, course.course_id, attempt['attempt_id'],
            CourseAssessmentRequest(execution_id=active['execution_id'], progress_version=2))
        first = await service.enqueue(scope)
        self.assertEqual((await service.enqueue(scope))['id'], first['id'])
        intent = requests[0]
        concept = str(intent.concept_ids[0])
        question = dict(id=str(uuid4()), concept_ids=[concept], validation={'state': 'valid'})
        assessment_id, unrelated_id, now = str(uuid4()), str(uuid4()), datetime.now(timezone.utc)

        def save_grade(identifier, operation):
            with self.db.sessions.begin() as db:
                db.execute(assessments.insert().values(
                    learner_id=owner, id=identifier, context_id=intent.context_id, title='Lesson quiz', purpose='verification',
                    revision=1, created_at=now, questions=[question], sources=[], operation_id=operation, fingerprint='fixture',
                ))
                db.execute(attempts.insert().values(
                    learner_id=owner, id=str(uuid4()), assessment_id=identifier, operation_id=str(uuid4()), attempt_number=1,
                    revision=1, state='graded', created_at=now, answers={}, grades=[dict(question_id=question['id'])],
                    worker_attempts=0, evidence_status='applied',
                    scoring=dict(adjusted_score=9, max_score=10, policy='self-reported-assistance-v1'),
                ))

        save_grade(unrelated_id, str(uuid4()))
        finish = SessionCommand(operation_id=uuid4(), expected_version=2, action='complete')
        with self.assertRaises(AppError):
            progress.action(owner, course.course_id, attempt['attempt_id'], lessons[0]['session_id'], finish)
        save_grade(assessment_id, str(intent.client_request_id))
        self.assertEqual(progress.action(owner, course.course_id, attempt['attempt_id'], lessons[0]['session_id'], finish)['status'], 'completed')
        clock = [datetime.now(timezone.utc)]
        reconciliation = CourseAssessmentReconciliation(self.db.sessions, clock=lambda: clock[0])
        self.assertTrue(reconciliation.run_once())
        self.assertEqual(progress.get(owner, course.course_id)['lessons'][0]['assessment_qualification'], 'qualified')
        self.assertFalse(reconciliation.run_once())
        progress.action(owner, course.course_id, attempt['attempt_id'], lessons[1]['session_id'],
                        SessionCommand(operation_id=uuid4(), expected_version=3, action='start'))
        with self.db.sessions.begin() as db:
            db.execute(update(assessments).where(assessments.c.id == assessment_id).values(
                questions=[question | {'validation': {'state': 'invalidated'}}],
            ))
        record_final_grade(self.db, owner, course.course_id, attempt['attempt_id'], lessons[1]['session_id'])
        progress.action(owner, course.course_id, attempt['attempt_id'], lessons[1]['session_id'],
                        SessionCommand(operation_id=uuid4(), expected_version=4, action='complete'))
        with self.assertRaisesRegex(AppError, 'prerequisite assessment needs review'):
            progress.action(owner, course.course_id, attempt['attempt_id'], lessons[2]['session_id'],
                            SessionCommand(operation_id=uuid4(), expected_version=5, action='start'))
        clock[0] += timedelta(seconds=45)
        self.assertTrue(reconciliation.run_once())
        lesson = progress.get(owner, course.course_id)['lessons'][0]
        self.assertEqual(lesson['status'], 'completed')
        self.assertEqual(lesson['assessment_qualification'], 'review')
        with self.db.sessions.begin() as db:
            db.execute(update(assessments).where(assessments.c.id == assessment_id).values(questions=[question]))
        clock[0] += timedelta(seconds=45)
        self.assertTrue(reconciliation.run_once())
        self.assertEqual(progress.get(owner, course.course_id)['lessons'][0]['assessment_qualification'], 'qualified')
        self.assertEqual(progress.action(
            owner, course.course_id, attempt['attempt_id'], lessons[2]['session_id'],
            SessionCommand(operation_id=uuid4(), expected_version=5, action='start'),
        )['status'], 'studying')
