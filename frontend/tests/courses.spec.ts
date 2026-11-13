import { expect, test } from '@playwright/test';
import { workspace } from './renovation-fixtures';

const course = {
  id: 'course-1', title: 'Reading Arabic letters', goal: 'Recognize letter forms',
  policy: 'linear', revision: 1, lifecycle_version: 1, archived_at: null, status: 'in_progress',
};
const lessons = ['Isolated forms', 'Medial forms'].map((title, index) => ({
  id: `lesson-${index}`, title, module_id: 'module-1', module_title: 'Letter forms', effort_minutes: 15,
  assessment_requirement: 'none', objectives: [{ id: `objective-${index}`, outcome: `Identify ${title.toLowerCase()}` }], sources: [],
}));

test('creates an outline with material mentions and pacing selected in the composer area', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await workspace(page);
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route('**/api/v1/documents/page?**', route => route.fulfill({ json: {
    items: [{ id: 'material-1', title: 'Motion and forces', filename: 'Physics.pdf',
      active_generation_id: 'generation-1', context_ids: ['physics'], archived: false }],
    offset: 0, total: 1, contexts: [{ context_id: 'physics', status: 'ACTIVE' }],
  } }));
  await page.route('**/api/v1/courses/generation', async route => {
    const { brief } = route.request().postDataJSON();
    expect(brief).toMatchObject({ goal: 'Learn about forces', document_ids: ['material-1'], session_count: 4, minutes_per_session: 15 });
    await route.fulfill({ json: { id: 'new-draft', state: 'queued', brief } });
  });
  await page.goto('/?mode=course');
  await page.getByRole('button', { name: 'Create a course' }).click();
  const form = page.getByRole('form', { name: 'Course setup' });
  const goal = form.getByRole('textbox', { name: 'What do you want to learn?' });
  await expect(goal).toHaveAttribute('placeholder', /Type @/);
  await expect(goal).toHaveCSS('padding-left', '12px');
  await page.keyboard.press('Tab');
  await goal.focus();
  await expect(goal).toHaveCSS('box-shadow', 'none');
  for (const name of ['Lessons', 'Minutes per lesson', 'Progression']) {
    await form.getByText(name, { exact: true }).click();
    await expect(form.getByRole('combobox', { name, exact: true })).toHaveAttribute('aria-expanded', 'false');
  }
  await goal.fill('Learn about forces @Motion');
  await expect(page.getByRole('option', { name: /Motion and forces/ })).toBeVisible();
  await goal.press('Enter');
  await expect(form.getByRole('list', { name: 'Referenced materials' })).toContainText('Motion and forces');
  await form.getByRole('combobox', { name: 'Lessons', exact: true }).click();
  await page.getByRole('option', { name: '4', exact: true }).click();
  await form.getByRole('combobox', { name: 'Minutes per lesson', exact: true }).click();
  await page.getByRole('option', { name: '15 min', exact: true }).click();
  const generate = form.getByRole('button', { name: 'Generate outline' });
  const formBox = (await form.boundingBox())!;
  expect(formBox.y + formBox.height).toBeGreaterThan(780);
  expect((await generate.boundingBox())!.x).toBeGreaterThan((await form.getByRole('button', { name: 'Cancel' }).boundingBox())!.x);
  await page.setViewportSize({ width: 1440, height: 900 });
  const dropdowns = ['Lessons', 'Minutes per lesson', 'Progression'].map(name =>
    form.getByRole('combobox', { name, exact: true }));
  await expect.poll(async () => {
    const tops = await Promise.all(dropdowns.map(async dropdown => (await dropdown.boundingBox())!.y));
    return Math.max(...tops) - Math.min(...tops);
  }).toBeLessThan(1);
  await generate.click();
  await expect(page).toHaveURL(/courseDraft=new-draft/);
});

test('reviews and publishes a replacement on the existing course', async ({ page }) => {
  await workspace(page);
  const target = { course_id: course.id, expected_revision: 1 };
  const brief = { goal: course.goal, session_count: 2, minutes_per_session: 15, policy: 'linear',
    passing_percent: null, document_ids: [], replacement: target };
  const draft = { id: 'replacement-1', state: 'review', brief, digest: 'checked-digest',
    curriculum: { title: course.title, modules: [{ key: 'module', title: 'Updated forms', sessions: [
      { key: 'lesson', title: 'Read letters in context', effort_minutes: 15, objectives: [{ key: 'read', outcome: 'Identify letters in a word' }] },
    ] }] } };
  let published = false;
  await page.route('**/api/v1/courses/**', route => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/replacement-options')) return route.fulfill({ json: { ...brief, materials: [] } });
    if (pathname.endsWith('/generation') && route.request().method() === 'POST') {
      expect(route.request().postDataJSON().brief.replacement).toEqual(target);
      return route.fulfill({ json: draft });
    }
    if (pathname.endsWith('/publish')) {
      expect(route.request().postDataJSON()).toEqual({ digest: draft.digest });
      published = true;
      return route.fulfill({ json: { ...draft, state: 'published', course_id: course.id } });
    }
    if (pathname.endsWith('/generation/replacement-1')) return route.fulfill({ json: draft });
    return route.fulfill({ json: { course: { ...course, revision: published ? 2 : 1 }, sessions: lessons, next_cursor: null } });
  });
  await page.goto('/progress?tab=courses&course=' + course.id);
  await page.getByRole('button', { name: 'Replace curriculum' }).click();
  await page.getByRole('button', { name: 'Generate replacement outline' }).click();
  await expect(page.getByText('Identify letters in a word')).toBeVisible();
  await page.getByRole('button', { name: 'Publish replacement' }).click();
  await expect(page).toHaveURL(/course=course-1/);
  expect(published).toBe(true);
});

test('finishing a lesson shows progress and a direct next step', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await workspace(page);
  let active = 0;
  let completed = 0;
  let finalRequested = false;
  let version = 2;
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [course], next_cursor: null } }));
  await page.route('**/api/v1/courses/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/page')) return route.fulfill({ json: { course, sessions: lessons, next_cursor: null } });
    if (path.endsWith('/progress')) {
      const attempt = { id: 'attempt-1', revision: 1, number: 1, progress_version: version, status: 'in_progress' };
      return route.fulfill({ json: {
        course, attempt, history: [attempt], execution: active < 0 ? null : { id: `run-${active}`, session_id: `lesson-${active}`, kind: 'initial' },
        lessons: lessons.map((lesson, index) => ({ session_id: lesson.id, title: lesson.title, module_title: lesson.module_title,
          status: index < completed ? 'completed' : index === active ? 'studying' : 'not_started', kind: 'teaching',
          assessment_requirement: 'none', due_on: null, missed_at: null })), activity: [],
      } });
    }
    if (path.endsWith('/mode')) return route.fulfill({ json: { conversation: { id: 'chat-1', revision: 1 }, items: [], has_more: false } });
    if (path.endsWith('/reminders')) return route.fulfill({ json: { timezone: 'UTC', reminders: true, revision: 0 } });
    if (path.endsWith('/assessment')) {
      if (route.request().method() === 'POST') {
        finalRequested = true;
        return route.fulfill({ json: { id: 'final-1' } });
      }
      return route.fulfill({ json: finalRequested ? { job_id: 'final-1', assessment_id: 'paper-1', qualified: true } : null });
    }
    if (path.endsWith('/actions')) {
      const body = route.request().postDataJSON();
      expect(body.expected_version).toBe(version);
      if (body.action === 'complete') { completed = 1; active = -1; }
      else if (body.action === 'start') { expect(path).toContain('/lesson-1/'); active = 1; }
      return route.fulfill({ json: { version: ++version } });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/?mode=course');
  await expect(page.getByRole('heading', { name: 'New course', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Open navigation menu' }).click();
  await page.getByRole('button', { name: 'Reading Arabic letters', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Course Mode' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Finish lesson', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Take final assessment', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Course Mode' })).toBeVisible();
  await page.getByRole('button', { name: 'Check assessment status', exact: true }).click();
  await page.getByRole('button', { name: 'Finish lesson', exact: true }).click();
  await expect(page.getByText('Isolated forms completed. 1 lesson to go.')).toBeVisible();
  if (process.env.COURSE_SCREENSHOTS) await page.screenshot({ path: process.env.COURSE_SCREENSHOTS + '/course-lesson-complete-mobile.png', animations: 'disabled' });
  await expect(page.getByRole('progressbar', { name: 'Lessons completed' })).toHaveAttribute('aria-valuenow', '1');
  await page.getByRole('button', { name: 'Start next lesson: Medial forms' }).click();
  await expect(page.getByRole('region', { name: 'Course Mode' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Lesson progress' }).getByText('Medial forms', { exact: true })).toBeVisible();
  const switcher = page.getByRole('group', { name: 'Chat mode' });
  await switcher.getByRole('button', { name: 'Chat', exact: true }).click();
  await switcher.getByRole('button', { name: 'Course', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Reading Arabic letters' })).toBeVisible();
  await page.getByRole('button', { name: 'Open navigation menu' }).click();
  await page.getByRole('button', { name: 'Open new course' }).click();
  await expect(page.getByRole('heading', { name: 'New course', exact: true })).toBeVisible();
  expect(await page.getByRole('region', { name: 'Chat workspace' }).evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
});

test('Library handoff selects materials and waits for Send', async ({ page }) => {
  await workspace(page, false, true);
  const sends: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/(conversations\/turns|courses\/generation)$/.test(new URL(request.url()).pathname)) sends.push(request.url());
  });
  await page.goto('/library');
  await page.getByRole('button', { name: 'Create course roadmap from materials' }).click();
  await page.getByRole('checkbox', { name: 'Motion and forces' }).check();
  await page.getByRole('button', { name: 'Continue in chat' }).click();
  await expect(page.getByRole('textbox', { name: 'Ask Mentra anything' })).toHaveValue('Create a course roadmap using the selected Library materials.');
  expect(sends).toEqual([]);
});

test('the empty-chat mode switch disappears after sending a message', async ({ page }) => {
  await workspace(page, false, true);
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [course], next_cursor: null } }));
  await page.goto('/');
  const switcher = page.getByRole('group', { name: 'Chat mode' });
  await expect(switcher).toBeVisible();
  await switcher.getByRole('button', { name: 'Course', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'New course', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Course list' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Ask Mentra anything' })).toHaveCount(0);
  await switcher.getByRole('button', { name: 'Chat', exact: true }).click();
  await page.getByRole('textbox', { name: 'Ask Mentra anything' }).fill('Explain gravity.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(switcher).toHaveCount(0);
});

test('new course warns about a duplicate without opening it or recording progress', async ({ page }) => {
  await workspace(page);
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [course], next_cursor: null } }));
  await page.route('**/api/v1/courses/generation', route => route.fulfill({ json:
    route.request().method() === 'POST' ? { id: 'request', state: 'duplicate', duplicate_course: course } : [],
  }));
  await page.goto('/?mode=course');
  await page.getByRole('button', { name: 'Create a course' }).click();
  await page.getByRole('textbox', { name: 'What do you want to learn?' }).fill(course.title);
  await page.getByRole('button', { name: 'Generate outline' }).click();
  await expect(page.getByRole('alert')).toContainText('Reading Arabic letters already exists');
  await expect(page.getByRole('region', { name: 'Course list' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'New course', exact: true })).toBeVisible();
});

test('an outline edit previews the optional current-attempt update before applying', async ({ page }) => {
  await workspace(page);
  let revision = 1;
  const commands: { confirm?: string; apply_to_current?: boolean; title: string }[] = [];
  await page.route('**/api/v1/courses/course-1/page?*', route => route.fulfill({ json: {
    course: { ...course, revision },
    sessions: lessons.map((lesson, index) => index === 1 && revision === 2 ? { ...lesson, title: 'Read medial letters' } : lesson),
    next_cursor: null,
  } }));
  await page.route('**/api/v1/courses/course-1/sessions/lesson-1/revision*', route => {
    const command = route.request().postDataJSON();
    commands.push(command);
    if (command.confirm) revision = 2;
    return route.fulfill({ json: { revision, digest: 'confirmed-outline', applied: revision === 2 } });
  });
  await page.goto('/progress?tab=courses&course=course-1');
  await page.getByRole('button', { name: 'Edit lesson' }).nth(1).click();
  const dialog = page.getByRole('dialog', { name: 'Edit lesson' });
  await dialog.getByRole('textbox', { name: 'Lesson title' }).fill('Read medial letters');
  await dialog.getByRole('switch', { name: 'Apply to the current attempt too' }).click();
  await dialog.getByRole('button', { name: 'Preview change' }).click();
  await expect(dialog.getByRole('status')).toContainText('Existing work and lesson dates are preserved.');
  expect(commands).toEqual([expect.objectContaining({ apply_to_current: true, title: 'Read medial letters' })]);
  await dialog.getByRole('button', { name: 'Apply change' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('heading', { name: /Read medial letters/ })).toBeVisible();
  expect(commands[1]).toEqual(expect.objectContaining({ apply_to_current: true, confirm: 'confirmed-outline' }));
});

test('course selection loads one progress payload and history is fetched on demand', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await workspace(page);
  const output = process.env.COURSE_SCREENSHOTS;
  const shots = async (name: string) => {
    if (output) await page.screenshot({ path: output + '/' + name + '.png', animations: 'disabled' });
  };
  const reviewLessons = [
    ...lessons,
    { ...lessons[1], id: 'lesson-2', title: 'Letters that stop joining' },
    { ...lessons[1], id: 'lesson-3', title: 'Read unfamiliar words' },
  ];
  const requests: string[] = [];
  const attempt = { id: 'attempt-1', revision: 1, number: 1, progress_version: 5, status: 'in_progress', policy: 'linear' };
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [course, {
    ...course, id: 'course-2', title: 'Everyday Arabic vocabulary', status: 'completed',
  }], next_cursor: null } }));
  await page.route('**/api/v1/courses/course-1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    requests.push(path);
    if (path.endsWith('/page')) return route.fulfill({ json: { course, sessions: reviewLessons, next_cursor: null } });
    if (path.endsWith('/progress')) return route.fulfill({ json: {
      course, attempt, history: [attempt], execution: { id: 'execution-2', session_id: 'lesson-2', kind: 'initial' },
      lessons: reviewLessons.map((lesson, index) => ({
        session_id: lesson.id, title: lesson.title, module_title: lesson.module_title,
        status: ['completed', 'skipped', 'studying', 'not_started'][index], kind: 'teaching',
        assessment_requirement: 'none', due_on: null, missed_at: null, missed_count: index === 1 ? 1 : null,
        practiced_objectives: index === 0 ? 2 : 0,
      })),
      activity: [
        { id: 'event-2', session_id: 'lesson-2', kind: 'started' },
        { id: 'event-1', session_id: 'lesson-1', kind: 'skipped' },
        { id: 'event-0', session_id: 'lesson-0', kind: 'completed' },
      ],
    } });
    if (path.endsWith('/mode')) return route.fulfill({ json: {
      conversation: { id: 'chat-1', revision: 3 }, has_more: false,
      items: [
        { id: 'q1', sequence: 1, role: 'user', content: 'Why does the connection stop after د?' },
        { id: 'a1', sequence: 2, role: 'assistant',
          content: 'In **درس**, د can join to a letter on its right, but it does not join to a letter on its left. Look for that break as you read from right to left.' },
      ],
    } });
    if (path.endsWith('/reminders')) return route.fulfill({ json: { timezone: 'UTC', reminders: true, revision: 0 } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/?mode=course');
  await expect(page.getByRole('heading', { name: 'New course', exact: true })).toBeVisible();
  await shots('course-mode-entry-dark');
  await page.getByRole('button', { name: course.title, exact: true }).click();
  await expect(page.getByRole('log', { name: 'Course conversation' })).toContainText('Look for that break');
  expect(requests.filter(path => path.endsWith('/progress'))).toHaveLength(1);
  expect(requests.some(path => path.endsWith('/page') || path.endsWith('/reminders'))).toBe(false);
  await shots('course-study-dark');

  requests.length = 0;
  await page.goto('/progress?tab=courses&course=course-1&courseTab=progress');
  await expect(page.getByRole('heading', { name: 'Lessons to revisit' })).toBeVisible();
  await expect(page.getByText('Previously missed a planned date')).toBeVisible();
  expect(requests.filter(path => path.endsWith('/progress'))).toHaveLength(1);
  expect(requests.some(path => path.endsWith('/page') || path.endsWith('/mode') || path.endsWith('/reminders'))).toBe(false);
  await shots('course-progress-dark');
  await page.getByRole('button', { name: 'Reminder settings' }).click();
  await expect(page.getByRole('switch', { name: 'Course reminders' })).toBeChecked();
  expect(requests.filter(path => path.endsWith('/reminders'))).toHaveLength(1);
  await page.getByRole('button', { name: 'Study conversation' }).click();
  await expect(page.getByRole('log', { name: 'Course conversation' })).toContainText('Look for that break');
  expect(requests.filter(path => path.endsWith('/mode'))).toHaveLength(1);
});


test('an active course turn refreshes incrementally and preserves loaded earlier messages', async ({ page }) => {
  await workspace(page);
  const attempt = { id: 'attempt-1', revision: 1, number: 1, progress_version: 3, status: 'in_progress' };
  let updateRequested = false;
  await page.route('**/api/v1/courses?*', route => route.fulfill({ json: { items: [course], next_cursor: null } }));
  await page.route('**/api/v1/courses/course-1/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/progress')) return route.fulfill({ json: {
      course, attempt, history: [attempt], execution: { id: 'run-1', session_id: 'lesson-0', kind: 'initial' },
      lessons: [{ session_id: 'lesson-0', title: 'Isolated forms', kind: 'teaching', status: 'studying', assessment_requirement: 'none' }],
      activity: [],
    } });
    if (url.pathname.endsWith('/mode')) {
      const incremental = url.searchParams.get('incremental') === 'true';
      const older = url.searchParams.has('before');
      if (incremental) updateRequested = true;
      const message = (sequence: number, role: string, content: string) => ({ id: 'm' + sequence, sequence, role, content });
      return route.fulfill({ json: {
        conversation: { id: 'chat-1', revision: incremental ? 4 : 3 },
        items: older ? [message(1, 'assistant', 'First lesson recap.')] : incremental
          ? [message(3, 'user', 'How do I recognize this letter?'), message(4, 'assistant', 'Look for the dot pattern.')]
          : [message(3, 'user', 'How do I recognize this letter?')],
        has_more: !older && !incremental, next_cursor: !older && !incremental ? 3 : null,
        turn: { id: 'turn-1', attempt: 1, state: incremental ? 'SUCCEEDED' : 'RUNNING', can_stop: !incremental },
      } });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/?mode=course');
  await page.getByRole('button', { name: course.title, exact: true }).click();
  await page.getByRole('button', { name: 'Earlier messages' }).click();
  const log = page.getByRole('log', { name: 'Course conversation' });
  await expect(log).toContainText('Look for the dot pattern.');
  await expect(log).toContainText('First lesson recap.');
  await expect(log).toContainText('How do I recognize this letter?');
  expect(updateRequested).toBe(true);
});

test('progression rules are previewed before publishing', async ({ page }) => {
  await workspace(page);
  const commands: { confirm?: string; policy: string; allow_waivers: boolean }[] = [];
  await page.route('**/api/v1/courses/course-1/page?*', route => route.fulfill({ json: { course, sessions: lessons, next_cursor: null } }));
  await page.route('**/api/v1/courses/course-1/policy*', route => {
    const command = route.request().postDataJSON();
    commands.push(command);
    return route.fulfill({ json: { revision: command.confirm ? 2 : 1, digest: 'confirmed-policy', applied: !!command.confirm } });
  });
  await page.goto('/progress?tab=courses&course=course-1');
  await page.getByRole('button', { name: 'Edit progression rules' }).click();
  const dialog = page.getByRole('dialog', { name: 'Edit progression rules' });
  await dialog.getByRole('combobox', { name: 'Lesson order' }).click();
  await page.getByRole('option', { name: 'Flexible, with prerequisites' }).click();
  await dialog.getByRole('switch', { name: 'Allow skipped lessons to be waived' }).click();
  await dialog.getByRole('button', { name: 'Preview rules' }).click();
  await expect(dialog.getByRole('status')).toContainText('Future attempts will use these progression rules.');
  expect(commands).toHaveLength(1);
  await dialog.getByRole('button', { name: 'Apply rules' }).click();
  await expect(dialog).toHaveCount(0);
  expect(commands[1]).toEqual(expect.objectContaining({ policy: 'nonlinear', allow_waivers: true, confirm: 'confirmed-policy' }));
});


test('Courses reuses the collapsible Recents list and modal search', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await workspace(page);
  const completed = { ...course, id: 'course-2', title: 'Everyday Arabic vocabulary', status: 'completed' };
  const queries: string[] = [];
  await page.route('**/api/v1/courses?*', route => {
    const query = new URL(route.request().url()).searchParams.get('query') ?? '';
    queries.push(query);
    return route.fulfill({ json: { items: query ? [completed] : [course], next_cursor: null } });
  });
  await page.route('**/api/v1/courses/course-2/progress', route => route.fulfill({ json: {
    course: completed, attempt: null, history: [], lessons: [], activity: [],
  } }));
  await page.goto('/?mode=course');
  const list = page.getByRole('region', { name: 'Course list' });
  const heading = list.getByRole('button', { name: 'Courses', exact: true });
  const search = list.getByRole('button', { name: 'Search saved courses' });
  await expect(list.getByRole('button', { name: course.title })).toBeVisible();
  await heading.click();
  await expect(heading).toHaveAttribute('aria-expanded', 'false');
  await expect(list.getByRole('button', { name: course.title })).toHaveCount(0);
  await search.click();
  const modal = page.getByRole('dialog', { name: 'Search your courses' });
  const input = modal.getByRole('searchbox', { name: 'Search course titles and goals' });
  await expect(input).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(search).toBeFocused();
  await search.click();
  await input.fill('vocabulary');
  const hit = modal.getByRole('button', { name: /Everyday Arabic vocabulary/ });
  await expect(hit).toBeVisible();
  if (process.env.COURSE_SCREENSHOTS) await page.screenshot({
    path: process.env.COURSE_SCREENSHOTS + '/course-search-shared.png', animations: 'disabled',
  });
  await hit.click();
  await expect(modal).toHaveCount(0);
  await expect(page.getByRole('heading', { name: completed.title })).toBeVisible();
  await heading.click();
  await expect(list.getByRole('region', { name: 'Completed courses' }).getByRole('button', { name: completed.title }))
    .toHaveAttribute('aria-current', 'page');
  expect(queries).toContain('vocabulary');
});


test('learning stats load in Settings and course stats stay in Course Progress', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await workspace(page);
  let overviewReads = 0, selfDirectedReads = 0;
  const study = { study_minutes: 142, sessions_logged: 8, study_days: 4, tests_graded: 2, test_accuracy: 87.5 };
  await page.route('**/api/v1/courses/overview', route => {
    overviewReads++;
    return route.fulfill({ json: { ...study, courses_completed: 2, courses_saved: 3, lessons_finished: 7,
      recently_completed: [{ id: course.id, title: course.title, completed_at: '2026-11-10T10:00:00Z' }] } });
  });
  await page.route('**/api/v1/learning/stats', route => {
    selfDirectedReads++;
    return route.fulfill({ json: { chats: 14, completed_replies: 42, chat_days: 8, tests_graded: 3, test_accuracy: 75 } });
  });
  await page.route('**/api/v1/courses/course-1/progress?*', route => {
    expect(new URL(route.request().url()).searchParams.get('include_stats')).toBe('true');
    const attempt = { id: 'attempt-1', revision: 1, number: 1, progress_version: 5, status: 'in_progress' };
    return route.fulfill({ json: {
      course, attempt, history: [attempt], stats: { ...study, test_accuracy: 81.3, days_since_start: 12,
        lesson_scores: { [lessons[0].id]: 87.5, 'joining-1': 75 } },
      lessons: [
        ...lessons.map((lesson, i) => ({ session_id: lesson.id, title: lesson.title,
          module_id: lesson.module_id, module_title: lesson.module_title,
          status: i === 0 ? 'completed' : 'skipped', missed_count: i })),
        { session_id: 'joining-1', title: 'Join letters in a word', module_id: 'module-2', module_title: 'Joining', status: 'completed' },
        { session_id: 'joining-2', title: 'Read a new word', module_id: 'module-2', module_title: 'Joining', status: 'not_started' },
      ].map(lesson => ({ ...lesson, kind: 'teaching', assessment_requirement: 'none' })),
      activity: [],
    } });
  });
  await page.goto('/settings');
  await expect(page.getByRole('tab', { name: 'Profile & preferences' })).toBeVisible();
  expect(overviewReads).toBe(0);
  await page.getByRole('tab', { name: 'Learning stats' }).click();
  await expect(page.getByText('Your learning in numbers')).toBeVisible();
  await expect(page.getByText('87.5%', { exact: true })).toBeVisible();
  await expect(page.getByText('2 h 22 min', { exact: true })).toBeVisible();
  if (process.env.COURSE_SCREENSHOTS) await page.screenshot({
    path: process.env.COURSE_SCREENSHOTS + '/learning-stats-settings.png', animations: 'disabled',
  });
  expect(selfDirectedReads).toBe(0);
  await page.getByRole('tab', { name: 'Self-directed' }).click();
  await expect(page.getByText('Chats explored', { exact: true })).toBeVisible();
  await expect(page.getByText('75%', { exact: true })).toBeVisible();
  await expect(page.getByText('Courses completed', { exact: true })).toHaveCount(0);
  if (process.env.COURSE_SCREENSHOTS) await page.screenshot({
    path: process.env.COURSE_SCREENSHOTS + '/self-directed-learning-stats.png', animations: 'disabled',
  });
  await page.getByRole('tab', { name: 'Courses', exact: true }).click();
  await expect(page.getByText('87.5%', { exact: true })).toBeVisible();
  expect(selfDirectedReads).toBe(1);
  await page.getByRole('link', { name: course.title }).click();
  await expect(page.getByText('Days since first start', { exact: true })).toBeVisible();
  await expect(page.getByRole('definition').filter({ hasText: /^50%$/ })).toBeVisible();
  await expect(page.getByText('Missed lessons', { exact: true })).toBeVisible();
  await expect(page.getByText('Skipped lessons', { exact: true })).toBeVisible();
  const charts = page.getByRole('region', { name: 'Progress by module' });
  await expect(charts.getByText('1 completed', { exact: true })).toHaveCount(2);
  await expect(charts.getByText('1 skipped', { exact: true })).toBeVisible();
  const grades = page.getByRole('region', { name: 'Lesson assessment scores' });
  await expect(grades.locator('svg.recharts-surface').first()).toBeVisible();
  await grades.getByText('View scores by lesson').click();
  await expect(grades.getByRole('definition').filter({ hasText: /^87\.5%$/ })).toBeVisible();
  await expect(grades.getByRole('definition').filter({ hasText: /^75%$/ })).toBeVisible();
  expect(overviewReads).toBe(1);
  if (process.env.COURSE_SCREENSHOTS) await page.screenshot({
    path: process.env.COURSE_SCREENSHOTS + '/course-progress-stats.png', animations: 'disabled',
  });
  if (process.env.COURSE_SCREENSHOTS) await charts.locator('..').screenshot({
    path: process.env.COURSE_SCREENSHOTS + '/course-outcome-charts.png', animations: 'disabled',
  });
  await page.setViewportSize({ width: 390, height: 850 });
  await expect(grades.locator('svg.recharts-surface').first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
