import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { ArrowUpRight } from 'lucide-react';
import { Button, Skeleton, buttonStyles } from '../ui';
import { Tabs } from '../ui/Tabs';
import { getSelfDirectedStats, type SelfDirectedStats } from '../../services/learning';
import { getLearningStats, type LearningStats } from '../../services/courses';

import { LearningStatCards, number, studyCards } from './LearningStatCards';

const completionDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

type StatsScope = 'courses' | 'self-directed';

function StatsPanel<T>({ active, load, children }: {
  active: boolean;
  load: (signal: AbortSignal) => Promise<T>;
  children: (stats: T) => ReactNode;
}) {
  const [stats, setStats] = useState<T>();
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!active || stats || error) return;
    const controller = new AbortController();
    void load(controller.signal).then(value => {
      if (!controller.signal.aborted) setStats(value);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [active, error, load, stats]);

  if (!active) return null;
  if (error) return <div role="alert" className="workspace-panel text-sm text-muted">
    <p>Unable to load your learning stats.</p>
    <Button variant="ghost" size="sm" onClick={() => setError(false)}>Try again</Button>
  </div>;
  return stats ? children(stats) : <Skeleton variant="list" rows={5} />;
}

function SelfDirectedPanel({ stats }: { stats: SelfDirectedStats }) {
  const cards = [
    { emoji: '💬', label: 'Chats explored', value: number.format(stats.chats) },
    { emoji: '✍️', label: 'Completed chat replies', value: number.format(stats.completed_replies) },
    { emoji: '🗓️', label: 'Active chat days', value: number.format(stats.chat_days) },
    { emoji: '📝', label: 'Graded assessments', value: number.format(stats.tests_graded) },
    { emoji: '🎯', label: 'Assessment accuracy',
      value: stats.test_accuracy == null ? '—' : number.format(stats.test_accuracy) + '%',
      detail: stats.tests_graded ? 'Latest valid result per assessment' : 'Appears after your first graded assessment' },
  ];
  return <div className="space-y-4">
    <p className="text-sm text-muted">Your chats and graded assessments outside Course Mode.</p>
    <LearningStatCards cards={cards} />
  </div>;
}

function CoursesPanel({ stats }: { stats: LearningStats }) {
  const cards = [
    { emoji: '🏆', label: 'Courses completed', value: number.format(stats.courses_completed) },
    { emoji: '📖', label: 'Lessons finished', value: number.format(stats.lessons_finished) },
    ...studyCards(stats),
  ];
  return <div className="space-y-6">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <p className="text-sm text-muted">Your study activity and results across courses.</p>
      <Link to="/progress?tab=courses" className={buttonStyles({ variant: 'ghost', size: 'sm' })}>View courses<ArrowUpRight size={14} aria-hidden="true" /></Link>
    </header>
    <LearningStatCards cards={cards} />
    <p className="text-xs text-muted">Study time estimates use ended sessions and cap each session at its planned lesson length. Test accuracy uses the latest valid result for each course test.</p>
    <section aria-labelledby="completed-courses-heading" className="space-y-3">
      <h3 id="completed-courses-heading" className="font-medium text-heading"><span aria-hidden="true">🎓 </span>Recently completed</h3>
      {stats.recently_completed.length ? <ul className="workspace-panel divide-y divide-border">
        {stats.recently_completed.map(course => <li key={course.id}>
          <Link to={'/progress?tab=courses&course=' + encodeURIComponent(course.id) + '&courseTab=progress'}
            className="flex flex-wrap items-center justify-between gap-2 rounded-control px-2 py-3 text-sm hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent">
            <span dir="auto" className="text-heading">{course.title}</span>
            <span className="flex items-center gap-2 text-xs text-muted"><time dateTime={course.completed_at}>{completionDate.format(new Date(course.completed_at))}</time><ArrowUpRight size={14} aria-hidden="true" /></span>
          </Link>
        </li>)}
      </ul> : <p className="text-sm text-muted">Completed courses will appear here.</p>}
    </section>
  </div>;
}

export function LearningStatsSettings() {
  const [scope, setScope] = useState<StatsScope>('courses');
  return <section aria-labelledby="learning-stats-heading" className="space-y-5">
    <h2 id="learning-stats-heading" className="text-xl font-medium text-heading">Your learning in numbers</h2>
    <Tabs<StatsScope> label="Learning activity" value={scope} onChange={setScope} options={[
      { value: 'courses', label: 'Courses', id: 'stats-tab-courses', panel: 'stats-panel-courses' },
      { value: 'self-directed', label: 'Self-directed', id: 'stats-tab-self-directed', panel: 'stats-panel-self-directed' },
    ]} />
    <div role="tabpanel" id="stats-panel-courses" aria-labelledby="stats-tab-courses" hidden={scope !== 'courses'}>
      <StatsPanel active={scope === 'courses'} load={getLearningStats}>{stats => <CoursesPanel stats={stats} />}</StatsPanel>
    </div>
    <div role="tabpanel" id="stats-panel-self-directed" aria-labelledby="stats-tab-self-directed" hidden={scope !== 'self-directed'}>
      <StatsPanel active={scope === 'self-directed'} load={getSelfDirectedStats}>{stats => <SelfDirectedPanel stats={stats} />}</StatsPanel>
    </div>
  </section>;
}
