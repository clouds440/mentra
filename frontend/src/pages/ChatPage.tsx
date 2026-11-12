import { buttonStyles } from '../components/ui/Button';
import { useChatScroll } from '../hooks/useChatScroll';
import { Skeleton } from '../components/ui/Skeleton';
import { ApiError } from '../services/api';
import { chatErrorMessage } from '../services/userError';
import { ArrowDown, BookOpen, FileText, Layers, MessageSquare, X } from 'lucide-react';
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useOutletContext, useParams, useSearchParams } from 'react-router';
import { useAuth } from '../components/auth/AuthProvider';
import type { ChatSelection } from '../types/rag';
import { SourceAnnotationChips, SourceSelection, useAnnotationDraft } from '../components/workspace/SourceAnnotations';
import { ChatComposer } from '../components/chat/ChatComposer';
import { ChatEmptyState } from '../components/chat/ChatEmptyState';
import { ChatSourceCatalog, hasChatSources } from '../components/chat/ChatSources';
import { useSidePanelActions } from '../components/workspace/sidePanelState';
import { ChatMessage } from '../components/chat/ChatMessage';
import { useChatFontSize } from '../components/chat/chatAppearance';
import { ChatActivity } from '../components/chat/ChatActivity';
import { chatStore, useConversation } from '../stores/chatStore';
import { IconButton, Spinner } from '../components/ui';
import { uploadChatAttachment, removeChatAttachment, type ChatAttachment } from '../services/chatAttachments';
import type { CourseReference } from '../components/chat/SourceSelector';

interface ChatOutletContext { newChatKey: number; newChatPending: boolean; selectedCourse: string | null; enterCourseMode: () => void }
interface StagedFile { id: string; file: File; preview?: string; saved?: ChatAttachment }
const SavedChatExchange = lazy(() => import('../components/chat/SavedChatExchange').then(module => ({default:module.SavedChatExchange})));
const CourseModeLanding = lazy(() => import('../components/chat/CourseModeLanding').then(module => ({ default: module.CourseModeLanding })));

export function ChatPage() {
  const chatFontSize = useChatFontSize();
  const { identity } = useAuth();
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const incoming = (location.state as { courseHandoff?: { owner: string; key: string; materials: { id: string; title: string }[] } } | null)?.courseHandoff;
  const courseHandoff = incoming?.owner === identity?.learner_id && !conversationId ? incoming : undefined;
  const [params, setParams] = useSearchParams();
  const [courseChatStarted, setCourseChatStarted] = useState(false);
  const courseMode = !conversationId && params.get('mode') === 'course';
  const selectedDocument = params.get('document');
  const practice = params.get('practice');
  const matchedMessage = params.get('message');
  function closeExchange() { const next = new URLSearchParams(params); next.delete('message'); setParams(next, {replace:true}); }
  const { newChatKey, newChatPending, selectedCourse, enterCourseMode } = useOutletContext<ChatOutletContext>();
  useEffect(() => { setCourseChatStarted(false); }, [selectedCourse]);
  const [draftId, setDraftId] = useState(() => crypto.randomUUID());
  const id = conversationId ?? draftId;
  useLayoutEffect(() => { if (!conversationId) chatStore.markDraft(id); }, [id, conversationId]);
  const view = useConversation(id);
  const panel = useSidePanelActions();
  const hasSources = useMemo(() => view.messages.some(hasChatSources), [view.messages]);
  useEffect(() => {
    if (!panel || (!hasSources && !(conversationId && view.before))) return;
    panel.setLauncher({ tab: { title: 'Chat sources', reuseKey: `chat-sources:${id}`, icon: <Layers size={14} aria-hidden="true" />,
      content: <ChatSourceCatalog key={id} messages={view.messages} conversationId={conversationId} before={view.before} /> },
      menuContent: <ChatSourceCatalog key={id} messages={view.messages} conversationId={conversationId} before={view.before} compact /> });
    return () => panel.setLauncher();
  }, [panel, id, hasSources, conversationId, view.before, view.messages]);
  const [, refreshPause] = useState(0);
  useEffect(() => {
    if (!view.turn?.can_resume || !view.turn.resume_until) return;
    const timer = setTimeout(() => refreshPause(value => value+1), Math.max(0, Date.parse(view.turn.resume_until)-Date.now()+50));
    return () => clearTimeout(timer);
  }, [view.turn?.resume_until, view.turn?.can_resume]);
  useEffect(() => {
    const changed = (event: Event) => {
      if ((event as CustomEvent).detail?.conversationId === id) void chatStore.open(id, false, true, true);
    };
    window.addEventListener('mentra:assessment-generation', changed);
    return () => window.removeEventListener('mentra:assessment-generation', changed);
  }, [id]);
  const [selection, setSelection] = useState<ChatSelection>({ mode: 'STANDARD' });
  const selectionTurn = useRef<{ key: string; chat: string; turn?: string; state?: string }>(undefined);
  const [draft, setDraft] = useState('');
  const [courseReferences, setCourseReferences] = useState<CourseReference[]>([]);
  const handedOff = useRef('');
  const [materialPickerRequest, setMaterialPickerRequest] = useState(0);
  useEffect(() => { if (practice) setDraft(`Help me practice ${practice.slice(0, 200)}. Ask one question at a time.`); }, [practice]);
  const [validation, setValidation] = useState<string | null>(null);
  const [files, setFiles] = useState<StagedFile[]>([]);
  const staged = useRef<StagedFile[]>([]);
  const sending = useRef(false);
  const [uploading, setUploading] = useState(false);
  const [stopping, setStopping] = useState(false);
  const latestMessage = view.messages[view.messages.length - 1];
  const responseNoticeInChat = !validation && !view.unsent && view.turn
    && ['partial', 'failed'].includes(view.turn.response_outcome?.state ?? '')
    && view.error === chatErrorMessage(view.turn.error, view.turn.response_outcome)
    && latestMessage?.role === 'assistant' && latestMessage.sequence > view.turn.user_sequence
    && latestMessage.response_outcome?.state === view.turn.response_outcome?.state;
  const partialResponse = !validation && !view.unsent && view.turn?.response_outcome?.state === 'partial'
    && view.error === chatErrorMessage(view.turn.error, view.turn.response_outcome);
  const uploadController = useRef(new AbortController());
  useLayoutEffect(() => {
    uploadController.current = new AbortController(); setFiles([]); staged.current = []; setUploading(false); sending.current = false;
    return () => {
      uploadController.current.abort();
      staged.current.forEach(item => { if (item.preview) URL.revokeObjectURL(item.preview); });
    };
  }, [id, identity?.learner_id]);

  function attach(selected: File[]) {
    if (newChatPending || sending.current || view.busy) return;
    const isImage = (file: File) => file.type.startsWith('image/') || /\.(png|jpe?g|gif|webp)$/i.test(file.name);
    if (selected.length + staged.current.length > 4) { setValidation('Attach up to four files per message, including at most three images.'); return; }
    if (selected.filter(isImage).length + staged.current.filter(item => isImage(item.file)).length > 3) { setValidation('Attach up to three images per message.'); return; }
    if (selected.some(file => !file.size || file.size > 25 * 1024 * 1024)) { setValidation('Choose nonempty files of at most 25 MiB each.'); return; }
    staged.current = [...staged.current, ...selected.map(file => ({ id: crypto.randomUUID(), file,
      preview: isImage(file) ? URL.createObjectURL(file) : undefined }))];
    setFiles([...staged.current]); setValidation(null);
  }
  function removeStaged(identifier: string) {
    if (sending.current) return;
    const item = staged.current.find(file => file.id === identifier);
    if (item?.preview) URL.revokeObjectURL(item.preview);
    if (item?.saved) void removeChatAttachment(item.saved.id).catch(() => {});
    staged.current = staged.current.filter(file => file.id !== identifier);
    setFiles([...staged.current]);
  }
  const scroll = useChatScroll(id, view.messages, view.loading, view.busy, chatStore.hasPending(id));
  const knownMessages = useRef<{ id: string; sequence: number | null }>({ id, sequence: null });
  const [revealing, setRevealing] = useState<Set<string>>(new Set());
  // Reset before the new workspace becomes interactive, so the first keystroke
  // cannot be erased by a deferred navigation/account effect.
  useLayoutEffect(() => { handedOff.current = ''; setDraftId(crypto.randomUUID()); setDraft(''); setCourseReferences([]); setValidation(null); setSelection({ mode: 'STANDARD' }); }, [newChatKey, identity?.learner_id]);
  useLayoutEffect(() => {
    setDraft(''); setCourseReferences([]); setValidation(null); setStopping(false);
    if (conversationId) void chatStore.open(conversationId, true);
    else setSelection({ mode: 'STANDARD' });
  }, [conversationId]);
  useEffect(() => {
    if (view.loading || (view.busy && !view.turn)) return;
    const turn = view.turn;
    const key = `${id}:${turn?.id}:${turn?.attempt}:${turn?.state}`;
    if (selectionTurn.current?.key === key) return;
    const previous = selectionTurn.current;
    selectionTurn.current = { key, chat: id, turn: turn?.id, state: turn?.state };
    const completed = turn?.state === 'SUCCEEDED' && previous?.chat === id && (previous.turn !== turn.id || previous.state !== 'SUCCEEDED');
    if (turn?.state === 'RUNNING' || turn?.state === 'FAILED') {
      // Resume and retry use the saved turn scope. The draft only exposes
      // concrete material references that the learner can see and remove.
      const documentIds = turn.selection.document_ids;
      setSelection(documentIds?.length ? { mode: 'SOURCE_SPECIFIC', document_ids: documentIds,
        include_archived: turn.selection.include_archived } : { mode: 'STANDARD' });
    }
    else setSelection(!completed && selectedDocument ? { mode: 'SOURCE_SPECIFIC', document_ids: [selectedDocument] }
      : !completed && !turn && courseHandoff ? { mode: 'SOURCE_SPECIFIC', document_ids: courseHandoff.materials.map(item => item.id) }
      : { mode: 'STANDARD' });
    if (completed && selectedDocument) setParams(current => {
      const next = new URLSearchParams(current); next.delete('document'); return next;
    }, { replace: true });
  }, [id, view.loading, view.busy, view.turn?.id, view.turn?.attempt, view.turn?.state]);
  useEffect(() => {
    if (selectedDocument) setSelection({ mode: 'SOURCE_SPECIFIC', document_ids: [selectedDocument] });
  }, [selectedDocument, newChatKey]);
  useLayoutEffect(() => {
    if (!courseHandoff || handedOff.current === courseHandoff.key || view.loading) return;
    handedOff.current = courseHandoff.key;
    setDraft(previous => previous.trim() ? previous : 'Create a course roadmap using the selected Library materials.');
    setSelection({ mode: 'SOURCE_SPECIFIC', document_ids: courseHandoff.materials.map(item => item.id) });
  }, [courseHandoff, view.loading]);

  function changeSelection(value: ChatSelection) {
    setSelection(value); setValidation(null);
    if (selectedDocument) setParams(current => {
      const next = new URLSearchParams(current); next.delete('document'); return next;
    }, { replace: true });
  }

  useLayoutEffect(() => {
    if (knownMessages.current.id !== id) {
      knownMessages.current = { id, sequence: null }; setRevealing(new Set());
    }
    if (view.loading || !view.messages.length) return;
    const previous = knownMessages.current.sequence;
    const answers = previous === null || view.loading ? [] : view.messages.filter(message => message.role === 'assistant' && message.sequence > previous);
    if (!view.loading) knownMessages.current.sequence = Math.max(previous ?? 0, ...view.messages.map(message => message.sequence));
    if (answers.length) setRevealing(current => new Set([...current, ...answers.map(message => message.id)]));
  }, [id, view.messages, view.busy, view.loading]);

  const { annotations, remove, clear, restore } = useAnnotationDraft();

  async function sendMessage(prompt?: string) {
    const content = prompt ?? (draft.trim() || (files.length ? 'Please help me understand the attached files.' : '')); if ((!content && !annotations.length) || newChatPending || view.busy || sending.current || view.loading) return;
    if (selection.mode === 'SOURCE_SPECIFIC' && !selection.document_ids?.length) {
      setValidation('Choose study sources before sending, or use automatic material selection.'); return;
    }
    const signal = uploadController.current.signal;
    sending.current = true; setUploading(true); setValidation(null);
    try {
      const saved: ChatAttachment[] = [];
      for (const item of staged.current) {
        item.saved ??= await uploadChatAttachment(item.file, signal);
        if (signal.aborted) return;
        saved.push(item.saved);
      }
      if (signal.aborted) return;
      setDraft(''); scroll.anchorNextSend();
      staged.current.forEach(item => { if (item.preview) URL.revokeObjectURL(item.preview); });
      staged.current = []; setFiles([]);
      const request = chatStore.send(id, content, selection, false, saved, undefined, annotations, undefined, courseReferences);
      setCourseReferences([]);
      clear();
      if (!conversationId) navigate(`/chat/${id}`, { replace: true });
      if (await request === false) restore('/chat/' + id);
    } catch (error) {
      if (!signal.aborted) setValidation(error instanceof ApiError ? error.message : 'Could not upload this file. Your message is still staged; try again.');
    } finally {
      if (!signal.aborted) { sending.current = false; setUploading(false); }
    }
  }

  return (
    <section aria-label="Chat workspace" data-chat-size={chatFontSize} className="chat-scope relative isolate flex h-full min-h-0 min-w-0 flex-col overflow-hidden">
      {!conversationId && !view.messages.length && !view.busy && !view.loading && (!courseMode || !courseChatStarted) && <div aria-label="Chat mode" role="group"
        className="z-10 mx-auto mt-3 flex shrink-0 items-center gap-1 rounded-control bg-surface p-1">
        {([{ value: 'chat', label: 'Chat', icon: MessageSquare }, { value: 'course', label: 'Course', icon: BookOpen }] as const).map(({ value, label, icon: Icon }) => {
          const selected = courseMode === (value === 'course');
          return <button key={value} type="button" aria-pressed={selected}
            className={buttonStyles({ variant: 'ghost', size: 'sm', className: selected ? 'bg-active text-heading' : 'text-muted' })}
            onClick={() => {
              if (selected) return;
              setCourseChatStarted(false);
              if (value === 'course') enterCourseMode();
              setParams(current => {
                const next = new URLSearchParams(current);
                if (value === 'course') next.set('mode', 'course');
                else { next.delete('mode'); next.delete('course'); }
                return next;
              });
            }}><Icon size={15} aria-hidden="true" /> {label}</button>;
        })}
      </div>}
      {courseMode ? <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <Suspense fallback={<Skeleton variant="chat" />}>
          <CourseModeLanding selected={selectedCourse} onStarted={() => setCourseChatStarted(true)} />
        </Suspense>
      </div> : <>
      {conversationId && matchedMessage && <Suspense fallback={null}><SavedChatExchange key={`${identity?.learner_id}:${conversationId}:${matchedMessage}`} conversation={conversationId} message={matchedMessage} onClose={closeExchange} /></Suspense>}
      {view.loading && !view.messages.length ? (
        <div className="min-h-0 flex-1 overflow-hidden"><Skeleton variant="chat" /></div>
      ) : view.messages.length === 0 ? <div className="relative min-h-0 flex-1 overflow-y-auto overscroll-contain"><ChatEmptyState disabled={newChatPending || view.busy || uploading || !!draft.trim() || !!files.length || !!annotations.length || !!selection.document_ids?.length} onChooseSuggestion={prompt => {
        if (prompt === 'study-material') { setMaterialPickerRequest(value => value + 1); return; }
        void sendMessage(prompt);
      }} /></div> : (
        <div aria-label="Conversation" className="min-h-0 flex-1 overflow-y-auto overscroll-contain [overflow-anchor:none] px-4 pb-4 pt-16 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent sm:px-6 lg:pt-8"
          ref={scroll.container} role="log" aria-live="polite" tabIndex={0}
          onWheel={scroll.noteUserScroll}
          onTouchMove={scroll.noteUserScroll}
          onPointerDown={event => { if (event.target === event.currentTarget) scroll.noteUserScroll(); }}
          onKeyDown={event => { if (['ArrowUp','ArrowDown','PageUp','PageDown','Home','End','Tab',' '].includes(event.key)) scroll.noteUserScroll(); }}
          onScroll={scroll.onScroll}>
          <div className="mx-auto flex min-h-full w-full max-w-[60rem] flex-col">
            <div className="flex flex-col gap-8">
            {view.before !== null && <button type="button" disabled={view.loading} className={buttonStyles({ variant: 'secondary', size: 'sm', className: 'self-center' })}
              onClick={() => { const done = scroll.preparePrepend(); void chatStore.older(id).finally(done); }}>
              {view.loading ? <Spinner className="h-4 w-4" /> : 'Load earlier messages'}
            </button>}
            {scroll.groups.map((group, index) => <div key={group.key} data-user-sequence={group.userSequence}
              data-latest-turn={scroll.anchor !== null && group.userSequence === scroll.anchor || undefined} ref={scroll.anchor !== null && group.userSequence === scroll.anchor ? scroll.latest : undefined}
              className={`flex flex-col gap-7 sm:gap-9 ${scroll.anchor !== null && group.userSequence === scroll.anchor ? 'min-h-[var(--latest-turn-height,0px)]' : ''}`}>
              {group.messages.map(message => <ChatMessage key={message.id} message={message} reveal={revealing.has(message.id)} showContextualAction={message.id === view.messages[view.messages.length - 1]?.id} />)}
              {view.busy && index === scroll.groups.length - 1 && <ChatActivity conversationId={id} turnId={view.turn?.id} attempt={view.turn?.attempt} responseSequence={view.turn ? view.turn.user_sequence+1 : undefined} stopping={stopping} />}
            </div>)}
            {view.olderWindow && <button type="button" className={buttonStyles({ variant: 'secondary', size: 'sm', className: 'self-center' })}
              onClick={() => { scroll.showLatest(); void chatStore.open(id, true); }}>Back to latest messages</button>}
            </div>
            <p data-chat-footer className="mt-auto shrink-0 pt-6 text-center text-[10px] leading-4 text-subtle" aria-label="Chat disclaimer">Mentra can make mistakes. Check important information.</p>
          </div>
        </div>
      )}
      <SourceSelection scope={scroll.container} />
      <div className="chat-composer-region relative shrink-0 px-4 pb-4 pt-2 sm:px-6 sm:pb-5">
        {scroll.showScrollToBottom && <div className="pointer-events-none absolute inset-x-0 -top-11 z-20 flex justify-center"><IconButton type="button" aria-label="Scroll to bottom" title="Scroll to bottom" className="pointer-events-auto rounded-full border border-border-strong bg-surface text-muted shadow-sm hover:bg-hover hover:text-heading" onClick={() => {
          if (view.olderWindow) { scroll.showLatest(); void chatStore.open(id, true); }
          else scroll.scrollToBottom();
        }}><ArrowDown size={16} aria-hidden="true" /></IconButton></div>}
        <div className="mx-auto w-full max-w-[52rem]">
          {!responseNoticeInChat && (validation || view.error || view.unsent) && <div className={`mb-3 rounded-xl border px-3.5 py-2.5 text-sm ${partialResponse ? 'border-warning/20 bg-warning/[0.06] text-warning' : 'border-danger/20 bg-danger/[0.06] text-danger'}`} role={partialResponse ? 'status' : 'alert'}>
            <p>{validation || view.error || 'Your question was not sent.'}</p>
            {view.unsent && <button type="button" className={buttonStyles({ variant: 'secondary', size: 'sm', className: 'mr-2 mt-2' })} onClick={() => { setDraft(view.unsent!); chatStore.clearUnsent(id); }}>Restore question</button>}
            {!view.turn && view.error && <button type="button" className={buttonStyles({ variant: 'secondary', size: 'sm', className: 'mr-2 mt-2' })} onClick={() => void chatStore.open(id, true)}>Check saved conversation</button>}
          </div>}
          <ChatComposer onResize={scroll.onComposerResize} key={`${identity?.learner_id}-${id}`} materialPickerRequest={materialPickerRequest} selection={selection} onSelectionBlocked={setValidation} onSelectionChange={changeSelection} isThinking={newChatPending || view.busy || view.loading || uploading} canStop={!newChatPending && !!(view.turn?.can_stop ?? (view.busy && view.turn?.state === 'RUNNING'))} canResume={!!view.turn?.can_resume && (!view.turn.resume_until || Date.parse(view.turn.resume_until) > Date.now())} onResume={() => void chatStore.resumeResponse(id)} canRetry={(view.turn?.can_retry ?? (view.turn?.state === 'FAILED' && view.turn.error !== 'Response stopped.')) || !!view.error && chatStore.hasPending(id)} retryPartial={view.turn?.response_outcome?.state === 'partial'} onRetry={() => void chatStore.send(id, '', selection, true)} stopping={stopping} onStop={() => { setStopping(true); void chatStore.stopResponse(id).finally(() => setStopping(false)); }} onChange={setDraft} onSubmit={() => void sendMessage()} value={draft} onFiles={attach} hasAttachments={!!files.length || !!annotations.length}
            courseReferences={courseReferences} onCourseReferencesChange={setCourseReferences}
            attachments={<>
              <SourceAnnotationChips annotations={annotations} remove={remove} disabled={uploading} />
              {!!files.length && <ul className="flex max-h-32 items-start gap-2 overflow-y-auto px-2.5 pb-2 pt-1" aria-label="Attached files">{files.map(item => <li key={item.id} className="staged-file relative min-h-6 min-w-6 shrink-0 overflow-hidden rounded-lg border border-border bg-background text-xs text-muted" title={item.file.name}>
                {item.preview ? <img src={item.preview} alt={`Preview of ${item.file.name}`} className="block h-auto max-h-24 w-auto max-w-32" />
                  : <div className="flex h-16 w-32 items-center gap-2 px-2.5 pr-7"><FileText className="h-5 w-5 shrink-0" aria-hidden="true" /><span className="line-clamp-2 break-all">{item.file.name}</span></div>}
                <IconButton disabled={uploading} className="attachment-remove absolute right-0 top-0 h-6 min-h-6 w-6 rounded-full p-0 text-foreground" aria-label={`Remove ${item.file.name}`} onClick={() => removeStaged(item.id)}><X size={12} aria-hidden="true" /></IconButton>
              </li>)}</ul>}
            </>} />
        </div>
      </div>
      </>}
    </section>
  );
}
