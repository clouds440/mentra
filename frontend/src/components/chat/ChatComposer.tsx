import { ArrowUp, Play, Pause, RotateCcw, Paperclip, Mic, Square, LoaderCircle, BookOpenText, Camera, Plus } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { ClipboardEvent, KeyboardEvent, ReactNode } from 'react';
import { SourceSelector, type CourseReference, type SourcePickerHandle } from './SourceSelector';
import type { ChatSelection } from '../../types/rag';
import { Button, IconButton, Textarea } from '../ui';
import { ActionMenu } from '../ui/ActionMenu';
import { ComposerCamera } from './ComposerCamera';
import { useVoiceInput } from './useVoiceInput';
import { VoiceInput } from './VoiceInput';
import { useAssessmentEvaluation } from '../../stores/assessmentSession';

const mobileComposer = '(max-width: 639px)';
function subscribeToComposerWidth(callback: () => void) {
  const query = matchMedia(mobileComposer);
  query.addEventListener('change', callback);
  return () => query.removeEventListener('change', callback);
}

interface ChatComposerProps {
  materialPickerRequest?: number;
  selection: ChatSelection;
  onSelectionChange: (value: ChatSelection) => void;
  onSelectionBlocked: (message: string) => void;
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  isThinking: boolean;
  canStop?: boolean;
  stopping?: boolean;
  onStop?: () => void;
  canResume?: boolean;
  onResume?: () => void;
  canRetry?: boolean;
  retryPartial?: boolean;
  onRetry?: () => void;
  onFiles: (files: File[]) => void;
  hasAttachments?: boolean;
  onResize?: () => void;
  attachments?: ReactNode;
  courseReferences?: CourseReference[];
  onCourseReferencesChange?: (references: CourseReference[]) => void;
  courseMode?: boolean;
}

export function ChatComposer({
  selection,
  onSelectionChange,
  onSelectionBlocked,
  value,
  onChange,
  onSubmit,
  isThinking,
  canStop, stopping, onStop, canResume, onResume, canRetry, onRetry, retryPartial,
  onFiles,
  hasAttachments,
  attachments,
  materialPickerRequest,
  onResize,
  courseReferences, onCourseReferencesChange,
  courseMode = false,
}: ChatComposerProps) {
  const compact = useSyncExternalStore(subscribeToComposerWidth, () => matchMedia(mobileComposer).matches);
  const evaluation = useAssessmentEvaluation();
  const pause = !!canStop && (isThinking || (!value.trim() && !hasAttachments));
  const resume = !!canResume && !value.trim() && !hasAttachments && !isThinking;
  const retry = !!canRetry && !value.trim() && !hasAttachments && !isThinking;
  const submit = () => {
    if (pause) return onStop?.();
    if (resume) return onResume?.();
    if (retry) return onRetry?.();
    const issue = pickerRef.current?.selectionIssue();
    if (issue) return onSelectionBlocked(issue);
    onSubmit();
  };
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const composerRef = useRef<HTMLFormElement>(null);
  const measureRef = useRef<HTMLTextAreaElement | null>(null);
  const [picker, setPicker] = useState<'mention' | 'browse' | null>(null);
  const pickerOpen = !!picker && !isThinking;
  const menuId = useId();
  const menuAnchor = useRef<HTMLButtonElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [cameraOpen, setCameraOpen] = useState(false);
  const previousPickerRequest = useRef(materialPickerRequest);
  useEffect(() => {
    if (previousPickerRequest.current !== materialPickerRequest) {
      previousPickerRequest.current = materialPickerRequest;
      openPicker();
    }
  }, [materialPickerRequest]);
  const [query, setQuery] = useState('');
  const [activeOptionId, setActiveOptionId] = useState<string>();
  const pickerRef = useRef<SourcePickerHandle>(null);
  const dismissedMention = useRef<number | null>(null);
  const mentionRef = useRef<{ start: number; end: number } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const voice = useVoiceInput(text => {
    onChange(value + (value && !/\s$/.test(value) ? ' ' : '') + text);
    requestAnimationFrame(() => textareaRef.current?.focus());
  }, isThinking);
  const menuVisible = menuOpen && !isThinking && !voice.busy;

  function resizeTextarea() {
    const textarea = textareaRef.current;
    if (!textarea || textarea.hidden) return;
    // Never collapse the visible textarea: its temporary height change clamps
    // the sibling chat's scrollTop even if its final height is unchanged.
    let measure = measureRef.current;
    if (!measure) {
      measure = textarea.cloneNode() as HTMLTextAreaElement;
      measure.removeAttribute('id'); measure.removeAttribute('name');
      for (const attr of [...measure.attributes]) if (attr.name.startsWith('aria-') || attr.name === 'placeholder' || attr.name === 'autofocus') measure.removeAttribute(attr.name);
      measure.setAttribute('aria-hidden', 'true'); measure.tabIndex = -1;
      measure.disabled = true; measure.hidden = false;
      Object.assign(measure.style, { position: 'fixed', top: '0', left: '0', visibility: 'hidden', pointerEvents: 'none', height: '0px', minHeight: '0px', maxHeight: 'none' });
      textarea.parentElement!.appendChild(measure); measureRef.current = measure;
    }
    measure.style.width = `${textarea.getBoundingClientRect().width}px`; measure.value = textarea.value;
    const previous = textarea.getBoundingClientRect().height;
    textarea.style.height = `${Math.min(measure.scrollHeight, 192)}px`;
    if (textarea.getBoundingClientRect().height !== previous) onResize?.();
  }
  useLayoutEffect(() => { resizeTextarea(); }, [value]);
  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    const resize = resizeTextarea;
    resize();
    let width = textarea.clientWidth;
    const observer = new ResizeObserver(() => {
      if (textarea.clientWidth === width) return;
      width = textarea.clientWidth;
      resize();
    });
    observer.observe(textarea);
    return () => { observer.disconnect(); measureRef.current?.remove(); measureRef.current = null; };
  }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (pickerRef.current?.handleKeyDown(event)) return;
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!voice.busy) submit();
    }
  }

  function handlePaste(event: ClipboardEvent<HTMLFormElement>) {
    // Files and items describe the same clipboard payload; use one collection
    // so screenshots aren't staged twice. Text-only paste remains native.
    const files = Array.from(event.clipboardData.files);
    if (!files.length) for (const item of Array.from(event.clipboardData.items)) {
      if (item.kind !== 'file') continue;
      const file = item.getAsFile();
      if (file) files.push(file);
    }
    if (!files.length) return;
    event.preventDefault();
    if (isThinking) return;
    onFiles(files);
    requestAnimationFrame(() => textareaRef.current?.focus());
  }

  function updateMention(text: string, cursor: number) {
    const match = /(?:^|\s)@([^@\n]*)$/.exec(text.slice(0, cursor));
    if (!match) {
      mentionRef.current = null; dismissedMention.current = null;
      setPicker(null); setQuery(''); return;
    }
    const start = cursor - match[1].length - 1;
    mentionRef.current = { start, end: cursor };
    setQuery(match[1]);
    setPicker(dismissedMention.current !== start ? 'mention' : null);
  }

  function closePicker(restoreFocus = false) {
    dismissedMention.current = mentionRef.current?.start ?? null;
    setPicker(null);
    if (restoreFocus) (picker === 'browse' ? menuAnchor.current : textareaRef.current)?.focus({ preventScroll: true });
  }
  function openPicker() {
    mentionRef.current = null;
    setQuery(''); setPicker('browse');
  }

  return (
    <>
    <form
      ref={composerRef}
      aria-label="Message Mentra"
      className="chat-composer chat-prose rounded-panel border border-border-strong bg-card p-1.5 shadow-panel"
      onPaste={handlePaste}
      onSubmit={(event) => {
        event.preventDefault();
        if (!voice.busy) submit();
      }}
    >
      <SourceSelector ref={pickerRef} selection={selection} onChange={onSelectionChange} disabled={isThinking}
        coursesOnly={courseMode}
        courseReferences={courseReferences} onCourseReferencesChange={onCourseReferencesChange}
        anchor={composerRef} picker={picker} query={query} onQueryChange={setQuery} onActiveOptionChange={setActiveOptionId} onClose={closePicker}
        onPick={() => {
          const mention = mentionRef.current;
          if (mention) onChange(value.slice(0, mention.start) + value.slice(mention.end));
          mentionRef.current = null; dismissedMention.current = null; setPicker(null); setQuery('');
          requestAnimationFrame(() => {
            textareaRef.current?.focus();
            if (mention) textareaRef.current?.setSelectionRange(mention.start, mention.start);
          });
        }} />
      {attachments}
      {(evaluation.evaluating > 0 || evaluation.submitting > 0) && <div role="status" aria-label="Quiz evaluation" aria-live="polite" className="flex items-center gap-2 px-2.5 py-2 text-xs text-muted">
        <LoaderCircle size={15} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
        <span>{evaluation.evaluating > 0 ? 'Evaluating quiz answers…' : 'Submitting quiz answers…'}</span>
      </div>}
      <div className={`composer-entry ${voice.busy ? 'composer-voice-active' : ''}`}>
      <Textarea
        dir="auto"
        hidden={voice.busy}
        aria-label={courseMode ? 'Ask Mentra about this lesson' : 'Ask Mentra anything'}
        aria-haspopup="listbox"
        aria-controls={pickerOpen ? 'study-material-results' : undefined}
        aria-activedescendant={pickerOpen ? activeOptionId : undefined}
        aria-autocomplete="list"
        className="max-h-[min(12rem,30dvh)] min-h-11 resize-none overflow-y-auto border-0 bg-transparent px-2.5 py-2 text-base leading-6 placeholder:text-subtle sm:text-sm focus-visible:border-0 focus-visible:ring-0 disabled:opacity-60"
        disabled={isThinking}
        onChange={(event) => {
          const text = event.currentTarget.value;
          const cursor = event.currentTarget.selectionStart;
          onChange(text);
          updateMention(text, cursor);
        }}
        onSelect={event => { if (picker !== 'browse') updateMention(event.currentTarget.value, event.currentTarget.selectionStart); }}
        onKeyDown={handleKeyDown}
        placeholder={courseMode ? 'Ask about this lesson… Type @ to reference a course'
          : compact ? 'Ask Mentra anything…' : 'Ask Mentra anything… Type @ to reference a course or material'}
        ref={textareaRef}
        rows={1}
        value={value}
      />
      <div className="composer-voice"><VoiceInput voice={voice} /></div>
      <div className="composer-toolbar flex items-center justify-between px-1 pb-0.5 pt-0">
        <input ref={fileRef} type="file" multiple className="hidden" aria-label="Upload chat files" disabled={isThinking}
          onChange={event => { onFiles(Array.from(event.target.files ?? [])); event.target.value = ''; requestAnimationFrame(() => textareaRef.current?.focus()); }} />
        <IconButton ref={menuAnchor} aria-label="Add to message" title="Add to message" aria-haspopup="menu"
          aria-expanded={menuVisible} aria-controls={menuVisible ? menuId : undefined}
          className="composer-attach composer-control text-muted" disabled={isThinking || voice.busy}
          onClick={() => { closePicker(); setMenuOpen(value => !value); }}>
          <Plus size={17} aria-hidden="true" className={menuVisible ? 'rotate-45 motion-safe:transition-transform motion-safe:duration-150' : 'motion-safe:transition-transform motion-safe:duration-150'} />
        </IconButton>
        <ActionMenu anchor={menuAnchor} open={menuVisible} onClose={() => setMenuOpen(false)}
          id={menuId} label="Add to message" placement="above" className="composer-add-menu" items={[
            { id: 'files', label: 'Attach files', icon: Paperclip, onSelect: () => fileRef.current?.click() },
            { id: 'material', label: courseMode ? 'Reference a course' : 'Reference material', icon: BookOpenText, onSelect: openPicker },
            { id: 'camera', label: 'Camera', icon: Camera, onSelect: () => setCameraOpen(true) },
          ]} />
        <div className="composer-actions flex items-center gap-3">
          <span className="hidden text-[11px] text-subtle sm:inline">
            Enter to send · Shift + Enter for a new line
          </span>
          <Button
            aria-label={voice.phase === 'recording' ? 'Stop recording' : 'Record voice message'}
            title={voice.phase === 'recording' ? 'Stop recording' : 'Record voice message'}
            className="composer-mic composer-control"
            disabled={isThinking || voice.phase === 'permission' || voice.phase === 'processing'}
            size="sm" variant="ghost" type="button"
            onClick={() => voice.phase === 'recording' ? voice.stop() : void voice.start()}
          >
            {voice.phase === 'recording' ? <Square size={17} aria-hidden="true" />
              : voice.phase === 'processing' || voice.phase === 'permission' ? <LoaderCircle size={17} className="animate-spin" aria-hidden="true" />
              : <Mic size={17} aria-hidden="true" />}
          </Button>
          <Button
            data-response-action={pause ? 'pause' : resume ? 'resume' : retry ? 'retry' : 'send'}
            aria-label={pause ? 'Pause response' : resume ? 'Resume response' : retry ? 'Retry response' : 'Send message'}
            title={pause ? 'Pause this response' : resume ? 'Resume paused response' : retry ? retryPartial ? 'Finish the missing part' : 'Retry the failed step' : 'Send message'}
            className={`composer-send composer-control ${pause || retry && retryPartial ? 'bg-warning/15 text-warning hover:bg-warning/25' : resume ? 'bg-success/15 text-success hover:bg-success/25' : retry ? 'bg-danger/15 text-danger hover:bg-danger/25' : ''}`}
            disabled={pause ? stopping : (!resume && !retry && !value.trim() && !hasAttachments) || isThinking || voice.busy}
            size="sm"
            type={pause ? 'button' : 'submit'}
            onClick={pause ? onStop : undefined}
          >
            {pause ? <Pause aria-hidden="true" size={16} fill="currentColor" /> : resume ? <Play aria-hidden="true" size={16} fill="currentColor" /> : retry ? <RotateCcw aria-hidden="true" size={17} /> : <ArrowUp strokeLinecap="round" aria-hidden="true" size={17} strokeWidth={2.2} />}
          </Button>
        </div>
      </div>
      </div>
    </form>
    {cameraOpen && <ComposerCamera onClose={() => setCameraOpen(false)} onPhoto={file => {
      onFiles([file]); setCameraOpen(false);
      requestAnimationFrame(() => textareaRef.current?.focus({ preventScroll: true }));
    }} />}
    </>
  );
}
