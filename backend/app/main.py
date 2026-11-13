from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import configure_logging, logger, workflow_logger
from app.core.observability.middleware import ObservedFastAPI
from app.db.database import init_db
from app.db.database import get_session_factory
from app.chat.repositories.postgres import ChatRepository
from app.chat.service import ConversationService
from app.langchain.chat_service import ChatService
from app.langchain.llm import MentraLLM
from app.langchain.model_factory import model_factory
from app.learner.factory import create_learner_engine
from app.auth.factory import create_auth_service
from app.student_profile.factory import create_student_profile_service
from app.rag.embedding_process import ProcessEmbeddingService as SentenceTransformerEmbeddingService
from app.rag.qdrant_store import QdrantVectorStore
from app.rag.vector_store import VectorStore
from app.rag.factory import create_rag_service
from app.files.upload_limit import FileUploadLimit
from app.history_management.factory import create_history_management
from app.speech.service import SpeechService
from starlette.concurrency import run_in_threadpool
from app.core.exceptions import AppError


def create_app() -> FastAPI:
    configure_logging()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None, None, None]:
        vector_store = None
        try:
            with workflow_logger.workflow('backend.startup') as startup:
                init_db()
                from app.files.factory import create_files
                application.state.files_service=create_files()
                application.state.files_service.check_configuration()
                application.state.speech_service = SpeechService(settings)
                if settings.speech_warm_on_startup:
                    try:
                        await run_in_threadpool(application.state.speech_service.warm)
                    except AppError:
                        logger.warning('Speech model warmup unavailable; voice requests may retry initialization.')
                embedding_service = SentenceTransformerEmbeddingService(settings)
                application.state.embedding_service = embedding_service
                vector_store: VectorStore = QdrantVectorStore(settings, embedding_service)
                application.state.llm = MentraLLM(model_factory)
                from app.db.admission import Admission
                application.state.work_admission = Admission(get_session_factory(), settings=settings)
                from app.courses.repositories.generation import CourseGeneration
                from app.learner.activity_stats import LearningStatsReader
                from app.courses.repositories.reading import CourseReader
                from app.courses.repositories.progression import CourseProgression
                from app.courses.repositories.revision import CourseRevisions
                from app.courses.repositories.teaching import CourseTeaching
                application.state.course_generation = CourseGeneration(get_session_factory(), require_review=True)
                application.state.learning_stats_reader = LearningStatsReader(get_session_factory())
                application.state.course_reader = CourseReader(get_session_factory())
                application.state.course_progression = CourseProgression(get_session_factory())
                application.state.course_revisions = CourseRevisions(get_session_factory())
                from app.db.health import readiness
                application.state.database_health_probe = lambda: readiness(get_session_factory())
                from app.db.worker_status import queue_status
                application.state.worker_health_probe = lambda: queue_status(get_session_factory())
                application.state.learner_service = create_learner_engine(application.state.llm)
                application.state.course_teaching = CourseTeaching(get_session_factory())
                application.state.auth_service = create_auth_service()
                application.state.student_profile_service = create_student_profile_service(model_factory, application.state.llm)
                application.state.vector_store = vector_store
                application.state.rag_service = create_rag_service(application.state.learner_service, embedding_service, vector_store,application.state.files_service)
                application.state.model_factory = model_factory
                application.state.chat_service = ChatService(application.state.llm)
                from app.web_search.factory import create_web_search
                application.state.web_search_service = create_web_search(get_session_factory(), settings)
                application.state.conversation_service = ConversationService(ChatRepository(get_session_factory()), summary_llm=application.state.llm,
                    admission=application.state.work_admission)
                application.state.history_management = create_history_management(get_session_factory(), application.state.llm,
                    application.state.student_profile_service, application.state.learner_service)
                from app.notifications.factory import create_notifications
                application.state.notifications_service = create_notifications(get_session_factory())
                from app.courses.repositories.scheduling import CourseScheduling
                application.state.course_scheduling = CourseScheduling(get_session_factory(), application.state.notifications_service)
                from app.courses.repositories.lifecycle import CourseLifecycle
                application.state.course_lifecycle = CourseLifecycle(
                    get_session_factory(), application.state.conversation_service.repository,
                    application.state.notifications_service,
                )
                application.state.history_management.events.repository.notifications = application.state.notifications_service
                from app.history_management.events.proposal_service import create_event_proposals
                application.state.event_proposal_service = create_event_proposals(get_session_factory(), application.state.history_management.events,application.state.llm)
                from app.assessments.service import create_assessments
                application.state.assessment_service = create_assessments(get_session_factory(), application.state.llm,
                    application.state.learner_service, application.state.rag_service, application.state.student_profile_service,files=application.state.files_service)
                from app.courses.repositories.assessment import CourseAssessments
                application.state.course_assessments = CourseAssessments(
                    get_session_factory(), application.state.assessment_service, application.state.learner_service,
                )
                from app.langchain.orchestration_service import OrchestrationService
                from app.chat.attachments import AttachmentService
                from app.chat.repositories.attachments import AttachmentRepository
                application.state.attachment_service = AttachmentService(AttachmentRepository(get_session_factory(),application.state.files_service),
                    admission=application.state.work_admission)
                application.state.orchestration_service = OrchestrationService(application.state.chat_service,
                    rag=application.state.rag_service, learner=application.state.learner_service,
                    history=application.state.history_management, attachments=application.state.attachment_service,
                    event_proposals=application.state.event_proposal_service, assessments=application.state.assessment_service,
                    web_search=application.state.web_search_service,
                    course_generation=application.state.course_generation, course_reader=application.state.course_reader)
                logger.info("Mentra backend started successfully.")
                startup.outcome = 'success'
            yield
        finally:
            if hasattr(application.state, 'speech_service'):
                await run_in_threadpool(application.state.speech_service.close)
            if hasattr(application.state, 'conversation_service'):
                await application.state.conversation_service.close()
            if hasattr(application.state, 'web_search_service'):
                await application.state.web_search_service.close()
            if hasattr(application.state, 'rag_service'):
                application.state.rag_service.close()
            if hasattr(application.state,'files_service'):
                application.state.files_service.close()
            if vector_store is not None:
                vector_store.close()
            close_embedding = getattr(getattr(application.state, 'embedding_service', None), 'close', None)
            if callable(close_embedding):
                await run_in_threadpool(close_embedding)
            workflow_logger.event('process.stopped')

    app = ObservedFastAPI(
        title="Mentra API",
        version="0.1.0",
        description="Adaptive AI learning companion backend.",
        lifespan=lifespan,
    )
    register_exception_handlers(app)
    from app.core.http_limits import JsonBodyLimit
    app.add_middleware(JsonBodyLimit)
    from app.core.http_privacy import PrivateApiResponses
    app.add_middleware(PrivateApiResponses)

    app.add_middleware(FileUploadLimit, maximum=max(25*1024*1024,settings.rag_max_upload_bytes,settings.speech_max_upload_bytes),speech_maximum=settings.speech_max_upload_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins + [settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=['X-Request-ID'],
    )

    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"message": "Welcome to Mentra API"}

    return app


app = create_app()
