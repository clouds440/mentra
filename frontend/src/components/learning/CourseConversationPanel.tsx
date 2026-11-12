import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { ChatComposer } from '../chat/ChatComposer';
import { ChatMessage } from '../chat/ChatMessage';
import type { CourseReference } from '../chat/SourceSelector';
import { Button, IconButton } from '../ui';
import { removeChatAttachment, uploadChatAttachment, type ChatAttachment } from '../../services/chatAttachments';
import type { ChatSelection } from '../../types/rag';
import {
  readCourseConversation, resumeCourseTurn, sendCourseTurn, stopCourseTurn,
  type CourseAttempt, type CourseConversation,
} from '../../services/courses';

const explain = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong. Try again.';
const courseSelection: ChatSelection = { mode: 'STANDARD' };
const keepSelection = () => {};

function mergeConversation(current: CourseConversation | undefined, result: CourseConversation) {
  if (!current) return result;
  if (result.conversation.revision < current.conversation.revision) return current;
  const bySequence = new Map(current.items.map(item => [item.sequence, item]));
  for (const item of result.items) {
    const previous = bySequence.get(item.sequence);
    if (!previous || JSON.stringify(previous) !== JSON.stringify(item)) bySequence.set(item.sequence, item);
  }
  const items = [...bySequence.values()].sort((left, right) => left.sequence - right.sequence);
  return { ...result, items, has_more: current.has_more, next_cursor: current.next_cursor };
}

export function CourseConversationPanel({ course, attempt, execution, onStart }: { course: string; attempt: CourseAttempt; execution?: string; onStart?: () => void }) {
  const [page, setPage] = useState<CourseConversation>();
  const [content, setContent] = useState('');
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [references, setReferences] = useState<CourseReference[]>([]);
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [stopping, setStopping] = useState(false);
  const pending = useRef<{ id: string; key: string } | null>(null);
  const upload = useRef<AbortController>(undefined);
  const loaded = useRef(false);
  useEffect(() => () => upload.current?.abort(), []);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    const poll = async () => {
      try {
        const result = await readCourseConversation(course, attempt.id, controller.signal, undefined, loaded.current);
        if (!controller.signal.aborted) {
          loaded.current = true;
          setPage(current => mergeConversation(current, result));
          if (result.items.length) onStart?.();
          if (result.turn?.state === 'RUNNING') timer = window.setTimeout(poll, 1200);
        }
      } catch (reason) { if (!controller.signal.aborted) setError(explain(reason)); }
    };
    void poll();
    return () => { controller.abort(); if (timer !== undefined) window.clearTimeout(timer); };
  }, [course, attempt.id, refresh]);

  async function send(retry = false) {
    if (!page || !execution || sending || page.turn?.state === 'RUNNING') return;
    const previous = retry ? [...page.items].reverse().find(item => item.role === 'user') : undefined;
    const message = previous?.content ?? (content.trim() || (attachments.length ? 'Help me understand the attached work for this lesson.' : ''));
    if (!message) return;
    const referenced = (previous ? previous.course_references ?? [] : references).map(item => item.id);
    const attached = (previous ? previous.attachments ?? [] : attachments).map(item => item.id);
    const key = JSON.stringify([message, referenced, attached]);
    if (pending.current?.key !== key) pending.current = { id: crypto.randomUUID(), key };
    const identifier = retry && page.turn ? page.turn.id : pending.current.id;
    setError(''); setSending(true);
    try {
      const result = await sendCourseTurn(course, attempt, execution, page.conversation.revision, message, identifier, retry, referenced, attached);
      if (result.items.length) onStart?.();
      pending.current = null;
      if (!retry) { setContent(''); setReferences([]); setAttachments([]); }
      setPage(current => mergeConversation(current, result));
      setRefresh(value => value + 1);
    } catch (reason) { setError(explain(reason)); }
    finally { setSending(false); }
  }

  async function attach(files: File[]) {
    if (uploading) return;
    const controller = new AbortController();
    upload.current = controller;
    setUploading(true); setError('');
    try {
      for (const file of files.slice(0, Math.max(0, 4 - attachments.length))) {
        const value = await uploadChatAttachment(file, controller.signal);
        if (!controller.signal.aborted) setAttachments(previous => [...previous, value]);
      }
    } catch (reason) { if (!controller.signal.aborted) setError(explain(reason)); }
    finally { if (!controller.signal.aborted) setUploading(false); }
  }

  return <section aria-label="Course Mode" className="space-y-3">
    <h3 className="text-sm font-medium text-heading">{execution ? 'Lesson conversation' : 'Study conversation'}</h3>
    {page?.has_more && page.next_cursor && <Button size="sm" variant="ghost" onClick={async () => {
      const controller = new AbortController();
      try {
        const older = await readCourseConversation(course, attempt.id, controller.signal, page.next_cursor!);
        setPage(current => current ? { ...current, items: [...older.items, ...current.items],
          has_more: older.has_more, next_cursor: older.next_cursor } : current);
      } catch (reason) { setError(explain(reason)); }
    }}>Earlier messages</Button>}
    <div className="space-y-4" role="log" aria-label="Course conversation" aria-live="polite">{page?.items.map(message =>
      <ChatMessage key={message.id} message={message} />)}</div>
    {page?.turn?.state === 'RUNNING' && <p role="status" className="text-sm text-muted">Mentra is responding…</p>}
    {page?.turn?.state === 'FAILED' && <p role="status" className="text-sm text-danger">{page.turn.error ?? 'The response was interrupted.'}
      {execution && page.turn.can_retry && <Button size="sm" variant="ghost" disabled={sending} onClick={() => void send(true)}>Retry message</Button>}</p>}
    {error && <p role="alert" className="text-sm text-danger">{error} <Button size="sm" variant="ghost" onClick={() => { setError(''); setRefresh(value => value + 1); }}>Refresh</Button></p>}
    {execution && <ChatComposer courseMode value={content} onChange={setContent} onSubmit={() => void send()}
      selection={courseSelection} onSelectionChange={keepSelection} onSelectionBlocked={setError}
      isThinking={!page || sending || uploading || page.turn?.state === 'RUNNING'}
      canRetry={page?.turn?.can_retry} onRetry={() => void send(true)} stopping={stopping}
      canResume={page?.turn?.can_resume}
      onResume={async () => {
        if (!page?.turn || !execution || sending) return;
        setSending(true); setError('');
        try {
          const result = await resumeCourseTurn(course, attempt, execution, page);
          setPage(current => mergeConversation(current, result));
          setRefresh(value => value + 1);
        }
        catch (reason) { setError(explain(reason)); }
        finally { setSending(false); }
      }}
      canStop={page?.turn?.can_stop && page.turn.state === 'RUNNING'}
      onStop={async () => {
        if (!page?.turn || stopping) return;
        setStopping(true);
        try {
          const result = await stopCourseTurn(course, attempt, page.turn);
          setPage(current => mergeConversation(current, result));
          setRefresh(value => value + 1);
        }
        catch (reason) { setError(explain(reason)); }
        finally { setStopping(false); }
      }}
      onFiles={files => void attach(files)} hasAttachments={attachments.length > 0}
      courseReferences={references} onCourseReferencesChange={setReferences}
      attachments={attachments.length > 0 && <ul aria-label="Attached files" className="flex flex-wrap gap-2 px-2 pb-1">
        {attachments.map(file => <li key={file.id} className="flex max-w-full items-center gap-1 rounded-control bg-active ps-2 text-xs">
          <span className="truncate">{file.filename}</span><IconButton aria-label={`Remove ${file.filename}`} size="sm" onClick={() => {
            setAttachments(previous => previous.filter(item => item.id !== file.id));
            void removeChatAttachment(file.id).catch(reason => setError(explain(reason)));
          }}><X size={14} aria-hidden="true" /></IconButton>
        </li>)}
      </ul>} />}
  </section>;
}
