import re
import json
from app.core.observability.timing import run_in_threadpool
from app.core.exceptions import AppError
from app.rag.schemas import ChatSelection
from app.chat.context import HistoryContextPolicy
from app.langchain.prompts import PromptSource, get_system_prompt
from app.chat.response import ChatResponse
from .activity import ActivityPublisher


from app.core.logging import workflow_logger

@workflow_logger.connect_module(default_outcome='success')
class OrchestrationService:
    """Shared AI coordination boundary; domain services retain validation and writes."""
    def __init__(self, chat, *, rag=None, learner=None, history=None, attachments=None, event_proposals=None, assessments=None, web_search=None,
                 course_generation=None, course_reader=None):
        self.chat, self.rag, self.learner, self.history = chat, rag, learner, history
        self.attachments = attachments
        self.event_proposals = event_proposals
        self.assessments = assessments
        self.web_search = web_search
        self.course_generation, self.course_reader = course_generation, course_reader

    async def generate_assessment(self, owner, request):
        if self.assessments is None: raise AppError('ASSESSMENT_UNAVAILABLE', 'Assessments are unavailable.', 503)
        return await self.assessments.generate(owner, request)

    async def chat_reply(self, messages, retrieval, owner, history_policy=None, history_scope=None):
        from .workflow_budget import model_budget
        from .activity import publish_activity
        publisher = history_scope.get('activity', ActivityPublisher()) if history_scope else ActivityPublisher()
        with model_budget(deadline=history_scope.get('_generation_deadline') if history_scope else None), publish_activity(publisher):
            return await self._chat_reply(messages, retrieval, owner, history_policy, history_scope)

    async def _chat_reply(self, messages, retrieval, owner, history_policy=None, history_scope=None):
        if history_scope and history_scope.get('challenge_action'):
            if self.assessments is None or history_scope.get('stateless'):
                raise AppError('ASSESSMENT_UNAVAILABLE','Assessments are unavailable.',503)
            activity=history_scope.get('activity',ActivityPublisher())
            await activity.ensure_active()
            from app.challenge.repositories.actions import queue_action
            job=await run_in_threadpool(queue_action,self.assessments,owner,history_scope)
            direction=history_scope['challenge_action']['direction']
            outcome=dict(version=3,state='in_progress',retryable=False,tasks=[dict(id='difficulty-revision',
                operation='assessment_revise',state='in_progress',required=True,job_id=job['id'],
                job_kind='generation',effect_certainty='committed')])
            history_scope['response_outcome']=outcome
            return ChatResponse(content=f'Creating a {direction} version. Your original is kept.',
                assessment_cards=[dict(id=job['id'],generation_job_id=job['id'],title=job['title'])],response_outcome=outcome)
        if history_scope is None and owner:
            from uuid import uuid4
            rows = [dict(id=str(uuid4()), role=role, content=content) for role, content in messages]
            history_scope = dict(context_rows=rows, current_user_message_id=next((row['id'] for row in reversed(rows) if row['role'] == 'user'), str(uuid4())),
                visible_ids=[], evidence_ids=set(), history_references=[], memory_references=[], user_sequence=0, stateless=True)
        activity = history_scope.get('activity', ActivityPublisher()) if history_scope else ActivityPublisher()
        recovery_scope = history_scope if history_scope is not None else {}
        from app.history_management.budgets import ToolBudget
        from .tool_execution import ToolExecutor
        from langchain_core.tools import StructuredTool
        from pydantic import BaseModel
        # Bounded server preparation is not a model-selected operation. Sharing
        # its allowance with the coordinator exhausted all six action slots on
        # an ordinary upload (profile, memories, card identity, preferences,
        # extraction, discovery), before the requested action could execute.
        # At most eight preparations, twelve physical attempts, and no writes.
        budget = ToolBudget(max_calls=12)
        executor = ToolExecutor(budget, recovery_scope, activity)
        class ReadInput(BaseModel):
            request_key: str
        async def read(name, action, *arguments, required=False, timeout=10):
            rejected_input = None
            async def invoke(request_key):
                nonlocal rejected_input
                try:
                    return await run_in_threadpool(action, *arguments)
                except AppError as error:
                    # Reject inaccessible/invalid explicit sources at the API
                    # boundary; a dependency outage can still yield a limited reply.
                    if required and error.status_code in (400, 401, 403, 404, 422) and error.code != 'RAG_QUERY_TOO_LONG':
                        rejected_input = error
                    raise
            from .tool_policy import DOMAINS
            tool = StructuredTool.from_function(name=name, description='Prepare requested context', args_schema=ReadInput, coroutine=invoke, metadata={'domain': DOMAINS.get(name, 'documents' if name == 'document_extract' else 'profile')})
            result = await executor.execute(tool, {'request_key': json.dumps(arguments, default=str)}, required=required, max_attempts=1 if required or timeout > 10 else 2, timeout=timeout)
            if rejected_input is not None:
                raise rejected_input
            if isinstance(result, dict) and result.get('code') and result.get('outcome') == 'unavailable':
                return None
            return result
        query = next((content for role, content in reversed(messages) if role == 'user'), '')
        from .attachment_selection import attachment_ids
        ids = attachment_ids(query, history_scope) if history_scope else []
        modules = {'chat', 'profile'}
        required = {'documents'} if ids else set()
        recovery_scope['orchestration_policy'] = 'semantic-v3'
        from .concurrent_reads import gather_reads
        preparations = []
        def prepare(key, action):
            preparations.append((key, action))
        if self.rag is not None and retrieval and (retrieval.document_ids or retrieval.context_ids or retrieval.mode != 'STANDARD' or retrieval.include_archived):
            prepare('source_selection', lambda: read('validate_study_selection', self.rag.validate_selection,
                owner, retrieval, required=True))
        course = recovery_scope.get('course_capsule')
        if course and self.learner is not None:
            from app.courses.learner_context import course_learner_context
            active_outcomes = [item['outcome'] for item in course.get('outcomes', ()) if item.get('current_lesson')]
            lesson_query = '\n'.join([course['lesson'], *active_outcomes, query[:600]])
            prepare('course_learner', lambda: run_in_threadpool(course_learner_context, self.learner, owner, lesson_query))
        if self.history is not None and self.history.profile is not None and 'profile' in modules:
            prepare('profile', lambda: read('profile_context', self.history.profile.prompt_context, owner))
        if self.history is not None and owner and hasattr(self.history, 'summary_context'):
            prepare('memories_summary', lambda: read('memory_summary_context', self.history.summary_context, owner))
        visible_cards=[card for row in recovery_scope.get('context_rows',[])[-8:] if row.get('role')=='assistant'
            for card in (row.get('metadata') or {}).get('assessment_cards',[])]
        generation_ids=[card['generation_job_id'] for card in visible_cards if card.get('generation_job_id')]
        if generation_ids and self.assessments is not None and not recovery_scope.get('stateless'):
            prepare('visible_assessments', lambda: read('assessment_visible_context',self.assessments.generation_jobs.visible_context,
                owner,recovery_scope['conversation_id'],generation_ids))
        if self.event_proposals is not None and not recovery_scope.get('stateless') and getattr(self.history, 'events', None) is not None:
            prepare('event_preferences', lambda: read('event_preferences', self.history.events.preferences, owner))
        if self.attachments is not None and history_scope and not history_scope.get('stateless'):
            history_scope['assessment_attachment_ids'] = ids
            async def attachment(identifier):
                image = await run_in_threadpool(self.attachments.image_input, owner, identifier, history_scope['conversation_id'])
                if image is not None:
                    return ('image', image)
                extracted = await read('document_extract', self.attachments.extract, owner, identifier,
                    history_scope['conversation_id'], required='documents' in required, timeout=120)
                return ('document', self.attachments.context(extracted, query, maximum=8000 // max(1, len(ids))) if extracted is not None else None)
            for identifier in ids:
                prepare('attachment:' + identifier, lambda identifier=identifier: attachment(identifier))
        async with workflow_logger.step('app.langchain.orchestration_service', 'context.prepare', input=dict(operation_count=len(preparations))):
            values = await gather_reads([action for _, action in preparations])
        prepared = dict(zip((key for key, _ in preparations), values))
        if course and prepared.get('course_learner') is not None:
            recovery_scope['course_learner'] = prepared['course_learner']
        if 'event_preferences' in prepared:
            recovery_scope['event_preferences'] = prepared.pop('event_preferences')
        await activity.emit('planning', 'completed', 'Your request is ready to process')
        chat_assessments = [card for row in (history_scope or {}).get('context_rows', [])[-8:] if row.get('role') == 'assistant' for card in (row.get('metadata') or {}).get('assessment_cards', []) if card.get('assessment')]
        prepared.pop('source_selection', None)  # Scope validation is not retrieved evidence.
        warning = None
        packet = dict(status='not_requested', sources=[])
        kwargs = {}
        images, documents = [], []
        for key, value in prepared.items():
            if key.startswith('attachment:') and value[1] is not None:
                (images if value[0] == 'image' else documents).append(value[1])
        if len(images) > 3:
            raise AppError('CHAT_IMAGE_LIMIT', 'Attach up to three images per message.', 422)
        if documents: kwargs['document_context'] = documents
        if images: kwargs['image_context'] = images
        if 'profile' in prepared:
            value = prepared['profile']
            kwargs['profile_context'] = value.model_dump(mode='json') if value is not None else None
        memory_context = prepared.get('memories_summary')
        kwargs['memories_summary'] = memory_context[0] if memory_context else dict(state='unavailable', content='', revision=0)
        if history_scope is not None and memory_context:
            history_scope['_memory_summary_fence'] = memory_context[1]
        if 'learner' in prepared:
            kwargs['learner_context'] = prepared['learner']
            if prepared['learner'] is not None:
                from app.learner.prompt_context import compact
                recovery_scope['_initial_learner_context'] = compact(prepared['learner'])
        policy = history_policy or HistoryContextPolicy()
        if history_scope is not None:
            history_scope['activity'] = activity
            history_scope['learner_service'] = self.learner
            history_scope['web_search_service'] = self.web_search
            history_scope['event_proposal_service'] = None if history_scope.get('stateless') else self.event_proposals
            history_scope['workflow_modules'] = modules
            history_scope['rag_service'] = self.rag
            history_scope['assessment_service'] = None if history_scope.get('stateless') else self.assessments
            history_scope['course_generation'] = None if history_scope.get('stateless') else self.course_generation
            history_scope['course_reader'] = self.course_reader
            history_scope['attachment_service'] = None if history_scope.get('stateless') else self.attachments
            history_scope['current_answer_text'] = query
            history_scope['chat_assessments'] = [dict(draft_id=card['id'], assessment_id=card['assessment_id'],
                title=card['assessment']['title'], question_count=len(card['assessment']['questions'])) for card in chat_assessments]
            history_scope['chat_assessments'].extend(prepared.get('visible_assessments') or [])
            history_scope['retrieval_selection'] = retrieval or ChatSelection()
            history_scope['study_sources'] = []
            async def delta(value):
                await activity.emit('response-stream', 'running', 'Writing your response', token_delta=value, token_reset=value is None)
            history_scope['on_delta'] = delta
            history_scope['history_token_budget'] = policy.max_tokens
            kwargs['history_runtime'] = (None if history_scope.get('stateless') else self.history, owner, history_scope)
        else:
            system_text = get_system_prompt(PromptSource.CHAT)
            if kwargs.get('learner_context') is not None:
                system_text += '\n' + kwargs['learner_context'].model_dump_json()
            if kwargs.get('document_context'):
                system_text += '\n' + json.dumps(kwargs['document_context'])
            messages = policy.for_prompt(messages, system_text)
        if recovery_scope.get('tool_warnings'):
            kwargs['recovery_context'] = recovery_scope['tool_warnings']
        async with activity.step('Preparing your answer'):
            from .image_fallback import chat_image_fallback
            async def fallback(prepared):
                # Replace only the rejected model input. Never replay prior tools.
                replacements = {}
                for image in images:
                    extracted = await run_in_threadpool(self.attachments.extract, owner, image['id'], history_scope['conversation_id'])
                    context = self.attachments.context(extracted, query, maximum=8000 // len(images))
                    replacements[image['block']['image_url']['url']] = dict(type='text', text=
                        'Image input was unavailable. OCR fallback provides text only; visual details cannot be verified.\n' + json.dumps(context, ensure_ascii=False))
                for message in prepared:
                    if isinstance(message.content, list):
                        message.content = [replacements.get(block['image_url']['url'], block) if isinstance(block, dict)
                            and block.get('type') == 'image_url' else block for block in message.content]
                workflow_logger.set_outcome('degraded', code='CHAT_VISION_OCR_FALLBACK')
            token = chat_image_fallback.set(fallback if images else None)
            try:
                reply = await self.chat.reply(messages, **kwargs)
            finally:
                chat_image_fallback.reset(token)
        if recovery_scope.get('tool_warnings'):
            workflow_logger.set_outcome('degraded', code='OPTIONAL_CAPABILITY_UNAVAILABLE')
        title = history_scope.get('conversation_title') if history_scope else None
        title_fields = dict(conversation_title=title) if title is not None else {}
        warning_fields = dict(tool_warnings=recovery_scope['tool_warnings']) if recovery_scope.get('tool_warnings') else {}
        if recovery_scope.get('response_outcome'):
            warning_fields['response_outcome'] = recovery_scope['response_outcome']
        from app.web_search.citations import web_citations
        web_sources = history_scope.get('web_sources', []) if history_scope else []
        if history_scope and history_scope.get('web_searches'):
            warning_fields.update(web_sources=web_sources, web_citations=web_citations(reply, {source.token for source in web_sources}),
                                  web_searches=history_scope['web_searches'])
        if self.rag is None:
            references = dict(history_references=history_scope['history_references'], memory_references=history_scope['memory_references']) if history_scope else {}
            if history_scope:
                references.update(event_proposals=history_scope.get('event_proposals', []), event_references=history_scope.get('event_references', []), assessment_cards=history_scope.get('assessment_cards', []), interactions=history_scope.get('interactions', []), course_drafts=history_scope.get('course_drafts', []))
            return ChatResponse(role='assistant', content=reply, **warning_fields, **title_fields, **references)
        sources = history_scope.get('study_sources', []) if history_scope else []
        if history_scope and history_scope.get('retrieval_status'):
            packet['status'] = history_scope['retrieval_status']
        elif history_scope and history_scope.get('_rag_requested'):
            packet['status'] = 'unavailable'
        dynamic_warnings = history_scope.get('retrieval_warnings', []) if history_scope else []
        if dynamic_warnings:
            warning = ' '.join(dict.fromkeys(([warning] if warning else []) + dynamic_warnings))
        valid = {s.token for s in sources}
        cited = list(dict.fromkeys(token for token in re.findall(r'\[\[(S\d+)\]\]', reply) if token in valid))
        # Unknown markers never become links. The UI only resolves the allowlisted tokens.
        return ChatResponse(role='assistant', content=reply, **title_fields, **warning_fields, sources=sources, citations=cited,
                            assessment_cards=history_scope.get('assessment_cards', []) if history_scope else [],
                            course_drafts=history_scope.get('course_drafts', []) if history_scope else [],
                            interactions=history_scope.get('interactions', []) if history_scope else [],
                            event_proposals=history_scope.get('event_proposals', []) if history_scope else [],
                            event_references=history_scope.get('event_references', []) if history_scope else [],
                            history_references=history_scope['history_references'] if history_scope else [],
                            memory_references=history_scope['memory_references'] if history_scope else [],
                            retrieval_status=packet['status'], retrieval_warning=warning,
                            retrieval_scope=ChatSelection(mode=retrieval.mode if retrieval else 'STANDARD',
                                context_ids=history_scope.get('retrieval_context_ids') if history_scope else None,
                                document_ids=list(dict.fromkeys(s.document_id for s in sources)),
                                include_archived=retrieval.include_archived if retrieval else False))
