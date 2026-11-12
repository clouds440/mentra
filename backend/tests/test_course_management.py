import os
import unittest
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from app.assessments.repositories.tables import assessments, attempts, chat_drafts
from app.chat.repositories.postgres import ChatRepository
from app.chat.repositories.tables import conversations, turns
from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.lifecycle import CourseLifecycle, CourseLifecycleCommand
from app.courses.repositories.progression import CourseProgression, SessionCommand, StartAttempt
from app.courses.repositories.reading import CourseReader
from app.courses.repositories.curriculum import CourseCurriculumRepository
from app.courses.repositories.revision import CourseRevisions, ObjectiveEdit, ReviseLesson, ReviseModule, RevisePolicy
from app.courses.repositories.scheduling import CourseScheduleSettings, CourseScheduling, PlanLesson
from app.courses.repositories.tables import executions
from app.learner.activity_stats import LearningStatsReader
from app.notifications.factory import create_notifications
from test_course_curriculum import outline
from testing.course_fixtures import record_final_grade
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.owner = learner_id('alice')
        self.course = CourseCurriculumRepository(self.db.sessions).publish_initial(
            self.owner, uuid4(), Curriculum.model_validate(outline()),
        )
        self.reader = CourseReader(self.db.sessions)
        self.progress = CourseProgression(self.db.sessions)

    def test_self_directed_stats_exclude_course_activity_and_other_learners(self):
        owner, course = self.owner, self.course.course_id
        attempt = self.progress.start(owner, course, StartAttempt(operation_id=uuid4(), revision=1))
        lesson = self.reader.page(owner, course)['sessions'][0]['id']
        self.progress.action(owner, course, attempt['attempt_id'], lesson,
                             SessionCommand(operation_id=uuid4(), expected_version=1, action='start'))
        record_final_grade(self.db, owner, course, attempt['attempt_id'], lesson)
        stamp = datetime.now(timezone.utc)
        other = learner_id('bob')
        with self.db.sessions.begin() as db:
            for learner, conversation in ((owner, str(uuid4())), (other, str(uuid4()))):
                db.execute(conversations.insert().values(
                    learner_id=learner, id=conversation, title='Chat', revision=1, message_count=0,
                    created_at=stamp, updated_at=stamp, selection={},
                ))
                for sequence, state in enumerate(('SUCCEEDED', 'FAILED'), start=1):
                    db.execute(turns.insert().values(
                        learner_id=learner, id=str(uuid4()), conversation_id=conversation,
                        request_hash='test', user_sequence=sequence, state=state, attempt=1,
                        selection={}, created_at=stamp,
                    ))
            db.execute(turns.insert().values(
                learner_id=owner, id=str(uuid4()), conversation_id=self.course.conversation_id,
                request_hash='test', user_sequence=1, state='SUCCEEDED', attempt=1,
                selection={}, created_at=stamp,
            ))
            context = db.scalar(select(assessments.c.context_id).where(assessments.c.learner_id == owner))
            for label, earned in (('Standalone', 6), ('Course practice', 10)):
                identifier, operation = str(uuid4()), str(uuid4())
                db.execute(assessments.insert().values(
                    learner_id=owner, id=identifier, operation_id=operation, context_id=context,
                    title=label, purpose='practice', revision=1, fingerprint=label,
                    created_at=stamp, questions=[], sources=[],
                ))
                db.execute(attempts.insert().values(
                    learner_id=owner, id=str(uuid4()), operation_id=str(uuid4()), assessment_id=identifier,
                    attempt_number=1, revision=1, state='graded', created_at=stamp, answers={},
                    worker_attempts=0, evidence_status='none', scoring=dict(adjusted_score=earned, max_score=10),
                ))
                if label == 'Course practice':
                    db.execute(chat_drafts.insert().values(
                        learner_id=owner, id=str(uuid4()), conversation_id=self.course.conversation_id,
                        assessment_id=identifier, operation_id=operation, payload={}, created_at=stamp,
                    ))

        stats = LearningStatsReader(self.db.sessions)
        self.assertEqual(stats.self_directed(owner), dict(
            chats=1, completed_replies=1, chat_days=1, tests_graded=1, test_accuracy=60.0,
        ))
        self.assertEqual(stats.self_directed(other), dict(
            chats=1, completed_replies=1, chat_days=1, tests_graded=0, test_accuracy=None,
        ))
        with self.db.sessions() as db:
            course_stats = self.reader.study_summary(db, owner, course_id=course)
            attempt_stats = self.reader.study_summary(db, owner, course_id=course, attempt_id=attempt['attempt_id'])
        self.assertEqual(course_stats['tests_graded'], 1)
        self.assertEqual(course_stats['test_accuracy'], 90.0)
        self.assertEqual(attempt_stats['lesson_scores'], {lesson: 90.0})
        self.assertEqual(attempt_stats['test_accuracy'], course_stats['test_accuracy'])

    def test_revision_requires_confirmation_and_preserves_running_attempt(self):
        self.progress.start(self.owner, self.course.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        original = self.reader.page(self.owner, self.course.course_id)['sessions'][0]
        service = CourseRevisions(self.db.sessions)
        edit = ReviseLesson(operation_id=uuid4(), revision=1, title='Read isolated letters', effort_minutes=15)
        preview = service.preview(self.owner, self.course.course_id, original['id'], edit)
        with self.assertRaises(AppError):
            service.apply(self.owner, self.course.course_id, original['id'], edit)
        confirmed = edit.model_copy(update={'confirm': preview['digest']})
        applied = service.apply(self.owner, self.course.course_id, original['id'], confirmed)
        self.assertEqual(applied['revision'], 2)
        self.assertEqual(service.apply(self.owner, self.course.course_id, original['id'], confirmed)['revision'], 2)
        updated = self.reader.page(self.owner, self.course.course_id)['sessions'][0]
        self.assertEqual(updated['id'], original['id'])
        self.assertEqual(updated['title'], 'Read isolated letters')
        self.assertEqual(self.progress.get(self.owner, self.course.course_id)['lessons'][0]['title'], original['title'])

    def test_revision_changes_objective_identity_and_keeps_the_prior_attempt(self):
        owner, course = self.owner, self.course.course_id
        started = self.progress.start(owner, course, StartAttempt(operation_id=uuid4(), revision=1))
        original = self.reader.page(owner, course)['sessions'][0]
        objective = original['objectives'][0]
        service = CourseRevisions(self.db.sessions)
        command = ReviseLesson(operation_id=uuid4(), revision=1, objectives=(
            ObjectiveEdit(key=objective['id'], outcome='Identify three letters in isolation'),
        ))
        preview = service.preview(owner, course, original['id'], command)
        confirmed = command.model_copy(update={'confirm': preview['digest']})
        self.assertEqual(service.apply(owner, course, original['id'], confirmed)['revision'], 2)
        changed = self.reader.page(owner, course)['sessions'][0]['objectives'][0]
        self.assertEqual(changed['outcome'], 'Identify three letters in isolation')
        self.assertNotEqual(changed['id'], objective['id'])
        self.assertEqual(self.progress.get(owner, course, started['attempt_id'])['attempt']['revision'], 1)

    def test_module_reorder_preserves_dependencies_and_allows_a_rename(self):
        data = outline()
        second = data['modules'][0]['sessions'].pop(1)
        data['modules'].append(dict(key='connected', title='Connected letters', sessions=[second]))
        course = CourseCurriculumRepository(self.db.sessions).publish_initial(
            self.owner, uuid4(), Curriculum.model_validate(data),
        ).course_id
        module = self.reader.page(self.owner, course)['sessions'][-1]['module_id']
        service = CourseRevisions(self.db.sessions)
        command = ReviseModule(operation_id=uuid4(), revision=1, title='Reading connected forms')
        with self.assertRaisesRegex(AppError, 'prerequisite'):
            service.preview(self.owner, course, module, command.model_copy(update={'move': 'earlier'}))
        preview = service.preview(self.owner, course, module, command)
        service.apply(self.owner, course, module, command.model_copy(update={'confirm': preview['digest']}))
        self.assertEqual(self.reader.page(self.owner, course)['sessions'][-1]['module_title'], 'Reading connected forms')

    def test_rebind_fences_stale_schedule_and_preserves_existing_work(self):
        owner, course = self.owner, self.course.course_id
        attempt = self.progress.start(owner, course, StartAttempt(operation_id=uuid4(), revision=1))
        identifier = attempt['attempt_id']
        first, upcoming, _ = self.reader.page(owner, course)['sessions']
        service = CourseRevisions(self.db.sessions)
        edit = ReviseLesson(operation_id=uuid4(), revision=1, title='Read medial letters', apply_to_current=True)
        active = self.progress.action(owner, course, identifier, first['id'],
                                      SessionCommand(operation_id=uuid4(), expected_version=1, action='start'))
        with self.assertRaisesRegex(AppError, 'Finish the active lesson'):
            service.preview(owner, course, upcoming['id'], edit)
        record_final_grade(self.db, owner, course, identifier, first['id'])
        self.progress.action(owner, course, identifier, first['id'],
                             SessionCommand(operation_id=uuid4(), expected_version=2, action='complete'))
        with self.assertRaisesRegex(AppError, 'already been started or resolved'):
            service.preview(owner, course, first['id'], edit)
        schedules = CourseScheduling(self.db.sessions, create_notifications(self.db.sessions))
        due = date.today() + timedelta(days=2)
        schedules.plan(owner, course, identifier, upcoming['id'], PlanLesson(due_on=due, expected_version=3))
        preview = service.preview(owner, course, upcoming['id'], edit)
        stale = edit.model_copy(update={'confirm': preview['digest']})
        schedules.set_settings(owner, course, CourseScheduleSettings(timezone='UTC', reminders=False, expected_revision=0))
        with self.assertRaisesRegex(AppError, 'Review the current change'):
            service.apply(owner, course, upcoming['id'], stale)
        preview = service.preview(owner, course, upcoming['id'], edit)
        confirm = edit.model_copy(update={'confirm': preview['digest']})
        applied = service.apply(owner, course, upcoming['id'], confirm)
        self.assertEqual(service.apply(owner, course, upcoming['id'], confirm), applied)
        progress = self.progress.get(owner, course, identifier)
        self.assertEqual(progress['attempt']['revision'], 2)
        self.assertEqual(progress['attempt']['progress_version'], 5)
        self.assertEqual(progress['lessons'][0]['status'], 'completed')
        self.assertEqual(progress['lessons'][1]['title'], 'Read medial letters')
        self.assertEqual(progress['lessons'][1]['due_on'], due)
        self.assertEqual(progress['activity'][0]['kind'], 'outline_updated')
        with self.db.sessions() as db:
            revision = db.scalar(select(executions.c.revision).filter_by(learner_id=owner, id=active['execution_id']))
        self.assertEqual(revision, 1)

    def test_future_reorder_and_policy_preserve_pinned_progress(self):
        owner, course = self.owner, self.course.course_id
        original = self.reader.page(owner, course)['sessions']
        first, middle, last = original
        self.progress.start(owner, course, StartAttempt(operation_id=uuid4(), revision=1))
        service = CourseRevisions(self.db.sessions)
        conflict = ReviseLesson(operation_id=uuid4(), revision=1, move='later')
        with self.assertRaisesRegex(AppError, 'prerequisite after'):
            service.preview(owner, course, first['id'], conflict)
        move = ReviseLesson(operation_id=uuid4(), revision=1, move='earlier')
        preview = service.preview(owner, course, last['id'], move)
        self.assertEqual(preview['adjacent_lesson'], middle['title'])
        moved = service.apply(owner, course, last['id'], move.model_copy(update={'confirm': preview['digest']}))
        self.assertEqual(moved['revision'], 2)
        self.assertEqual([item['id'] for item in self.reader.page(owner, course)['sessions']],
                         [first['id'], last['id'], middle['id']])
        passing = RevisePolicy(operation_id=uuid4(), revision=2, policy='linear_passing', passing_percent=80.0)
        with self.assertRaisesRegex(AppError, 'required assessment'):
            service.preview(owner, course, None, passing)
        policy = RevisePolicy(operation_id=uuid4(), revision=2, policy='nonlinear')
        preview = service.preview(owner, course, None, policy)
        confirmed = policy.model_copy(update={'confirm': preview['digest']})
        self.assertEqual(service.apply(owner, course, None, confirmed)['revision'], 3)
        self.assertEqual(service.apply(owner, course, None, confirmed)['revision'], 3)
        progress = self.progress.get(owner, course)
        self.assertEqual(progress['course']['policy'], 'nonlinear')
        self.assertEqual(progress['attempt']['policy'], 'linear')
        self.assertEqual([item['session_id'] for item in progress['lessons']], [item['id'] for item in original])

    def test_confirmed_waiver_is_opt_in_and_separate_from_study(self):
        owner, course = self.owner, self.course.course_id
        service = CourseRevisions(self.db.sessions)
        change = RevisePolicy(operation_id=uuid4(), revision=1, policy='nonlinear', allow_waivers=True)
        preview = service.preview(owner, course, None, change)
        service.apply(owner, course, None, change.model_copy(update={'confirm': preview['digest']}))
        attempt = self.progress.start(owner, course, StartAttempt(operation_id=uuid4(), revision=2))
        identifier = attempt['attempt_id']
        first, second, _ = self.progress.get(owner, course)['lessons']
        def action(lesson, command, version, reason=None):
            return self.progress.action(owner, course, identifier, lesson, SessionCommand(
                operation_id=uuid4(), expected_version=version, action=command, reason=reason,
            ))
        with self.assertRaisesRegex(AppError, 'cannot be waived'):
            action(first['session_id'], 'waive', 1, 'Known material')
        action(first['session_id'], 'skip', 1)
        with self.assertRaisesRegex(AppError, 'prerequisite lessons'):
            action(second['session_id'], 'start', 2)
        with self.assertRaisesRegex(AppError, 'Enter a reason'):
            action(first['session_id'], 'waive', 2)
        self.assertEqual(action(first['session_id'], 'waive', 2, 'Already covered in class')['status'], 'waived')
        view = self.progress.get(owner, course)
        self.assertEqual(view['activity'][0]['kind'], 'waived')
        self.assertEqual(view['activity'][0]['reason'], 'Already covered in class')
        self.assertFalse(view['lessons'][0].get('practiced_objectives'))
        self.assertEqual(action(second['session_id'], 'start', 3)['status'], 'studying')

    def test_archive_filters_then_confirmed_delete_removes_course(self):
        service = CourseLifecycle(self.db.sessions, ChatRepository(self.db.sessions), create_notifications(self.db.sessions))
        service.change(self.owner, self.course.course_id, CourseLifecycleCommand(action='archive', expected_version=1))
        self.assertNotIn(self.course.course_id, {item['id'] for item in self.reader.list(self.owner)['items']})
        self.assertIn(self.course.course_id, {item['id'] for item in self.reader.list(self.owner, archived=True)['items']})
        with self.assertRaises(AppError):
            self.progress.start(self.owner, self.course.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        with self.assertRaises(AppError):
            service.change(self.owner, self.course.course_id, CourseLifecycleCommand(
                action='delete', expected_version=2, confirmation='Wrong title',
            ))
        service.change(self.owner, self.course.course_id, CourseLifecycleCommand(
            action='delete', expected_version=2, confirmation=outline()['title'],
        ))
        with self.assertRaises(AppError):
            self.reader.page(self.owner, self.course.course_id)
