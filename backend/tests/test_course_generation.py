from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from langchain_core.messages import AIMessage
from app.langchain.llm import MentraLLM

from app.core.config import settings
from app.core.exceptions import AppError
from app.courses.quality import OutlineReview
from app.courses.repositories.generation import CourseBrief, CourseGeneration, GenerateCourse, GeneratedCourse, PublishCourse, ReplacementTarget
from app.courses.repositories.progression import CourseProgression, SessionCommand, StartAttempt
from app.courses.repositories.reading import CourseReader
from app.courses.worker import CourseWorker, ModuleBatch, OutlinePlan
from app.files.tables import assets
from app.rag.repositories.tables import chunks, documents, generations, versions
from test_course_curriculum import outline
from testing.identities import learner_id
from testing.course_fixtures import record_final_grade
from testing.postgres import PostgresSandbox


class FixtureModel:
    def __init__(self, *, stop_on_batch=False):
        self.phases = []
        self.stop_on_batch = stop_on_batch

    async def ainvoke(self, source, payload, *, output_schema):
        self.phases.append(payload['phase'])
        if output_schema is GeneratedCourse:
            return GeneratedCourse.model_validate(dict(curriculum=outline()))
        if output_schema is OutlinePlan:
            return OutlinePlan.model_validate(dict(title='Arabic alphabet', modules=[
                dict(title=f'Section {number}', focus='Letter forms', lesson_count=3)
                for number in range(3)
            ]))
        assert output_schema is ModuleBatch
        if self.stop_on_batch and self.phases.count('one module') == 2:
            raise TimeoutError()
        data = outline()
        return ModuleBatch.model_validate(dict(sessions=data['modules'][0]['sessions'], dependencies=data['dependencies']))


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'Requires dedicated database')
class CourseGenerationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = PostgresSandbox()
        self.addCleanup(self.db.close)
        self.service = CourseGeneration(self.db.sessions)
        self.owner = learner_id('alice')
        self.other = learner_id('bob')

    def enqueue(self, **brief):
        command = GenerateCourse(operation_id=uuid4(), brief=CourseBrief(
            goal='Recognize letters in connected words.', **brief,
        ))
        self.service.enqueue(self.owner, command)
        return command

    async def test_generate_review_publish_and_read_paged_outline(self):
        command = self.enqueue(session_count=3)
        identifier = str(command.operation_id)
        self.assertEqual(self.service.enqueue(self.owner, command)['state'], 'queued')
        self.assertTrue(await CourseWorker(self.service, FixtureModel()).run_once())
        draft = self.service.get(self.owner, identifier)
        self.assertEqual(draft['state'], 'review')
        with self.assertRaises(AppError):
            self.service.get(self.other, identifier)
        with self.assertRaises(AppError):
            self.service.publish(self.owner, identifier, PublishCourse(digest='0' * 64))
        confirm = PublishCourse(digest=draft['digest'])
        result = self.service.publish(self.owner, identifier, confirm)
        self.assertEqual(result, self.service.publish(self.owner, identifier, confirm))
        reader = CourseReader(self.db.sessions)
        page = reader.page(self.owner, result['course_id'], limit=2)
        self.assertEqual(len(page['sessions']), 2)
        after = tuple(int(part) for part in page['next_cursor'].split(':'))
        following = reader.page(self.owner, result['course_id'], after=after)
        self.assertEqual([lesson['title'] for lesson in following['sessions']], ['Explain when joining stops'])
        self.assertEqual(len(reader.page(self.owner, result['course_id'], query='medial')['sessions']), 1)
        with self.assertRaises(AppError):
            reader.page(self.other, result['course_id'])
        duplicate = self.service.enqueue(self.owner, GenerateCourse(
            operation_id=uuid4(), brief=command.brief,
        ))
        self.assertEqual(duplicate['state'], 'duplicate')
        self.assertEqual(duplicate['duplicate_course']['id'], result['course_id'])

    async def test_replacement_publishes_a_new_snapshot_without_rebinding_work(self):
        original = self.enqueue(session_count=3)
        worker = CourseWorker(self.service, FixtureModel())
        await worker.run_once()
        job = self.service.get(self.owner, str(original.operation_id))
        course = self.service.publish(self.owner, job['id'], PublishCourse(digest=job['digest']))['course_id']
        reader = CourseReader(self.db.sessions)
        options = reader.replacement_options(self.owner, course)
        self.assertEqual(options['session_count'], 3)
        self.assertEqual(options['document_ids'], [])
        progression = CourseProgression(self.db.sessions)
        attempt = progression.start(self.owner, course, StartAttempt(operation_id=uuid4(), revision=1))['attempt_id']
        lesson = reader.page(self.owner, course)['sessions'][0]['id']
        progression.action(self.owner, course, attempt, lesson, SessionCommand(
            operation_id=uuid4(), expected_version=1, action='start',
        ))
        record_final_grade(self.db, self.owner, course, attempt, lesson)
        progression.action(self.owner, course, attempt, lesson, SessionCommand(
            operation_id=uuid4(), expected_version=2, action='complete',
        ))
        replacement = original.brief.model_copy(update={
            'replacement': ReplacementTarget(course_id=course, expected_revision=1),
        })
        with self.assertRaisesRegex(AppError, 'Course not found'):
            self.service.enqueue(self.other, GenerateCourse(operation_id=uuid4(), brief=replacement))
        command = GenerateCourse(operation_id=uuid4(), brief=replacement)
        self.assertEqual(self.service.enqueue(self.owner, command)['state'], 'queued')
        await worker.run_once()
        review = self.service.get(self.owner, str(command.operation_id))
        confirm = PublishCourse(digest=review['digest'])
        receipt = self.service.publish(self.owner, review['id'], confirm)
        self.assertEqual(receipt, self.service.publish(self.owner, review['id'], confirm))
        self.assertEqual((receipt['course_id'], receipt['revision']), (course, 2))
        self.assertNotEqual(reader.page(self.owner, course)['sessions'][0]['id'], lesson)
        history = progression.get(self.owner, course, attempt, include_stats=True)
        self.assertEqual(history['attempt']['revision'], 1)
        self.assertEqual(history['lessons'][0]['status'], 'completed')
        self.assertEqual(history['stats']['lesson_scores'][lesson], 90)
        with self.assertRaisesRegex(AppError, 'course changed'):
            self.service.enqueue(self.owner, GenerateCourse(operation_id=uuid4(), brief=replacement))
        current = reader.page(self.owner, course)['sessions']
        with self.assertRaisesRegex(AppError, 'across its boundary'):
            reader.replacement_options(self.owner, course, session_id=current[0]['id'])
        scoped = original.brief.model_copy(update={
            'replacement': ReplacementTarget(course_id=course, expected_revision=2, module_id=current[0]['module_id']),
        })
        command = GenerateCourse(operation_id=uuid4(), brief=scoped)
        self.service.enqueue(self.owner, command)
        await worker.run_once()
        draft = self.service.get(self.owner, str(command.operation_id))
        self.assertEqual(self.service.publish(self.owner, draft['id'], PublishCourse(digest=draft['digest']))['revision'], 3)
        updated = reader.page(self.owner, course)['sessions']
        self.assertEqual(updated[0]['module_id'], current[0]['module_id'])
        self.assertNotEqual(updated[0]['id'], current[0]['id'])

        independent = outline()
        independent['dependencies'] = []
        independent['goal'] = 'Recognize isolated marks in a separate course.'
        course = self.service.curricula.publish_initial(
            self.owner, uuid4(), GeneratedCourse.model_validate(dict(curriculum=independent)).curriculum,
        ).course_id
        original_lessons = reader.page(self.owner, course)['sessions']
        target = ReplacementTarget(course_id=course, expected_revision=1, session_id=original_lessons[0]['id'])

        class OneLesson(FixtureModel):
            async def ainvoke(self, source, payload, *, output_schema):
                data = outline()
                data['dependencies'] = []
                data['modules'][0]['sessions'] = data['modules'][0]['sessions'][:1]
                data['modules'][0]['sessions'][0]['title'] = 'Recognize isolated letters in context'
                return output_schema.model_validate(dict(curriculum=data))

        command = self.enqueue(session_count=1, replacement=target)
        await CourseWorker(self.service, OneLesson()).run_once()
        draft = self.service.get(self.owner, str(command.operation_id))
        self.service.publish(self.owner, draft['id'], PublishCourse(digest=draft['digest']))
        latest = reader.page(self.owner, course)['sessions']
        self.assertEqual(latest[0]['title'], 'Recognize isolated letters in context')
        self.assertEqual(latest[1:], original_lessons[1:])

    async def test_outline_review_applies_and_rechecks_a_bounded_factual_correction(self):
        class RangeModel(FixtureModel):
            async def ainvoke(self, source, payload, *, output_schema):
                data = outline()
                data['modules'][0]['sessions'][0]['objectives'][0]['outcome'] = 'Compute b - a for any range(a, b).'
                return output_schema.model_validate(dict(curriculum=data))

        corrected = 'For ascending unit steps, range(a, b) has max(0, b - a) items.'

        class Reviewer:
            def __init__(self):
                self.seen = []

            async def ainvoke(self, source, payload, *, output_schema):
                self.assert_schema(output_schema)
                outcome = payload['outline']['curriculum']['modules'][0]['sessions'][0]['objectives'][0]['outcome']
                self.seen.append(outcome)
                return OutlineReview.model_validate(dict(blockers=[], objective_fixes=[] if outcome == corrected else [
                    dict(lesson_key='isolated', objective_key='identify', issue='Reversed bounds produce an empty range.',
                         outcome=corrected),
                ]))

            @staticmethod
            def assert_schema(schema):
                assert schema is OutlineReview

        command = self.enqueue(session_count=3)
        reviewer = Reviewer()
        await CourseWorker(self.service, RangeModel(), reviewer=reviewer).run_once()
        review = self.service.get(self.owner, str(command.operation_id))
        self.assertEqual(review['state'], 'review')
        self.assertEqual(reviewer.seen, ['Compute b - a for any range(a, b).', corrected])
        guarded = CourseGeneration(self.db.sessions, require_review=True)
        self.assertEqual(guarded.publish(self.owner, review['id'], PublishCourse(digest=review['digest']))['state'], 'published')

    async def test_outline_review_blocks_material_defects_and_pre_review_drafts(self):
        class RejectingReviewer:
            async def ainvoke(self, source, payload, *, output_schema):
                return output_schema.model_validate(dict(objective_fixes=[], blockers=['A mandatory foundation is missing.']))

        command = self.enqueue(session_count=3)
        await CourseWorker(self.service, FixtureModel(), reviewer=RejectingReviewer()).run_once()
        rejected = self.service.get(self.owner, str(command.operation_id))
        self.assertEqual((rejected['state'], rejected['error_code']), ('failed', 'COURSE_OUTLINE_REVIEW_FAILED'))
        command = self.enqueue(session_count=3)
        await CourseWorker(self.service, FixtureModel()).run_once()
        unchecked = self.service.get(self.owner, str(command.operation_id))
        guarded = CourseGeneration(self.db.sessions, require_review=True)
        with self.assertRaisesRegex(AppError, 'fresh draft'):
            guarded.publish(self.owner, unchecked['id'], PublishCourse(digest=unchecked['digest']))

    async def test_generated_checkpoint_uses_local_objectives_in_one_call(self):
        class WrongTargets(FixtureModel):
            async def ainvoke(self, source, payload, *, output_schema):
                self.phases.append(payload['phase'])
                data = outline()
                data['modules'][0]['sessions'][2]['assessment'] = {
                    'required': False, 'objective_keys': ['from_earlier_lesson'],
                }
                return output_schema.model_validate(dict(curriculum=data))

        command = self.enqueue(session_count=3)
        model = WrongTargets()
        await CourseWorker(self.service, model).run_once()
        draft = self.service.get(self.owner, str(command.operation_id))
        self.assertEqual(draft['state'], 'review')
        checkpoint = draft['curriculum']['modules'][0]['sessions'][2]['assessment']
        self.assertEqual(checkpoint['objective_keys'], ['identify'])
        self.assertEqual(model.phases, ['whole outline'])

    async def test_provider_schema_failure_gets_one_bounded_repair(self):
        class BrokenFirst(FixtureModel):
            async def ainvoke(self, source, payload, *, output_schema):
                if 'repair' not in payload:
                    return output_schema.model_validate({'title': 'missing curriculum wrapper'})
                assert any(issue['field'] == ('curriculum',) for issue in payload['schema_issues'])
                return await super().ainvoke(source, payload, output_schema=output_schema)

        command = self.enqueue(session_count=3)
        await CourseWorker(self.service, BrokenFirst()).run_once()
        self.assertEqual(self.service.get(self.owner, str(command.operation_id))['state'], 'review')

    async def test_malformed_tool_call_falls_back_to_validated_json_text(self):
        class WireModel:
            def __init__(self):
                self.schema = None
                self.calls = 0

            def get_model(self):
                return self

            def with_structured_output(self, schema, **kwargs):
                self.schema = schema
                return self

            async def ainvoke(self, messages):
                self.calls += 1
                if self.calls == 1:
                    return {'raw': AIMessage(content='invalid structured output'), 'parsed': None}
                assert 'Return only one JSON object' in messages[0].content
                return AIMessage(content=self.schema.model_validate(dict(curriculum=outline())).model_dump_json())

        command = self.enqueue(session_count=3)
        model = WireModel()
        await CourseWorker(self.service, MentraLLM(model)).run_once()
        self.assertEqual(self.service.get(self.owner, str(command.operation_id))['state'], 'review')
        self.assertEqual(model.calls, 2)

    async def test_retry_resumes_after_accepted_module(self):
        command = self.enqueue(session_count=9)
        identifier = str(command.operation_id)
        await CourseWorker(self.service, FixtureModel(stop_on_batch=True)).run_once()
        self.assertEqual(self.service.get(self.owner, identifier)['state'], 'failed')
        self.service.change(self.owner, identifier, 'retry')
        recovered = FixtureModel()
        await CourseWorker(self.service, recovered).run_once()
        self.assertEqual(recovered.phases, ['one module', 'one module'])
        self.assertEqual(self.service.get(self.owner, identifier)['state'], 'review')
        self.service.change(self.owner, identifier, 'cancel')

    async def test_generation_switch_preserves_draft_review_and_publication(self):
        command = self.enqueue(session_count=3)
        identifier = str(command.operation_id)
        await CourseWorker(self.service, FixtureModel()).run_once()
        with patch.object(settings, 'courses_generation_enabled', False):
            draft = self.service.get(self.owner, identifier)
            with self.assertRaisesRegex(AppError, 'temporarily unavailable'):
                self.enqueue(session_count=3)
            published = self.service.publish(self.owner, identifier, PublishCourse(digest=draft['digest']))
        self.assertEqual(CourseReader(self.db.sessions).page(self.owner, published['course_id'])['course']['revision'], 1)

    async def test_cancel_invalidates_claim(self):
        command = self.enqueue(session_count=3)
        job = self.service.claim()
        self.service.change(self.owner, str(command.operation_id), 'cancel')
        self.assertFalse(self.service.save(job, state='review', lease_id=None, lease_until=None))

    async def test_unavailable_selected_material_never_admits_original_generation(self):
        with self.assertRaises(AppError) as error:
            self.enqueue(session_count=3, document_ids=('foreign-document',))
        self.assertEqual(error.exception.code, 'COURSE_SOURCE_UNAVAILABLE')

    async def test_selected_material_provenance_is_pinned_through_publish(self):
        now = datetime.now(timezone.utc)
        document, file_id, version, generation = [str(uuid4()) for _ in range(4)]
        with self.db.sessions.begin() as db:
            db.execute(assets.insert().values(
                id=file_id, learner_id=self.owner, purpose='rag', request_key=file_id, filename='Letters.txt',
                size_bytes=150, sha256='test-hash', media_type='text/plain', environment='test',
                public_id=file_id, resource_type='raw', state='ACTIVE', created_at=now,
            ))
            db.execute(documents.insert().values(
                id=document, learner_id=self.owner, title='Letter notes', filename='Letters.txt', context_ids=['test'],
                archived=False, active_generation_id=generation, revision=1, created_at=now, updated_at=now,
            ))
            db.execute(versions.insert().values(
                id=version, learner_id=self.owner, document_id=document, file_hash='test-hash', media_type='text/plain',
                size_bytes=150, file_id=file_id, filename='Letters.txt', created_at=now,
            ))
            db.execute(generations.insert().values(
                id=generation, learner_id=self.owner, document_id=document, version_id=version, state='READY',
                config={}, warnings=[], chunk_count=1, created_at=now,
            ))
            db.execute(chunks.insert().values(
                id=str(uuid4()), learner_id=self.owner, document_id=document, generation_id=generation, ordinal=0,
                content='The Arabic letters have isolated and medial forms. Some letters stop joining.',
                content_hash='test-content', heading_path=['Letter forms'], spans=[], token_count=20, concept_ids=[],
            ))

        class GroundedFixture:
            async def ainvoke(_, source, payload, *, output_schema):
                assert payload['source_only'] and [item['title'] for item in payload['evidence']] == ['Letter notes']
                data = outline()
                return output_schema.model_validate(dict(curriculum=data, citations=[
                    dict(session_key=lesson['key'], evidence_key='e1') for lesson in data['modules'][0]['sessions']
                ]))

        command = self.enqueue(session_count=3, document_ids=(document,))
        identifier = str(command.operation_id)
        await CourseWorker(self.service, GroundedFixture()).run_once()
        draft = self.service.get(self.owner, identifier)
        self.assertEqual(draft['state'], 'review')
        self.assertEqual({row['version_id'] for row in draft['provenance']}, {version})
        with self.db.sessions.begin() as db:
            db.execute(documents.update().where(documents.c.id == document).values(archived=True))
        with self.assertRaises(AppError) as error:
            self.service.publish(self.owner, identifier, PublishCourse(digest=draft['digest']))
        self.assertEqual(error.exception.code, 'COURSE_SOURCE_UNAVAILABLE')
        with self.db.sessions.begin() as db:
            db.execute(documents.update().where(documents.c.id == document).values(archived=False))
        result = self.service.publish(self.owner, identifier, PublishCourse(digest=draft['digest']))
        reader = CourseReader(self.db.sessions)
        course = result['course_id']
        original = reader.page(self.owner, course)['sessions'][0]
        self.assertEqual(original['sources'][0]['title'], 'Letter notes')
        options = reader.replacement_options(self.owner, course, module_id=original['module_id'])
        self.assertEqual(options['document_ids'], [document])
        replacement = self.enqueue(session_count=3, document_ids=(document,), replacement=ReplacementTarget(
            course_id=course, expected_revision=1, module_id=original['module_id'],
        ))
        await CourseWorker(self.service, GroundedFixture()).run_once()
        draft = self.service.get(self.owner, str(replacement.operation_id))
        self.service.publish(self.owner, draft['id'], PublishCourse(digest=draft['digest']))
        latest = reader.page(self.owner, course)['sessions'][0]
        self.assertEqual(latest['sources'], [dict(source, session_id=latest['id']) for source in original['sources']])
        self.assertNotEqual(latest['id'], original['id'])
