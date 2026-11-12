import os
import unittest
from uuid import uuid4
from unittest.mock import patch

from app.core.config import settings
from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.progression import CourseGuidance, CourseProgression, LessonGuidance, SessionCommand, StartAttempt
from app.courses.repositories.curriculum import CourseCurriculumRepository
from app.courses.repositories.reading import CourseReader
from app.courses.repositories.teaching import CourseTeaching
from test_course_curriculum import outline
from testing.course_fixtures import record_final_grade
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseProgressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.progress = CourseProgression(self.db.sessions)
        self.owner = learner_id('alice')

    def start(self, data):
        publication = CourseCurriculumRepository(self.db.sessions).publish_initial(
            self.owner, uuid4(), Curriculum.model_validate(data),
        )
        self.course_id = publication.course_id
        command = StartAttempt(operation_id=uuid4(), revision=1)
        result = self.progress.start(self.owner, self.course_id, command)
        self.assertEqual(result, self.progress.start(self.owner, self.course_id, command))
        self.attempt_id = result['attempt_id']
        return self.progress.get(self.owner, self.course_id)['lessons']

    def change(self, index, lessons, action, version, operation_id=None):
        return self.progress.action(self.owner, self.course_id, self.attempt_id, lessons[index]['session_id'],
                                    SessionCommand(operation_id=operation_id or uuid4(), action=action,
                                                   expected_version=version))

    def test_prerequisite_skip_completion_and_attempt_history(self):
        lessons = self.start(outline())
        with self.assertRaises(AppError) as blocked:
            self.change(1, lessons, 'start', 1)
        self.assertEqual(blocked.exception.code, 'COURSE_PREREQUISITE_REQUIRED')
        self.change(0, lessons, 'skip', 1)
        self.change(1, lessons, 'start', 2)
        with self.assertRaises(AppError):
            self.change(2, lessons, 'start', 2)
        record_final_grade(self.db, self.owner, self.course_id, self.attempt_id, lessons[1]['session_id'])
        operation = uuid4()
        completed = self.change(1, lessons, 'complete', 3, operation)
        self.assertEqual(self.change(1, lessons, 'complete', 3, operation), completed)
        self.change(2, lessons, 'start', 4)
        record_final_grade(self.db, self.owner, self.course_id, self.attempt_id, lessons[2]['session_id'])
        self.assertEqual(self.change(2, lessons, 'complete', 5)['attempt_status'], 'completed')
        previous = self.attempt_id
        repeated = self.progress.start(self.owner, self.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        teaching = CourseTeaching(self.db.sessions)
        self.assertNotEqual(teaching.resolve(self.owner, self.course_id, previous).conversation_id,
                            teaching.resolve(self.owner, self.course_id, repeated['attempt_id']).conversation_id)
        progress = self.progress.get(self.owner, self.course_id, previous)
        self.assertEqual([lesson['status'] for lesson in progress['lessons']], ['skipped', 'completed', 'completed'])
        self.assertEqual(len(progress['history']), 2)
        with self.assertRaises(AppError):
            self.progress.get(learner_id('bob'), self.course_id)
        reader = CourseReader(self.db.sessions)
        context = reader.reference_context(self.owner, [self.course_id])
        self.assertEqual(context[0]['outline'][0]['lesson'], lessons[0]['title'])
        self.assertEqual(context[0]['progress']['completed'], 0)
        self.assertEqual(context[0]['progress']['total'], 3)
        self.assertEqual(reader.reference_context(learner_id('bob'), [self.course_id]), [])

    def test_guidance_updates_active_lesson_without_replacing_progress_or_execution(self):
        lessons = self.start(outline())
        execution = self.change(0, lessons, 'start', 1)
        lesson = lessons[0]['session_id']
        command = LessonGuidance(operation_id=uuid4(), expected_version=2, guidance='more_guidance')
        result = self.progress.set_guidance(self.owner, self.course_id, self.attempt_id, lesson, command)
        self.assertEqual(self.progress.set_guidance(self.owner, self.course_id, self.attempt_id, lesson, command), result)
        with self.assertRaises(AppError):
            self.progress.set_guidance(self.owner, self.course_id, self.attempt_id, lesson,
                                       LessonGuidance(operation_id=uuid4(), expected_version=2, guidance='more_challenge'))
        view = self.progress.get(self.owner, self.course_id, include_stats=True)
        self.assertEqual(view['execution']['id'], execution['execution_id'])
        self.assertEqual([item['guidance'] for item in view['lessons']], ['more_guidance', 'balanced', 'balanced'])
        self.assertEqual(view['stats']['days_since_start'], 0)
        self.assertIsNone(view['stats']['test_accuracy'])
        self.assertEqual(view['lessons'][0]['status'], 'studying')
        with self.assertRaisesRegex(AppError, 'final assessment'):
            self.change(0, lessons, 'complete', 3)
        record_final_grade(self.db, self.owner, self.course_id, self.attempt_id, lesson)
        self.change(0, lessons, 'complete', 3)
        self.assertEqual(self.progress.get(self.owner, self.course_id, include_stats=True)['stats']['sessions_logged'], 1)

    def test_required_assessment_never_treats_study_as_pass(self):
        data = outline()
        data['policy'] = 'linear_passing'
        data['passing_percent'] = 70
        data['modules'][0]['sessions'][0]['assessment'] = {'objective_keys': ['identify'], 'required': True}
        lessons = self.start(data)
        self.change(0, lessons, 'start', 1)
        with self.assertRaises(AppError) as blocked:
            self.change(0, lessons, 'complete', 2)
        self.assertEqual(blocked.exception.code, 'COURSE_ASSESSMENT_REQUIRED')
        self.change(0, lessons, 'skip', 2)
        with self.assertRaises(AppError) as blocked:
            self.change(1, lessons, 'start', 3)
        self.assertEqual(blocked.exception.code, 'COURSE_PREREQUISITE_REQUIRED')

    def test_course_default_applies_at_lesson_start_and_manual_choice_wins(self):
        lessons = self.start(outline())
        command = CourseGuidance(operation_id=uuid4(), expected_version=1, guidance='more_challenge')
        result = self.progress.set_course_guidance(self.owner, self.course_id, command)
        self.assertEqual(result, self.progress.set_course_guidance(self.owner, self.course_id, command))
        execution = self.change(0, lessons, 'start', 1)
        self.assertEqual(self.progress.get(self.owner, self.course_id)['lessons'][0]['guidance'], 'more_challenge')
        manual = LessonGuidance(operation_id=uuid4(), expected_version=2, guidance='more_guidance')
        self.progress.set_guidance(self.owner, self.course_id, self.attempt_id, lessons[0]['session_id'], manual)
        view = self.progress.get(self.owner, self.course_id)
        self.assertEqual(view['lessons'][0]['guidance'], 'more_guidance')
        self.assertEqual(view['lessons'][0]['guidance_source'], 'manual')
        self.assertEqual(view['execution']['id'], execution['execution_id'])

    def test_opted_in_guidance_requires_two_distinct_independent_prerequisite_grades(self):
        for assistance, expected in (('independent', 'adaptive'), ('assisted', 'default')):
            with self.subTest(assistance=assistance), patch.object(settings, 'courses_adaptive_guidance_enabled', True):
                lessons = self.start(outline())
                self.progress.set_course_guidance(self.owner, self.course_id, CourseGuidance(
                    operation_id=uuid4(), expected_version=1, guidance='balanced', adaptive=True,
                ))
                for index, kind in enumerate(('independent', assistance)):
                    self.change(index, lessons, 'start', index * 2 + 1)
                    active = self.progress.get(self.owner, self.course_id)['lessons'][index]
                    self.assertEqual(active['guidance_source'], 'default')
                    record_final_grade(self.db, self.owner, self.course_id, self.attempt_id, active['session_id'],
                                       earned=4, assistance=kind)
                    self.change(index, lessons, 'complete', index * 2 + 2)
                self.change(2, lessons, 'start', 5)
                active = self.progress.get(self.owner, self.course_id)['lessons'][2]
                self.assertEqual(active['guidance_source'], expected)
                self.assertEqual(active['guidance'], 'more_guidance' if expected == 'adaptive' else 'balanced')
