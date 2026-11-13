const key = 'mentra.course-visit.v1';

export function lastVisitedCourse(owner: string | undefined): string | null {
  if (!owner) return null;
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? 'null') as { owner?: string; id?: string } | null;
    return value?.owner === owner && typeof value.id === 'string' ? value.id : null;
  } catch { return null; }
}

export function rememberCourseVisit(owner: string | undefined, id: string) {
  if (!owner) return;
  try { sessionStorage.setItem(key, JSON.stringify({ owner, id })); } catch { /* The in-memory visit still works. */ }
}

export function clearCourseVisit() {
  try { sessionStorage.removeItem(key); } catch { /* Storage may be unavailable. */ }
}
