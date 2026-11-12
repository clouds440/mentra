from datetime import date, datetime, timezone
import os
import unittest
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.courses.curriculum import Curriculum
from app.courses.repositories.progression import CourseProgression, SessionCommand, StartAttempt
from app.courses.repositories.curriculum import CourseCurriculumRepository
from app.courses.repositories.scheduling import CourseScheduleSettings, CourseScheduling, PlanLesson, phase_time
from app.notifications.factory import create_notifications
from test_course_curriculum import outline
from testing.identities import learner_id
from testing.postgres import PostgresSandbox


class CourseTimeTests(unittest.TestCase):
    def test_skipped_civil_date_moves_to_first_real_instant(self):
        self.assertEqual(phase_time(date(2011, 12, 30), 'due', ZoneInfo('Pacific/Apia')),
                         datetime(2011, 12, 30, 10, tzinfo=timezone.utc))


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseSchedulingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = PostgresSandbox()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_due_digest_and_missed_followups_respect_course_toggle(self):
        clock = [datetime(2026, 11, 13, 8, tzinfo=timezone.utc)]
        owner = learner_id('alice')
        notifications = create_notifications(self.db.sessions)
        schedule = CourseScheduling(self.db.sessions, notifications, clock=lambda: clock[0])
        progress = CourseProgression(self.db.sessions, clock=lambda: clock[0])
        course = CourseCurriculumRepository(self.db.sessions).publish_initial(owner, uuid4(), Curriculum.model_validate(outline()))
        attempt = progress.start(owner, course.course_id, StartAttempt(operation_id=uuid4(), revision=1))
        lessons = progress.get(owner, course.course_id)['lessons']
        for index in range(2):
            schedule.plan(owner, course.course_id, attempt['attempt_id'], lessons[index]['session_id'],
                          PlanLesson(due_on=date(2026, 11, 13), expected_version=1+index))
        clock[0] = datetime(2026, 11, 13, 9, tzinfo=timezone.utc)
        self.assertTrue(schedule.run_once())
        self.assertFalse(schedule.run_once())
        inbox = notifications.inbox(owner)['items']
        self.assertEqual([item['kind'] for item in inbox], ['course_due'])
        self.assertIn('Identify medial', inbox[0]['body'])
        self.assertEqual(inbox[0]['target_id'], course.course_id)
        clock[0] = datetime(2026, 11, 14, 9, tzinfo=timezone.utc)
        self.assertTrue(schedule.run_once())  # Date closure.
        self.assertTrue(schedule.run_once())  # First follow-up.
        self.assertFalse(schedule.run_once())
        self.assertEqual([item['kind'] for item in notifications.inbox(owner)['items']], ['course_missed', 'course_due'])
        schedule.set_settings(owner, course.course_id, CourseScheduleSettings(
            timezone='UTC', reminders=False, expected_revision=0,
        ))
        clock[0] = datetime(2026, 11, 16, 9, tzinfo=timezone.utc)
        self.assertTrue(schedule.run_once())
        self.assertEqual(len(notifications.inbox(owner)['items']), 2)
        self.assertEqual([event['kind'] for event in progress.get(owner, course.course_id)['activity']], ['missed', 'missed'])
        progress.action(owner, course.course_id, attempt['attempt_id'], lessons[0]['session_id'],
                        SessionCommand(operation_id=uuid4(), expected_version=3, action='skip'))
        closed = progress.get(owner, course.course_id)['lessons'][0]
        self.assertIsNone(closed['due_on'])
        self.assertEqual(closed['missed_count'], 1)
        self.assertEqual(closed['status'], 'skipped')

    def test_missed_lessons_send_three_daily_followups_and_skips_receive_none(self):
        clock = [datetime(2026, 11, 13, 8, tzinfo=timezone.utc)]
        owner = learner_id('bob')
        notifications = create_notifications(self.db.sessions)
        scheduling = CourseScheduling(self.db.sessions, notifications, clock=lambda: clock[0])
        progress = CourseProgression(self.db.sessions, clock=lambda: clock[0])
        course = CourseCurriculumRepository(self.db.sessions).publish_initial(owner, uuid4(), Curriculum.model_validate(outline()))
        attempt = progress.start(owner, course.course_id, StartAttempt(operation_id=uuid4(), revision=1))['attempt_id']
        lessons = progress.get(owner, course.course_id)['lessons']
        for index, lesson in enumerate(lessons[:2], 1):
            scheduling.plan(owner, course.course_id, attempt, lesson['session_id'],
                            PlanLesson(due_on=date(2026, 11, 13), expected_version=index))
        progress.action(owner, course.course_id, attempt, lessons[1]['session_id'],
                        SessionCommand(operation_id=uuid4(), expected_version=3, action='skip'))
        for day in range(13, 18):
            clock[0] = datetime(2026, 11, day, 9, tzinfo=timezone.utc)
            for _ in range(20):
                if not scheduling.run_once():
                    break
            reminders = [item for item in notifications.inbox(owner)['items'] if item['kind'] == 'course_missed']
            self.assertEqual(len(reminders), min(day-13, 3))
            self.assertTrue(all(lessons[0]['title'] in row['body'] and lessons[1]['title'] not in row['body'] for row in reminders))
