import type { CourseStudyStats } from '../../services/courses';

export const number = new Intl.NumberFormat();

function studyTime(minutes: number, sessions: number) {
  if (minutes === 0 && sessions > 0) return '<1 min';
  if (minutes < 60) return number.format(minutes) + ' min';
  const hours = Math.floor(minutes / 60);
  const remaining = minutes % 60;
  return number.format(hours) + ' h' + (remaining ? ' ' + remaining + ' min' : '');
}

export interface LearningStatCard {
  emoji: string;
  label: string;
  value: string;
  detail?: string;
}

export function studyCards(stats: CourseStudyStats): LearningStatCard[] {
  return [
    { emoji: '⏳', label: 'Estimated study time', value: studyTime(stats.study_minutes, stats.sessions_logged) },
    { emoji: '🎯', label: 'Course test accuracy', value: stats.test_accuracy == null ? '—' : number.format(stats.test_accuracy) + '%',
      detail: stats.tests_graded ? number.format(stats.tests_graded) + ' graded course tests' : 'Appears after your first graded course test' },
    { emoji: '🗓️', label: 'Study days', value: number.format(stats.study_days) },
    { emoji: '✍️', label: 'Study sessions', value: number.format(stats.sessions_logged) },
  ];
}

export function LearningStatCards({ cards }: { cards: LearningStatCard[] }) {
  return <dl className="grid grid-cols-2 gap-2.5 sm:gap-4 lg:grid-cols-3">
      {cards.map(card => <div key={card.label} className="workspace-panel min-w-0 space-y-3 p-3 sm:p-5">
        <span className="grid h-9 w-9 place-items-center rounded-control bg-active text-lg" aria-hidden="true">{card.emoji}</span>
        <div><dt className="text-xs font-medium text-muted sm:text-sm">{card.label}</dt>
          <dd className="mt-1 text-xl font-medium tabular-nums text-heading sm:text-3xl">{card.value}</dd></div>
        {card.detail && <p className="text-xs text-muted">{card.detail}</p>}
      </div>)}
    </dl>;
}
