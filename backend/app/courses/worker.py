"""Courses worker with bounded generation and recoverable module checkpoints."""

import asyncio
from time import monotonic
from typing import Annotated

from langchain_core.exceptions import OutputParserException
from pydantic import Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from app.core.exceptions import AppError
from app.core.logging import workflow_logger
from app.courses.curriculum import Contract, Curriculum, Dependency, Session, Title
from app.courses.repositories.generation import (
    CourseBrief, CourseGeneration, GeneratedCourse, GENERATION_SECONDS, SourceCitation,
    normalize_generated_assessment_targets,
)
from app.courses.learner_context import course_learner_context
from app.courses.quality import review_outline
from app.db.admission import background_capacity
from app.langchain.prompts import PromptSource, get_prompt_version
from app.langchain.workflow_budget import model_budget

SOURCE = PromptSource.COURSE_GENERATION


class ModulePlan(Contract):
    title: Title
    focus: Annotated[str, Field(min_length=1, max_length=360)]
    lesson_count: int = Field(strict=True, ge=1, le=8)


class OutlinePlan(Contract):
    title: Title
    modules: tuple[ModulePlan, ...] = Field(min_length=1, max_length=6)


class ModuleBatch(Contract):
    sessions: tuple[Session, ...] = Field(min_length=1, max_length=8)
    dependencies: tuple[Dependency, ...] = Field(default=(), max_length=40)
    citations: tuple[SourceCitation, ...] = Field(default=(), max_length=40)

    @field_validator('sessions', mode='before')
    @classmethod
    def scope_generated_targets(cls, lessons):
        return normalize_generated_assessment_targets(lessons)


class CourseWorker:
    def __init__(self, jobs, llm, admission=None, *, model_identity='test', learner=None, reviewer=None):
        self.jobs, self.llm, self.admission = jobs, llm, admission
        self.learner = learner
        self.reviewer = reviewer
        self.version = f'{get_prompt_version(SOURCE)}:{model_identity}'
        if reviewer:
            self.version += ':' + get_prompt_version(PromptSource.COURSE_REVIEW)

    async def run_once(self):
        job = await run_in_threadpool(self.jobs.claim)
        if not job:
            return False
        with workflow_logger.workflow('course.generation') as workflow:
            try:
                async with background_capacity(self.admission, job['learner_id'], seconds=GENERATION_SECONDS + 15):
                    with model_budget(deadline=monotonic() + GENERATION_SECONDS, max_rounds=13,
                                      max_input_tokens=200_000, max_total_tokens=236_000):
                        result = await asyncio.wait_for(self.generate(job), GENERATION_SECONDS)
                if result is not None:
                    await run_in_threadpool(self.jobs.save, job, state='review', result=result, error_code=None,
                                            lease_id=None, lease_until=None)
                workflow.outcome = 'success'
            except Exception as error:
                from datetime import timedelta
                code = error.code if isinstance(error, AppError) else (
                    'COURSE_TIMEOUT' if isinstance(error, TimeoutError) else
                    'COURSE_INVALID_OUTLINE' if isinstance(error, (ValueError, OutputParserException)) else 'COURSE_GENERATION_FAILED'
                )
                workflow_logger.event('course.generation_failed', error_code=code, error_type=type(error).__name__)
                if code == 'WORK_CAPACITY':
                    await run_in_threadpool(self.jobs.save, job, state='queued', lease_id=None, lease_until=None,
                                            attempts=job['attempts'] - 1, available_at=self.jobs.clock() + timedelta(seconds=5))
                else:
                    await run_in_threadpool(self.jobs.save, job, state='failed', error_code=code, lease_id=None, lease_until=None)
                workflow.outcome = 'failed'
        return True

    async def generate(self, job):
        brief = CourseBrief.model_validate(job['request'])
        evidence = await run_in_threadpool(self.jobs.evidence, job)
        payload = dict(
            brief=brief.model_dump(mode='json', exclude={'document_ids', 'replacement'}),
            source_only=bool(brief.document_ids),
            evidence=[dict(key=key, title=record['title'], heading=record['heading'], excerpt=record['excerpt'])
                      for key, record in evidence.items()],
        )
        checkpoint = job['checkpoint'] or {}
        if checkpoint.get('version') != self.version:
            checkpoint = {'version': self.version, 'batches': []}
        if 'learner' not in checkpoint:
            checkpoint['learner'] = await run_in_threadpool(course_learner_context, self.learner, job['learner_id'], brief.goal)
            if not await run_in_threadpool(self.jobs.save, job, checkpoint=checkpoint):
                return None
        if checkpoint['learner']:
            payload['learner'] = checkpoint['learner']
        scoped = brief.replacement and (brief.replacement.module_id or brief.replacement.session_id)
        if scoped and brief.session_count <= 8:
            payload['scope_instruction'] = 'Return exactly one module. Keep its lessons within the selected topic.'
        if brief.session_count <= 8:
            response = await self.generate_validated(
                GeneratedCourse, dict(payload, phase='whole outline'), lambda outline: outline.validate_brief(brief, evidence),
            )
        else:
            response = await self.generate_batches(job, brief, payload, evidence, checkpoint)
            if response is None:
                return None
        response.validate_brief(brief, evidence)
        if self.reviewer:
            try:
                response = await review_outline(self.reviewer, response, payload, lambda result: result.validate_brief(brief, evidence))
            except AppError as error:
                if error.code == 'COURSE_OUTLINE_REVIEW_FAILED':
                    await run_in_threadpool(self.jobs.save, job, checkpoint=None)
                raise
        curriculum = response.curriculum.model_copy(update={'goal': brief.goal})
        provenance = [
            {'session_key': citation.session_key} | {
                key: value for key, value in evidence[citation.evidence_key].items() if key not in ('heading', 'excerpt')
            }
            for citation in response.citations
        ]
        result = dict(curriculum=curriculum.model_dump(mode='json'), digest=curriculum.canonical_digest(), provenance=provenance)
        if self.reviewer:
            result['quality_review'] = get_prompt_version(PromptSource.COURSE_REVIEW)
        return result

    async def generate_validated(self, schema, request, validate):
        for attempt in range(2):
            try:
                result = await self.llm.ainvoke(SOURCE, request, output_schema=schema)
                validate(result)
                return result
            except (ValidationError, OutputParserException, AppError) as error:
                if attempt or isinstance(error, AppError) and error.code != 'COURSE_INVALID_OUTLINE':
                    raise
                repair = 'Return one complete compact response matching the schema. Limit each lesson to two concise outcomes.'
                if isinstance(error, ValidationError):
                    issues = [{'field': issue['loc'], 'type': issue['type']}
                              for issue in error.errors(include_input=False, include_url=False)[:8]]
                    request = dict(request, repair=repair, schema_issues=issues)
                elif isinstance(error, OutputParserException):
                    request = dict(request, repair=repair, repair_format='json_object')
                else:
                    request = dict(request, repair=repair, validation_issue=error.message)

    async def generate_batches(self, job, brief, payload, evidence, checkpoint):
        if 'plan' in checkpoint:
            plan = OutlinePlan.model_validate(checkpoint['plan'])
        else:
            def validate_plan(plan):
                if sum(item.lesson_count for item in plan.modules) != brief.session_count:
                    raise AppError('COURSE_INVALID_OUTLINE', 'The outline plan did not match the lesson count.', 422)

            plan = await self.generate_validated(OutlinePlan, dict(payload, phase='module plan'), validate_plan)
            checkpoint['plan'] = plan.model_dump(mode='json')
            if not await run_in_threadpool(self.jobs.save, job, checkpoint=checkpoint):
                return None
        batches = [ModuleBatch.model_validate(batch) for batch in checkpoint['batches']]
        for index in range(len(batches), len(plan.modules)):
            module = plan.modules[index]
            request = dict(payload, phase='one module', module=module.model_dump(mode='json'),
                           module_plan=plan.model_dump(mode='json'),
                           required_assessment=brief.policy == 'linear_passing' and index == len(plan.modules)-1)
            batch = await self.generate_validated(
                ModuleBatch, request,
                lambda result: self.check_batch(result, module, brief, evidence, request['required_assessment']),
            )
            batches.append(batch)
            checkpoint['batches'].append(batch.model_dump(mode='json'))
            if not await run_in_threadpool(self.jobs.save, job, checkpoint=checkpoint):
                return None

        modules, dependencies, citations = [], [], []
        for index, (module, batch) in enumerate(zip(plan.modules, batches, strict=True), 1):
            prefix = f'm{index}_'
            modules.append(dict(key=f'm{index}', title=module.title, sessions=[
                lesson.model_dump() | {'key': prefix + lesson.key} for lesson in batch.sessions
            ]))
            dependencies.extend(edge.model_dump() | dict(
                prerequisite=prefix + edge.prerequisite, dependent=prefix + edge.dependent,
            ) for edge in batch.dependencies)
            citations.extend(citation.model_copy(update={'session_key': prefix + citation.session_key})
                             for citation in batch.citations)
        return GeneratedCourse(curriculum=Curriculum.model_validate(dict(
            title=plan.title, goal=brief.goal, policy=brief.policy, passing_percent=brief.passing_percent,
            modules=modules, dependencies=dependencies,
        )), citations=tuple(citations))

    @staticmethod
    def check_batch(batch, module, brief, evidence, required):
        if required and not any(item.assessment and item.assessment.required for item in batch.sessions):
            raise AppError('COURSE_INVALID_OUTLINE', 'The outline needs a required assessment.', 422)
        if any(len(item.key) > 72 for item in batch.sessions):
            raise AppError('COURSE_INVALID_OUTLINE', 'An outline key is too long.', 422)
        policy = 'nonlinear' if brief.policy == 'nonlinear' else 'linear'
        mini_brief = brief.model_copy(update=dict(session_count=module.lesson_count, policy=policy, passing_percent=None))
        curriculum = Curriculum.model_validate(dict(
            title=module.title, goal=brief.goal, policy=policy,
            modules=[dict(key='module', title=module.title, sessions=batch.sessions)],
            dependencies=batch.dependencies,
        ))
        GeneratedCourse(curriculum=curriculum, citations=batch.citations).validate_brief(mini_brief, evidence)


async def serve():
    import logging
    import signal
    from app.core.config import settings
    from app.core.logging import configure_logging
    from app.db.admission import Admission
    from app.db.database import get_session_factory, init_db
    from app.db.worker_status import Heartbeat
    from app.langchain.llm import MentraLLM
    from app.langchain.model_factory import ModelFactory
    from app.learner.factory import create_learner_engine
    from app.notifications.factory import create_notifications
    from app.courses.repositories.reconciliation import CourseAssessmentReconciliation
    from app.courses.repositories.scheduling import CourseScheduling

    settings.database_role = 'worker'
    configure_logging('courses-worker')
    init_db()
    sessions = get_session_factory()
    jobs = CourseGeneration(sessions)
    llm = MentraLLM(ModelFactory(settings))
    worker = CourseWorker(jobs, llm, Admission(sessions, settings=settings),
                          model_identity=settings.ai_model, learner=create_learner_engine(), reviewer=llm)
    heartbeat = Heartbeat(sessions)
    reminders = CourseScheduling(sessions, create_notifications(sessions))
    assessment_reconciliation = CourseAssessmentReconciliation(sessions)
    stopping = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stopping.set())

    async def consume(run_once, role):
        while not stopping.is_set():
            try:
                await run_in_threadpool(heartbeat.pulse, role)
                if await run_once():
                    continue
            except Exception as error:
                logging.getLogger('mentra').warning('Course worker %s unavailable (%s)', role, type(error).__name__)
            try:
                await asyncio.wait_for(stopping.wait(), 2)
            except TimeoutError:
                pass

    async def maintain():
        while not stopping.is_set():
            try:
                await run_in_threadpool(jobs.prune)
            except Exception as error:
                logging.getLogger('mentra').warning('Course maintenance unavailable (%s)', type(error).__name__)
            try:
                await asyncio.wait_for(stopping.wait(), 60)
            except TimeoutError:
                pass

    async def remind():
        return await run_in_threadpool(reminders.run_once)

    async def reconcile():
        return await run_in_threadpool(assessment_reconciliation.run_once)

    lanes = [maintain()]
    if settings.courses_generation_enabled:
        lanes.append(consume(worker.run_once, 'course.generation'))
    if settings.courses_reminders_enabled:
        lanes.append(consume(remind, 'course.reminders'))
    if settings.courses_reconciliation_enabled:
        lanes.append(consume(reconcile, 'course.assessment_reconciliation'))
    await asyncio.gather(*lanes)


if __name__ == '__main__':
    asyncio.run(serve())
