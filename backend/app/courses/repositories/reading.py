"""Owner-scoped, bounded reads for published courses and their outlines."""

from sqlalchemy import and_, exists, extract, func, or_, select, tuple_

from app.assessments.repositories.score_summary import assessment_score_rows, assessment_score_summary
from app.assessments.repositories.tables import assessments
from app.core.exceptions import AppError
from app.courses.repositories.tables import assessment_executions, attempts, attempt_sessions, courses, executions, modules, objectives, revisions, sessions, sources


def same_revision(left, right):
    return and_(*(left.c[key] == right.c[key] for key in ('learner_id', 'course_id', 'revision')))


class CourseReader:
    def __init__(self, sessions_factory):
        self.sessions_factory = sessions_factory

    def replacement_options(self, owner, course_id, *, module_id=None, session_id=None):
        with self.sessions_factory() as db:
            course = db.execute(self.current(owner).where(courses.c.id == course_id)).mappings().first()
            if not course or course['archived_at']:
                raise AppError('COURSE_NOT_FOUND', 'Active course not found.', 404)
            scope = dict(learner_id=owner, course_id=course_id, revision=course['revision'])
            target = dict(course_id=course_id, expected_revision=course['revision'])
            selected = None
            label = None
            if module_id or session_id:
                from app.courses.repositories.generation import ReplacementTarget
                from app.courses.repositories.replacement import selected_sessions
                target.update(module_id=module_id, session_id=session_id)
                selected = selected_sessions(db, scope, ReplacementTarget.model_validate(target))
                table, identifier = (modules, module_id) if module_id else (sessions, session_id)
                label = db.scalar(select(table.c.title).filter_by(**scope, id=identifier))
            lesson_filter = (sessions.c.id.in_(selected),) if selected else ()
            source_filter = (sources.c.session_id.in_(selected),) if selected else ()
            count, longest = db.execute(select(func.count(), func.max(sessions.c.effort_minutes))
                                        .select_from(sessions).filter_by(**scope).where(*lesson_filter)).one()
            materials = [dict(row) for row in db.execute(select(
                sources.c.document_id.label('id'), func.max(sources.c.title).label('title'),
            ).filter_by(**scope).where(*source_filter).group_by(sources.c.document_id).order_by(sources.c.document_id)).mappings()]
        return dict(
            replacement=target,
            goal=f'{label}. Course context: {course["goal"]}'[:1000] if label else course['goal'], session_count=max(1, min(count, 24)),
            minutes_per_session=max(5, min(longest or 25, 120)),
            policy='linear' if selected and course['policy'] == 'linear_passing' else course['policy'],
            passing_percent=None if selected else course['passing_percent'],
            document_ids=[row['id'] for row in materials], materials=materials,
        )

    @staticmethod
    def current(owner):
        status = select(attempts.c.status).where(
            attempts.c.learner_id == courses.c.learner_id, attempts.c.course_id == courses.c.id,
        ).order_by(attempts.c.number.desc()).limit(1).correlate(courses).scalar_subquery()
        return select(
            courses.c.id, courses.c.created_at, revisions.c.revision, revisions.c.title,
            revisions.c.goal, revisions.c.policy, revisions.c.passing_percent, revisions.c.allow_waivers,
            func.coalesce(status, 'ready').label('status'),
            courses.c.archived_at, courses.c.lifecycle_version,
            courses.c.study_guidance, courses.c.adaptive_guidance,
        ).join(revisions, and_(
            courses.c.learner_id == revisions.c.learner_id,
            courses.c.id == revisions.c.course_id,
            courses.c.current_revision == revisions.c.revision,
        )).where(courses.c.learner_id == owner)

    @staticmethod
    def study_summary(db, owner, *, course_id=None, attempt_id=None):
        scope = {'learner_id': owner}
        if course_id:
            scope['course_id'] = course_id
        if attempt_id:
            scope['attempt_id'] = attempt_id
        elapsed = extract('epoch', executions.c.ended_at - executions.c.started_at)
        seconds, logged, days = db.execute(select(
            func.coalesce(func.sum(func.least(func.greatest(elapsed, 0), sessions.c.effort_minutes * 60)), 0),
            func.count(), func.count(func.date(func.timezone('UTC', executions.c.started_at)).distinct()),
        ).select_from(executions).join(sessions, and_(same_revision(executions, sessions), sessions.c.id == executions.c.session_id))
            .where(*(executions.c[key] == value for key, value in scope.items()), executions.c.ended_at.is_not(None))).one()
        bindings = select(
            assessment_executions.c.operation_id, assessment_executions.c.session_id, assessment_executions.c.created_at,
        ).filter_by(**scope).subquery()
        score_scope = assessments.c.operation_id.in_(select(bindings.c.operation_id))
        result = dict(study_minutes=round(float(seconds) / 60), sessions_logged=logged, study_days=days)
        if not attempt_id:
            return result | assessment_score_summary(db, owner, score_scope)
        # One score read powers both the totals and the latest valid lesson bars.
        graded = assessment_score_rows(owner, score_scope).subquery()
        results = select(
            bindings.c.session_id, graded.c.earned, graded.c.possible,
            func.count().over().label('tests_graded'),
            func.sum(graded.c.earned).over().label('earned_total'),
            func.sum(graded.c.possible).over().label('possible_total'),
            func.row_number().over(partition_by=bindings.c.session_id, order_by=(
                bindings.c.created_at.desc(), bindings.c.operation_id.desc(),
            )).label('recency'),
        ).join(
            graded, graded.c.operation_id == bindings.c.operation_id,
        ).subquery()
        rows = db.execute(select(results).where(results.c.recency == 1)).all()
        lesson_scores = {row.session_id: round(100 * row.earned / row.possible, 1) for row in rows}
        overall = rows[0] if rows else None
        return result | dict(
            tests_graded=overall.tests_graded if overall else 0,
            test_accuracy=round(100 * overall.earned_total / overall.possible_total, 1) if overall else None,
            lesson_scores=lesson_scores,
        )

    def overview(self, owner):
        finished = select(attempts.c.course_id, func.max(attempts.c.ended_at).label('completed_at')).where(
            attempts.c.learner_id == owner, attempts.c.status == 'completed',
        ).group_by(attempts.c.course_id).subquery()
        with self.sessions_factory() as db:
            course_counts = db.execute(select(
                func.count().filter(finished.c.course_id.is_not(None)).label('courses_completed'),
                func.count().filter(courses.c.archived_at.is_(None)).label('courses_saved'),
            ).select_from(courses).outerjoin(finished, finished.c.course_id == courses.c.id)
                .where(courses.c.learner_id == owner)).mappings().one()
            recent = [dict(row) for row in db.execute(self.current(owner).join(
                finished, finished.c.course_id == courses.c.id,
            ).with_only_columns(courses.c.id, revisions.c.title, finished.c.completed_at)
                .order_by(finished.c.completed_at.desc(), courses.c.id).limit(5)).mappings()]
            lessons_finished = db.scalar(select(func.count()).select_from(attempt_sessions).where(
                attempt_sessions.c.learner_id == owner, attempt_sessions.c.status == 'completed',
            ))
            study = self.study_summary(db, owner)
        return dict(course_counts) | study | dict(lessons_finished=lessons_finished, recently_completed=recent)

    def list(self, owner, query='', before=None, limit=20, archived=False):
        statement = self.current(owner).where(
            courses.c.archived_at.is_not(None) if archived else courses.c.archived_at.is_(None),
        )
        if query:
            statement = statement.where(or_(
                revisions.c.title.icontains(query, autoescape=True), revisions.c.goal.icontains(query, autoescape=True),
            ))
        with self.sessions_factory() as connection:
            if before:
                cursor = connection.execute(select(courses.c.created_at, courses.c.id).where(
                    courses.c.learner_id == owner, courses.c.id == before,
                )).first()
                if cursor is None:
                    raise AppError('COURSE_CURSOR_INVALID', 'Refresh the course list and try again.', 422)
                statement = statement.where(tuple_(courses.c.created_at, courses.c.id) < (cursor.created_at, cursor.id))
            rows = [dict(row) for row in connection.execute(statement.order_by(
                courses.c.created_at.desc(), courses.c.id.desc(),
            ).limit(limit + 1)).mappings()]
        return dict(items=rows[:limit], next_cursor=rows[limit-1]['id'] if len(rows) > limit else None)

    def page(self, owner, course_id, query='', after=None, limit=24):
        with self.sessions_factory() as connection:
            course = connection.execute(self.current(owner).where(courses.c.id == course_id)).mappings().first()
            if course is None:
                raise AppError('COURSE_NOT_FOUND', 'Course not found.', 404)
            scope = (sessions.c.learner_id == owner, sessions.c.course_id == course_id,
                     sessions.c.revision == course['revision'])
            position = tuple_(modules.c.position, sessions.c.position)
            statement = select(
                sessions.c.id, sessions.c.title, sessions.c.kind, sessions.c.effort_minutes,
                sessions.c.assessment_requirement, sessions.c.position,
                modules.c.id.label('module_id'), modules.c.title.label('module_title'),
                modules.c.position.label('module_position'),
            ).join(modules, and_(same_revision(sessions, modules), sessions.c.module_id == modules.c.id)).where(*scope)
            if query:
                statement = statement.where(or_(
                    sessions.c.title.icontains(query, autoescape=True), modules.c.title.icontains(query, autoescape=True),
                    exists(select(1).where(same_revision(sessions, objectives), objectives.c.session_id == sessions.c.id,
                                          objectives.c.outcome.icontains(query, autoescape=True))),
                ))
            if after is not None:
                revision, module_position, session_position = after
                if revision != course['revision']:
                    raise AppError('COURSE_CURSOR_INVALID', 'The outline changed. Start the search again.', 409)
                statement = statement.where(position > (module_position, session_position))
            rows = [dict(row) for row in connection.execute(statement.order_by(
                modules.c.position, sessions.c.position,
            ).limit(limit + 1)).mappings()]
            visible = rows[:limit]
            identifiers = [row['id'] for row in visible]
            objective_rows = connection.execute(select(
                objectives.c.id, objectives.c.session_id, objectives.c.outcome, objectives.c.assessment_target,
            ).where(
                objectives.c.learner_id == owner, objectives.c.course_id == course_id,
                objectives.c.revision == course['revision'], objectives.c.session_id.in_(identifiers),
            ).order_by(objectives.c.session_id, objectives.c.position)).mappings() if identifiers else ()
            by_id = {row['id']: row | dict(objectives=[], sources=[]) for row in visible}
            for row in objective_rows:
                by_id[row['session_id']]['objectives'].append(dict(row))
            if identifiers:
                for row in connection.execute(select(
                    sources.c.session_id, sources.c.document_id, sources.c.title,
                ).distinct().where(
                    sources.c.learner_id == owner, sources.c.course_id == course_id,
                    sources.c.revision == course['revision'], sources.c.session_id.in_(identifiers),
                ).order_by(sources.c.session_id, sources.c.title, sources.c.document_id)).mappings():
                    by_id[row['session_id']]['sources'].append(dict(row))
        cursor = None
        if len(rows) > limit:
            last = visible[-1]
            cursor = f"{course['revision']}:{last['module_position']}:{last['position']}"
        return dict(course=dict(course), sessions=list(by_id.values()), next_cursor=cursor)

    def reference_context(self, owner, identifiers):
        """Bounded and read-only. Fetch outline and latest attempt for this turn."""
        identifiers = list(dict.fromkeys(identifiers))[:5]
        if not identifiers:
            return []
        with self.sessions_factory() as db:
            rows = db.execute(self.current(owner).where(courses.c.id.in_(identifiers))).mappings().all()
            result = {row['id']: dict(
                title=row['title'], goal=row['goal'][:250], revision=row['revision'],
                path=f"/progress?tab=courses&course={row['id']}", outline=[], progress=None,
            ) for row in rows}
            if not result:
                return []
            ordered = select(
                sessions.c.course_id, sessions.c.title, modules.c.title.label('module'),
                func.row_number().over(partition_by=sessions.c.course_id,
                                       order_by=(modules.c.position, sessions.c.position)).label('position'),
            ).select_from(sessions).join(modules, and_(
                same_revision(sessions, modules), sessions.c.module_id == modules.c.id,
            )).join(courses, and_(
                sessions.c.learner_id == courses.c.learner_id, sessions.c.course_id == courses.c.id,
                sessions.c.revision == courses.c.current_revision,
            )).where(sessions.c.learner_id == owner, sessions.c.course_id.in_(result)).subquery()
            for row in db.execute(select(ordered).where(ordered.c.position <= 8)
                                  .order_by(ordered.c.course_id, ordered.c.position)).mappings():
                result[row['course_id']]['outline'].append(dict(module=row['module'][:80], lesson=row['title'][:100]))
            recent = select(
                attempts.c.id, attempts.c.course_id, attempts.c.learner_id, attempts.c.revision, attempts.c.status,
                func.row_number().over(partition_by=attempts.c.course_id,
                                       order_by=attempts.c.number.desc()).label('position'),
            ).where(attempts.c.learner_id == owner, attempts.c.course_id.in_(result)).subquery()
            for row in db.execute(select(
                recent.c.course_id, recent.c.revision, recent.c.status, func.count().label('total'),
                func.count().filter(attempt_sessions.c.status == 'completed').label('completed'),
                func.count().filter(attempt_sessions.c.status == 'skipped').label('skipped'),
            ).select_from(recent).join(attempt_sessions, and_(
                attempt_sessions.c.learner_id == recent.c.learner_id, attempt_sessions.c.course_id == recent.c.course_id,
                attempt_sessions.c.attempt_id == recent.c.id,
            )).where(recent.c.position == 1).group_by(recent.c.course_id, recent.c.revision, recent.c.status)).mappings():
                result[row['course_id']]['progress'] = {key: row[key] for key in ('revision', 'status', 'total', 'completed', 'skipped')}
        return [result[identifier] for identifier in identifiers if identifier in result]
