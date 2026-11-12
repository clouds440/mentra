from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    courses_generation_enabled: bool = True
    courses_reminders_enabled: bool = True
    courses_reconciliation_enabled: bool = True
    courses_adaptive_guidance_enabled: bool = False
    learner_ranking_mode: Literal['adaptive','recent_due'] = 'adaptive'
    learner_personalization_enabled: bool = True
    learner_challenge_adaptation_enabled: bool = True
    learner_challenge_capture_enabled: bool = True
    learner_capture_enabled: bool = True
    learner_organization_enabled: bool = True
    log_level: Literal['DEBUG', 'INFO', 'WARNING', 'ERROR'] = 'INFO'
    log_format: Literal['console', 'json'] | None = None
    log_file_enabled: bool = True
    log_directory: str = 'logs/backend'
    log_workflow_summaries: bool = True
    log_summary_max_steps: int = Field(default=500, ge=1, le=5000)
    log_event_max_bytes: int = Field(default=32768, ge=8192, le=1048576)
    log_health_requests: bool = False
    log_poll_requests: bool = False
    log_retention_days: int = Field(default=14, ge=1, le=365)
    log_max_file_bytes: int = Field(default=64 * 1024 * 1024, ge=65536)
    log_queue_bytes: int = Field(default=8 * 1024 * 1024, ge=65536)
    log_shutdown_seconds: float = Field(default=2, gt=0, le=10)
    log_parameter_details: bool = True
    app_env: str = "development"
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    frontend_origin: str = "http://localhost:5173"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    database_url: str = Field(default='', repr=False)
    database_role: Literal['api', 'worker'] = 'api'
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_pool_overflow: int = Field(default=5, ge=0, le=100)
    database_pool_timeout: float = Field(default=5, gt=0, le=60)
    database_connect_timeout: int = Field(default=5, ge=1, le=60)
    database_api_statement_ms: int = Field(default=30000, ge=100, le=300000)
    database_worker_statement_ms: int = Field(default=120000, ge=100, le=1800000)
    database_lock_ms: int = Field(default=5000, ge=100, le=60000)
    auth_session_seconds: int = Field(default=3600, ge=60, le=86400)
    auth_persistent_session_seconds: int = Field(default=30 * 86400, ge=86400, le=365 * 86400)
    auth_cookie_secure: bool = False
    auth_global_capacity: int = Field(default=16, ge=1, le=64)
    auth_owner_capacity: int = Field(default=8, ge=1, le=32)
    auth_account_minute_limit: int = Field(default=20, ge=1, le=100)
    auth_client_minute_limit: int = Field(default=60, ge=1, le=1000)
    work_global_capacity: int = Field(default=16, ge=1, le=100)
    work_owner_capacity: int = Field(default=2, ge=1, le=10)
    parse_global_capacity: int = Field(default=4, ge=1, le=32)
    parse_owner_capacity: int = Field(default=1, ge=1, le=4)
    auth_cookie_same_site: Literal['lax', 'strict', 'none'] = 'lax'
    ai_provider: str = "openai_compatible"
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: str = Field(default='', repr=False)
    ai_temperature: float = Field(default=0.2, ge=0, le=2)
    ai_timeout: float = Field(default=60, gt=0)
    chat_turn_timeout_seconds: float = Field(default=180, ge=60, le=300)
    ai_max_retries: int = Field(default=2, ge=0)
    tool_read_timeout_seconds: float = Field(default=10, gt=0, le=60)
    tool_read_max_attempts: int = Field(default=3, ge=1, le=3)
    web_search_enabled: bool = False
    web_search_timezone: str = 'UTC'
    web_search_daily_limit: int = Field(default=90, ge=1, le=100)
    web_search_user_daily_limit: int = Field(default=30, ge=1, le=100)
    web_search_user_minute_limit: int = Field(default=10, ge=1, le=10)
    web_search_cache_seconds: int = Field(default=120, ge=0, le=300)
    you_web_search_api_key: str = Field(default='', repr=False)
    web_research_daily_limit: int = Field(default=20, ge=1, le=100)
    web_research_user_daily_limit: int = Field(default=5, ge=1, le=100)
    chat_history_token_budget: int = Field(default=1800, ge=256, le=100000)
    chat_input_tokens: int = Field(default=16384, ge=4096, le=131072)
    chat_recovery_input_tokens: int = Field(default=28672, ge=4096, le=131072)
    chat_summary_enabled: bool = True
    chat_summary_max_tokens: int = Field(default=600, ge=128, le=2000)
    chat_summary_max_characters: int = Field(default=2400, ge=256, le=8000)
    memory_summary_enabled: bool = True
    memory_summary_max_tokens: int = Field(default=800, ge=128, le=2000)
    memory_summary_max_characters: int = Field(default=3200, ge=256, le=8000)
    memory_summary_input_tokens: int = Field(default=6000, ge=3000, le=12000)
    memory_capture_enabled: bool = True
    memory_semantic_enabled: bool = True
    summarizer_concurrency: int = Field(default=2, ge=1, le=4)
    chat_context_window_tokens: int = Field(default=32768, ge=1024)
    chat_output_token_reserve: int = Field(default=4000, ge=128)
    assessment_generation_output_tokens: int = Field(default=8192, ge=512, le=32768)
    assessment_grading_output_tokens: int = Field(default=8192, ge=512, le=32768)
    assessment_vision_enabled: bool = True
    ai_vision_model: str = ''
    memory_active_limit: int = Field(default=200, ge=1, le=1000)
    memory_pending_limit: int = Field(default=50, ge=1, le=1000)
    memory_goal_days: int = Field(default=30, ge=1, le=3650)
    memory_fact_days: int = Field(default=180, ge=1, le=3650)
    memory_preference_days: int = Field(default=365, ge=1, le=3650)
    embedding_model: str = "intfloat/multilingual-e5-small"
    embedding_model_revision: str = ''
    local_inference_device: Literal['auto', 'cpu', 'cuda'] = 'auto'
    embedding_device: Literal['auto', 'cpu', 'cuda'] = 'auto'
    embedding_worker_timeout: float = Field(default=10, gt=0, le=60)
    embedding_initialization_timeout: float = Field(default=45, gt=0, le=120)
    qdrant_url: str = ""
    qdrant_api_key: str = Field(default='', repr=False)
    qdrant_collection: str = ""
    qdrant_distance: str = "Cosine"
    cloudinary_url: str = Field(default='', repr=False)
    files_namespace: str = Field(default='mentra', pattern=r'^[a-zA-Z0-9_-]{1,50}$')
    # Independent of deployment security mode so existing original paths survive
    # a development-to-production promotion. Empty retains historical behavior.
    files_environment: str = Field(default='', pattern=r'^[a-zA-Z0-9_-]{0,80}$')
    files_timeout_seconds: int = Field(default=60, ge=10, le=120)
    files_concurrency: int = Field(default=8, ge=1, le=32)
    rag_max_upload_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)
    rag_max_pages: int = Field(default=200, ge=1, le=1000)
    rag_max_chunks: int = Field(default=5000, ge=1)
    rag_storage_quota_bytes: int = Field(default=512 * 1024 * 1024, ge=1024)
    rag_parser_timeout: int = Field(default=120, ge=1, le=600)
    document_cpu_seconds: int = Field(default=120, ge=1, le=600)
    document_memory_bytes: int = Field(default=1024 ** 3, ge=64 * 1024 ** 2)
    rag_job_lease_seconds: int = Field(default=300, ge=30)
    rag_hybrid_enabled: bool = True
    rag_dense_candidates: int = Field(default=80, ge=1, le=500)
    rag_max_scope_documents: int = Field(default=1000, ge=20, le=10000)
    rag_lexical_candidates: int = Field(default=80, ge=1, le=500)
    rag_lexical_policy: Literal['simple', 'structured'] = 'simple'
    rag_reranker_path: str = ''
    rag_reranker_model_revision: str = ''
    rag_reranker_warm_on_startup: bool = False
    rag_min_reranker_score: float | None = Field(default=None, allow_inf_nan=False)
    rag_reranker_timeout: float = Field(default=5, gt=0, le=30)
    rag_reranker_max_candidates: int = Field(default=20, ge=1, le=40)
    rag_inference_wait_seconds: float = Field(default=2, gt=0, le=10)
    speech_model: Literal['tiny', 'base', 'small'] = 'base'
    speech_model_path: str = ''
    speech_cpu_threads: int = Field(default=2, ge=1, le=16)
    speech_beam_size: int = Field(default=3, ge=1, le=5)
    speech_max_seconds: int = Field(default=30, ge=1, le=30)
    speech_max_upload_bytes: int = Field(default=4 * 1024 * 1024, ge=1024, le=8 * 1024 * 1024)
    speech_timeout_seconds: float = Field(default=20, gt=0, le=60)
    speech_warm_on_startup: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    @model_validator(mode='after')
    def cookie_settings(self):
        development = self.app_env.lower() in {'development', 'dev', 'test'}
        if self.auth_cookie_same_site == 'none' and development and not self.auth_cookie_secure:
            raise ValueError('AUTH_COOKIE_SAME_SITE=none requires AUTH_COOKIE_SECURE=true and HTTPS')
        return self

    @model_validator(mode='after')
    def browser_origins(self):
        from urllib.parse import urlsplit
        development = self.app_env.lower() in {'development', 'dev', 'test'}
        normalized = []
        for origin in [self.frontend_origin, *self.allowed_origins]:
            origin = origin.strip()
            if origin == '*' and development:
                normalized.append(origin)
                continue
            parsed = urlsplit(origin)
            port = parsed.port  # Reject malformed/out-of-range ports before startup.
            if (parsed.scheme not in {'http', 'https'} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.path not in {'', '/'}
                    or parsed.query or parsed.fragment or '*' in parsed.hostname
                    or '%' in parsed.hostname or any(char.isspace() for char in parsed.hostname)):
                raise ValueError('FRONTEND_ORIGIN and CORS_ORIGINS must contain explicit HTTP(S) origins without paths or credentials')
            if not development and parsed.scheme != 'https':
                raise ValueError('Production FRONTEND_ORIGIN and CORS_ORIGINS require explicit HTTPS origins')
            # Browsers lowercase/IDNA-encode hosts and omit default ports in
            # Origin headers. Store the same spelling for CORS and cookie CSRF.
            hostname = parsed.hostname.encode('idna').decode('ascii').lower()
            if ':' in hostname:
                from ipaddress import IPv6Address
                hostname = f'[{IPv6Address(hostname).compressed}]'
            suffix = '' if port is None or port == (443 if parsed.scheme == 'https' else 80) else f':{port}'
            normalized.append(f'{parsed.scheme}://{hostname}{suffix}')
        self.frontend_origin = normalized[0]
        self.cors_origins = ','.join(dict.fromkeys(normalized[1:]))
        return self

    @model_validator(mode='after')
    def rag_limits(self):
        if self.rag_min_reranker_score is not None and (not self.rag_reranker_path or not self.rag_reranker_model_revision):
            raise ValueError('A support threshold requires an enabled reranker and a pinned reranker revision')
        if self.rag_job_lease_seconds <= self.rag_parser_timeout:
            raise ValueError('RAG_JOB_LEASE_SECONDS must exceed RAG_PARSER_TIMEOUT')
        inference_window = self.embedding_initialization_timeout + max(self.embedding_worker_timeout,self.rag_parser_timeout+1) + self.rag_inference_wait_seconds + 6
        if self.rag_job_lease_seconds <= inference_window:
            raise ValueError('RAG_JOB_LEASE_SECONDS must exceed embedding initialization, inference, wait and cleanup budgets')
        return self

    @field_validator('rag_min_reranker_score', mode='before')
    @classmethod
    def optional_reranker_score(cls, value):
        return None if value == '' else value

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator('web_search_timezone')
    @classmethod
    def validate_search_timezone(cls, value):
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(value)
        except (ValueError, KeyError) as error:
            raise ValueError('WEB_SEARCH_TIMEZONE must be an IANA timezone.') from error
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
