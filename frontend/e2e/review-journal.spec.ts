import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const files = join(import.meta.dirname, '../../devtools');
const packet = () => readFileSync(join(files, 'review/synthetic-packet.json'));
const journal = (name: string) => readFileSync(join(files, `journal/${name}.json`));

async function openHistory(page: import('@playwright/test').Page) {
  await page.goto('/review-journal.html');
  await expect(page.getByRole('heading', { name: 'Review history you can verify.' })).toBeVisible();
  await page.getByLabel('Blinded review packet JSON').setInputFiles({
    name: 'packet.json', mimeType: 'application/json', buffer: packet(),
  });
  await expect(page.getByRole('status').filter({ hasText: /Packet checked/ })).toBeVisible();
}

async function importJournal(page: import('@playwright/test').Page, name: string) {
  await page.getByLabel('Review journal JSON').setInputFiles({
    name: `${name}.json`, mimeType: 'application/json', buffer: journal(name),
  });
}

test('offline review-history page has visible limitations and no implicit authority claims', async ({ page }) => {
  await page.goto('/review-journal.html');
  await expect(page.getByRole('heading', { name: /Review history you can verify/ })).toBeVisible();
  await expect(page.getByText(/cannot authenticate the reviewer/)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Review sources' })).toHaveAttribute('href',
    '/independent-review.html');
});

test('review packet must be present before a journal can be loaded', async ({ page }) => {
  await page.goto('/review-journal.html');
  await expect(page.getByLabel('Review journal JSON')).toBeDisabled();
});

test('imports a Python-created event journal and verifies its hash chain', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  await expect(page.getByText(/VERIFIED LOCAL STRUCTURE/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Append-only review history' })).toBeVisible();
  await expect(page.getByText(/2 matching events/)).toBeVisible();
  await expect(page.locator('.journal-events').getByText('Source decision updated')).toBeVisible();
  await expect(page.getByText('Private note edit recorded; content hidden in history view.')).toBeVisible();
});

test('progress page exposes review counts without disclosing reviewer notes', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  await page.getByRole('button', { name: 'Progress' }).click();
  await expect(page.getByRole('heading', { name: 'Human review progress' })).toBeVisible();
  await expect(page.getByText('Not currently valid')).toBeVisible();
  await expect(page.getByText('2', { exact: true }).first()).toBeVisible();
  await expect(page.getByText('Rechecked source footnote')).toHaveCount(0);
});

test('summary export is quote-free and does not contain source passages', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export quote-free summary' }).click();
  const result = await download;
  expect(result.suggestedFilename()).toBe('noticebridge-review-summary.json');
  const readable = await result.path();
  expect(readable).not.toBeNull();
  const contents = readFileSync(readable!, 'utf8');
  expect(contents).not.toContain('Application deadline');
  expect(contents).not.toContain('Rechecked source footnote');
  expect(JSON.parse(contents).authority_verified).toBe(false);
});

test('completed review export stays disabled for an unattested journal', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  await expect(page.getByRole('button', { name: 'Export completed submission' })).toBeDisabled();
});

test('tampered imported journal fails closed and does not show review state', async ({ page }) => {
  await openHistory(page);
  const data = JSON.parse(journal('python-journal').toString('utf8'));
  data.events[0].payload.note = 'Tampered without recomputing digest';
  await page.getByLabel('Review journal JSON').setInputFiles({
    name: 'altered.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(data)),
  });
  await expect(page.getByRole('alert')).toContainText(/digest differs/i);
  await expect(page.getByRole('heading', { name: 'Append-only review history' })).toHaveCount(0);
});

test('source packet switch invalidates previously shown review history', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  await expect(page.getByText(/2 matching events/)).toBeVisible();
  const p = JSON.parse(packet().toString('utf8'));
  p.batch_key = 'another-batch';
  await page.getByLabel('Blinded review packet JSON').setInputFiles({
    name: 'other-packet.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(p)),
  });
  await expect(page.getByRole('heading', { name: 'Append-only review history' })).toHaveCount(0);
});

test('disjoint offline forks merge without automatic human attestation', async ({ page }) => {
  await openHistory(page);
  for (const [label, filename] of [
    ['Shared base journal', 'base-journal'],
    ['first edited journal', 'first-journal'],
    ['second edited journal', 'second-journal'],
  ]) {
    await page.getByLabel(label).setInputFiles({
      name: filename + '.json', mimeType: 'application/json', buffer: journal(filename),
    });
  }
  await page.getByRole('button', { name: 'Check and merge disjoint edits' }).click();
  await expect(page.getByText(/Forks merged into a new unsigned history/)).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save private merged JSON' }).click();
  const file = await download;
  const saved = JSON.parse(readFileSync((await file.path())!, 'utf8'));
  expect(saved.events).toHaveLength(2);
  expect(saved.events.every((event: { action: string }) => event.action === 'note')).toBe(true);
  expect(saved.authority_verified).toBe(false);
});

test('keyboard navigation reaches import and progress buttons', async ({ page }) => {
  await openHistory(page);
  await importJournal(page, 'python-journal');
  const progress = page.getByRole('button', { name: 'Progress' });
  await progress.focus();
  await expect(progress).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Human review progress' })).toBeVisible();
});

test('local page does not send private review data to third party endpoints', async ({ page }) => {
  const outgoing: string[] = [];
  page.on('request', request => {
    if (!new URL(request.url()).hostname.match(/^(?:127\.0\.0\.1|localhost)$/)) {
      outgoing.push(request.url());
    }
  });
  await openHistory(page);
  await importJournal(page, 'python-journal');
  await page.getByRole('button', { name: 'Progress' }).click();
  expect(outgoing).toEqual([]);
});
