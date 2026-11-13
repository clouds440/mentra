import type { ChatMessageData } from './chat';
import type { ChatSelection } from './rag';

export interface Conversation {
  archived_at?: string | null; pinned_at?: string | null;
  pending_action?: ChatAction | null; pending_action_id?: string | null;
  id: string; title: string; revision: number; message_count: number;
  selection: ChatSelection; created_at: string; updated_at: string; deleted_at: string | null;
}
export type ChatAction = 'archive' | 'unarchive' | 'delete';
export interface BulkChatRequest { client_request_id: string; action: ChatAction; items: { conversation_id: string; expected_revision: number }[] }
export interface ChatManagementJob {
  id: string; action: ChatAction; items: BulkChatRequest['items']; completed_ids: string[];
  failed_items: { conversation_id: string; error: string }[]; state: 'queued' | 'running' | 'completed';
}
export interface ChatManagementOutbox { request: BulkChatRequest; accepted: boolean; finished?: string[] }
export interface StoredMessage extends ChatMessageData {
  conversation_id: string; sequence: number; created_at: string;
}
export interface PendingTurn {
  challenge_action?: ChallengeAction;
  course_references?: string[];
  source_annotations?: import('./sourceAnnotations').SourceAnnotation[];
  timezone?: string;
  interaction_response?: import('./interactions').InteractionResponse;
  conversation_id: string; client_turn_id: string; expected_revision: number;
  content: string; retrieval: ChatSelection; retry?: boolean;
  attachment_ids?: string[];
}
export interface ChallengeAction { source_kind:'draft'|'assessment'; source_id:string; expected_revision:number; direction:'easier'|'harder' }
export interface Turn {
  response_outcome?: import('./chat').ResponseOutcome;
  control_action?: import('./chat').ResponseOutcome['control_action'];
  can_resume?: boolean; can_retry?: boolean; can_stop?: boolean; resume_until?: string | null;
  attempt: number;
  id: string; state: 'RUNNING' | 'SUCCEEDED' | 'FAILED'; error: string | null;
  selection: ChatSelection; user_sequence: number;
  attachment_ids?: string[];
}
export interface MessagePage {
  continued_turn_id?: string;
  conversation: Conversation; items: StoredMessage[]; has_more: boolean; next_cursor: number | null;
  turn?: Turn | null;
  incremental?: boolean;
}
export interface SyncPage {
  reset: boolean; cursor: number; has_more: boolean;
  conversations: Conversation[]; deleted_ids: string[]; active?: MessagePage; list_cursor?: string | null;
}
export interface ChatSearchHit {
  archived_at?: string | null;
  conversation_id: string; title: string; matched_message_id: string; sequence: number;
  role: 'user' | 'assistant'; snippet: string; created_at: string; matched_in: 'message' | 'title';
}
export interface ChatSearchPage { items: ChatSearchHit[]; next_offset: number | null; truncated: boolean }
export interface SavedExchange {
  conversation_id: string; title: string; matched_message_id: string;
  messages: { id: string; role: 'user' | 'assistant'; content: string; created_at: string; source_annotations?: import('./sourceAnnotations').SourceAnnotation[] }[];
}
