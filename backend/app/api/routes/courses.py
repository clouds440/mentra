from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from starlette.concurrency import run_in_threadpool

from app.chat.schemas import SendTurn, StopTurn
from app.chat.generation import generate_reply
from app.courses.repositories.assessment import CourseAssessmentRequest
from app.core.exceptions import AppError
from app.courses.repositories.generation import GenerateCourse, PublishCourse
from app.courses.repositories.lifecycle import CourseLifecycleCommand
from app.courses.repositories.progression import CourseGuidance, LessonGuidance, SessionCommand, StartAttempt
from app.courses.repositories.revision import ReviseLesson, ReviseModule, RevisePolicy
from app.courses.repositories.teaching import CourseResume, CourseSend, course_mode, validated_observations
from app.courses.repositories.scheduling import CourseScheduleSettings, PlanLesson
from app.rag.schemas import ChatSelection
from app.student_profile.dependencies import require_onboarded_identity

router = APIRouter(prefix='/courses', tags=['courses'])


@router.get('')
def course_list(request: Request, query: str = Query('', max_length=160), before: UUID | None = None,
                limit: int = Query(20, ge=1, le=40), archived: bool = False, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_reader.list(identity.learner_id, query.strip(), str(before) if before else None, limit, archived)


@router.get('/generation')
def drafts(request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_generation.recent(identity.learner_id)


@router.post('/generation', status_code=202)
def generate(command: GenerateCourse, request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_generation.enqueue(identity.learner_id, command)


@router.get('/generation/{job_id}')
def generation_status(job_id: UUID, request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_generation.get(identity.learner_id, str(job_id))


@router.post('/generation/{job_id}/publish')
def publish(job_id: UUID, command: PublishCourse, request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_generation.publish(identity.learner_id, str(job_id), command)


@router.post('/generation/{job_id}/{action}')
def change(job_id: UUID, action: Literal['cancel', 'retry'], request: Request,
           identity=Depends(require_onboarded_identity)):
    return request.app.state.course_generation.change(identity.learner_id, str(job_id), action)


@router.get('/overview')
def overview(request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_reader.overview(identity.learner_id)


@router.get('/{course_id}/page')
def page(course_id: UUID, request: Request, query: str = Query('', max_length=160),
         after: str | None = Query(None, max_length=35), limit: int = Query(24, ge=1, le=40),
         identity=Depends(require_onboarded_identity)):
    cursor = None
    if after is not None:
        try:
            parts = tuple(int(value) for value in after.split(':'))
            if len(parts) != 3 or any(value < 0 for value in parts):
                raise ValueError()
            cursor = parts
        except ValueError:
            raise AppError('COURSE_CURSOR_INVALID', 'Refresh the outline and try again.', 422) from None
    return request.app.state.course_reader.page(identity.learner_id, str(course_id), query.strip(), cursor, limit)


@router.get('/{course_id}/replacement-options')
def replacement_options(course_id: UUID, request: Request, module_id: UUID | None = None, session_id: UUID | None = None,
                        identity=Depends(require_onboarded_identity)):
    if module_id and session_id:
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'Choose either a module or a lesson.', 422)
    return request.app.state.course_reader.replacement_options(
        identity.learner_id, str(course_id), module_id=str(module_id) if module_id else None,
        session_id=str(session_id) if session_id else None,
    )


@router.get('/{course_id}/progress')
def progress(course_id: UUID, request: Request, attempt_id: UUID | None = None, include_stats: bool = False,
             identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.get(
        identity.learner_id, str(course_id), str(attempt_id) if attempt_id else None, include_stats=include_stats,
    )


@router.post('/{course_id}/attempts', status_code=201)
def start_attempt(course_id: UUID, command: StartAttempt, request: Request,
                  identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.start(identity.learner_id, str(course_id), command)


@router.post('/{course_id}/attempts/{attempt_id}/sessions/{session_id}/actions')
def session_action(course_id: UUID, attempt_id: UUID, session_id: UUID, command: SessionCommand, request: Request,
                   identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.action(
        identity.learner_id, str(course_id), str(attempt_id), str(session_id), command,
    )


@router.patch('/{course_id}/guidance')
def course_guidance(course_id: UUID, command: CourseGuidance, request: Request,
                    identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.set_course_guidance(identity.learner_id, str(course_id), command)


@router.patch('/{course_id}/attempts/{attempt_id}/sessions/{session_id}/guidance')
def lesson_guidance(course_id: UUID, attempt_id: UUID, session_id: UUID, command: LessonGuidance, request: Request,
                    identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.set_guidance(
        identity.learner_id, str(course_id), str(attempt_id), str(session_id), command,
    )


@router.get('/{course_id}/attempts/{attempt_id}/mode')
def mode_history(course_id: UUID, attempt_id: UUID, request: Request, turn_id: UUID | None = None,
                 before: int | None = Query(None, ge=1), incremental: bool = False,
                 identity=Depends(require_onboarded_identity)):
    state = request.app.state
    owner = identity.learner_id
    scope = state.course_teaching.resolve(owner, str(course_id), str(attempt_id))
    with course_mode(scope):
        repository = state.conversation_service.repository
        if before is not None:
            return repository.history(owner, scope.conversation_id, before=before)
        return repository.status(owner, scope.conversation_id, str(turn_id) if turn_id else None, incremental=incremental)


@router.post('/{course_id}/attempts/{attempt_id}/mode/turns', status_code=202)
async def mode_send(course_id: UUID, attempt_id: UUID, command: CourseSend, request: Request,
                    identity=Depends(require_onboarded_identity)):
    state = request.app.state
    owner = identity.learner_id
    scope = await run_in_threadpool(state.course_teaching.resolve, owner, str(course_id), str(attempt_id), command)
    # Build the capsule before admission so missing source material never leaves a pending turn.
    capsule = await run_in_threadpool(state.course_teaching.capsule, scope, command.content)
    document_ids = capsule['library_document_ids']
    turn = SendTurn(conversation_id=scope.conversation_id, client_turn_id=command.client_turn_id,
                    expected_revision=command.conversation_revision, content=command.content, retry=command.retry,
                    course_references=list(command.course_references),
                    attachment_ids=list(command.attachment_ids),
                    retrieval=ChatSelection(mode='SOURCE_SPECIFIC', document_ids=document_ids) if document_ids else ChatSelection())

    with course_mode(scope):
        return await state.conversation_service.send(
            owner, turn, lesson_reply(request, identity, capsule), with_scope=True, wait=False,
        )


def lesson_reply(request, identity, capsule):
    async def teach(messages, selection, history_scope):
        history_scope['course_capsule'] = capsule
        response = await generate_reply(messages, ChatSelection(**selection), request, identity,
                                        request.app.state.conversation_service.policy, history_scope)
        result = response.model_dump(mode='json')
        user_text = next((value for role, value in reversed(messages) if role == 'user'), '')
        result['_course_observations'] = validated_observations(
            capsule, history_scope.get('course_observations', ()), user_text, response.content,
        )
        result['_course_sources'] = capsule['pinned_sources']
        return result
    return teach


@router.post('/{course_id}/attempts/{attempt_id}/mode/turns/{turn_id}/stop')
async def stop_course_turn(course_id: UUID, attempt_id: UUID, turn_id: UUID, command: StopTurn, request: Request,
                           identity=Depends(require_onboarded_identity)):
    state = request.app.state
    owner = identity.learner_id
    scope = await run_in_threadpool(state.course_teaching.resolve, owner, str(course_id), str(attempt_id))
    with course_mode(scope):
        return await state.conversation_service.stop(owner, scope.conversation_id, str(turn_id), command.attempt)


@router.post('/{course_id}/attempts/{attempt_id}/mode/turns/{turn_id}/resume')
async def resume_course_turn(course_id: UUID, attempt_id: UUID, turn_id: UUID, command: CourseResume, request: Request,
                             identity=Depends(require_onboarded_identity)):
    state = request.app.state
    owner = identity.learner_id
    scope = await run_in_threadpool(state.course_teaching.resolve, owner, str(course_id), str(attempt_id), command)
    capsule = await run_in_threadpool(state.course_teaching.capsule, scope, command.instruction or '')
    with course_mode(scope):
        return await state.conversation_service.resume(
            owner, scope.conversation_id, str(turn_id), command, lesson_reply(request, identity, capsule),
        )


@router.post('/{course_id}/attempts/{attempt_id}/assessment', status_code=202)
async def request_assessment(course_id: UUID, attempt_id: UUID, command: CourseAssessmentRequest, request: Request,
                             identity=Depends(require_onboarded_identity)):
    state = request.app.state
    scope = await run_in_threadpool(state.course_teaching.resolve, identity.learner_id, str(course_id), str(attempt_id), command)
    return await state.course_assessments.enqueue(scope)


@router.get('/{course_id}/attempts/{attempt_id}/sessions/{session_id}/assessment')
def assessment_status(course_id: UUID, attempt_id: UUID, session_id: UUID, request: Request, execution_id: UUID | None = None,
                      identity=Depends(require_onboarded_identity)):
    return request.app.state.course_progression.assessment_status(
        identity.learner_id, str(course_id), str(attempt_id), str(session_id),
        str(execution_id) if execution_id else None,
    )


@router.get('/{course_id}/reminders')
def reminder_settings(course_id: UUID, request: Request, identity=Depends(require_onboarded_identity)):
    return request.app.state.course_scheduling.get_settings(identity.learner_id, str(course_id))


@router.patch('/{course_id}/reminders')
def update_reminders(course_id: UUID, command: CourseScheduleSettings, request: Request,
                     identity=Depends(require_onboarded_identity)):
    return request.app.state.course_scheduling.set_settings(identity.learner_id, str(course_id), command)


@router.patch('/{course_id}/attempts/{attempt_id}/sessions/{session_id}/schedule')
def schedule_lesson(course_id: UUID, attempt_id: UUID, session_id: UUID, command: PlanLesson, request: Request,
                    identity=Depends(require_onboarded_identity)):
    return request.app.state.course_scheduling.plan(identity.learner_id, str(course_id), str(attempt_id), str(session_id), command)


@router.post('/{course_id}/lifecycle')
def course_lifecycle(course_id: UUID, command: CourseLifecycleCommand, request: Request,
                     identity=Depends(require_onboarded_identity)):
    return request.app.state.course_lifecycle.change(identity.learner_id, str(course_id), command)


@router.post('/{course_id}/sessions/{session_id}/revision-preview')
def preview_revision(course_id: UUID, session_id: UUID, command: ReviseLesson, request: Request,
                     identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.preview(identity.learner_id, str(course_id), str(session_id), command)


@router.post('/{course_id}/sessions/{session_id}/revision')
def apply_revision(course_id: UUID, session_id: UUID, command: ReviseLesson, request: Request,
                   identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.apply(identity.learner_id, str(course_id), str(session_id), command)


@router.post('/{course_id}/modules/{module_id}/revision-preview')
def preview_module_revision(course_id: UUID, module_id: UUID, command: ReviseModule, request: Request,
                            identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.preview(identity.learner_id, str(course_id), str(module_id), command)


@router.post('/{course_id}/modules/{module_id}/revision')
def apply_module_revision(course_id: UUID, module_id: UUID, command: ReviseModule, request: Request,
                          identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.apply(identity.learner_id, str(course_id), str(module_id), command)


@router.post('/{course_id}/policy-preview')
def preview_policy(course_id: UUID, command: RevisePolicy, request: Request,
                   identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.preview(identity.learner_id, str(course_id), None, command)


@router.post('/{course_id}/policy')
def apply_policy(course_id: UUID, command: RevisePolicy, request: Request,
                 identity=Depends(require_onboarded_identity)):
    return request.app.state.course_revisions.apply(identity.learner_id, str(course_id), None, command)
