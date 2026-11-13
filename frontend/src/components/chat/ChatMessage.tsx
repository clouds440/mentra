import { buttonStyles } from '../ui/Button';
import { Skeleton } from '../ui/Skeleton';
import { SourceAnnotationChips } from '../workspace/SourceAnnotations';
import { MarkdownContent } from '../content/MarkdownContent';
import { MentraLogo } from '../brand/MentraLogo';
import type { ChatMessageData } from '../../types/chat';
import type { InteractionCardData } from '../../types/interactions';
import { memo, useMemo, lazy, Suspense, type ReactNode } from 'react';
import { SourceMarkdownLink } from '../webSearch/SourceLink';
import { ChatAttachmentCard } from './ChatAttachmentCard';
import { EventProposalCard } from '../events/EventProposalCard';
import { ChoiceCard } from './ChoiceCard';
import { ConversationalQuestionnaire } from './ConversationalQuestionnaire';
import { Link } from 'react-router';
import { WebCitation } from '../webSearch/WebCitation';
import { CopyResponse } from './CopyResponse';
import { ChatSourceButtons, useSourceTabs } from './ChatSources';
import { ContextualActions } from './ContextualActions';
import { assessmentViewKey } from '../assessments/assessmentDelivery';

const ChatAssessmentCard = lazy(() => import('../assessments/ChatAssessmentCard').then(module => ({ default: module.ChatAssessmentCard })));
const AssessmentGenerationCard = lazy(() => import('../assessments/AssessmentGenerationCard').then(module => ({ default: module.AssessmentGenerationCard })));

interface MarkdownNode { type: string; value?: string; url?: string; children?: MarkdownNode[]; position?: { start: { offset?: number }; end: { offset?: number } } }
function citationPlugin(tokens: string[], content: string) {
  return () => (tree: MarkdownNode) => {
    function visit(node: MarkdownNode) {
      if (['code', 'inlineCode', 'link'].includes(node.type) || !node.children) return;
      node.children = node.children.flatMap(child => {
        if (child.type !== 'text' || !child.value) { visit(child); return [child]; }
        const parts: MarkdownNode[] = []; let start = 0;
        const raw = content.slice(child.position?.start.offset ?? 0, child.position?.end.offset ?? 0);
        const originals = [...raw.matchAll(/\[\[([SHMW]\d+)\]\]/g)];
        let occurrence = 0;
        for (const match of child.value.matchAll(/\[\[([SHMW]\d+)\]\]/g)) {
          const original = originals[occurrence++];
          const before = original ? raw.slice(0, original.index) : '';
          const slashCount = /\\+$/.exec(before)?.[0].length ?? 0;
          if (!original || slashCount % 2 === 1) continue;
          if (!tokens.includes(match[1])) continue;
          const index = match.index ?? 0;
          parts.push({ type: 'text', value: child.value.slice(start, index) }, { type: 'link', url: `#mentra-source-${match[1]}`, children: [{ type: 'text', value: `[${match[1]}]` }] });
          start = index + match[0].length;
        }
        parts.push({ type: 'text', value: child.value.slice(start) }); return parts;
      });
    }
    visit(tree);
  };
}

interface ChatMessageProps {
  message: ChatMessageData;
  reveal?: boolean;
  showContextualAction?: boolean;
}

export const ChatMessage = memo(function ChatMessage({ message, reveal = false, showContextualAction = false }: ChatMessageProps) {
  const { openSource, openReference } = useSourceTabs();
  const isAssistant = message.role === 'assistant';
  const inputCards = message.interactions?.filter((card): card is Exclude<InteractionCardData, { kind: 'value_bars' }> => card.kind !== 'value_bars' && ['single_choice', 'multiple_choice', 'text_input', 'form', 'questionnaire'].includes(card.kind)) ?? [];
  const grouped = inputCards.length > 1 || inputCards.some(card => card.kind === 'questionnaire');
  const citations = useMemo(() => citationPlugin([...(message.citations ?? []), ...(message.web_citations ?? []), ...(message.history_references ?? []).map(item => item.token), ...(message.memory_references ?? []).map(item => item.token)], message.content), [message.content, message.citations, message.web_citations, message.history_references, message.memory_references]);
  const hasReferences = !!(message.citations?.length || message.web_citations?.length || message.history_references?.length || message.memory_references?.length);
  const markdownPlugins = useMemo(() => hasReferences ? [citations] : [], [hasReferences, citations]);
  // Keep the renderer identity stable so opening the dialog retains its trigger
  // node and native dialog focus restoration works for keyboard users.
  const markdownComponents = useMemo(() => ({ a: ({ href, children }: { href?: string; children?: ReactNode }) => {
    const token = href?.startsWith('#mentra-source-') ? href.slice('#mentra-source-'.length) : undefined;
    const found = message.sources?.find(s => s.token === token && message.citations?.includes(s.token));
    const history = [...(message.history_references ?? []), ...(message.memory_references ?? [])].find(item => item.token === token);
    const web = message.web_sources?.find(item => item.token === token && message.web_citations?.includes(item.token));
    if (web) return <WebCitation source={web}>{children}</WebCitation>;
    if (history) return <button className="text-accent underline" onClick={() => openReference(history)} aria-label={`Open ${history.token.startsWith('H') ? 'history' : 'memory'} reference ${history.token}`}>{children}</button>;
    return found ? <button className="text-accent underline" onClick={() => openSource(found)} aria-label={`Open cited source ${found.title}`}>{children}</button> : <SourceMarkdownLink href={href}>{children}</SourceMarkdownLink>;
  } }), [message.sources, message.citations, message.web_sources, message.web_citations, message.history_references, message.memory_references, openSource, openReference]);

  return (
    <article
      data-message-id={message.id}
      aria-label={isAssistant ? 'Mentra response' : 'Your message'}
      className={isAssistant ? `flex flex-col gap-2 sm:flex-row sm:gap-3.5${reveal && !message.assessment_cards?.length && !message.interactions?.length ? ' chat-response-reveal' : ''}` : 'flex justify-end'}
    >
      {isAssistant && (
        <div
          aria-hidden="true"
          className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center"
        >
          <MentraLogo className="h-6 w-6" />
        </div>
      )}
      <div
        className={
          isAssistant
            ? 'chat-prose min-w-0 max-w-full flex-1 text-body'
              : 'chat-prose flex min-w-0 max-w-[94%] flex-col items-end gap-2 text-foreground sm:max-w-[88%]'
        }
      >
        {isAssistant ? (
          <div className="markdown-content">
            <div data-chat-excerpt="Mentra response"><MarkdownContent content={message.content} plugins={markdownPlugins} linkComponent={markdownComponents.a} /></div>
            {['partial','failed'].includes(message.response_outcome?.state ?? '') && <p role="status" className={`mt-3 text-sm ${message.response_outcome?.state === 'partial' ? 'text-warning' : 'text-danger'}`}>{message.response_outcome?.state === 'partial' ? 'This response is partly complete. Completed results are saved.' : 'This response failed.'} {message.response_outcome?.retryable ? 'You can retry the unfinished step.' : 'See the response or card for what to do next.'}</p>}
            {message.conversation_id && grouped && <ConversationalQuestionnaire cards={inputCards} messageId={message.id} conversationId={message.conversation_id} />}
            {message.conversation_id && message.interactions?.filter(card => !grouped || !inputCards.some(input => input.id === card.id)).map(card => <ChoiceCard key={card.id} card={card} messageId={message.id} conversationId={message.conversation_id!} />)}
            {!!message.event_proposals?.length && <div className="chat-domain-card">{message.event_proposals.map(proposal => <EventProposalCard key={proposal.id} initial={proposal} />)}</div>}
            {!!message.assessment_cards?.length && <div className="chat-domain-card"><Suspense fallback={<Skeleton variant="card" />}>{message.assessment_cards.map(card => 'generation_job_id' in card ? <AssessmentGenerationCard key={card.id} id={card.generation_job_id} title={card.title} viewId={assessmentViewKey(message.conversation_id??'',message.sequence??message.id,card.generation_job_id)} /> : <ChatAssessmentCard key={card.attempt_id ?? card.id ?? card.assessment_id} initial={card} viewId={assessmentViewKey(message.conversation_id??'',message.sequence??message.id,card.id??card.assessment_id??card.assessment.id)} />)}</Suspense></div>}
            {message.course_drafts?.map(draft => <Link key={draft.id} to={`/progress?tab=courses&courseDraft=${encodeURIComponent(draft.id)}`} className={buttonStyles({ variant: 'secondary', size: 'sm' })}>View course draft</Link>)}
            {!!message.event_references?.length && <div className="mt-3 flex flex-wrap gap-3">{message.event_references.map(event => <Link key={event.id} className={buttonStyles({ variant: 'secondary', size: 'sm', className: 'max-w-full text-left' })} to={`/progress?tab=events&event=${event.id}`}>{event.title}</Link>)}</div>}
            <ChatSourceButtons message={message} />
            {!!message.content.trim() && <CopyResponse content={message.content} />}
            {showContextualAction && message.conversation_id && <ContextualActions message={message} conversationId={message.conversation_id} />}
          </div>
        ) : (
          <>{message.conversation_id && !!message.attachments?.length && <div className="flex max-w-full flex-wrap justify-end gap-3">{message.attachments.map(file => <ChatAttachmentCard key={file.id} file={file} conversationId={message.conversation_id!} />)}</div>}
          <SourceAnnotationChips annotations={message.source_annotations} />
          {!!message.course_references?.length && <div className="flex max-w-full flex-wrap justify-end gap-1" aria-label="Referenced courses">
            {message.course_references.map(course => <Link key={course.id} to={`/progress?tab=courses&course=${encodeURIComponent(course.id)}`}
              className={buttonStyles({ variant: 'ghost', size: 'sm', className: 'max-w-full' })}><span dir="auto" className="truncate">{course.title}</span></Link>)}
          </div>}
          {!!message.content.trim() && <><div data-chat-excerpt="Your message" className="max-w-full rounded-2xl border border-border bg-message px-4 py-3"><MarkdownContent content={message.content} /></div><CopyResponse content={message.content} subject="message" /></>}</>
        )}
      </div>
    </article>
  );
});
ChatMessage.displayName = 'ChatMessage';

interface ThinkingIndicatorProps {
  label?: string;
}

export function ThinkingIndicator({ label = '' }: ThinkingIndicatorProps) {
  return (
    <div role="status" aria-live="polite" className="flex items-center gap-3.5 text-sm text-subtle">
      <span className="grid h-7 w-7 place-items-center">
        <MentraLogo working className="h-6 w-6" />
      </span>
      <span className="flex items-center gap-2">
        <span className="activity-label">{label}</span>
        <span aria-hidden="true" className="flex gap-1">
          <i className="h-1 w-1 motion-safe:animate-pulse rounded-full bg-subtle" />
          <i className="h-1 w-1 motion-safe:animate-pulse rounded-full bg-subtle [animation-delay:150ms]" />
          <i className="h-1 w-1 motion-safe:animate-pulse rounded-full bg-subtle [animation-delay:300ms]" />
        </span>
      </span>
    </div>
  );
}
