import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { BookOpen, CircleCheck, RotateCcw } from 'lucide-react';
import { Button, Dialog, Input, Select, Toggle } from '../ui';
import { LearningStatCards, number, studyCards } from './LearningStatCards';
import { useLatestAssessmentAttempt } from '../../stores/assessmentSession';
import { ProgressBar } from '../ui/ProgressBar';
import { PageSkeleton } from '../workspace/PageShell';
import {
  actOnCourseLesson, getCourseProgress, readCourseAssessment, requestCourseAssessment, startCourseAttempt,
  planCourseLesson, readCourseSchedule, saveCourseGuidance, saveCourseSchedule, setLessonGuidance,
  type CourseAction, type CourseAssessmentStatus, type CourseAttempt, type CourseProgress, type CourseScheduleSettings, type CourseSummary, type LessonGuidance,
} from '../../services/courses';

const status = { not_started: 'Upcoming', studying: 'Studying', completed: 'Completed', skipped: 'Skipped', waived: 'Waived' };
const eventLabel: Record<string, string> = {
  started: 'Started', presented: 'Mentra taught', completed: 'Completed', skipped: 'Skipped',
  outline_updated: 'Outline updated', revisited: 'Revisited', repeated: 'Repeated', waived: 'Waived', missed: 'Missed',
};
const explain = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong. Try again.';
const CourseConversationPanel = lazy(() => import('./CourseConversationPanel').then(module => ({ default: module.CourseConversationPanel })));
const CourseOutcomeCharts = lazy(() => import('./CourseOutcomeCharts').then(module => ({ default: module.CourseOutcomeCharts })));
const AssessmentGenerationCard = lazy(() => import('../assessments/AssessmentGenerationCard').then(module => ({ default: module.AssessmentGenerationCard })));

export function CourseStudy({ courseId, initialProgress, onConversationStart, onCourseSettingsChanged, readOnly = false }: {
  courseId: string; initialProgress?: CourseProgress; onConversationStart?: () => void; readOnly?: boolean;
  onCourseSettingsChanged?: (value: Awaited<ReturnType<typeof saveCourseGuidance>>) => void;
}) {
  const [progress, setProgress] = useState<CourseProgress | undefined>(initialProgress);
  const [selection, setSelection] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [finishedLesson, setFinishedLesson] = useState<{ id: string; title: string }>();
  const [plannedLesson, setPlannedLesson] = useState<string>();
  const [date, setDate] = useState('');
  const [waiver, setWaiver] = useState<{ id: string; title: string; reason: string }>();
  const [showReminders, setShowReminders] = useState(false);
  const [showGuidance, setShowGuidance] = useState(false);
  const [historyAttempt, setHistoryAttempt] = useState<string>();
  const course = progress?.course ?? initialProgress?.course;
  const operation = useRef<{ key: string; id: string } | null>(null);

  useEffect(() => {
    if (initialProgress && !selection && !reload) {
      setProgress(initialProgress);
      return;
    }
    const controller = new AbortController();
    void getCourseProgress(courseId, selection, controller.signal, readOnly).then(result => {
      if (!controller.signal.aborted) { setProgress(result); setBusy(false); }
    }).catch(reason => { if (!controller.signal.aborted) { setError(explain(reason)); setBusy(false); } });
    return () => controller.abort();
  }, [courseId, selection, reload, initialProgress, readOnly]);

  async function perform(action: CourseAction | 'new', lesson?: string, reason?: string) {
    if (!course || busy || action !== 'new' && (!progress?.attempt || !lesson)) return;
    const attempt = progress?.attempt;
    const key = JSON.stringify([action, lesson, attempt?.progress_version, reason]);
    if (operation.current?.key !== key) operation.current = { key, id: crypto.randomUUID() };
    setError(''); setBusy(true);
    try {
      if (action === 'new') await startCourseAttempt(course.id, course.revision, operation.current.id);
      else await actOnCourseLesson(course.id, attempt!, lesson!, action, operation.current.id, reason);
      if (action === 'waive') setWaiver(undefined);
      const title = progress?.lessons.find(item => item.session_id === lesson)?.title;
      if (action === 'complete' && lesson && title &&
          progress?.lessons.find(item => item.session_id === lesson)?.status !== 'completed') {
        setFinishedLesson({ id: lesson, title });
      }
      if (action === 'start' || action === 'new') setFinishedLesson(undefined);
      operation.current = null;
      if (action === 'new') setSelection(null);
      setReload(value => value + 1);
    } catch (reason) { setError(explain(reason)); setBusy(false); }
  }

  const attempt = progress?.attempt;
  async function chooseGuidance(guidance: LessonGuidance) {
    if (!course || !attempt || !activeLesson || busy || guidance === (activeLesson.guidance ?? 'balanced')) return;
    const key = JSON.stringify(['guidance', activeLesson.session_id, attempt.progress_version, guidance]);
    if (operation.current?.key !== key) operation.current = { key, id: crypto.randomUUID() };
    setBusy(true); setError('');
    try {
      const result = await setLessonGuidance(course.id, attempt, activeLesson.session_id, guidance, operation.current.id);
      setProgress(previous => previous?.attempt?.id === attempt.id ? {
        ...previous, attempt: { ...previous.attempt, progress_version: result.version },
        lessons: previous.lessons.map(lesson => lesson.session_id === activeLesson.session_id
          ? { ...lesson, guidance: result.guidance, guidance_source: 'manual' } : lesson),
      } : previous);
      operation.current = null;
    } catch (reason) { setError(explain(reason)); }
    finally { setBusy(false); }
  }
  const latest = !readOnly && course && !course.archived_at && attempt?.id === progress?.history[0]?.id;
  const policy = attempt?.policy ?? course?.policy;
  const execution = progress?.execution;
  const reviewExecution = latest && !execution ? progress?.review_execution : undefined;
  const conversationExecution = execution ?? reviewExecution;
  const activeLesson = progress?.lessons.find(lesson => lesson.session_id === execution?.session_id);
  const conversationLesson = progress?.lessons.find(lesson => lesson.session_id === conversationExecution?.session_id);
  const finished = progress?.lessons.filter(lesson => lesson.status === 'completed').length ?? 0;
  const skipped = progress?.lessons.filter(lesson => lesson.status === 'skipped').length ?? 0;
  const total = progress?.lessons.length ?? 0;
  const waived = progress?.lessons.filter(lesson => lesson.status === 'waived').length ?? 0;
  const remaining = Math.max(0, total - finished - waived - (policy === 'linear' ? skipped : 0));
  const missed = progress?.lessons.filter(lesson => lesson.missed_count || lesson.missed_at).length ?? 0;
  const review = progress?.lessons.filter(lesson => lesson.assessment_qualification === 'review' ||
    lesson.status === 'skipped' || (lesson.missed_at && lesson.status !== 'completed' && lesson.status !== 'waived')).slice(0, 3) ?? [];
  const titles = new Map(progress?.lessons.map(lesson => [lesson.session_id, lesson.title]));
  const lastFinished = finishedLesson ?? (conversationLesson && reviewExecution
    ? { id: conversationLesson.session_id, title: conversationLesson.title } : undefined);
  const finishPosition = progress?.lessons.findIndex(lesson => lesson.session_id === lastFinished?.id) ?? -1;
  const nextLesson = latest && !execution && attempt?.status === 'in_progress' && finishPosition >= 0
    ? progress?.lessons.slice(finishPosition + 1).find(lesson => lesson.status === 'not_started' && !lesson.blocked_by?.length)
    : undefined;

  return <div className="space-y-5">
    {!readOnly && <h1 dir="auto" className="flex items-center gap-2 text-lg font-medium text-heading">
      <BookOpen className="size-5 shrink-0 text-muted" aria-hidden="true" /> {course?.title ?? 'Course'}
    </h1>}
    {error && <p role="alert" className="text-sm text-danger">{error} <Button variant="ghost" size="sm" onClick={() => { setError(''); setReload(value => value + 1); }}>Refresh</Button></p>}
    {!progress && !error && <PageSkeleton />}
    {course && !course.archived_at && <div>
      <Button variant="ghost" size="sm" onClick={() => setShowGuidance(true)}>Course difficulty</Button>
      {showGuidance && <CourseGuidanceDialog course={course} adaptiveAvailable={!!progress?.guidance_adaptation_available}
        onClose={() => setShowGuidance(false)} onSave={result => {
          setProgress(previous => previous && { ...previous, course: { ...previous.course, ...result } });
          onCourseSettingsChanged?.(result);
          setShowGuidance(false);
        }} />}
    </div>}
    {progress && !attempt && course && !course.archived_at && !readOnly && <Button disabled={busy} onClick={() => void perform('new')}><BookOpen className="size-4" aria-hidden="true" /> Start course</Button>}
    {progress && !attempt && readOnly && <p className="text-sm text-muted">Study your first lesson to see progress here.</p>}
    {progress && attempt && course && <>
      {(progress.history.length > 1 || latest && attempt.status === 'completed' && !execution) && <div className="flex flex-wrap items-center gap-3">
        {progress.history.length > 1 && <Select aria-label="Course attempt" value={selection ?? ''} disabled={busy} onChange={event => { setFinishedLesson(undefined); setProgress(undefined); setSelection(event.target.value || null); }}>
          <option value="">Current or most recent attempt</option>
          {progress.history.map(item => <option key={item.id} value={item.id}>Attempt {item.number} · {item.status.replace(/_/g, ' ')}</option>)}
        </Select>}
        {latest && attempt.status === 'completed' && !execution && <Button variant="secondary" disabled={busy} onClick={() => void perform('new')}><RotateCcw className="size-4" aria-hidden="true" /> Repeat course</Button>}
      </div>}
      <div className="workspace-panel space-y-2">
        <p className="text-sm text-heading"><strong>{finished} of {total}</strong> lessons completed</p>
        <ProgressBar label="Lessons completed" max={total} value={finished} showValue={false} />
        {(skipped > 0 || missed > 0 || waived > 0) && <p className="text-xs text-muted">
          {[skipped && `${skipped} skipped`, missed && `${missed} with a missed date`, waived && `${waived} waived`].filter(Boolean).join(' · ')}
        </p>}
      </div>
      {readOnly && progress.stats && <LearningStatCards cards={[
        { emoji: '📈', label: 'Course completion', value: number.format(total ? Math.round(100 * finished / total) : 0) + '%' },
        { emoji: '🕰️', label: 'Days since first start', value: number.format(progress.stats.days_since_start) },
        { emoji: '📅', label: 'Missed lessons', value: number.format(missed) },
        { emoji: '⏭️', label: 'Skipped lessons', value: number.format(skipped) },
        ...studyCards(progress.stats),
      ]} />}
      {readOnly && progress.stats && <Suspense fallback={<PageSkeleton />}>
        <CourseOutcomeCharts lessons={progress.lessons} scores={progress.stats.lesson_scores ?? {}} />
      </Suspense>}
      {readOnly && review.length > 0 && <section aria-label="Lessons to revisit" className="space-y-2">
        <h3 className="text-sm font-medium text-heading">Lessons to revisit</h3>
        <ul className="space-y-1 text-sm text-muted">{review.map(lesson => <li key={lesson.session_id}>
          <span dir="auto">{lesson.title}</span> · {lesson.assessment_qualification === 'review'
            ? 'Assessment needs review' : lesson.status === 'skipped' ? 'Skipped' : 'Missed study date'}
        </li>)}</ul>
      </section>}
      {!course.archived_at && <div>
        <Button variant="ghost" size="sm" aria-expanded={showReminders} onClick={() => setShowReminders(value => !value)}>Reminder settings</Button>
        {showReminders && <CourseReminderSettings course={course.id} />}
      </div>}
      {lastFinished && !execution && <div className="flex flex-wrap items-center justify-between gap-3 rounded-control bg-active px-4 py-3">
        <div role="status" className="flex items-center gap-2 text-sm text-heading">
          <CircleCheck className="size-4 shrink-0 text-accent" aria-hidden="true" />
          <span><strong dir="auto">{lastFinished.title}</strong> completed. {attempt.status === 'completed'
            ? 'You’ve reached the end of this attempt.' : `${remaining} ${remaining === 1 ? 'lesson' : 'lessons'} to go.`}</span>
        </div>
        {nextLesson && <Button size="sm" variant="secondary" disabled={busy}
          onClick={() => void perform('start', nextLesson.session_id)}>Start next lesson: {nextLesson.title}</Button>}
      </div>}
      {execution && latest && activeLesson?.kind === 'teaching' && <label className="block max-w-64 space-y-1 text-sm">
        <span className="text-muted">Lesson guidance</span>
        <Select value={activeLesson.guidance ?? 'balanced'} disabled={busy} onChange={event => void chooseGuidance(event.target.value as LessonGuidance)}>
          <option value="balanced">Balanced</option><option value="more_guidance">More guidance</option><option value="more_challenge">More challenge</option>
        </Select>
        <span className="text-xs text-muted">{activeLesson.guidance_source === 'adaptive'
          ? 'Extra guidance is on after two recent prerequisite assessments. You can change it here.'
          : 'Applies to the next reply.'}</span>
      </label>}
      {conversationExecution && latest && (reviewExecution || conversationLesson?.kind !== 'assessment_only') && <Suspense fallback={<PageSkeleton />}>
        <CourseConversationPanel key={conversationExecution.id} course={course.id} attempt={attempt} execution={conversationExecution.id} onStart={onConversationStart} />
      </Suspense>}
      {conversationExecution && latest && conversationLesson && (reviewExecution || conversationLesson.status !== 'completed') &&
        <CourseAssessment key={conversationExecution.id} course={course.id} attempt={attempt} execution={conversationExecution.id} lesson={conversationLesson}
          reviewing={!!reviewExecution} busyFinishing={busy} onFinish={() => void perform('complete', conversationLesson.session_id)} />}
      {(!latest || !conversationExecution) && <div>
        <Button variant="ghost" size="sm" aria-expanded={historyAttempt === attempt.id}
          onClick={() => setHistoryAttempt(current => current === attempt.id ? undefined : attempt.id)}>Study conversation</Button>
        {historyAttempt === attempt.id && <Suspense fallback={<PageSkeleton />}><CourseConversationPanel key={attempt.id} course={course.id} attempt={attempt} /></Suspense>}
      </div>}
      <ol aria-label="Lesson progress" className="space-y-2">
        {progress.lessons.map(lesson => <li key={lesson.session_id} className="workspace-panel flex flex-wrap items-center justify-between gap-3">
          <div><p dir="auto" className="text-sm font-medium text-heading">{lesson.title}</p><p className="text-xs text-muted">{status[lesson.status]}{lesson.assessment_requirement === 'required' && ' · Assessment required'}
            {lesson.due_on && <> · {lesson.missed_at ? 'Missed' : 'Planned'} <time dateTime={lesson.due_on}>{lesson.due_on}</time></>}</p>
            {!!lesson.blocked_by?.length && <p className="text-xs text-muted">Requires {titles.get(lesson.blocked_by[0])}</p>}
            {!!lesson.missed_count && !lesson.missed_at && <p className="text-xs text-muted">Previously missed a planned date</p>}
            {lesson.assessment_qualification === 'review' && <p className="text-xs text-muted">Assessment needs review or another attempt.</p>}
            {lesson.assessment_qualification === 'pending' && <p className="text-xs text-muted">Waiting for a qualifying grade.</p>}
            {!!(lesson.practiced_objectives || lesson.presented_objectives) && <p className="text-xs text-muted">
              {lesson.practiced_objectives ? `${lesson.practiced_objectives} objectives practiced` : `${lesson.presented_objectives} objectives discussed`}
              {lesson.covered_elsewhere && ' · Includes discussion in another lesson'}
            </p>}</div>
          {latest && <div className="flex flex-wrap gap-2">
            {execution?.session_id === lesson.session_id
              ? <>{lesson.status === 'completed' && <Button size="sm" disabled={busy} onClick={() => void perform('complete', lesson.session_id)}>End review</Button>}
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform('skip', lesson.session_id)}>Skip</Button></>
              : !execution && (lesson.status === 'completed' || lesson.status === 'waived'
                ? <><Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform('revisit', lesson.session_id)}>Revisit</Button><Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform('repeat', lesson.session_id)}>Repeat</Button></>
                : attempt.status === 'in_progress' && <>{nextLesson?.session_id !== lesson.session_id && <Button variant="secondary" size="sm" disabled={busy || !!lesson.blocked_by?.length} onClick={() => void perform('start', lesson.session_id)}>Start lesson</Button>}{lesson.status !== 'skipped' && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform('skip', lesson.session_id)}>Skip</Button>}</>)}
            {!execution && attempt.allow_waivers && attempt.status === 'in_progress' && lesson.status === 'skipped' &&
              <Button variant="ghost" size="sm" onClick={() => { setError(''); setWaiver({ id: lesson.session_id, title: lesson.title, reason: '' }); }}>Waive</Button>}
            {attempt.status === 'in_progress' && ['not_started', 'studying'].includes(lesson.status) && <Button variant="ghost" size="sm" disabled={busy}
              onClick={() => { setPlannedLesson(lesson.session_id); setDate(lesson.due_on ?? ''); }}>{lesson.due_on ? 'Reschedule' : 'Plan date'}</Button>}
          </div>}
          {latest && plannedLesson === lesson.session_id && <form className="flex w-full flex-wrap items-end gap-2" onSubmit={async event => {
            event.preventDefault();
            if (busy) return;
            setBusy(true); setError('');
            try {
              await planCourseLesson(course.id, attempt, lesson.session_id, date || null);
              setPlannedLesson(undefined);
              setReload(value => value + 1);
            } catch (reason) { setError(explain(reason)); setBusy(false); }
          }}>
            <label className="text-sm">Planned date<Input type="date" value={date} onChange={event => setDate(event.target.value)} /></label>
            <Button size="sm" type="submit" disabled={busy}>{!date && lesson.due_on ? 'Clear date' : 'Save date'}</Button>
            <Button size="sm" variant="ghost" type="button" onClick={() => setPlannedLesson(undefined)}>Cancel</Button>
          </form>}
        </li>)}
      </ol>
      {waiver && <Dialog open title="Waive skipped lesson" onDismiss={() => setWaiver(undefined)} busy={busy}>
        <form className="space-y-3" onSubmit={event => {
          event.preventDefault();
          if (waiver.reason.trim()) void perform('waive', waiver.id, waiver.reason.trim());
        }}>
          <p className="text-sm text-muted"><strong dir="auto">{waiver.title}</strong> will be recorded as waived. The waiver gives no study or assessment credit.</p>
          <label className="block text-sm">Reason<Input required maxLength={300} value={waiver.reason} disabled={busy}
            onChange={event => setWaiver({ ...waiver, reason: event.target.value })} /></label>
          {error && <p role="alert" className="text-sm text-danger">{error}</p>}
          <Button type="submit" disabled={busy || !waiver.reason.trim()}>Confirm waiver</Button>
        </form>
      </Dialog>}
      {progress.activity.length > 0 && <section aria-label="Recent study activity" className="space-y-2">
        <h4 className="font-medium text-heading">Recent study activity</h4>
        <ul className="space-y-1 text-sm text-muted">{progress.activity.map(event => <li key={event.id}>
          {eventLabel[event.kind] ?? event.kind} · {titles.get(event.session_id)}
        </li>)}</ul>
      </section>}
    </>}
  </div>;
}

function CourseReminderSettings({ course }: { course: string }) {
  const [settings, setSettings] = useState<CourseScheduleSettings>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  useEffect(() => {
    const controller = new AbortController();
    void readCourseSchedule(course, controller.signal).then(value => {
      if (!controller.signal.aborted) setSettings(value);
    }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
    return () => controller.abort();
  }, [course]);
  async function save(zone: string, reminders: boolean) {
    if (!settings || busy) return;
    setBusy(true); setError('');
    try { setSettings(await saveCourseSchedule(course, settings, zone, reminders)); }
    catch (reason) { setError(explain(reason)); }
    finally { setBusy(false); }
  }
  return <div className="space-y-2">
    {settings && <div className="flex flex-wrap items-center gap-3 text-sm">
      <Toggle label="Course reminders" checked={settings.reminders} disabled={busy}
        onCheckedChange={checked => void save(settings.timezone, checked)} />
      <span className="text-muted">{settings.timezone}</span>
      {local && local !== settings.timezone && <Button size="sm" variant="ghost" disabled={busy} onClick={() => void save(local, settings.reminders)}>Use local time zone</Button>}
    </div>}
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
  </div>;
}

function CourseGuidanceDialog({ course, adaptiveAvailable, onClose, onSave }: {
  course: CourseSummary; adaptiveAvailable: boolean; onClose: () => void;
  onSave: (value: Awaited<ReturnType<typeof saveCourseGuidance>>) => void;
}) {
  const [guidance, setGuidance] = useState(course.study_guidance ?? 'balanced');
  const [adaptive, setAdaptive] = useState(!!course.adaptive_guidance && adaptiveAvailable);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const receipt = useRef<{ key: string; id: string } | null>(null);
  return <Dialog open title="Course difficulty" busy={busy} onDismiss={onClose}>
    <form className="space-y-4" onSubmit={async event => {
      event.preventDefault();
      if (busy) return;
      setBusy(true); setError('');
      const key = `${guidance}:${adaptive}`;
      if (receipt.current?.key !== key) receipt.current = { key, id: crypto.randomUUID() };
      try { onSave(await saveCourseGuidance(course, guidance, adaptiveAvailable ? adaptive : undefined, receipt.current.id)); }
      catch (reason) { setError(explain(reason)); }
      finally { setBusy(false); }
    }}>
      <label className="block text-sm">Default for teaching lessons
        <Select value={guidance} disabled={busy} onChange={event => setGuidance(event.target.value as LessonGuidance)}>
          <option value="balanced">Balanced</option>
          <option value="more_guidance">More guidance</option>
          <option value="more_challenge">More challenge</option>
        </Select>
      </label>
      <p className="text-sm text-muted">Applies when you open a lesson. You can override it inside that lesson. Assessment requirements stay fixed.</p>
      {adaptiveAvailable && <Toggle label="Add guidance after repeated difficulty" type="button"
        disabled={busy || guidance !== 'balanced'} checked={guidance === 'balanced' && adaptive}
        onCheckedChange={setAdaptive} />}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>Save difficulty</Button>
        <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button></div>
    </form>
  </Dialog>;
}

function CourseAssessment({ course, attempt, execution, lesson, reviewing, busyFinishing, onFinish }: {
  course: string; attempt: CourseAttempt; execution: string; lesson: CourseProgress['lessons'][number];
  reviewing: boolean; busyFinishing: boolean; onFinish: () => void;
}) {
  const [outcome, setOutcome] = useState<CourseAssessmentStatus | null>(null);
  const [assessmentId, setAssessmentId] = useState('');
  const latest = useLatestAssessmentAttempt(assessmentId || outcome?.assessment_id || '');
  const gradeRevision = latest?.revision;
  const gradeId = latest?.id;
  const gradeState = latest?.state;
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void readCourseAssessment(course, attempt.id, lesson.session_id, execution, controller.signal).then(value => {
      if (!controller.signal.aborted) { setOutcome(value); setLoaded(true); }
    }).catch(reason => { if (!controller.signal.aborted) { setError(explain(reason)); setLoaded(true); } });
    return () => controller.abort();
  }, [course, attempt.id, lesson.session_id, execution, refresh, gradeId, gradeRevision, gradeState]);
  return <section className="space-y-2" aria-label="Lesson assessment">
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    {outcome?.job_id && <Suspense fallback={<PageSkeleton />}><AssessmentGenerationCard id={outcome.job_id} title={lesson.title} onAssessmentReady={setAssessmentId} /></Suspense>}
    {!reviewing && outcome?.qualified && <Button disabled={busyFinishing} onClick={onFinish}><CircleCheck className="size-4" aria-hidden="true" /> Finish lesson</Button>}
    {!reviewing && outcome?.job_id && <Button variant="ghost" size="sm" onClick={() => { setError(''); setRefresh(value => value + 1); }}>Check assessment status</Button>}
    {!reviewing && loaded && !outcome?.job_id && <Button variant="secondary" disabled={busy} onClick={async () => {
      if (busy) return;
      setBusy(true); setError('');
      try {
        const job = await requestCourseAssessment(course, attempt, execution);
        setOutcome({ job_id: job.id, assessment_id: null, qualified: false });
      } catch (reason) { setError(explain(reason)); }
      finally { setBusy(false); }
    }}>Take final assessment</Button>}
  </section>;
}
