"""Shared LangChain invocation component with mandatory prompt-source selection."""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from .model_factory import ModelFactory
from .prompts import PromptSource, get_system_prompt


from app.core.logging import workflow_logger

@workflow_logger.connect_module(default_outcome='success', policies={
    'ainvoke': {'input': lambda args: dict(prompt_source=args['source'].value)},
    'ainvoke_messages': {'input': lambda args: dict(prompt_source=args['source'].value, tool_count=len(args.get('tools') or []))},
})
class MentraLLM:
    """Build and invoke every model request under an explicit internal workflow.

    Workflow code selects the source. The model/user cannot select a prompt source.
    Optional system context stays data, separate from versioned prompt instructions.
    """

    def __init__(self, model_factory: ModelFactory) -> None:
        self.model_factory = model_factory

    def messages(self, source: PromptSource, inputs: str | Mapping[str, Any], *,
                 system_context: str | None = None,
                 additional_sources: Sequence[PromptSource] = ()) -> list[BaseMessage]:
        payload = (inputs if isinstance(inputs, str) else
                   json.dumps(inputs.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
                   if isinstance(inputs, BaseModel) else
                   json.dumps(inputs, ensure_ascii=False, separators=(",", ":")))
        system = "\n\n".join(get_system_prompt(prompt_source)
                              for prompt_source in (source, *additional_sources))
        if system_context:
            system = f"{system}\n\n{system_context}"
        return [SystemMessage(content=system), HumanMessage(content=payload)]

    def _model(self, source: PromptSource, output_schema: type[BaseModel] | None, *, output_tokens=None):
        from .token_policy import output_budget
        model = (self.model_factory.get_model(output_tokens=output_tokens or output_budget(source, self.model_factory._settings),
                    maximum_retries=0 if source in (PromptSource.CHAT_SUMMARY, PromptSource.MEMORY_SUMMARY, PromptSource.ASSESSMENT_GRADING) else None,
                    model_name=self.model_factory._settings.ai_vision_model if source is PromptSource.ASSESSMENT_TRANSCRIPTION else None)
                 if isinstance(self.model_factory, ModelFactory) else self.model_factory.get_model())
        if output_schema is not None:
            from urllib.parse import urlsplit
            json_review=(source in (PromptSource.ASSESSMENT_CHOICE_REVIEW, PromptSource.COURSE_GENERATION, PromptSource.COURSE_REVIEW) and isinstance(self.model_factory,ModelFactory)
                and urlsplit(self.model_factory._settings.ai_base_url).hostname=='api.deepseek.com')
            return model.with_structured_output(output_schema, method="json_mode" if json_review else "function_calling",
                **({'include_raw': True} if isinstance(self.model_factory, ModelFactory) else {}))
        return model

    async def ainvoke(self, source: PromptSource, inputs: str | Mapping[str, Any], *,
                      system_context: str | None = None,
                      additional_sources: Sequence[PromptSource] = (),
                      output_schema: type[BaseModel] | None = None, output_tokens: int | None = None):
        """Invoke the shared provider component with source-specific instructions."""
        from .token_policy import check_input, log_usage, reserve_workflow
        text_repair = (
            source is PromptSource.COURSE_GENERATION and output_schema is not None
            and isinstance(inputs, Mapping) and inputs.get('repair_format') == 'json_object'
        )
        from urllib.parse import urlsplit
        course_json = (source in (PromptSource.COURSE_GENERATION, PromptSource.COURSE_REVIEW) and output_schema is not None
                       and isinstance(self.model_factory, ModelFactory)
                       and urlsplit(self.model_factory._settings.ai_base_url).hostname == 'api.deepseek.com')
        if text_repair or course_json:
            schema = json.dumps(output_schema.model_json_schema(), ensure_ascii=False, separators=(',', ':'))
            instruction = f'Return only one JSON object conforming to this JSON schema.\n{schema}'
            system_context = f'{system_context}\n{instruction}' if system_context else instruction
        prepared = self.messages(source, inputs, system_context=system_context, additional_sources=additional_sources)
        config = getattr(self.model_factory, '_settings', None)
        if output_tokens is not None:
            from .token_policy import output_budget
            from app.core.config import settings
            effective = config or settings
            if source is not PromptSource.ASSESSMENT_GRADING or not 512 <= output_tokens <= output_budget(source, effective):
                raise ValueError('Invalid grading output reserve')
            config = effective.model_copy(update={'assessment_grading_output_tokens': output_tokens})
        tool_schema = None if text_repair else output_schema
        cost = check_input(prepared, source, tools=[tool_schema] if tool_schema and not course_json else None,
                           **({'config': config} if config else {}))
        reserve_workflow(source, cost, **({'config': config} if config else {}))
        model = self._model(source, tool_schema, output_tokens=output_tokens)
        from .provider_invocation import invoke_provider
        result = await invoke_provider(model, prepared, maximum_attempts=1 if source in (PromptSource.CHAT_SUMMARY, PromptSource.MEMORY_SUMMARY, PromptSource.ASSESSMENT_GRADING) else getattr(config, 'ai_max_retries', 2) + 1)
        if output_schema and isinstance(result, dict) and 'raw' in result and 'parsed' in result:
            log_usage(result['raw'], source, cost)
            if source is PromptSource.MEMORY_SUMMARY and getattr(result['raw'], 'response_metadata', {}).get('finish_reason') == 'length':
                raise ValueError('Truncated memory summary')
            if result.get('parsing_error') or result['parsed'] is None:
                from .structured_result import candidate
                result = candidate(result['raw'],output_schema)
            else:
                result = result['parsed']
        else:
            log_usage(result, source, cost)
        if output_schema is not None:
            from .structured_result import candidate, validate
            if text_repair:
                result = candidate(result, output_schema)
            return validate(result,output_schema,assessment=source is PromptSource.ASSESSMENT_GENERATION)
        return result

    async def ainvoke_messages(self, source: PromptSource, messages: Sequence[BaseMessage], *,
                               output_schema: type[BaseModel] | None = None,
                               additional_sources: Sequence[PromptSource] = (),
                               system_context: str | None = None,
                               tools: Sequence | None = None, tool_choice=None, on_delta=None):
        """Use a registered source prompt with ordered chat turns and optional data."""
        system_messages = [message for message in messages if isinstance(message, SystemMessage)]
        if system_messages:
            # Existing server-owned system context (such as learner packets) is
            # retained after the selected source prompt, never instead of it.
            context = "\n\n".join(str(message.content) for message in system_messages)
            if system_context:
                context += '\n\n' + system_context
            turns = [message for message in messages if not isinstance(message, SystemMessage)]
            system = "\n\n".join(get_system_prompt(prompt_source)
                                    for prompt_source in (source, *additional_sources))
            prepared: list[BaseMessage] = [SystemMessage(content=f"{system}\n\n{context}"), *turns]
        else:
            system = "\n\n".join(get_system_prompt(prompt_source)
                                    for prompt_source in (source, *additional_sources))
            if system_context:
                system = f"{system}\n\n{system_context}"
            prepared = [SystemMessage(content=system), *messages]
        from .token_policy import check_input, log_usage, reserve_workflow
        config = getattr(self.model_factory, '_settings', None)
        cost = check_input(prepared, source, tools=[*(tools or []), *([output_schema] if output_schema else [])],
                           **({'config': config} if config else {}))
        reserve_workflow(source, cost, **({'config': config} if config else {}))
        model = self._model(source, output_schema)
        if tools:
            if not callable(getattr(model,'bind_tools',None)):
                raise NotImplementedError('Configured model does not support tool binding.')
            model = model.bind_tools(tools, **({'tool_choice': tool_choice} if tool_choice is not None else {}))
        from .provider_invocation import invoke_provider
        try:
            result = await invoke_provider(model, prepared, on_delta=None if output_schema else on_delta,
                                           maximum_attempts=getattr(config, 'ai_max_retries', 2) + 1)
        except Exception as error:
            from .image_fallback import chat_image_fallback, has_images, recoverable_image_failure
            fallback = chat_image_fallback.get()
            if not has_images(prepared) or not recoverable_image_failure(error):
                raise
            from .source_visuals import fallback_images
            source_recovered = fallback_images(prepared)
            if fallback is None and not source_recovered:
                raise
            if on_delta is not None:
                await on_delta(None)
            if fallback is not None:
                await fallback(prepared)
            cost = check_input(prepared, source, tools=[*(tools or []), *([output_schema] if output_schema else [])],
                               **({'config': config} if config else {}))
            reserve_workflow(source, cost, **({'config': config} if config else {}))
            result = await invoke_provider(model, prepared, on_delta=None if output_schema else on_delta,
                                           maximum_attempts=getattr(config, 'ai_max_retries', 2) + 1)
        if output_schema and isinstance(result, dict) and 'raw' in result and 'parsed' in result:
            log_usage(result['raw'], source, cost)
            if result.get('parsing_error') or result['parsed'] is None:
                from .structured_result import candidate
                result = candidate(result['raw'],output_schema)
            else:
                result = result['parsed']
        else:
            log_usage(result, source, cost)
        if output_schema is not None:
            from .structured_result import validate
            return validate(result,output_schema,assessment=source is PromptSource.ASSESSMENT_GENERATION)
        return result
