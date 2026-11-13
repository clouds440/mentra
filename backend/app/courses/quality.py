"""Review and narrowly correct an outline before it reaches the publication screen."""

from typing import Annotated

from langchain_core.exceptions import OutputParserException
from pydantic import Field, ValidationError

from app.core.exceptions import AppError
from app.courses.curriculum import Contract, Key
from app.courses.repositories.generation import GeneratedCourse
from app.langchain.prompts import PromptSource


class ObjectiveFix(Contract):
    lesson_key: Key
    objective_key: Key
    issue: Annotated[str, Field(min_length=1, max_length=300)]
    outcome: Annotated[str, Field(min_length=1, max_length=600)]


class OutlineReview(Contract):
    objective_fixes: tuple[ObjectiveFix, ...] = Field(max_length=8)
    blockers: tuple[Annotated[str, Field(min_length=1, max_length=300)], ...] = Field(max_length=6)


async def review_outline(reviewer, outline, context, validate):
    async def check(candidate):
        request = {
            'brief': context['brief'], 'source_only': context['source_only'],
            'evidence': context['evidence'], 'outline': candidate.model_dump(mode='json'),
        }
        try:
            return await reviewer.ainvoke(PromptSource.COURSE_REVIEW, request, output_schema=OutlineReview)
        except (OutputParserException, ValidationError):
            return await reviewer.ainvoke(PromptSource.COURSE_REVIEW, request | {
                'format_reminder': 'Return both arrays objective_fixes and blockers. Use an empty array when there are no items.',
            }, output_schema=OutlineReview)

    def rejected():
        return AppError('COURSE_OUTLINE_REVIEW_FAILED', 'The outline could not pass the quality check. Retry or narrow the course brief.', 422)

    review = await check(outline)
    if review.blockers:
        raise rejected()
    if not review.objective_fixes:
        return outline
    updated = outline.model_dump(mode='json')
    objectives = {
        (lesson['key'], objective['key']): objective
        for module in updated['curriculum']['modules'] for lesson in module['sessions']
        for objective in lesson['objectives']
    }
    fixes = {(fix.lesson_key, fix.objective_key): fix.outcome for fix in review.objective_fixes}
    if len(fixes) != len(review.objective_fixes) or not fixes.keys() <= objectives.keys():
        raise rejected()
    for identity, outcome in fixes.items():
        objectives[identity]['outcome'] = outcome
    try:
        corrected = GeneratedCourse.model_validate(updated)
        validate(corrected)
    except (ValidationError, AppError) as error:
        raise rejected() from error
    result = await check(corrected)
    if result.blockers or result.objective_fixes:
        raise rejected()
    return corrected
