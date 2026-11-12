import { apiRequest } from './api';
import type { LearningSignal } from '../types/learning';

export const learningSignals=(signal:AbortSignal,context='',query='',offset=0)=>{
  const params=new URLSearchParams({status:'all',query,offset:String(offset),limit:'20'});if(context)params.set('context_id',context);
  return apiRequest<{items:LearningSignal[];next_offset:number|null}>(`/api/v1/learning/signals?${params}`,{signal,cache:'no-store'});
};
export const withdrawLearningSignal=(id:string,signal:AbortSignal)=>apiRequest<void>(`/api/v1/learning/signals/${id}`,{method:'DELETE',signal});
export const failedSignalCaptures=(signal:AbortSignal)=>apiRequest<{items:{turn_id:string;conversation_id:string;title:string;disposition:string|null}[]}>('/api/v1/learning/signal-captures',{signal,cache:'no-store'});
export const retrySignalCapture=(turn:string,signal:AbortSignal)=>apiRequest(`/api/v1/learning/signal-captures/${turn}/retry`,{method:'POST',signal});
export const reviewLearningSignal=(item:LearningSignal,context:string,target:{concept_id:string}|{new_label:string},signal:AbortSignal)=>apiRequest(`/api/v1/learning/signals/${item.id}/review`,{method:'POST',signal,body:JSON.stringify({context_id:context,...target,source_revision:item.source_revision})});
import type { ProgressExplanation } from '../types/learning';
import type { LearningTopicsPage, TopicSkillsPage } from '../types/learning';
function topicParams(context: string, query: string, offset: number, allContexts: boolean) {
  const params = new URLSearchParams({ query, offset: String(offset), limit: '10' });
  if (context) params.set('context_id', context);
  else if (allContexts) params.set('all_contexts', 'true');
  return params;
}
export const learningTopics = (signal: AbortSignal, context = '', query = '', offset = 0, allContexts = false) => apiRequest<LearningTopicsPage>(`/api/v1/learning/topics?${topicParams(context, query, offset, allContexts)}`, { signal });
export const topicSubskills = (id: string, signal: AbortSignal, context = '', query = '', offset = 0, allContexts = false) => apiRequest<TopicSkillsPage>(`/api/v1/learning/topics/${encodeURIComponent(id)}/subskills?${topicParams(context, query, offset, allContexts)}`, { signal });
export interface TopicGroupingPreview { proposal_id?: number; organized?: number; unresolved?: number; placements?: { topic_name: string; subskill_name: string; scope: string }[] }
export const organizeLearningTopics = (context: string, signal: AbortSignal) => apiRequest<TopicGroupingPreview>('/api/v1/learning/topics/organize', { method: 'POST', signal, body: JSON.stringify({ context_id: context }) });
export const applyTopicGrouping = (id: number, signal: AbortSignal, undo = false) => apiRequest<{ organized: number }>(`/api/v1/learning/topics/organize/${id}/${undo ? 'undo' : 'apply'}`, { method: 'POST', signal });
export const renameLearningTopic = (id: string, name: string, revision: number, signal: AbortSignal) => apiRequest(`/api/v1/learning/topics/${id}`, { method: 'PATCH', signal, body: JSON.stringify({ name, expected_revision: revision }) });
export const moveLearningSubskill = (source: string, skill: string, target: string, revision: number, operation: string, signal: AbortSignal, undo = false) => apiRequest(`/api/v1/learning/topics/${source}/subskills/${skill}/move`, { method: 'POST', signal, body: JSON.stringify({ target_topic_id: target, expected_revision: revision, client_request_id: operation, undo }) });
export const progressExplanation = (id: string, context: string, signal: AbortSignal) => apiRequest<ProgressExplanation>(`/api/v1/learning/understanding/${encodeURIComponent(id)}${context ? `?context_id=${encodeURIComponent(context)}` : ''}`, { signal, cache:'no-store' });
export interface PendingConcept { id: string; label: string; context_id: string | null }
export const pendingConcepts = (signal: AbortSignal) => apiRequest<PendingConcept[]>('/api/v1/learning/concept-candidates', { signal });
export const reviewConcept = (id: string, decision: 'confirm' | 'discard', signal: AbortSignal) => apiRequest<{ status: string; concept_id: string | null }>(`/api/v1/learning/concept-candidates/${id}`, { method:'POST', signal, body:JSON.stringify({decision}) });
import type { LearningOverview, LearningProgressPage } from '../types/learning';
export interface ProgressPageData {
  overview: LearningOverview;
  contexts: import('../types/rag').LearningContext[];
  candidates: PendingConcept[];
  understanding: LearningProgressPage;
}
export const progressPage = (signal: AbortSignal, context?: string, allContexts = true) => apiRequest<ProgressPageData>(`/api/v1/learning/page${context ? `?context_id=${encodeURIComponent(context)}` : allContexts ? '?all_contexts=true' : ''}`, { signal });
export const learningOverview = (signal: AbortSignal, context?: string) => apiRequest<LearningOverview>(`/api/v1/learning${context ? `?context_id=${encodeURIComponent(context)}` : ''}`, { signal });
export const learningProgress = (signal: AbortSignal, query: string, offset: number, context?: string) => {
  const params = new URLSearchParams({query, offset:String(offset), limit:'10'});
  if (context) params.set('context_id', context);
  return apiRequest<LearningProgressPage>(`/api/v1/learning/understanding?${params}`, {signal});
};
export interface SelfDirectedStats {
  chats: number;
  completed_replies: number;
  chat_days: number;
  tests_graded: number;
  test_accuracy: number | null;
}

export const getSelfDirectedStats = (signal: AbortSignal) =>
  apiRequest<SelfDirectedStats>('/api/v1/learning/stats', { signal, cache: 'no-store' });
