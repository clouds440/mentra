import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { Button, Input, Select, Textarea, buttonStyles } from '../ui';
import { generateCourse, type CourseBrief, type CourseDraft } from '../../services/courses';
import { listMaterials } from '../../services/rag';
import type { MaterialList } from '../../types/rag';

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

export function CourseSetupForm({ onCreated, onCancel, inCourseMode = false, initialBrief, initialMaterials = [] }: {
  onCreated: (draft: CourseDraft) => void; onCancel: () => void; inCourseMode?: boolean;
  initialBrief?: CourseBrief; initialMaterials?: { id: string; title: string }[];
}) {
  const [brief, setBrief] = useState<CourseBrief>(initialBrief ?? defaults);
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
        <label className="space-y-2"><span className="text-sm">Lessons</span><Input type="number" min={1} max={24} required readOnly={!!brief.replacement?.session_id} value={brief.session_count || ''} onChange={event => setBrief({ ...brief, session_count: Number(event.target.value) })} /></label>
        <label className="space-y-2"><span className="text-sm">Minutes per lesson</span><Input type="number" min={5} max={120} required value={brief.minutes_per_session || ''} onChange={event => setBrief({ ...brief, minutes_per_session: Number(event.target.value) })} /></label>
        <label className="space-y-2"><span className="text-sm">Progression</span><Select value={brief.policy} disabled={!!(brief.replacement?.module_id || brief.replacement?.session_id)} onChange={event => {
          const policy = event.target.value as CourseBrief['policy'];
          setBrief({ ...brief, policy, passing_percent: policy === 'linear_passing' ? 80 : null });
        }}><option value="linear">In order</option><option value="nonlinear">Flexible</option><option value="linear_passing">With a passing score</option></Select></label>
      </div>
      {brief.policy === 'linear_passing' && <label className="block max-w-40 space-y-2"><span className="text-sm">Passing score (%)</span><Input type="number" min={1} max={100} required readOnly={!!(brief.replacement?.module_id || brief.replacement?.session_id)} value={brief.passing_percent || ''} onChange={event => setBrief({ ...brief, passing_percent: Number(event.target.value) })} /></label>}
      {brief.replacement && <ReplacementMaterials initial={initialMaterials} onChange={ids => setBrief(previous => ({
        ...previous, document_ids: ids,
      }))} />}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>{brief.replacement ? 'Generate replacement outline' : 'Generate outline'}</Button><Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button></div>
    </form>
  </div>;
}

function ReplacementMaterials({ initial, onChange }: {
  initial: { id: string; title: string }[]; onChange: (ids: string[]) => void;
}) {
  const [selected, setSelected] = useState(initial);
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<MaterialList>();
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void listMaterials(offset, false, controller.signal, undefined, query).then(value => {
      if (!controller.signal.aborted) setPage(value);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [offset, open, query]);
  function change(material: { id: string; title: string }) {
    const next = selected.some(item => item.id === material.id) ? selected.filter(item => item.id !== material.id) : [...selected, material];
    setSelected(next);
    onChange(next.map(item => item.id));
  }
  return <fieldset className="space-y-2">
    <legend className="text-sm font-medium">Library materials</legend>
    {selected.length ? <ul className="flex flex-wrap gap-2">{selected.map(item => <li key={item.id}>
      <Button type="button" variant="ghost" size="sm" onClick={() => change(item)} aria-label={`Remove ${item.title}`}>{item.title} ×</Button>
    </li>)}</ul> : <p className="text-sm text-muted">Generate from the course goal.</p>}
    <Button type="button" size="sm" variant="secondary" aria-expanded={open} onClick={() => { setOpen(value => !value); setError(false); }}>Choose Library materials</Button>
    {open && <div className="space-y-2">
      <div className="flex items-center gap-2"><Input value={search} type="search" aria-label="Search Library materials" maxLength={160}
        onChange={event => setSearch(event.target.value)} />
        <Button type="button" size="sm" variant="ghost" onClick={() => { setQuery(search.trim()); setOffset(0); setError(false); }}>Search</Button>
      </div>
      {error && <p role="alert" className="text-sm text-danger">Unable to load Library materials. Close and reopen the chooser to retry.</p>}
      {page?.items.filter(item => item.active_generation_id && !item.archived).map(item => {
        const checked = selected.some(value => value.id === item.id);
        return <label key={item.id} className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={checked} disabled={!checked && selected.length >= 20} onChange={() => change(item)} />
          <span dir="auto">{item.title}</span>
        </label>;
      })}
      {page && <div className="flex gap-2">
        {offset > 0 && <Button type="button" size="sm" variant="ghost" onClick={() => setOffset(Math.max(0, offset - page.limit))}>Previous materials</Button>}
        {offset + page.limit < page.total && <Button type="button" size="sm" variant="ghost" onClick={() => setOffset(offset + page.limit)}>More materials</Button>}
      </div>}
    </div>}
  </fieldset>;
}
