import { lazy, Suspense, useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { BookOpen } from 'lucide-react';
import { Button } from '../ui';
import { PageSkeleton } from '../workspace/PageShell';

const CourseStudy = lazy(() => import('../learning/CourseStudy').then(module => ({ default: module.CourseStudy })));
const CourseSetupForm = lazy(() => import('../learning/CourseSetupForm').then(module => ({ default: module.CourseSetupForm })));

export function CourseModeLanding({ selected, onStarted }: {
  selected: string | null; onStarted: () => void;
}) {
  const [creating, setCreating] = useState(false);
  const navigate = useNavigate();
  useEffect(() => { setCreating(false); }, [selected]);
  return <div className="mx-auto w-full max-w-[52rem] space-y-5 px-4 py-8 sm:px-6">
    <Suspense fallback={<PageSkeleton />}>
      {selected ? <CourseStudy key={selected} courseId={selected} onConversationStart={onStarted} /> : <>
        <h1 className="flex items-center gap-2 text-lg font-medium text-heading">
          <BookOpen className="size-5 shrink-0 text-muted" aria-hidden="true" /> New course
        </h1>
        <p className="text-sm text-muted">Open a course from the sidebar to continue studying, or create a new one.</p>
        {creating ? <CourseSetupForm inCourseMode onCancel={() => setCreating(false)}
          onCreated={draft => navigate(`/progress?tab=courses&courseDraft=${encodeURIComponent(draft.id)}`)} />
          : <Button variant="secondary" size="sm" onClick={() => setCreating(true)}>Create a course</Button>}
      </>}
    </Suspense>
  </div>;
}
