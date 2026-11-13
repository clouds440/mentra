import { ChevronRight, Pin } from 'lucide-react';
import { useEffect, useId, useState, type KeyboardEventHandler, type ReactNode } from 'react';
import { chatStore, useChatList } from '../../stores/chatStore';
import { ChatSearch, CourseSearch } from './ChatSearch';
import { ChatSelectionBar, ConversationRow, BulkDeleteConfirmation } from './ChatCollection';
import { Button, Skeleton } from '../ui';
import type { ChatAction, Conversation } from '../../types/conversations';
import { listCourses, type CourseSummary } from '../../services/courses';
import { cn } from '../../utils/cn';

interface CourseListSelection {
  selected: string | null;
  onSelect: (id: string) => void;
}

interface ConversationListProps {
  onOpen: () => void;
  onNewChat: () => void;
  courses?: CourseListSelection;
}

export function ConversationList({ courses, ...chat }: ConversationListProps) {
  return courses ? <CourseRows {...courses} /> : <ChatRows {...chat} />;
}

function SidebarList({ label, heading, search, children, before, pinned, onKeyDown, forceExpanded }: {
  label: string;
  heading: string;
  search: ReactNode;
  children: ReactNode;
  before?: ReactNode;
  pinned?: ReactNode;
  onKeyDown?: KeyboardEventHandler<HTMLElement>;
  forceExpanded?: boolean;
}) {
  const listId = useId();
  const [expanded, setExpanded] = useState(true);
  useEffect(() => { if (forceExpanded) setExpanded(true); }, [forceExpanded]);
  return <section aria-label={label} className="mt-6 flex min-h-0 flex-1 flex-col overflow-hidden px-3" onKeyDown={onKeyDown}>
    {before}
    <div className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain">
      {pinned}
      <div className="recents-header mb-1 flex shrink-0 items-center rounded-lg text-muted transition-colors">
        <h2 className="min-w-0 flex-1"><button type="button" aria-expanded={expanded} aria-controls={listId} className="recents-toggle flex h-10 w-full items-center gap-3 rounded-lg px-3 text-start text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent" onClick={() => setExpanded(value => !value)}><ChevronRight size={18} strokeWidth={1.8} aria-hidden="true" className={cn('shrink-0 motion-safe:transition-transform motion-safe:duration-150', expanded && 'rotate-90')} />{heading}</button></h2>
        {search}
      </div>
      <div className="recents-list-reveal" data-expanded={expanded}><div id={listId} inert={!expanded} aria-hidden={!expanded || undefined} className="min-h-0 min-w-0">
        {children}
      </div></div>
    </div>
  </section>;
}

function ChatRows({ onOpen, onNewChat }: Omit<ConversationListProps, 'courses'>) {
  const view = useChatList();
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState<Conversation[] | null>(null);
  const chats = view.items.filter(chat => !chat.archived_at);
  const pinned = chats.filter(chat => chat.pinned_at).sort((a, b) => b.pinned_at!.localeCompare(a.pinned_at!) || b.id.localeCompare(a.id));
  const recent = chats.filter(chat => !chat.pinned_at);
  const picked = chats.filter(chat => selected.has(chat.id) && !chat.pending_action);
  function cancelSelection() { setSelecting(false); setSelected(new Set()); }
  function toggle(id: string) { setSelected(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else if (next.size < 100) next.add(id); return next; }); }
  function act(rows: Conversation[], action: ChatAction) {
    if (!chatStore.bulk(rows, action)) return;
    setDeleting(null); cancelSelection(); onNewChat(); onOpen();
  }
  function row(chat: Conversation) { return <ConversationRow key={chat.id} chat={chat} selecting={selecting} selected={selected.has(chat.id)}
    onSelect={() => { setSelecting(true); setSelected(new Set([chat.id])); }} onToggle={() => toggle(chat.id)}
    onOpen={onOpen} onNewChat={() => { onNewChat(); onOpen(); }} onArchive={action => act([chat], action)} />; }
  return <>
    <SidebarList label="Conversation history" heading="Recents" forceExpanded={selecting} search={<ChatSearch onOpen={onOpen} />} onKeyDown={event => {
      if (selecting && event.key === 'Escape' && !document.querySelector('dialog[open]')) { event.preventDefault(); cancelSelection(); }
    }} before={selecting && <ChatSelectionBar count={picked.length} onCancel={cancelSelection} onSelectAll={() => setSelected(new Set(chats.filter(chat => !chat.pending_action).slice(0, 100).map(chat => chat.id)))} onArchive={() => act(picked, 'archive')} onDelete={() => setDeleting(picked)} />}
      pinned={pinned.length > 0 && <section aria-label="Pinned chats" className="chat-pinned-section"><h2 className="chat-pinned-heading"><Pin size={18} strokeWidth={1.8} aria-hidden="true" />Pinned</h2>{pinned.map(row)}</section>}>
      {recent.map(row)}
      {!recent.length && (view.loading ? <Skeleton variant="list" rows={5} className="px-3 py-3" /> : <p className="px-3 py-3 text-xs leading-5 text-subtle">Your conversations will appear here.</p>)}
      {view.error && <div className="px-3 py-2 text-xs text-danger" role="alert"><p>{view.error}</p><Button size="sm" variant="secondary" className="mt-1" onClick={() => void chatStore.sync()}>Try again</Button></div>}
      {view.more && <Button size="sm" variant="secondary" className="mx-3 my-3" disabled={view.loading} loading={view.loading} onClick={() => void chatStore.more()}>Load more chats</Button>}
    </SidebarList>
    {deleting && <BulkDeleteConfirmation chats={deleting} onCancel={() => setDeleting(null)} onConfirm={() => act(deleting, 'delete')} />}
  </>;
}

function CourseRows({ selected, onSelect }: CourseListSelection) {
  const [courses, setCourses] = useState<CourseSummary[]>();
  const [next, setNext] = useState<string | null>(null);
  const [after, setAfter] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError(false);
    void listCourses('', controller.signal, after).then(result => {
      if (controller.signal.aborted) return;
      setCourses(previous => {
        const combined = new Map((previous ?? []).map(course => [course.id, course]));
        for (const course of result.items) combined.set(course.id, course);
        return [...combined.values()];
      });
      setNext(result.next_cursor);
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [after, reload]);

  function rows(items: CourseSummary[]) {
    return items.map(course => <button key={course.id} type="button" title={course.title} dir="auto"
      aria-current={selected === course.id ? 'page' : undefined} onClick={() => onSelect(course.id)}
      className={cn('chat-row-link text-start', selected === course.id && 'bg-active font-medium text-foreground')}>{course.title}</button>);
  }
  const completed = courses?.filter(course => course.status === 'completed') ?? [];
  return <SidebarList label="Course list" heading="Courses" search={<CourseSearch onSelect={course => {
    setCourses(previous => previous?.some(row => row.id === course.id) ? previous : [course, ...(previous ?? [])]);
    onSelect(course.id);
  }} />}>
    {rows(courses?.filter(course => course.status !== 'completed') ?? [])}
    {completed.length > 0 && <section aria-label="Completed courses">
      <h3 className="px-3 pb-1 pt-3 text-xs text-muted">Completed</h3>{rows(completed)}
    </section>}
    {!courses?.length && (loading ? <Skeleton variant="list" rows={5} className="px-3 py-3" />
      : !error && <p className="px-3 py-3 text-xs leading-5 text-subtle">Your courses will appear here.</p>)}
    {error && <div className="px-3 py-2 text-xs text-danger" role="alert"><p>Unable to load your courses.</p>
      <Button size="sm" variant="secondary" className="mt-1" onClick={() => setReload(value => value + 1)}>Try again</Button></div>}
    {next && !error && <Button size="sm" variant="secondary" className="mx-3 my-3" disabled={loading} loading={loading} onClick={() => setAfter(next)}>Load more courses</Button>}
  </SidebarList>;
}
