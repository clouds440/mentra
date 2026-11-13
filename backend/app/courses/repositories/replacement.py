"""Merge a scoped replacement into an immutable, validated future revision."""

from pydantic import ValidationError
from sqlalchemy import select

from app.core.exceptions import AppError
from app.courses.curriculum import Curriculum
from app.courses.repositories.curriculum import snapshot_rows, source_rows
from app.courses.repositories.tables import dependencies, modules, objectives, sessions, sources


def selected_sessions(db, scope, target):
    statement = select(sessions.c.id).filter_by(**scope)
    if target.module_id:
        statement = statement.where(sessions.c.module_id == str(target.module_id))
    else:
        statement = statement.where(sessions.c.id == str(target.session_id))
    selected = set(db.scalars(statement))
    if not selected:
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'This part of the outline is unavailable.', 404)
    if db.scalar(select(dependencies.c.dependent_id).filter_by(**scope).where(
        dependencies.c.dependent_id.in_(selected) != dependencies.c.prerequisite_id.in_(selected),
    ).limit(1)):
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'This selection has prerequisites across its boundary. Replace the full curriculum to review those relationships together.', 409)
    return selected


def merge_replacement(db, scope, base, target, draft, provenance):
    selected = selected_sessions(db, scope, target)
    by_table = {
        table: [{key: value for key, value in row.items() if key not in scope}
                for row in db.execute(select(table).filter_by(**scope)).mappings()]
        for table in (modules, sessions, objectives, dependencies, sources)
    }
    original_sessions = by_table[sessions]
    first = min((row for row in original_sessions if row['id'] in selected), key=lambda row: row['position'])
    fresh = dict(snapshot_rows(draft))
    fresh_sources = source_rows(draft, fresh[sessions], provenance)
    if (any(row['assessment_requirement'] == 'required' for row in original_sessions if row['id'] in selected)
            and not any(row['assessment_requirement'] == 'required' for row in fresh[sessions])):
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'Keep a required assessment in this replacement. Add it to the replacement brief and regenerate.', 422)
    if target.session_id and len(fresh[sessions]) != 1:
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'A lesson replacement needs exactly one lesson.', 422)
    for position, row in enumerate(fresh[sessions], first['position']):
        row.update(module_id=first['module_id'], position=position)
    if target.module_id:
        for module in by_table[modules]:
            if module['id'] == first['module_id']:
                module['title'] = fresh[modules][0]['title']
    by_table[sessions] = [row for row in original_sessions if row['id'] not in selected] + fresh[sessions]
    for table, added in ((objectives, fresh[objectives]), (sources, fresh_sources)):
        by_table[table] = [row for row in by_table[table] if row['session_id'] not in selected] + added
    by_table[dependencies] = [row for row in by_table[dependencies]
                              if row['prerequisite_id'] not in selected and row['dependent_id'] not in selected] + fresh[dependencies]
    from app.courses.repositories.generation import verify_sources
    provenance_by_version = {
        (row['document_id'], row['version_id'], row['generation_id']):
        {key: row[key] for key in ('document_id', 'version_id', 'generation_id')}
        for row in by_table[sources]
    }
    if len({key[0] for key in provenance_by_version}) > 20:
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'A course can use up to 20 distinct Library materials.', 422)
    verify_sources(db, scope['learner_id'], [provenance_by_version[key] for key in sorted(provenance_by_version)], lock=True)

    def lesson_contract(row):
        items = sorted((item for item in by_table[objectives] if item['session_id'] == row['id']), key=lambda item: item['position'])
        requirement = row['assessment_requirement']
        return dict(
            key=row['id'], title=row['title'], effort_minutes=row['effort_minutes'], kind=row['kind'],
            objectives=[dict(key=item['id'], outcome=item['outcome']) for item in items],
            assessment=None if requirement == 'none' else dict(
                required=requirement == 'required', objective_keys=[item['id'] for item in items if item['assessment_target']],
            ),
        )

    try:
        merged = Curriculum.model_validate(dict(
            title=base.title, goal=base.goal, policy=base.policy, passing_percent=base.passing_percent,
            modules=[
                dict(key=module['id'], title=module['title'], sessions=[
                    lesson_contract(row) for row in sorted(by_table[sessions], key=lambda row: row['position'])
                    if row['module_id'] == module['id']
                ]) for module in sorted(by_table[modules], key=lambda row: row['position'])
            ],
            dependencies=[dict(prerequisite=row['prerequisite_id'], dependent=row['dependent_id'], kind=row['kind'])
                          for row in by_table[dependencies]],
        ))
    except ValidationError as error:
        raise AppError('COURSE_REPLACEMENT_SCOPE', 'The replacement conflicts with the rest of the outline or removes a required checkpoint.', 422) from error
    return merged, tuple(by_table.items())
