import { useId, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { AtSign } from 'lucide-react';
import { Button, Input, Select, Textarea, buttonStyles } from '../ui';
import { generateCourse, type CourseBrief, type CourseDraft } from '../../services/courses';
import { SourceSelector } from '../chat/SourceSelector';
import { useSourceMention } from '../chat/useSourceMention';

const defaults: CourseBrief = {
  goal: '', session_count: 6, minutes_per_session: 25, policy: 'linear',
  passing_percent: null, document_ids: [],
};
const lessonOptions = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24];
const durationOptions = [5, 10, 15, 20, 25, 30, 45, 60, 90, 120];
const includeCurrent = (values: number[], current: number) =>
  values.includes(current) ? values : [...values, current].sort((a, b) => a - b);

export function DuplicateCourseNotice({ duplicate, inCourseMode = false }: {
  duplicate: NonNullable<CourseDraft['duplicate_course']>; inCourseMode?: boolean;
}) {
  return <div role="alert" className="flex flex-wrap items-center gap-2 rounded-control bg-active px-3 py-2 text-sm">
      <span><strong dir="auto">{duplicate.title}</strong> already exists. {duplicate.archived_at ? 'Restore it in Courses to continue.' : 'Open it from the Course Mode sidebar to continue studying.'}</span>
      {(!inCourseMode || duplicate.archived_at) && <Link to={duplicate.archived_at ? `/progress?tab=courses&course=${duplicate.id}` : '/?mode=course'}
        className={buttonStyles({ variant: 'ghost', size: 'sm' })}>{duplicate.archived_at ? 'View archived course' : 'Go to Course Mode'}</Link>}
  </div>;
}

export function CourseSetupForm({ onCreated, onCancel, inCourseMode = false, initialBrief }: {
  onCreated: (draft: CourseDraft) => void; onCancel: () => void; inCourseMode?: boolean;
  initialBrief?: CourseBrief;
}) {
  const [brief, setBrief] = useState<CourseBrief>(initialBrief ?? defaults);
  const request = useRef<{ value: string; id: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [duplicate, setDuplicate] = useState<CourseDraft['duplicate_course']>();
  const goalRef = useRef<HTMLTextAreaElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const materialsRef = useRef<HTMLButtonElement>(null);
  const labels = useId();
  function changeGoal(goal: string) {
    setDuplicate(undefined);
    setBrief(previous => ({ ...previous, goal }));
  }
  const mention = useSourceMention(brief.goal, changeGoal, goalRef, materialsRef);
  const explain = (reason: unknown) => reason instanceof Error ? reason.message : 'Unable to start the outline.';

  async function start(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const issue = mention.pickerRef.current?.selectionIssue();
    if (issue) { setError(issue); return; }
    const goal = brief.goal.trim();
    if (goal.length < 5) { setError('Describe what you want to learn in at least 5 characters.'); return; }
    const submission = { ...brief, goal };
    const input = JSON.stringify(submission);
    if (request.current?.value !== input) request.current = { value: input, id: crypto.randomUUID() };
    setBusy(true); setError('');
    setDuplicate(undefined);
    try {
      const job = await generateCourse(request.current.id, submission);
      request.current = null;
      if (job.duplicate_course) { setDuplicate(job.duplicate_course); return; }
      onCreated(job);
    } catch (reason) { setError(explain(reason)); }
    finally { setBusy(false); }
  }


  return <div className="space-y-3">
    {duplicate && <DuplicateCourseNotice duplicate={duplicate} inCourseMode={inCourseMode} />}
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    <form ref={formRef} aria-label="Course setup" className={inCourseMode
      ? 'chat-prose space-y-3 rounded-panel border border-border-strong bg-card p-3 sm:p-4'
      : 'workspace-panel space-y-4'} onSubmit={start}>
      <label className="block space-y-2"><span className="text-sm font-medium">What do you want to learn?</span>
        <Textarea ref={goalRef} dir="auto" value={brief.goal} required maxLength={1000} disabled={busy}
          placeholder="Describe your goal. Type @ to reference Library materials."
          aria-haspopup="listbox" aria-controls={mention.picker ? 'study-material-results' : undefined}
          aria-autocomplete="list" aria-activedescendant={mention.picker ? mention.activeOptionId : undefined}
          className="course-goal-field min-h-14 resize-none px-3 focus-visible:ring-0"
          onChange={event => {
            changeGoal(event.currentTarget.value);
            mention.updateMention(event.currentTarget.value, event.currentTarget.selectionStart);
          }}
          onSelect={event => { if (mention.picker !== 'browse') mention.updateMention(event.currentTarget.value, event.currentTarget.selectionStart); }}
          onKeyDown={event => mention.pickerRef.current?.handleKeyDown(event)} />
      </label>
      <SourceSelector ref={mention.pickerRef} anchor={formRef} disabled={busy}
        selection={{ mode: brief.document_ids.length ? 'SOURCE_SPECIFIC' : 'STANDARD', document_ids: brief.document_ids }}
        onChange={selection => {
          setDuplicate(undefined);
          setBrief(previous => ({ ...previous, document_ids: selection.document_ids ?? [] }));
        }}
        picker={mention.picker} query={mention.query} onQueryChange={mention.setQuery}
        onActiveOptionChange={mention.setActiveOptionId} onClose={mention.closePicker} onPick={mention.pickSource} />
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div className="space-y-2"><span id={labels + '-lessons'} className="block text-sm">Lessons</span><Select aria-labelledby={labels + '-lessons'} disabled={busy || !!brief.replacement?.session_id} value={brief.session_count} onChange={event => setBrief({ ...brief, session_count: Number(event.target.value) })}>
          {includeCurrent(lessonOptions, brief.session_count).map(value => <option key={value} value={value}>{value}</option>)}
        </Select></div>
        <div className="space-y-2"><span id={labels + '-duration'} className="block text-sm">Minutes per lesson</span><Select aria-labelledby={labels + '-duration'} disabled={busy} value={brief.minutes_per_session} onChange={event => setBrief({ ...brief, minutes_per_session: Number(event.target.value) })}>
          {includeCurrent(durationOptions, brief.minutes_per_session).map(value => <option key={value} value={value}>{value} min</option>)}
        </Select></div>
        <div className="col-span-2 space-y-2 sm:col-span-1"><span id={labels + '-progression'} className="block text-sm">Progression</span><Select aria-labelledby={labels + '-progression'} value={brief.policy} disabled={busy || !!(brief.replacement?.module_id || brief.replacement?.session_id)} onChange={event => {
          const policy = event.target.value as CourseBrief['policy'];
          setBrief({ ...brief, policy, passing_percent: policy === 'linear_passing' ? 80 : null });
        }}><option value="linear">In order</option><option value="nonlinear">Flexible</option><option value="linear_passing">With a passing score</option></Select></div>
      </div>
      {brief.policy === 'linear_passing' && <label className="block max-w-40 space-y-2"><span className="text-sm">Passing score (%)</span><Input type="number" min={1} max={100} required disabled={busy} readOnly={!!(brief.replacement?.module_id || brief.replacement?.session_id)} value={brief.passing_percent || ''} onChange={event => setBrief({ ...brief, passing_percent: Number(event.target.value) })} /></label>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1">
          <Button variant="ghost" size="sm" type="button" disabled={busy} onClick={onCancel}>Cancel</Button>
          <Button ref={materialsRef} variant="ghost" size="sm" type="button" disabled={busy}
            aria-haspopup="dialog" aria-expanded={mention.picker === 'browse'} onClick={mention.openPicker}>
            <AtSign size={15} aria-hidden="true" /> Add materials
          </Button>
        </div>
        <Button className="ms-auto" type="submit" disabled={busy}>{brief.replacement ? 'Generate replacement outline' : 'Generate outline'}</Button>
      </div>
    </form>
  </div>;
}
