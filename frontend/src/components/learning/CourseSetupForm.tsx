import { useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { Button, Input, Select, Textarea, buttonStyles } from '../ui';
import { generateCourse, type CourseBrief, type CourseDraft } from '../../services/courses';

const defaults: CourseBrief = {
  goal: '', session_count: 6, minutes_per_session: 25, policy: 'linear',
  passing_percent: null, document_ids: [],
};

export function DuplicateCourseNotice({ duplicate, inCourseMode = false }: {
  duplicate: NonNullable<CourseDraft['duplicate_course']>; inCourseMode?: boolean;
}) {
  return <div role="alert" className="flex flex-wrap items-center gap-2 rounded-control bg-active px-3 py-2 text-sm">
      <span><strong dir="auto">{duplicate.title}</strong> already exists. {duplicate.archived_at ? 'Restore it in Courses to continue.' : 'Open it from the Course Mode sidebar to continue studying.'}</span>
      {(!inCourseMode || duplicate.archived_at) && <Link to={duplicate.archived_at ? `/progress?tab=courses&course=${duplicate.id}` : '/?mode=course'}
        className={buttonStyles({ variant: 'ghost', size: 'sm' })}>{duplicate.archived_at ? 'View archived course' : 'Go to Course Mode'}</Link>}
  </div>;
}

export function CourseSetupForm({ onCreated, onCancel, inCourseMode = false }: {
  onCreated: (draft: CourseDraft) => void; onCancel: () => void; inCourseMode?: boolean;
}) {
  const [brief, setBrief] = useState<CourseBrief>(defaults);
  const request = useRef<{ value: string; id: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [duplicate, setDuplicate] = useState<CourseDraft['duplicate_course']>();
  const explain = (reason: unknown) => reason instanceof Error ? reason.message : 'Unable to start the outline.';

  async function start(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const input = JSON.stringify(brief);
    if (request.current?.value !== input) request.current = { value: input, id: crypto.randomUUID() };
    setBusy(true); setError('');
    setDuplicate(undefined);
    try {
      const job = await generateCourse(request.current.id, brief);
      request.current = null;
      if (job.duplicate_course) { setDuplicate(job.duplicate_course); return; }
      onCreated(job);
    } catch (reason) { setError(explain(reason)); }
    finally { setBusy(false); }
  }


  return <div className="space-y-3">
    {duplicate && <DuplicateCourseNotice duplicate={duplicate} inCourseMode={inCourseMode} />}
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    <form className="workspace-panel space-y-4" onSubmit={start}>
      <label className="block space-y-2"><span className="text-sm font-medium">What do you want to learn?</span><Textarea value={brief.goal} required minLength={5} maxLength={1000} onChange={event => { setDuplicate(undefined); setBrief({ ...brief, goal: event.target.value }); }} /></label>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="space-y-2"><span className="text-sm">Lessons</span><Input type="number" min={1} max={24} required value={brief.session_count || ''} onChange={event => setBrief({ ...brief, session_count: Number(event.target.value) })} /></label>
        <label className="space-y-2"><span className="text-sm">Minutes per lesson</span><Input type="number" min={5} max={120} required value={brief.minutes_per_session || ''} onChange={event => setBrief({ ...brief, minutes_per_session: Number(event.target.value) })} /></label>
        <label className="space-y-2"><span className="text-sm">Progression</span><Select value={brief.policy} onChange={event => {
          const policy = event.target.value as CourseBrief['policy'];
          setBrief({ ...brief, policy, passing_percent: policy === 'linear_passing' ? 80 : null });
        }}><option value="linear">In order</option><option value="nonlinear">Flexible</option><option value="linear_passing">With a passing score</option></Select></label>
      </div>
      {brief.policy === 'linear_passing' && <label className="block max-w-40 space-y-2"><span className="text-sm">Passing score (%)</span><Input type="number" min={1} max={100} required value={brief.passing_percent || ''} onChange={event => setBrief({ ...brief, passing_percent: Number(event.target.value) })} /></label>}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>Generate outline</Button><Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button></div>
    </form>
  </div>;
}
