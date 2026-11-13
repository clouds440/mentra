# Courses

| Area | Current behavior |
| --- | --- |
| Course Mode | The sidebar selects an owned course and its attempt. A new course can be outlined, reviewed and published from Course Mode, with optional Library material. An @ course reference reads context for that turn. |
| Chat | Course Mode shares the ordinary chat, history, summaries, sources and learner pipeline. The attempt owns its conversation and Course Mode supplies its own teaching instructions. |
| Lessons | Starting a lesson opens a study execution. The learner can keep asking questions and can change teaching guidance without changing execution or losing progress. Course difficulty sets the default for newly opened teaching lessons. |
| Final assessment | **Take final assessment** starts a formal assessment scoped to the active execution and lesson objectives. An eligible finalized grade unlocks **Finish lesson**. An outline checkpoint can also require a passing score. A standalone chat quiz has independent results. |
| After grading | Per-question feedback stays on the assessment card. The latest completed lesson stays open for discussion of its own saved grade and feedback. **Start next lesson** explicitly opens the next available lesson. Its scheduled date controls reminders. |
| Outline revisions | Rename or reorder a module and revise objectives for an unsourced lesson through preview and confirmation. A rewritten objective receives a fresh identity. Current and historical attempts keep their pinned content. |
| Curriculum replacement | Generate and review a replacement for the full curriculum, a module, or a lesson. Choose current or new Library material before generation. Publishing advances the same course to a new revision for future attempts. A scoped replacement with external prerequisites requires the full-curriculum flow. |
| History | Skip, miss, completion and coverage are separate records. Repeating a course starts a new attempt and retains prior chat and results. |
| Reminders | The course can opt out. Eligible missed sessions get one follow-up per local day for three days. Skipped lessons are excluded. |
| Stats | Settings → Learning stats switches between Courses and Self-directed. Courses aggregates course activity. Self-directed shows ordinary chat activity and standalone graded assessments using recorded ownership and origin. Progress → Courses → Progress shows per-attempt completion, misses, skips and study statistics. Course study time is estimated from ended sessions and capped at the planned lesson duration. |
| Outcome charts | The selected attempt shows a segmented status breakdown by module and bars for the latest eligible final assessment in each lesson. Text counts and a keyboard-accessible score list accompany the charts. Missed dates can overlap with any lesson status. |

The Courses API is mounted under /api/v1/courses. Its [route definitions](../../backend/app/api/routes/courses.py) expose generation and publication, attempts, lesson actions and guidance, Course Mode turns, assessment and progress. The [course repositories](../../backend/app/courses/repositories/) own the curriculum and progression records. The [Assessments repository](../../backend/app/assessments/repositories/course_outcomes.py) supplies formal grade outcomes.

## Deployment and recovery

Use the [production runbook](../deployment/production-readiness.md) for backups, versioned images and Compose configuration. Include courses-worker alongside the backend and existing workers. Apply database migrations before starting new workers. The Courses implementation in this revision uses migration head 20261113_0066. Budget one additional worker connection under the default pool settings.

| Switch | When disabled |
| --- | --- |
| COURSES_GENERATION_ENABLED | New outline jobs are rejected and the generation lane pauses. Published courses remain readable. |
| COURSES_REMINDERS_ENABLED | The worker stops dispatching course reminders. |
| COURSES_RECONCILIATION_ENABLED | Background course grade reconciliation pauses. Formal grades remain in Assessments. |
| COURSES_ADAPTIVE_GUIDANCE_ENABLED | Off by default. When enabled, a learner can opt in to extra teaching guidance based on two recent low scores from distinct independently attempted prerequisites. The adjustment applies to a newly started balanced lesson, with a 48-hour cooldown. |

The production Compose overlay defaults to the restricted rollout. New outline generation and automatic guidance are disabled while the curriculum quality gate remains open. Local Compose keeps outline generation enabled for preview. Production operators can enable generation explicitly after the quality gate passes.

The generation worker runs a factual and source-grounding review before an outline can reach publication. Localized corrections are validated and reviewed again. A failed review leaves the draft unpublished.

Inspect the course.generation, course.reminders and course.assessment_reconciliation worker lanes. Verify an ordinary chat, then a small course from outline through final grading and completion. Check that a skipped lesson stays out of the reminder sequence.

For an incident limited to a course worker lane, disable that lane on the API and worker and restart them with the same image version. Preserve course data. Before rolling application images back across the schema change, verify compatibility against a restored database copy. A destructive schema downgrade cannot preserve course records. Use a verified snapshot for recovery where a backward-compatible application rollback is unavailable.
