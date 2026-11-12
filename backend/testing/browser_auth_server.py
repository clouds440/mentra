"""Browser tests use real auth endpoints and an isolated migrated PostgreSQL schema."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from app.api.routes.auth import router as auth_router
from app.api.routes.health import router as health_router
from app.auth.repositories.postgres import PostgresIdentityRepository
from app.auth.service import AuthService
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from testing.postgres import PostgresSandbox
from testing.profile_evaluator import TestProfileEvaluator
from testing.profile_evaluator import UnavailableTestProfileEvaluator
from pydantic import BaseModel
from typing import Literal
import asyncio
from qdrant_client import QdrantClient
from app.learner.engine import LearnerEngine
from app.rag.repositories.postgres import RAGRepository
from app.rag.service import RAGService
from testing.files import create_test_files
from app.rag.qdrant_store import QdrantVectorStore
from app.rag.worker import IngestionWorker
from app.api.routes.rag import router as rag_router
from app.api.routes.chat import router as chat_router
from app.langchain.chat_service import ChatService
from app.chat.repositories.postgres import ChatRepository
from app.chat.service import ConversationService
from app.api.routes.conversations import router as conversations_router
from testing.rag import TestEmbedding
from testing.history_model import HistoryChatFactory
from app.langchain.llm import MentraLLM
from app.history_management.factory import create_history_management
from app.api.routes.memories import router as memories_router
from app.student_profile.repositories.postgres import PostgresStudentProfileRepository
from app.student_profile.service import StudentProfileService
from app.api.routes.student_profile import router as profile_router


class BrowserCourseModel:
    """Deterministic course generation over the real worker and database."""

    async def ainvoke(self, source, payload, *, output_schema):
        from app.courses.repositories.generation import GeneratedCourse
        if output_schema is not GeneratedCourse:
            raise AssertionError('Browser course fixture only generates a short outline.')
        brief = payload['brief']
        lessons = [
            dict(key=f'lesson_{index}', title='Read joined letters' if index == 1 else f'Practice {index}',
                 effort_minutes=brief['minutes_per_session'],
                 objectives=[dict(key='read', outcome='Identify each letter in a joined word')])
            for index in range(1, brief['session_count'] + 1)
        ]
        return output_schema.model_validate(dict(curriculum=dict(
            title=brief['goal'], goal=brief['goal'], policy=brief['policy'],
            modules=[dict(key='letters', title='Letter forms', sessions=lessons)],
        )))


class BrowserModelFactory:
    """Each concurrent browser request owns its mutable fake tool bindings."""
    def __init__(self,factory):self.factory=factory
    def get_model(self):
        from copy import copy
        return copy(self.factory).get_model()


@asynccontextmanager
async def lifespan(application):
    database = PostgresSandbox(seed_learners=False)
    application.state.test_database = database
    from app.db.admission import Admission
    application.state.work_admission = Admission(database.sessions, settings=settings)
    application.state.auth_service = AuthService(
        PostgresIdentityRepository(database.sessions), admission=application.state.work_admission)
    application.state.student_profile_service = StudentProfileService(
        PostgresStudentProfileRepository(database.sessions), TestProfileEvaluator())
    files=create_test_files(database.sessions,settings)
    application.state.files_service=files
    embedding = TestEmbedding()
    vector = QdrantVectorStore(settings.model_copy(update={'qdrant_url':'http://test', 'qdrant_api_key':'test', 'qdrant_collection':'browser'}),
                               embedding, QdrantClient(':memory:', force_disable_check_same_thread=True))
    application.state.rag_service = RAGService(RAGRepository(database.sessions,files), LearnerEngine(database.repository),
        embedding, vector, files, settings, admission=application.state.work_admission)
    from app.langchain.model_factory import ModelFactory
    model_factory=HistoryChatFactory()
    llm = MentraLLM(model_factory if isinstance(model_factory,ModelFactory) else BrowserModelFactory(model_factory))
    from app.langchain.concept_identity import ConceptIdentityResolver
    application.state.learner_service = LearnerEngine(database.repository, generated_concept_resolver=ConceptIdentityResolver(llm))
    application.state.chat_service = ChatService(llm)
    application.state.conversation_service = ConversationService(ChatRepository(database.sessions), admission=application.state.work_admission)
    application.state.history_management = create_history_management(database.sessions, llm, application.state.student_profile_service)
    from app.notifications.factory import create_notifications
    application.state.notifications_service = create_notifications(database.sessions)
    application.state.history_management.events.repository.notifications = application.state.notifications_service
    from app.history_management.events.proposal_service import create_event_proposals
    application.state.event_proposal_service = create_event_proposals(database.sessions, application.state.history_management.events)
    from app.assessments.service import create_assessments
    application.state.assessment_service = create_assessments(database.sessions, llm, application.state.learner_service, application.state.rag_service, application.state.student_profile_service,files=files)
    from app.assessments.worker import AssessmentWorker
    from app.assessments.evidence_worker import AssessmentEvidenceWorker
    grading_worker = AssessmentWorker(application.state.assessment_service)
    assessment_evidence_worker = AssessmentEvidenceWorker(application.state.assessment_service)
    from app.challenge.repositories.worker import ChallengeWorker
    challenge_worker=ChallengeWorker(application.state.assessment_service.repository)
    from app.assessments.generation_worker import AssessmentGenerationWorker
    generation_worker = AssessmentGenerationWorker(application.state.assessment_service)
    from app.assessments.source_worker import SourceWorker
    source_worker=SourceWorker(application.state.assessment_service)
    from app.chat.attachments import AttachmentService
    from app.chat.repositories.attachments import AttachmentRepository
    from app.langchain.orchestration_service import OrchestrationService
    application.state.attachment_service = AttachmentService(AttachmentRepository(database.sessions,files), admission=application.state.work_admission)
    from app.web_search import WebSearchService
    from app.web_search.repositories.postgres import UsageRepository
    from testing.web_search_provider import BrowserSearchProvider
    application.state.web_search_service = WebSearchService(BrowserSearchProvider(), UsageRepository(database.sessions), enabled=True, reference_timezone='Asia/Karachi')
    application.state.orchestration_service = OrchestrationService(application.state.chat_service,
        learner=application.state.learner_service,
        rag=application.state.rag_service, history=application.state.history_management,
        attachments=application.state.attachment_service, event_proposals=application.state.event_proposal_service,
        assessments=application.state.assessment_service, web_search=application.state.web_search_service)
    from app.courses.repositories.assessment import CourseAssessments
    from app.courses.repositories.generation import CourseGeneration
    from app.courses.repositories.lifecycle import CourseLifecycle
    from app.courses.repositories.progression import CourseProgression
    from app.learner.activity_stats import LearningStatsReader
    from app.courses.repositories.reading import CourseReader
    from app.courses.repositories.revision import CourseRevisions
    from app.courses.repositories.scheduling import CourseScheduling
    from app.courses.repositories.teaching import CourseTeaching
    from app.courses.worker import CourseWorker

    application.state.course_generation = CourseGeneration(database.sessions)
    application.state.learning_stats_reader = LearningStatsReader(database.sessions)
    application.state.course_reader = CourseReader(database.sessions)
    application.state.course_progression = CourseProgression(database.sessions)
    application.state.course_revisions = CourseRevisions(database.sessions)
    application.state.course_teaching = CourseTeaching(database.sessions)
    application.state.course_lifecycle = CourseLifecycle(
        database.sessions, application.state.conversation_service.repository, application.state.notifications_service,
    )
    application.state.course_scheduling = CourseScheduling(database.sessions, application.state.notifications_service)
    application.state.course_assessments = CourseAssessments(
        database.sessions, application.state.assessment_service, application.state.learner_service,
    )
    course_worker = CourseWorker(application.state.course_generation, BrowserCourseModel())
    worker = IngestionWorker(application.state.rag_service)
    stopping = asyncio.Event()

    async def process_jobs():
        while not stopping.is_set():
            await asyncio.to_thread(worker.run_once)
            await asyncio.to_thread(application.state.history_management.events.repository.deliver_reminders)
            await grading_worker.run_once()
            await assessment_evidence_worker.run_once()
            await challenge_worker.run_once()
            await source_worker.run_once()
            await asyncio.sleep(0.2)

    async def process_generation():
        while not stopping.is_set():
            await generation_worker.run_once()
            await course_worker.run_once()
            await asyncio.sleep(.2)

    task = asyncio.gather(process_jobs(), process_generation())
    application.state.rag_stopping = stopping
    application.state.rag_worker_task = task
    try:
        yield
    finally:
        await application.state.conversation_service.close()
        await application.state.web_search_service.close()
        stopping.set()
        await task
        vector.close()
        files.close()
        cleanup_database()


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
from app.core.http_limits import JsonBodyLimit
from app.core.http_privacy import PrivateApiResponses
app.add_middleware(JsonBodyLimit)
app.add_middleware(PrivateApiResponses)
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin],
                   allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
app.include_router(auth_router, prefix='/api/v1')
app.include_router(health_router, prefix='/api/v1')
app.include_router(profile_router, prefix='/api/v1')
from app.api.routes.files import router as files_router
app.include_router(files_router,prefix='/api/v1')
app.include_router(rag_router, prefix='/api/v1')
app.include_router(chat_router, prefix='/api/v1')
app.include_router(conversations_router, prefix='/api/v1')
app.include_router(memories_router, prefix='/api/v1')
from app.api.routes.chat_attachments import router as attachments_router
app.include_router(attachments_router, prefix='/api/v1')
from app.api.routes.events import router as events_router
from app.api.routes.notifications import router as notifications_router
app.include_router(events_router, prefix='/api/v1')
app.include_router(notifications_router, prefix='/api/v1')
from app.api.routes.event_proposals import router as event_proposals_router
app.include_router(event_proposals_router, prefix='/api/v1')
from app.api.routes.learning import router as learning_router
app.include_router(learning_router, prefix='/api/v1')
from app.api.routes.assessments import router as assessments_router
app.include_router(assessments_router, prefix='/api/v1')
from app.api.routes.challenge import router as challenge_router
app.include_router(challenge_router,prefix='/api/v1')
from app.api.routes.courses import router as courses_router
app.include_router(courses_router, prefix='/api/v1')


def cleanup_database():
    database = app.state.test_database
    if database is not None:
        database.close()
        app.state.test_database = None


@app.post('/testing/cleanup', status_code=204)
async def cleanup():
    # Playwright terminates processes forcibly on Windows; teardown calls this first.
    # This route exists only in this localhost test server, never the application API.
    app.state.rag_stopping.set()
    await app.state.rag_worker_task
    cleanup_database()
    return Response(status_code=204)


class EvaluatorMode(BaseModel):
    mode: Literal['available', 'unavailable']


@app.post('/testing/profile-evaluator', status_code=204)
def test_evaluator(body: EvaluatorMode):
    app.state.student_profile_service.evidence.evaluator = TestProfileEvaluator() if body.mode == 'available' else UnavailableTestProfileEvaluator()
    return Response(status_code=204)

if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=18003, log_level='warning')
