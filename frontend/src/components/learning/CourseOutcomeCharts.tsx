import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { CourseProgress } from '../../services/courses';
import { number } from './LearningStatCards';

type Lesson = CourseProgress['lessons'][number];
type Status = Lesson['status'];

const segments: { status: Status; label: string; color: string }[] = [
  { status: 'completed', label: 'Completed', color: 'bg-success' },
  { status: 'studying', label: 'Studying', color: 'bg-accent' },
  { status: 'skipped', label: 'Skipped', color: 'bg-warning' },
  { status: 'waived', label: 'Waived', color: 'bg-muted/60' },
  { status: 'not_started', label: 'Upcoming', color: 'bg-hover' },
];

export function CourseOutcomeCharts({ lessons, scores }: { lessons: Lesson[]; scores: Record<string, number> }) {
  const modules = new Map<string, { title: string; counts: Record<Status, number>; missed: number }>();
  const grades = lessons.flatMap((lesson, index) => {
    const score = scores[lesson.session_id];
    return typeof score === 'number' ? [{ lesson: `L${index + 1}`, title: lesson.title, score }] : [];
  });
  for (const lesson of lessons) {
    let module = modules.get(lesson.module_id);
    if (!module) {
      module = {
        title: lesson.module_title,
        counts: { completed: 0, studying: 0, skipped: 0, waived: 0, not_started: 0 },
        missed: 0,
      };
      modules.set(lesson.module_id, module);
    }
    module.counts[lesson.status]++;
    if (lesson.missed_at || lesson.missed_count) module.missed++;
  }

  return <div className="grid min-w-0 gap-4 lg:grid-cols-2">
    <section aria-labelledby="course-modules-heading" className="workspace-panel min-w-0 space-y-4">
      <h3 id="course-modules-heading" className="font-medium text-heading">Progress by module</h3>
      <ul className="space-y-4">
        {[...modules].map(([id, module]) => <li key={id} className="space-y-2">
          <h4 dir="auto" className="text-sm font-medium text-heading">{module.title}</h4>
          <div aria-hidden="true" className="flex h-2 gap-0.5 overflow-hidden rounded-full">
            {segments.filter(segment => module.counts[segment.status] > 0).map(segment =>
              <span key={segment.status} className={segment.color} style={{ flex: module.counts[segment.status] }} />)}
          </div>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
            {segments.filter(segment => module.counts[segment.status] > 0).map(segment =>
              <span key={segment.status} className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className={`size-2 rounded-full ${segment.color}`} />
                {number.format(module.counts[segment.status])} {segment.label.toLowerCase()}
              </span>)}
            {module.missed > 0 && <span>{number.format(module.missed)} with missed dates</span>}
          </div>
        </li>)}
      </ul>
    </section>
    <section aria-labelledby="course-assessment-scores-heading" className="workspace-panel min-w-0 space-y-3">
      <h3 id="course-assessment-scores-heading" className="font-medium text-heading">Lesson assessment scores</h3>
      {!grades.length ? <p className="text-sm text-muted">Scores appear after a final assessment is graded.</p> : <>
        <p className="text-xs text-muted">Latest eligible final assessment per lesson in this attempt.</p>
        <div className="h-48 min-w-0" aria-hidden="true">
          <ResponsiveContainer width="100%" height="100%" minWidth={0}>
            <BarChart data={grades} accessibilityLayer={false} margin={{ left: 0, right: 4, top: 6, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="rgb(var(--border))" strokeDasharray="3 3" />
              <XAxis dataKey="lesson" tick={{ fill: 'rgb(var(--muted))', fontSize: 11 }} axisLine={false} tickLine={false} />
              <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={value => value + '%'}
                tick={{ fill: 'rgb(var(--muted))', fontSize: 11 }} axisLine={false} tickLine={false} width={42} />
              <Tooltip content={({ active, payload }) => {
                const grade = active ? payload?.[0]?.payload as (typeof grades)[number] | undefined : undefined;
                return grade ? <div className="rounded-control bg-surface px-3 py-2 text-sm text-heading shadow-sm">
                  <span dir="auto">{grade.title}</span> · {number.format(grade.score)}%
                </div> : null;
              }} />
              <Bar dataKey="score" fill="rgb(var(--accent))" radius={[4, 4, 0, 0]} maxBarSize={30} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <details className="text-sm text-muted">
          <summary className="cursor-pointer rounded-control focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">View scores by lesson</summary>
          <dl className="mt-2 divide-y divide-border">
            {grades.map(grade => <div key={grade.lesson} className="flex items-baseline justify-between gap-3 py-2">
              <dt dir="auto">{grade.title}</dt>
              <dd className="shrink-0 tabular-nums text-heading">{number.format(grade.score)}%</dd>
            </div>)}
          </dl>
        </details>
      </>}
    </section>
  </div>;
}
