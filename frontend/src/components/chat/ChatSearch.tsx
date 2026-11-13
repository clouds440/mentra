import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';
import { Search, MessageSquare, ArrowUpRight, X, BookOpen } from 'lucide-react';
import { Button, IconButton, Input } from '../ui';
import { Dialog } from '../ui/Dialog';
import { Skeleton } from '../ui/Skeleton';
import { useAuth } from '../auth/AuthProvider';
import { searchChats } from '../../services/conversations';
import { ApiError } from '../../services/api';
import type { ChatSearchPage } from '../../types/conversations';
import { listCourses, type CourseSummary } from '../../services/courses';
import { Toggle } from '../ui/Toggle';

function SavedSearch({ label, title, open, onOpen, onClose, descriptionId, children }: {
  label: string; title: string; open: boolean; onOpen: () => void; onClose: () => void; descriptionId?: string; children: ReactNode;
}) {
  return <>
    <IconButton size="sm" aria-label={label} title={label} className="mr-1 text-inherit" onClick={onOpen}><Search size={15} aria-hidden="true" /></IconButton>
    {open && <Dialog open onDismiss={onClose} aria-describedby={descriptionId} layout="viewer" className="chat-search-dialog max-w-2xl"
      title={<span className="flex items-center gap-2"><Search size={17} aria-hidden="true" />{title}</span>}>{children}</Dialog>}
  </>;
}

export function ChatSearch({ onOpen }: { onOpen: () => void }) {
  const { identity } = useAuth();
  const [params, setParams] = useSearchParams();
  const open = params.get('search_open') === '1';
  const text = params.get('chat_search') ?? '';
  const includeArchived = params.get('chat_search_archived') === '1';
  const offset = Math.min(180, Math.max(0, Number(params.get('chat_search_offset')) || 0));
  const results = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState(text.trim()), [data, setData] = useState<ChatSearchPage>();
  const [loaded, setLoaded] = useState(''), [loading, setLoading] = useState(false), [error, setError] = useState(''), [retry, setRetry] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const key = JSON.stringify([identity?.learner_id, query, offset, includeArchived]);
  const visible = loaded === key && query === text.trim() ? data : undefined;
  useEffect(() => { if (!open) return; const frame = requestAnimationFrame(() => input.current?.focus()); return () => cancelAnimationFrame(frame); }, [open]);
  useEffect(() => { const timer = setTimeout(() => setQuery(text.trim()), 300); return () => clearTimeout(timer); }, [text]);
  useEffect(() => {
    if (!open || !query || query !== text.trim()) return;
    const controller = new AbortController(); setLoading(true); setError('');
    void searchChats(query, offset, controller.signal, includeArchived).then(value => {
      if (!controller.signal.aborted) { setData(value); setLoaded(key); }
    }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof ApiError ? reason.message : 'Unable to search your chats. Try again.'); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [open, key, text, retry]);
  useEffect(() => { if (results.current) results.current.scrollTop = 0; }, [query, offset, includeArchived]);
  function close() { const next = new URLSearchParams(params); next.delete('search_open'); setParams(next, {replace:true}); }
  function page(value: number) { const next = new URLSearchParams(params); next.set('chat_search_offset', String(value)); setParams(next, {replace:true}); }
  function changeSearch(value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set('chat_search', value);
    else next.delete('chat_search');
    next.delete('chat_search_offset');
    setError('');
    setParams(next, { replace: true });
  }
  return <SavedSearch label="Search saved chats" title="Search your chats" descriptionId="chat-search-description" open={open} onClose={close} onOpen={() => {
    const next = new URLSearchParams(params); next.set('search_open', '1'); next.delete('message'); setParams(next);
  }}>
      <div className="chat-search-fields">
        <p id="chat-search-description" className="text-xs text-muted">Find a phrase in your saved messages or chat titles.</p>
        <Toggle label="Include archived chats" checked={includeArchived} onCheckedChange={value => { const next = new URLSearchParams(params); if (value) next.set('chat_search_archived', '1'); else next.delete('chat_search_archived'); next.delete('chat_search_offset'); setParams(next, { replace: true }); }} />
        <div className="chat-search-input">
          {text && <IconButton size="sm" aria-label="Clear chat search" onClick={() => { changeSearch(''); input.current?.focus(); }}><X size={15} aria-hidden="true" /></IconButton>}
          <Input ref={input} autoFocus type="search" aria-label="Search chat titles and messages" placeholder="A topic, phrase or question…" maxLength={200} value={text} onChange={event => changeSearch(event.target.value)} />
        </div>
      </div>
      <div ref={results} className="chat-search-results" aria-live="polite" aria-busy={!!text.trim() && (!visible && !error || loading)}>
        {!text.trim() ? <div className="px-4 py-10 text-center"><MessageSquare size={28} className="mx-auto mb-3 text-subtle" aria-hidden="true" /><p className="text-sm text-heading">Find your way back to an idea</p><p className="mt-1 text-xs text-muted">Search saved conversations. Turn on “Include archived chats” to look in your archive too.</p></div> : error ? <p role="alert" className="p-3 text-sm text-danger">{error} <Button size="sm" variant="ghost" onClick={() => setRetry(value => value+1)}>Retry search</Button></p> : !visible ? <Skeleton variant="list" rows={4} /> : <>
          {!visible.items.length && <div className="px-4 py-8 text-center"><p className="text-sm font-medium text-heading">No matching chats</p><p className="mt-1 text-xs text-muted">Try a shorter phrase or a different word.</p></div>}
          <ul className="divide-y divide-border" aria-label="Chat search results">{visible.items.map(hit => <li key={hit.matched_message_id}><Link onClick={onOpen} to={`/chat/${encodeURIComponent(hit.conversation_id)}?${new URLSearchParams({message:hit.matched_message_id,chat_search:text})}`} className="block rounded-control px-3 py-3.5 hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent">
            <div className="flex items-start gap-2"><span className="min-w-0 flex-1 break-words text-sm font-medium text-heading">{hit.title}</span>{hit.archived_at && <span className="text-[10px] text-subtle">Archived</span>}<ArrowUpRight size={15} className="shrink-0 text-subtle" aria-hidden="true" /></div>
            <p className="mt-1.5 line-clamp-3 whitespace-pre-wrap break-words text-xs leading-5 text-muted">{hit.snippet}</p><p className="mt-2 text-[10px] text-subtle">{hit.role==='user' ? 'You' : 'Mentra'} · {new Date(hit.created_at).toLocaleDateString()}{hit.matched_in==='title' ? ' · Title match' : ''}</p>
          </Link></li>)}</ul>
          {(offset>0 || visible.next_offset!==null) && <nav aria-label="Chat search pages" className="mt-4 flex justify-between gap-3"><Button size="sm" variant="secondary" disabled={loading || offset===0} onClick={() => page(offset-20)}>Previous results</Button><Button size="sm" variant="secondary" disabled={loading || visible.next_offset===null} onClick={() => page(visible.next_offset!)}>Next results</Button></nav>}
          {visible.truncated && <p className="mt-3 text-xs text-muted">Showing the first 200 matches. Use a more specific phrase to narrow your results.</p>}
        </>}
      </div>
  </SavedSearch>;
}

export function CourseSearch({ onSelect }: { onSelect: (course: CourseSummary) => void }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [cursors, setCursors] = useState<string[]>([]);
  const [result, setResult] = useState<{ items: CourseSummary[]; next_cursor: string | null }>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const cursor = cursors.at(-1);
  useEffect(() => {
    if (!open) return;
    const frame = requestAnimationFrame(() => input.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [open]);

  useEffect(() => {
    if (!open || !query.trim()) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => void listCourses(query.trim(), controller.signal, cursor).then(value => {
      if (!controller.signal.aborted) setResult(value);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    }), cursor ? 0 : 300);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [open, query, cursor, retry]);
  useEffect(() => { if (results.current) results.current.scrollTop = 0; }, [query, cursor]);

  function change(value: string) {
    setQuery(value); setCursors([]); setResult(undefined); setFailed(false);
  }

  function close() { setOpen(false); change(''); }

  return <SavedSearch label="Search saved courses" title="Search your courses" open={open} onOpen={() => setOpen(true)} onClose={close}>
    <div className="chat-search-fields">
      <p className="text-xs text-muted">Find a course by its title or learning goal.</p>
      <div className="chat-search-input">
        {query && <IconButton size="sm" aria-label="Clear course search" onClick={() => { change(''); input.current?.focus(); }}><X size={15} aria-hidden="true" /></IconButton>}
        <Input ref={input} autoFocus type="search" aria-label="Search course titles and goals" placeholder="A course or topic…" maxLength={160}
          value={query} onChange={event => change(event.target.value)} />
      </div>
    </div>
    <div ref={results} className="chat-search-results" aria-live="polite" aria-busy={!!query.trim() && !result && !failed}>
      {!query.trim() ? <div className="px-4 py-10 text-center"><BookOpen size={28} className="mx-auto mb-3 text-subtle" aria-hidden="true" />
        <p className="text-sm text-heading">Find a course to continue</p></div>
      : failed ? <p className="p-3 text-sm text-danger" role="alert">Unable to search your courses.
        <Button size="sm" variant="ghost" onClick={() => { setFailed(false); setRetry(value => value + 1); }}>Retry search</Button></p>
      : !result ? <Skeleton variant="list" rows={4} /> : <>
        {!result.items.length && <p className="px-4 py-8 text-center text-sm text-heading">No matching courses</p>}
        <ul className="divide-y divide-border" aria-label="Course search results">{result.items.map(course => <li key={course.id}>
          <button type="button" onClick={() => { close(); onSelect(course); }} className="block w-full rounded-control px-3 py-3.5 text-start hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent">
            <span className="flex items-start gap-2"><span dir="auto" className="min-w-0 flex-1 break-words text-sm font-medium text-heading">{course.title}</span>
              {course.status === 'completed' && <span className="text-[10px] text-subtle">Completed</span>}<ArrowUpRight size={15} className="shrink-0 text-subtle" aria-hidden="true" /></span>
            {course.goal && <span dir="auto" className="mt-1.5 block line-clamp-3 break-words text-xs leading-5 text-muted">{course.goal}</span>}
          </button>
        </li>)}</ul>
        {(cursors.length > 0 || result.next_cursor) && <nav aria-label="Course search pages" className="mt-4 flex justify-between gap-3">
          <Button size="sm" variant="secondary" disabled={!cursors.length} onClick={() => { setResult(undefined); setCursors(value => value.slice(0, -1)); }}>Previous results</Button>
          <Button size="sm" variant="secondary" disabled={!result.next_cursor} onClick={() => {
            if (!result.next_cursor) return;
            setResult(undefined); setCursors([...cursors, result.next_cursor]);
          }}>Next results</Button>
        </nav>}
      </>}
    </div>
  </SavedSearch>;
}
