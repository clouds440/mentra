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
  return <div className={selected
    ? 'mx-auto w-full max-w-[52rem] space-y-5 px-4 py-8 sm:px-6'
    : 'flex min-h-full flex-col'}>
    <Suspense fallback={<PageSkeleton />}>
      {selected ? <CourseStudy key={selected} courseId={selected} onConversationStart={onStarted} /> : <>
        <div className="mx-auto w-full max-w-[52rem] space-y-5 px-4 py-8 sm:px-6">
          <h1 className="flex items-center gap-2 text-lg font-medium text-heading">
            <BookOpen className="size-5 shrink-0 text-muted" aria-hidden="true" /> New course
          </h1>
          <p className="text-sm text-muted">Open a course from the sidebar to continue studying, or create a new one.</p>
          {!creating && <Button variant="secondary" size="sm" onClick={() => setCreating(true)}>Create a course</Button>}
        </div>
        {creating && <div className="chat-composer-region relative mt-auto shrink-0 px-4 pb-4 pt-2 sm:px-6 sm:pb-5">
          <div className="mx-auto w-full max-w-[52rem]">
            <CourseSetupForm inCourseMode onCancel={() => setCreating(false)}
              onCreated={draft => navigate(`/progress?tab=courses&courseDraft=${encodeURIComponent(draft.id)}`)} />
          </div>
        </div>}
      </>}
    </Suspense>
  </div>;
}
