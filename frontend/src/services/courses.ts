import { apiRequest } from './api';
import type { ChatMessageData } from '../types/chat';

export type CoursePolicy = 'linear' | 'linear_passing' | 'nonlinear';

export interface CourseBrief {
  goal: string;
  session_count: number;
  minutes_per_session: number;
  policy: CoursePolicy;
  passing_percent: number | null;
  document_ids: string[];
  replacement?: { course_id: string; expected_revision: number; module_id?: string | null; session_id?: string | null };
}

export interface CourseReplacementOptions extends CourseBrief {
  materials: { id: string; title: string }[];
}

interface DraftLesson {
  key: string;
  title: string;
  effort_minutes: number;
  objectives: { key: string; outcome: string }[];
  assessment?: { objective_keys: string[]; required: boolean } | null;
}

export interface CourseDraft {
  id: string;
  state: 'queued' | 'running' | 'review' | 'failed' | 'cancelled' | 'published' | 'duplicate';
  brief: CourseBrief;
  error_code: string | null;
  completed_modules?: number;
  total_modules?: number;
  duplicate_course?: { id: string; title: string; archived_at: string | null };
  course_id?: string;
  digest?: string;
  curriculum?: {
    title: string;
    modules: { key: string; title: string; sessions: DraftLesson[] }[];
    dependencies?: { prerequisite: string; dependent: string; kind: 'mandatory' | 'advisory' }[];
  };
  provenance?: { session_key: string; title: string; document_id: string }[];
}

export interface CourseSummary {
  id: string;
  title: string;
  goal: string;
  policy: CoursePolicy;
  passing_percent?: number | null;
  allow_waivers?: boolean;
  revision: number;
  status: 'ready' | CourseAttempt['status'];
  archived_at: string | null;
  lifecycle_version: number;
  study_guidance?: LessonGuidance;
  adaptive_guidance?: boolean;
}

export interface CourseLesson {
  id: string;
  title: string;
  module_id: string;
  module_title: string;
  effort_minutes: number;
  assessment_requirement: 'none' | 'optional' | 'required';
  objectives: { id: string; outcome: string; assessment_target?: boolean }[];
  sources: { document_id: string; title: string }[];
}

export interface CoursePage {
  course: CourseSummary;
  sessions: CourseLesson[];
  next_cursor: string | null;
}

export interface CourseAttempt {
  id: string;
  revision: number;
  number: number;
  progress_version: number;
  policy?: CoursePolicy;
  allow_waivers?: boolean;
  status: 'in_progress' | 'paused' | 'completed' | 'ended';
}

export type LessonGuidance = 'balanced' | 'more_guidance' | 'more_challenge';

export interface CourseStudyStats {
  study_minutes: number;
  sessions_logged: number;
  study_days: number;
  tests_graded: number;
  test_accuracy: number | null;
}

export interface CourseProgress {
  guidance_adaptation_available?: boolean;
  stats?: (CourseStudyStats & { days_since_start: number; lesson_scores: Record<string, number> }) | null;
  course: CourseSummary;
  attempt: CourseAttempt | null;
  history: CourseAttempt[];
  lessons: {
    session_id: string; title: string; module_id: string; module_title: string;
    kind: 'teaching' | 'assessment_only';
    due_on: string | null;
    missed_at: string | null;
    missed_count?: number | null;
    blocked_by?: string[];
    guidance?: LessonGuidance;
    guidance_source?: 'default' | 'manual' | 'adaptive';
    presented_objectives?: number;
    practiced_objectives?: number;
    covered_elsewhere?: boolean;
    assessment_qualification?: 'pending' | 'qualified' | 'review';
    status: 'not_started' | 'studying' | 'completed' | 'skipped' | 'waived';
    assessment_requirement: 'none' | 'optional' | 'required';
  }[];
  activity: { id: string; session_id: string; kind: string; reason?: string; occurred_at: string }[];
  execution?: { id: string; session_id: string; kind: string } | null;
  review_execution?: { id: string; session_id: string; kind: string } | null;
}

export type CourseAction = 'start' | 'complete' | 'skip' | 'revisit' | 'repeat' | 'waive';
export interface CourseConversation {
  conversation: { id: string; revision: number };
  items: (ChatMessageData & { sequence: number })[];
  turn?: { id: string; attempt: number; state: 'RUNNING' | 'SUCCEEDED' | 'FAILED'; error?: string; can_retry?: boolean; can_stop?: boolean; can_resume?: boolean } | null;
  has_more: boolean;
  incremental?: boolean;
  next_cursor?: number | null;
}

const base = '/api/v1/courses';

export type ReplacementScope = { module_id?: string; session_id?: string };

export const readCourseReplacement = (course: string, scope: ReplacementScope, signal: AbortSignal) =>
  apiRequest<CourseReplacementOptions>(`${base}/${encodeURIComponent(course)}/replacement-options?${new URLSearchParams(scope)}`, { signal });
const post = <T>(path: string, body?: unknown) =>
  apiRequest<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) =>
  apiRequest<T>(path, { method: 'PATCH', body: JSON.stringify(body) });

export function listCourses(query: string, signal: AbortSignal, before?: string, archived = false) {
  const params = new URLSearchParams({ query });
  if (before) params.set('before', before);
  if (archived) params.set('archived', 'true');
  return apiRequest<{ items: CourseSummary[]; next_cursor: string | null }>(`${base}?${params}`, { signal });
}

export function readCourse(id: string, query: string, signal: AbortSignal, after?: string) {
  const params = new URLSearchParams({ query });
  if (after) params.set('after', after);
  return apiRequest<CoursePage>(`${base}/${encodeURIComponent(id)}/page?${params}`, { signal });
}

export const listCourseDrafts = (signal: AbortSignal) => apiRequest<CourseDraft[]>(`${base}/generation`, { signal });
export const readCourseDraft = (id: string, signal: AbortSignal) => apiRequest<CourseDraft>(`${base}/generation/${id}`, { signal });
export const generateCourse = (operationId: string, brief: CourseBrief) =>
  post<CourseDraft>(`${base}/generation`, { operation_id: operationId, brief });
export const changeCourseDraft = (id: string, action: 'retry' | 'cancel') =>
  post<CourseDraft>(`${base}/generation/${id}/${action}`);
export const publishCourse = (id: string, digest: string) => post<CourseDraft>(`${base}/generation/${id}/publish`, { digest });
export function getCourseProgress(course: string, attempt: string | null, signal: AbortSignal, includeStats = false) {
  const params = new URLSearchParams();
  if (attempt) params.set('attempt_id', attempt);
  if (includeStats) params.set('include_stats', 'true');
  return apiRequest<CourseProgress>(`${base}/${course}/progress${params.size ? '?' + params : ''}`, { signal });
}
export const startCourseAttempt = (course: string, revision: number, operationId: string) =>
  post(`${base}/${course}/attempts`, { revision, operation_id: operationId });
export const actOnCourseLesson = (course: string, attempt: CourseAttempt, session: string, action: CourseAction, operationId: string, reason?: string) =>
  post(`${base}/${course}/attempts/${attempt.id}/sessions/${session}/actions`, {
    action, expected_version: attempt.progress_version, operation_id: operationId, reason,
  });
export const setLessonGuidance = (course: string, attempt: CourseAttempt, lesson: string, guidance: LessonGuidance, operationId: string) =>
  patch<{ guidance: LessonGuidance; version: number }>(`${base}/${course}/attempts/${attempt.id}/sessions/${lesson}/guidance`, {
    guidance, expected_version: attempt.progress_version, operation_id: operationId,
  });
export const readCourseConversation = (course: string, attempt: string, signal: AbortSignal, before?: number, incremental = false) =>
  apiRequest<CourseConversation>(
    `${base}/${course}/attempts/${attempt}/mode${before ? `?before=${before}` : incremental ? '?incremental=true' : ''}`, { signal },
  );
export const sendCourseTurn = (course: string, attempt: CourseAttempt, execution: string, revision: number,
                               content: string, id: string, retry = false, references: string[] = [], attachments: string[] = []) =>
  post<CourseConversation>(`${base}/${course}/attempts/${attempt.id}/mode/turns`, {
    client_turn_id: id, execution_id: execution, progress_version: attempt.progress_version,
    conversation_revision: revision, content, retry, course_references: references, attachment_ids: attachments,
  });
export const stopCourseTurn = (course: string, attempt: CourseAttempt, turn: NonNullable<CourseConversation['turn']>) =>
  post<CourseConversation>(`${base}/${course}/attempts/${attempt.id}/mode/turns/${turn.id}/stop`, { attempt: turn.attempt });
export const resumeCourseTurn = (course: string, attempt: CourseAttempt, execution: string, page: CourseConversation) =>
  post<CourseConversation>(`${base}/${course}/attempts/${attempt.id}/mode/turns/${page.turn!.id}/resume`, {
    execution_id: execution, progress_version: attempt.progress_version, attempt: page.turn!.attempt,
    expected_revision: page.conversation.revision,
  });
export interface CourseAssessmentStatus {
  job_id: string | null;
  assessment_id: string | null;
  qualified: boolean;
  percent?: number;
}
export const requestCourseAssessment = (course: string, attempt: CourseAttempt, execution: string) =>
  post<{ id: string }>(`${base}/${course}/attempts/${attempt.id}/assessment`, {
    execution_id: execution, progress_version: attempt.progress_version,
  });
export const readCourseAssessment = (course: string, attempt: string, lesson: string, execution: string, signal: AbortSignal) =>
  apiRequest<CourseAssessmentStatus | null>(`${base}/${course}/attempts/${attempt}/sessions/${lesson}/assessment?execution_id=${execution}`, { signal });

export interface CourseScheduleSettings {
  timezone: string;
  reminders: boolean;
  revision: number;
}
export const readCourseSchedule = (course: string, signal: AbortSignal) =>
  apiRequest<CourseScheduleSettings>(`${base}/${course}/reminders`, { signal });
export const saveCourseSchedule = (course: string, settings: CourseScheduleSettings, timezone: string, reminders: boolean) =>
  patch<CourseScheduleSettings>(`${base}/${course}/reminders`, { timezone, reminders, expected_revision: settings.revision });
export const planCourseLesson = (course: string, attempt: CourseAttempt, lesson: string, dueOn: string | null) =>
  patch(`${base}/${course}/attempts/${attempt.id}/sessions/${lesson}/schedule`, { due_on: dueOn, expected_version: attempt.progress_version });
export const changeCourseLifecycle = (course: CourseSummary, action: 'archive' | 'restore' | 'delete', confirmation?: string) =>
  post(`${base}/${course.id}/lifecycle`, { action, expected_version: course.lifecycle_version, confirmation });

export const saveCourseGuidance = (course: CourseSummary, guidance: LessonGuidance, adaptive: boolean | undefined, operationId: string) =>
  patch<Pick<CourseSummary, 'study_guidance' | 'adaptive_guidance' | 'lifecycle_version'>>(`${base}/${course.id}/guidance`, {
    guidance, adaptive, operation_id: operationId, expected_version: course.lifecycle_version,
  });
export interface LessonRevision {
  operation_id: string;
  revision: number;
  title: string;
  effort_minutes: number;
  confirm?: string;
  apply_to_current?: boolean;
  move?: 'earlier' | 'later';
  objectives?: { key: string | null; outcome: string; assessment_target: boolean }[];
}
export const changeLessonRevision = (course: string, lesson: string, command: LessonRevision) =>
  post<{ digest: string; revision: number; applied: boolean; adjacent_lesson?: string }>(
    `${base}/${course}/sessions/${lesson}/${command.confirm ? 'revision' : 'revision-preview'}`, command,
  );

export type ModuleRevision = Pick<LessonRevision, 'operation_id' | 'revision' | 'title' | 'move' | 'confirm'>;

export const changeModuleRevision = (course: string, module: string, command: ModuleRevision) =>
  post<{ digest: string; revision: number; applied: boolean; adjacent_module?: string }>(
    `${base}/${course}/modules/${module}/${command.confirm ? 'revision' : 'revision-preview'}`, command,
  );


export interface CoursePolicyRevision {
  operation_id: string;
  revision: number;
  policy: CoursePolicy;
  passing_percent: number | null;
  allow_waivers: boolean;
  confirm?: string;
}

export const changeCoursePolicy = (course: string, command: CoursePolicyRevision) =>
  post<{ digest: string; revision: number; applied: boolean }>(
    `${base}/${course}/${command.confirm ? 'policy' : 'policy-preview'}`, command,
  );

export interface LearningStats extends CourseStudyStats {
  courses_completed: number;
  courses_saved: number;
  lessons_finished: number;
  recently_completed: { id: string; title: string; completed_at: string }[];
}

export const getLearningStats = (signal: AbortSignal) => apiRequest<LearningStats>(`${base}/overview`, { signal });
