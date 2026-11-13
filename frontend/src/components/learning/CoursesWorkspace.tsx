import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { BookOpen, Pencil, Plus, Search } from 'lucide-react';
import { Button, Dialog, Input, Select, Tabs, Textarea, Toggle, buttonStyles } from '../ui';
import { CourseStudy } from './CourseStudy';
import { CourseSetupForm, DuplicateCourseNotice } from './CourseSetupForm';
import { PageSkeleton } from '../workspace/PageShell';
import {
  changeCourseDraft, changeCourseLifecycle, changeCoursePolicy, changeLessonRevision, changeModuleRevision, getCourseProgress, listCourseDrafts, listCourses, publishCourse, readCourse, readCourseDraft, readCourseReplacement,
  type CourseDraft, type CourseLesson, type CoursePage, type CoursePolicy, type CoursePolicyRevision, type CourseProgress, type CourseReplacementOptions, type CourseSummary, type LessonRevision, type ReplacementScope,
} from '../../services/courses';
import { errorMessage } from '../../services/userError';

const processing = (draft?: CourseDraft) => draft?.state === 'queued' || draft?.state === 'running';
const explain = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong. Try again.';

export function CoursesWorkspace() {
  const [params, setParams] = useSearchParams();
  const courseId = params.get('course');
  const draftId = params.get('courseDraft');
  const [formOpen, setFormOpen] = useState(params.get('newCourse') === '1');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<CourseDraft>();
  const [drafts, setDrafts] = useState<CourseDraft[]>([]);
  const [duplicate, setDuplicate] = useState<CourseDraft['duplicate_course']>();
  const [refresh, setRefresh] = useState(0);
  const route = useRef({ courseId, draftId });
  route.current = { courseId, draftId };

  const select = (course: string | null, job: string | null) => {
    setError('');
    setParams(previous => {
      const next = new URLSearchParams(previous);
      next.set('tab', 'courses');
      if (course) next.set('course', course); else next.delete('course');
      if (job) next.set('courseDraft', job); else next.delete('courseDraft');
      return next;
    });
  };

  useEffect(() => {
    if (courseId || draftId) return;
    const controller = new AbortController();
    void listCourseDrafts(controller.signal).then(items => {
      if (!controller.signal.aborted) setDrafts(items.filter(item => item.state !== 'cancelled'));
    }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
    return () => controller.abort();
  }, [courseId, draftId, refresh]);

  useEffect(() => {
    if (!draftId) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const poll = async () => {
      try {
        const job = await readCourseDraft(draftId, controller.signal);
        if (controller.signal.aborted) return;
        setDraft(job);
        if (processing(job)) timer = window.setTimeout(poll, 2000);
      } catch (reason) {
        if (!controller.signal.aborted) setError(explain(reason));
      }
    };
    void poll();
    return () => { controller.abort(); if (timer !== undefined) window.clearTimeout(timer); };
  }, [draftId, refresh]);

  async function act(job: CourseDraft, action: 'retry' | 'cancel' | 'publish') {
    if (busy || action === 'publish' && !job.digest) return;
    setBusy(true); setError('');
    try {
      const result = action === 'publish'
        ? await publishCourse(job.id, job.digest!)
        : await changeCourseDraft(job.id, action);
      if (route.current.draftId !== job.id) return;
      if (result.duplicate_course) { setDuplicate(result.duplicate_course); return; }
      setDraft(result);
      setRefresh(value => value + 1);
      if (result.course_id) select(result.course_id, null);
      if (action === 'cancel') select(job.brief.replacement?.course_id ?? null, null);
    } catch (reason) {
      if (route.current.draftId === job.id) setError(explain(reason));
    } finally { setBusy(false); }
  }

  const activeDraft = draft?.id === draftId ? draft : undefined;
  const draftTitles = new Map(activeDraft?.curriculum?.modules.flatMap(module => module.sessions.map(lesson => [lesson.key, lesson.title] as const)));
  return <div className="space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-2"><BookOpen className="size-5 text-muted" aria-hidden="true" /><h2 className="text-lg font-medium text-heading">Courses</h2></div>
      {courseId || draftId
        ? <Button variant="ghost" onClick={() => select(null, null)}>All courses</Button>
        : <Button disabled={busy} onClick={() => setFormOpen(value => !value)}><Plus className="size-4" aria-hidden="true" /> New course</Button>}
    </header>
    {error && <p role="alert" className="text-sm text-danger">{error} <Button variant="ghost" size="sm" onClick={() => { setError(''); setRefresh(value => value + 1); }}>Refresh</Button></p>}
    {duplicate && <DuplicateCourseNotice duplicate={duplicate} />}
    {!courseId && !draftId && formOpen && <CourseSetupForm onCancel={() => setFormOpen(false)}
      onCreated={job => { setFormOpen(false); setDraft(job); select(null, job.id); }} />}
    {draftId && activeDraft && <section className="space-y-4" aria-label="Course draft">
      {processing(activeDraft) && <p role="status" className="text-sm text-muted">Preparing your outline. You can return to this draft later.</p>}
      {!!activeDraft.total_modules && !activeDraft.curriculum && <p className="text-xs text-muted">
        {activeDraft.completed_modules ?? 0} of {activeDraft.total_modules} modules ready
      </p>}
      {activeDraft.state === 'failed' && <p role="status" className="text-sm text-danger">{errorMessage(409, activeDraft.error_code ?? 'COURSE_GENERATION_FAILED')}</p>}
      {activeDraft.curriculum && <>
        <h3 className="text-lg font-medium text-heading" dir="auto">{activeDraft.brief.replacement ? 'Proposed replacement curriculum' : activeDraft.curriculum.title}</h3>
        {activeDraft.brief.replacement && <p className="text-sm text-muted">This outline applies to future attempts. Current study, earlier attempts, and saved grades keep their original outline.</p>}
        {activeDraft.curriculum.modules.map(module => <section key={module.key} className="workspace-panel space-y-3"><h4 className="font-medium text-heading" dir="auto">{module.title}</h4>
          <ol className="space-y-2">{module.sessions.map(lesson => <li key={lesson.key} className="space-y-1">
            <p className="text-sm font-medium" dir="auto">{lesson.title} <span className="text-xs font-normal text-muted">· {lesson.effort_minutes} min</span></p>
            <ul className="list-disc space-y-1 ps-5 text-sm text-muted">{lesson.objectives.map(objective => <li key={objective.key} dir="auto">{objective.outcome}</li>)}</ul>
            {lesson.assessment?.required && <p className="text-xs text-muted">Required checkpoint</p>}
            {activeDraft.curriculum?.dependencies?.filter(edge => edge.dependent === lesson.key).map(edge =>
              <p className="text-xs text-muted" key={edge.prerequisite}>{edge.kind === 'mandatory' ? 'Requires' : 'Recommended first'} {draftTitles.get(edge.prerequisite)}</p>)}
            {activeDraft.provenance?.some(source => source.session_key === lesson.key) && <p className="text-xs text-muted">
              {Array.from(new Set(activeDraft.provenance.filter(source => source.session_key === lesson.key).map(source => source.title))).join(', ')}
            </p>}
          </li>)}</ol>
        </section>)}
      </>}
      <div className="flex flex-wrap gap-2">
        {activeDraft.state === 'review' && <Button disabled={busy} onClick={() => void act(activeDraft, 'publish')}>{activeDraft.brief.replacement ? 'Publish replacement' : 'Publish course'}</Button>}
        {activeDraft.state === 'failed' && <Button disabled={busy} onClick={() => void act(activeDraft, 'retry')}>Retry</Button>}
        {!['published', 'cancelled'].includes(activeDraft.state) && <Button disabled={busy} variant="ghost" onClick={() => void act(activeDraft, 'cancel')}>Cancel draft</Button>}
        {activeDraft.course_id && <Button onClick={() => select(activeDraft.course_id!, null)}>Open course</Button>}
      </div>
    </section>}
    {draftId && !activeDraft && !error && <PageSkeleton />}
    {courseId && <CourseOutline key={courseId} courseId={courseId} onDeleted={() => select(null, null)}
      onReplacement={job => { setDraft(job); select(null, job.id); }} />}
    {!courseId && !draftId && <>
      {drafts.length > 0 && <section aria-label="Draft courses" className="space-y-2"><h3 className="text-sm font-medium text-heading">Drafts</h3>
        {drafts.map(item => <Button key={item.id} variant="ghost" className="max-w-full justify-start" onClick={() => { setDraft(item); select(null, item.id); }}><span className="truncate" dir="auto">{item.curriculum?.title ?? item.brief.goal}</span></Button>)}
      </section>}
      <CourseList key={refresh} onOpen={id => select(id, null)} />
    </>}
  </div>;
}

function SearchField({ label, onSearch }: { label: string; onSearch: (query: string) => void }) {
  const [value, setValue] = useState('');
  return <form className="flex items-center gap-2" role="search" onSubmit={event => { event.preventDefault(); onSearch(value.trim()); }}>
    <Input type="search" value={value} onChange={event => { setValue(event.target.value); if (!event.target.value) onSearch(''); }} maxLength={160} aria-label={label} placeholder={label} />
    <Button type="submit" variant="ghost"><Search className="size-4" aria-hidden="true" /> Search</Button>
  </form>;
}

function CourseList({ onOpen }: { onOpen: (id: string) => void }) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<CourseSummary[]>();
  const [next, setNext] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string>();
  const [error, setError] = useState('');
  const [archived, setArchived] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void listCourses(query, controller.signal, cursor, archived).then(page => {
      if (controller.signal.aborted) return;
      setItems(previous => cursor ? [...(previous ?? []), ...page.items] : page.items);
      setNext(page.next_cursor);
    }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
    return () => controller.abort();
  }, [query, cursor, archived]);
  return <section className="space-y-3" aria-label="Published courses">
    <Button variant="ghost" size="sm" aria-pressed={archived} onClick={() => {
      setItems(undefined); setNext(null); setCursor(undefined); setError(''); setArchived(value => !value);
    }}>{archived ? 'Back to current courses' : 'View archived courses'}</Button>
    <SearchField label="Search courses" onSearch={value => { if (query !== value) { setItems(undefined); setNext(null); setCursor(undefined); setError(''); setQuery(value); } }} />
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    {!items && !error && <PageSkeleton />}
    {items?.length === 0 && <p className="text-sm text-muted">{query ? 'No matching courses.' : archived ? 'No archived courses.' : 'Your published courses will appear here.'}</p>}
    {items && (archived ? [{ label: 'Archived courses', courses: items }] : [
      { label: 'Active courses', courses: items.filter(course => course.status !== 'completed') },
      { label: 'Completed courses', courses: items.filter(course => course.status === 'completed') },
    ]).filter(section => section.courses.length > 0).map(section => <section key={section.label} aria-label={section.label} className="space-y-2">
      <h3 className="text-sm font-medium text-heading">{section.label}</h3>
      {section.courses.map(course => <article key={course.id} className="workspace-panel space-y-2">
        <h4 className="font-medium text-heading" dir="auto">{course.title}</h4><p className="text-sm text-muted" dir="auto">{course.goal}</p>
        <Button variant="ghost" onClick={() => onOpen(course.id)}>Open outline</Button>
      </article>)}
    </section>)}
    {next && next !== cursor && <Button variant="ghost" onClick={() => setCursor(next)}>More courses</Button>}
  </section>;
}

function CourseOutline({ courseId, onDeleted, onReplacement }: {
  courseId: string; onDeleted: () => void; onReplacement: (draft: CourseDraft) => void;
}) {
  const [params, setParams] = useSearchParams();
  const tab = params.get('courseTab') === 'progress' ? 'progress' : 'outline';
  const [query, setQuery] = useState('');
  const [page, setPage] = useState<CoursePage>();
  const [progressPage, setProgressPage] = useState<CourseProgress>();
  const current = tab === 'progress' ? progressPage?.course ?? page?.course : page?.course ?? progressPage?.course;
  const [cursor, setCursor] = useState<string>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [deleting, setDeleting] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<{ lesson: CourseLesson; module: boolean }>();
  const [editingPolicy, setEditingPolicy] = useState(false);
  const [replacing, setReplacing] = useState<ReplacementScope>();
  useEffect(() => {
    const controller = new AbortController();
    if (tab === 'progress') {
      void getCourseProgress(courseId, null, controller.signal, true).then(result => {
        if (!controller.signal.aborted) setProgressPage(result);
      }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
      return () => controller.abort();
    }
    void readCourse(courseId, query, controller.signal, cursor).then(result => {
      if (!controller.signal.aborted) setPage(previous => cursor && previous
        ? { ...result, sessions: [...previous.sessions, ...result.sessions] } : result);
    }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
    return () => controller.abort();
  }, [courseId, query, cursor, refresh, tab]);
  async function change(action: 'archive' | 'restore' | 'delete') {
    if (!current || busy) return;
    setBusy(true); setError('');
    try {
      await changeCourseLifecycle(current, action, action === 'delete' ? confirmation : undefined);
      if (action === 'delete') { onDeleted(); return; }
      setCursor(undefined);
      setRefresh(value => value + 1);
    } catch (reason) { setError(explain(reason)); }
    finally { setBusy(false); }
  }
  return <section aria-label="Course outline" className="space-y-4">
    {current && <header className="flex flex-wrap items-start justify-between gap-2">
      <div><h3 className="text-xl font-medium text-heading" dir="auto">{current.title}</h3><p className="text-sm text-muted" dir="auto">{current.goal}</p></div>
      <div className="flex gap-2"><Button size="sm" variant="ghost" disabled={busy} onClick={() => void change(current.archived_at ? 'restore' : 'archive')}>{current.archived_at ? 'Restore' : 'Archive'}</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => { setDeleting(true); setConfirmation(''); }}>Delete</Button></div>
    </header>}
    <Dialog open={deleting} title="Delete course" onDismiss={() => { if (!busy) setDeleting(false); }} busy={busy}>
      <form className="space-y-3" onSubmit={event => { event.preventDefault(); void change('delete'); }}>
        <p className="text-sm text-muted">This removes the course, its study history, and its dedicated chat. Saved assessments are kept.</p>
        <label className="block text-sm">Enter the exact course title<Input value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label>
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <div className="flex gap-2"><Button type="submit" variant="danger" disabled={busy || confirmation !== current?.title}>Delete course</Button>
          <Button variant="ghost" type="button" disabled={busy} onClick={() => setDeleting(false)}>Cancel</Button></div>
      </form>
    </Dialog>
    {current && <Tabs label="Course sections" value={tab} options={[
      { value: 'outline', label: 'Outline', id: 'course-outline-tab', panel: 'course-outline-panel' },
      { value: 'progress', label: 'Progress', id: 'course-progress-tab', panel: 'course-progress-panel' },
    ]} onChange={value => {
      setCursor(undefined);
      setError('');
      setParams(previous => {
        const next = new URLSearchParams(previous);
        next.set('courseTab', value);
        return next;
      });
    }} />}
    {tab === 'progress' && <div role="tabpanel" id="course-progress-panel" aria-labelledby="course-progress-tab">
      {!current?.archived_at && current && <Link to="/?mode=course" className={buttonStyles({ variant: 'ghost', size: 'sm', className: 'mb-3' })}>Study in Course Mode</Link>}
      {progressPage ? <CourseStudy courseId={courseId} initialProgress={progressPage} readOnly
        onCourseSettingsChanged={result => {
          setProgressPage(previous => previous && { ...previous, course: { ...previous.course, ...result } });
          setPage(previous => previous && { ...previous, course: { ...previous.course, ...result } });
        }} /> : !error && <PageSkeleton />}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </div>}
    <div role="tabpanel" id="course-outline-panel" aria-labelledby="course-outline-tab" hidden={tab !== 'outline'} className="space-y-4">
    {page && !page.course.archived_at && <div className="flex flex-wrap gap-2">
      <Button variant="ghost" size="sm" onClick={() => setEditingPolicy(true)}>Edit progression rules</Button>
      <Button variant="ghost" size="sm" onClick={() => setReplacing({})}>Replace curriculum</Button>
    </div>}
    <SearchField label="Search this outline" onSearch={value => { if (value !== query) { setPage(undefined); setCursor(undefined); setError(''); setQuery(value); } }} />
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    {!page && !error && <PageSkeleton />}
    {page?.sessions.length === 0 && <p className="text-sm text-muted">No matching lessons.</p>}
    {page?.sessions.map((lesson, index) => <div key={lesson.id} className="space-y-2">
      {lesson.module_id !== page.sessions[index - 1]?.module_id && <div className="flex items-center justify-between gap-2">
        <h4 className="font-medium text-heading" dir="auto">{lesson.module_title}</h4>
        {!page.course.archived_at && <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" onClick={() => setEditing({ lesson, module: true })}>Edit module</Button>
          <Button size="sm" variant="ghost" onClick={() => setReplacing({ module_id: lesson.module_id })}>Replace module</Button>
        </div>}
      </div>}
      <article className="workspace-panel space-y-2"><div className="flex items-start justify-between gap-2">
        <h5 className="font-medium" dir="auto">{lesson.title} <span className="text-xs font-normal text-muted">· {lesson.effort_minutes} min</span></h5>
        {!page.course.archived_at && <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" onClick={() => setEditing({ lesson, module: false })}><Pencil className="size-4" aria-hidden="true" /> Edit lesson</Button>
          <Button size="sm" variant="ghost" onClick={() => setReplacing({ session_id: lesson.id })}>Replace lesson</Button>
        </div>}
      </div>
        <ul className="list-disc space-y-1 ps-5 text-sm text-muted">{lesson.objectives.map(objective => <li key={objective.id} dir="auto">{objective.outcome}</li>)}</ul>
        {lesson.sources.length > 0 && <p className="text-xs text-muted">{lesson.sources.map(source => source.title).join(', ')}</p>}
      </article>
    </div>)}
    {page?.next_cursor && page.next_cursor !== cursor && <Button variant="ghost" onClick={() => setCursor(page.next_cursor!)}>More lessons</Button>}
    </div>
    {editingPolicy && page && <PolicyRevisionDialog course={page.course} onClose={() => setEditingPolicy(false)}
      onApplied={() => { setEditingPolicy(false); setCursor(undefined); setRefresh(value => value + 1); }} />}
    {editing && page && <LessonRevisionDialog key={editing.lesson.id} lesson={editing.lesson} module={editing.module} course={page.course} onClose={() => setEditing(undefined)}
      onApplied={() => { setEditing(undefined); setCursor(undefined); setRefresh(value => value + 1); }} />}
    {replacing && <CurriculumReplacementDialog courseId={courseId} scope={replacing} onCreated={onReplacement} onClose={() => setReplacing(undefined)} />}
  </section>;
}

function CurriculumReplacementDialog({ courseId, scope, onCreated, onClose }: {
  courseId: string; scope: ReplacementScope; onCreated: (draft: CourseDraft) => void; onClose: () => void;
}) {
  const [options, setOptions] = useState<CourseReplacementOptions>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void readCourseReplacement(courseId, scope, controller.signal).then(value => {
      if (!controller.signal.aborted) setOptions(value);
    }).catch(reason => { if (!controller.signal.aborted) setError(explain(reason)); });
    return () => controller.abort();
  }, [courseId, scope]);
  const part = scope.module_id ? 'module' : scope.session_id ? 'lesson' : 'curriculum';
  return <Dialog open title={`Replace ${part}`} onDismiss={onClose}>
    <p className="mb-3 text-sm text-muted">Create a replacement {part} for future attempts. Current study and saved grades keep their original outline.</p>
    {options ? <ReplacementSetup options={options} onCreated={onCreated} onClose={onClose} />
      : error ? <p role="alert" className="text-sm text-danger">{error}</p> : <PageSkeleton />}
  </Dialog>;
}

function ReplacementSetup({ options, onCreated, onClose }: {
  options: CourseReplacementOptions; onCreated: (draft: CourseDraft) => void; onClose: () => void;
}) {
  const { materials, ...brief } = options;
  return <CourseSetupForm initialBrief={brief} initialMaterials={materials} onCreated={onCreated} onCancel={onClose} />;
}

function LessonRevisionDialog({ lesson, module, course, onClose, onApplied }: {
  lesson: CourseLesson; module: boolean; course: CourseSummary; onClose: () => void; onApplied: () => void;
}) {
  const [command, setCommand] = useState<LessonRevision>(() => ({
    operation_id: crypto.randomUUID(), revision: course.revision, title: module ? lesson.module_title : lesson.title, effort_minutes: lesson.effort_minutes,
  }));
  const [outcomes, setOutcomes] = useState(() => lesson.objectives.map(item => ({
    row: item.id, key: item.id as string | null, outcome: item.outcome, assessment_target: !!item.assessment_target,
  })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [adjacent, setAdjacent] = useState<string>();
  function changeOutcomes(values: typeof outcomes) {
    setOutcomes(values);
    setCommand(previous => ({ ...previous, apply_to_current: false, confirm: undefined,
      objectives: values.map(({ key, outcome, assessment_target }) => ({ key, outcome, assessment_target })),
    }));
  }
  return <Dialog open title={module ? 'Edit module' : 'Edit lesson'} busy={busy} onDismiss={onClose}>
    <form className="space-y-3" onSubmit={async event => {
      event.preventDefault();
      if (busy) return;
      setBusy(true); setError('');
      try {
        const { operation_id, revision, title, move, confirm } = command;
        const result = module
          ? await changeModuleRevision(course.id, lesson.module_id, { operation_id, revision, title, move, confirm })
          : await changeLessonRevision(course.id, lesson.id, command);
        if (result.applied) onApplied();
        else {
          setAdjacent('adjacent_module' in result ? result.adjacent_module : 'adjacent_lesson' in result ? result.adjacent_lesson : undefined);
          setCommand({ ...command, confirm: result.digest });
        }
      } catch (reason) { setError(explain(reason)); }
      finally { setBusy(false); }
    }}>
      <label className="block text-sm">{module ? 'Module title' : 'Lesson title'}<Input required maxLength={200} value={command.title} disabled={busy} onChange={event => setCommand({ ...command, title: event.target.value, confirm: undefined })} /></label>
      {!module && <label className="block text-sm">Minutes<Input required type="number" min={1} max={480} value={command.effort_minutes || ''} disabled={busy} onChange={event => setCommand({ ...command, effort_minutes: Number(event.target.value), confirm: undefined })} /></label>}
      <label className="block text-sm">{module ? 'Position in outline' : 'Position in module'}
        <Select value={command.move ?? ''} disabled={busy} onChange={event => {
          const move = event.target.value === 'earlier' || event.target.value === 'later' ? event.target.value : undefined;
          setCommand({ ...command, move, apply_to_current: move ? false : command.apply_to_current, confirm: undefined });
        }}>
          <option value="">Keep position</option>
          <option value="earlier">{module ? 'Move one module earlier' : 'Move one lesson earlier'}</option>
          <option value="later">{module ? 'Move one module later' : 'Move one lesson later'}</option>
        </Select>
      </label>
      {!module && !lesson.sources.length && <details className="space-y-2 text-sm">
        <summary className="cursor-pointer text-heading">Learning objectives</summary>
        {outcomes.map((item, index) => <div key={item.row} className="space-y-2">
          <label className="block">Objective {index + 1}<Textarea required maxLength={600} value={item.outcome}
            disabled={busy} onChange={event => changeOutcomes(outcomes.map(row => row.row === item.row ? { ...row, outcome: event.target.value } : row))} /></label>
          {lesson.assessment_requirement !== 'none' && <Toggle label="Include in assessment" type="button"
            checked={item.assessment_target} disabled={busy} onCheckedChange={checked =>
              changeOutcomes(outcomes.map(row => row.row === item.row ? { ...row, assessment_target: checked } : row))} />}
          {outcomes.length > 1 && <Button type="button" size="sm" variant="ghost" disabled={busy}
            onClick={() => changeOutcomes(outcomes.filter(row => row.row !== item.row))}>Remove objective {index + 1}</Button>}
        </div>)}
        <Button type="button" size="sm" variant="secondary" disabled={busy || outcomes.length >= 20}
          onClick={() => changeOutcomes([...outcomes, { row: crypto.randomUUID(), key: null, outcome: '', assessment_target: false }])}>Add objective</Button>
      </details>}
      {!module && !command.move && !command.objectives && course.status === 'in_progress' && <Toggle label="Apply to the current attempt too" type="button"
        checked={command.apply_to_current ?? false} disabled={busy}
        onCheckedChange={checked => setCommand({ ...command, apply_to_current: checked, confirm: undefined })} />}
      {command.confirm && <p role="status" className="text-sm text-muted">{command.apply_to_current
        ? 'The upcoming lesson will use this title and duration. Existing work and lesson dates are preserved.'
        : adjacent ? `Future attempts will swap this ${module ? 'module' : 'lesson'} with ${adjacent}.` : 'Future attempts will use these outline changes.'}</p>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>{command.confirm ? 'Apply change' : 'Preview change'}</Button>
        <Button variant="ghost" type="button" disabled={busy} onClick={onClose}>Cancel</Button></div>
    </form>
  </Dialog>;
}


function PolicyRevisionDialog({ course, onClose, onApplied }: {
  course: CourseSummary; onClose: () => void; onApplied: () => void;
}) {
  const [command, setCommand] = useState<CoursePolicyRevision>(() => ({
    operation_id: crypto.randomUUID(), revision: course.revision, policy: course.policy,
    passing_percent: course.passing_percent ?? null, allow_waivers: !!course.allow_waivers,
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return <Dialog open title="Edit progression rules" onDismiss={onClose} busy={busy}>
    <form className="space-y-3" onSubmit={async event => {
      event.preventDefault();
      if (busy) return;
      setBusy(true); setError('');
      try {
        const result = await changeCoursePolicy(course.id, command);
        if (result.applied) onApplied(); else setCommand({ ...command, confirm: result.digest });
      } catch (reason) { setError(explain(reason)); }
      finally { setBusy(false); }
    }}>
      <label className="block text-sm">Lesson order
        <Select value={command.policy} disabled={busy} onChange={event => {
          const policy = event.target.value as CoursePolicy;
          setCommand({ ...command, policy, passing_percent: policy === 'linear_passing' ? command.passing_percent ?? 80 : null, confirm: undefined });
        }}>
          <option value="linear">In order</option>
          <option value="linear_passing">In order with passing assessments</option>
          <option value="nonlinear">Flexible, with prerequisites</option>
        </Select>
      </label>
      {command.policy === 'linear_passing' && <label className="block text-sm">Passing score (%)
        <Input type="number" required min={1} max={100} value={command.passing_percent ?? ''} disabled={busy}
          onChange={event => setCommand({ ...command, passing_percent: event.target.value ? Number(event.target.value) : null, confirm: undefined })} />
      </label>}
      <Toggle label="Allow skipped lessons to be waived" type="button" checked={command.allow_waivers} disabled={busy}
        onCheckedChange={allow_waivers => setCommand({ ...command, allow_waivers, confirm: undefined })} />
      {command.confirm && <p role="status" className="text-sm text-muted">Future attempts will use these progression rules.</p>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>{command.confirm ? 'Apply rules' : 'Preview rules'}</Button>
        <Button variant="ghost" type="button" disabled={busy} onClick={onClose}>Cancel</Button>
      </div>
    </form>
  </Dialog>;
}
