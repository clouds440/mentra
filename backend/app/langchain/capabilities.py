"""Trusted capability metadata; schemas and authorization remain domain-owned."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Capability:
    domain: str
    outcome: str
    tools: tuple[str, ...]
    writes: tuple[str, ...] = ()


CAPABILITIES = (
    Capability('history', 'Find earlier conversations and recover original wording.',
               ('history_lookup', 'conversation_summary_search', 'read_chat_attachment')),
    Capability('memory', 'Recall relevant preferences or propose evidence-backed saved facts.', ('user_memory',)),
    Capability('learner', 'Personalize learning roadmaps using observed skills, source-backed struggles, practice priorities and verification needs; look up topic identity.',
               ('get_active_learning_contexts', 'get_relevant_learner_context', 'get_study_recommendations',
                'get_verification_candidates', 'lookup_student_concept'), ()),
    Capability('rag', 'Study selected Library material using cited passages.',
               ('search_study_material', 'get_study_source_chunk', 'find_study_material', 'read_study_material', 'read_study_visual')),
    Capability('events', 'Read the agenda or prepare authorized schedule changes.',
               ('event_lookup', 'event_manage'), ('event_manage',)),
    Capability('courses', 'Create a reviewable course outline or find an owned course by name.',
               ('course_generate', 'course_lookup', 'course_observe'), ('course_generate',)),
    Capability('assessment', 'Test understanding with native interactive practice; read, revise, answer or review assessments. Written papers when requested.',
               ('assessment_generate', 'assessment_generate_advanced', 'assessment_lookup', 'assessment_revise', 'assessment_question',
                'assessment_answer', 'assessment_status'),
               ('assessment_generate', 'assessment_generate_advanced', 'assessment_revise', 'assessment_answer')),
    Capability('chat', 'Collect needed answers using clickable choices, custom text or compact forms; explain or draft directly.',
               ('present_questionnaire', 'present_choices', 'request_input', 'present_visuals')),
    Capability('web', 'Quick public lookups with web_search; read returned sources with web_read when snippets lack details; deep investigations with web_research when listed.', ('web_search', 'web_read', 'web_research')),
)
DOMAINS = {tool: capability.domain for capability in CAPABILITIES for tool in capability.tools}
DOMAINS['memory_summary_context'] = 'memory'
DOMAINS['validate_study_selection'] = 'rag'
WRITES = {tool for capability in CAPABILITIES for tool in capability.writes}
PRESENTATIONS = frozenset({'present_questionnaire', 'present_choices', 'request_input', 'present_visuals'})
OUTCOMES = {capability.domain: capability.outcome for capability in CAPABILITIES}


def catalog(tools, domains):
    """Only constructed tools appear: metadata never grants unavailable access."""
    available = {}
    for tool in tools:
        domain = domains.get(tool.name)
        if domain:
            available.setdefault(domain, []).append(tool.name)
    return {domain: dict(description=OUTCOMES.get(domain, domain), tools=names,
        effects={name:('read_or_write' if name=='user_memory' else 'write' if name in WRITES else
            'input' if name in PRESENTATIONS-{'present_visuals'} else 'display' if name=='present_visuals' else 'read') for name in names})
            for domain, names in available.items()}
