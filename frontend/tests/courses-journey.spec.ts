
import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import { fillProfile } from './profile-helpers';

test('publishes, studies, and repeats a course through the real API and database', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  const title = 'Reading joined Arabic words';
  await page.goto('/register');
  await page.getByLabel('Username', { exact: true }).fill('course_' + randomUUID().slice(0, 8));
  await page.getByLabel('Password', { exact: true }).fill('a long course test passphrase');
  await page.getByRole('button', { name: 'Create account', exact: true }).click();
  await fillProfile(page);
  await page.getByRole('button', { name: 'Skip for now', exact: true }).click();
  await expect(page.getByRole('navigation', { name: 'Workspace' })).toBeVisible();

  await page.goto('/?mode=course');
  await page.getByRole('button', { name: 'Create a course' }).click();
  await page.getByRole('textbox', { name: 'What do you want to learn?' }).fill(title);
  await page.getByRole('combobox', { name: 'Lessons', exact: true }).click();
  await page.getByRole('option', { name: '1', exact: true }).click();
  await page.getByRole('button', { name: 'Generate outline' }).click();
  await expect(page.getByRole('button', { name: 'Publish course' })).toBeVisible({ timeout: 12_000 });
  await page.getByRole('button', { name: 'Publish course' }).click();
  await expect(page.getByRole('heading', { name: title })).toBeVisible();
  await expect(page.getByRole('heading', { name: /Read joined letters/ })).toBeVisible();
  const outlineUrl = page.url();

  await page.goto('/?mode=course');
  await expect(page.getByRole('heading', { name: 'New course' })).toBeVisible();
  await page.getByRole('button', { name: title, exact: true }).click();
  await page.getByRole('button', { name: 'Start course', exact: true }).click();
  await page.getByRole('button', { name: 'Course difficulty' }).click();
  const difficulty = page.getByRole('dialog', { name: 'Course difficulty' });
  await difficulty.getByRole('combobox', { name: 'Default for teaching lessons' }).click();
  await difficulty.getByRole('option', { name: 'More challenge' }).click();
  await difficulty.getByRole('button', { name: 'Save difficulty' }).click();
  await page.getByRole('button', { name: 'Start lesson', exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Lesson guidance' })).toHaveText('More challenge');
  await expect(page.getByRole('button', { name: 'Finish lesson', exact: true })).toHaveCount(0);
  const queued = page.waitForResponse(response => response.request().method() === 'POST' && /courses\/.+\/assessment$/.test(response.url()));
  await page.getByRole('button', { name: 'Take final assessment', exact: true }).click();
  const receipt = await queued;
  expect(receipt.status()).toBe(202);
  const jobId = (await receipt.json()).id;
  const api = 'http://127.0.0.1:18003/api/v1/assessments';
  const headers = { Origin: 'http://127.0.0.1:15173' };
  let job!: { state: string; result: { id: string; questions: { id: string }[]; assessment?: { id: string; questions: { id: string }[] } } };
  await expect.poll(async () => {
    job = await (await page.request.get(api + '/generation-jobs/' + jobId)).json();
    return job.state;
  }, { timeout: 15_000 }).toBe('completed');
  const paper = job.result.assessment ?? job.result;
  const attemptResponse = await page.request.post(api + '/' + paper.id + '/attempts', {
    headers, data: { client_request_id: randomUUID() },
  });
  expect(attemptResponse.ok()).toBeTruthy();
  const attempt = await attemptResponse.json();
  const answers = Object.fromEntries(paper.questions.map((item: { id: string; options?: { id: string }[]; answer_mode?: string }) => [
    item.id, item.answer_mode === 'multiple_choice' ? item.options?.slice(0, 2).map(option => option.id).join(',')
      : item.options?.[0]?.id ?? 'A supported explanation.',
  ]));
  const submission = await page.request.post(api + '/attempts/' + attempt.id + '/submission', {
    headers, data: { expected_revision: attempt.revision, client_request_id: randomUUID(), answers, assistance: 'independent' },
  });
  expect(submission.ok()).toBeTruthy();
  await expect.poll(async () => (await (await page.request.get(api + '/attempts/' + attempt.id)).json()).state,
    { timeout: 15_000 }).toBe('graded');
  const selfDirected = await page.request.get('http://127.0.0.1:18003/api/v1/learning/stats');
  expect(selfDirected.ok()).toBeTruthy();
  expect(await selfDirected.json()).toEqual({
    chats: 0, completed_replies: 0, chat_days: 0, tests_graded: 0, test_accuracy: null,
  });
  await page.getByRole('button', { name: 'Check assessment status' }).click();
  await page.getByRole('button', { name: 'Finish lesson', exact: true }).click();
  await expect(page.getByRole('progressbar', { name: 'Lessons completed' })).toHaveAttribute('aria-valuenow', '1');
  await expect(page.getByText('You’ve reached the end of this attempt.', { exact: false })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Lesson assessment' })).toBeVisible();
  const question = page.getByRole('textbox', { name: 'Ask Mentra about this lesson' });
  await question.fill('Why did I lose a mark in the final assessment?');
  const submitted = page.waitForResponse(response => response.request().method() === 'POST' && response.url().endsWith('/mode/turns'));
  await page.getByRole('button', { name: 'Send message' }).click();
  expect((await submitted).status()).toBe(202);
  await expect(page.getByText('Mentra is responding…', { exact: true })).toHaveCount(0, { timeout: 12_000 });
  await expect(page.getByRole('progressbar', { name: 'Lessons completed' })).toHaveAttribute('aria-valuenow', '1');
  await page.getByRole('button', { name: 'Repeat course' }).click();
  await expect(page.getByRole('progressbar', { name: 'Lessons completed' })).toHaveAttribute('aria-valuenow', '0');

  await page.goto(outlineUrl + '&courseTab=progress');
  await page.getByRole('combobox', { name: 'Course attempt' }).click();
  await page.getByRole('option', { name: 'Attempt 1 · completed' }).click();
  await expect(page.getByRole('progressbar', { name: 'Lessons completed' })).toHaveAttribute('aria-valuenow', '1');
  await expect(page.getByRole('button', { name: 'Start lesson' })).toHaveCount(0);
  const grades = page.getByRole('region', { name: 'Lesson assessment scores' });
  await grades.getByText('View scores by lesson').click();
  await expect(grades.locator('dd')).toHaveCount(1);
  await page.goto('/settings?tab=stats');
  await page.getByRole('tab', { name: 'Self-directed' }).click();
  await expect(page.getByText('Chats explored', { exact: true })).toBeVisible();
  await expect(page.getByText('Appears after your first graded assessment')).toBeVisible();
});
