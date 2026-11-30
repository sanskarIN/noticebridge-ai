import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
const fixtures = resolve(process.cwd(), '../devtools/comparison-drift');

async function upload(page: import('@playwright/test').Page, name: string, fixture: string) {
  await page.getByLabel(name).setInputFiles(resolve(fixtures, `${fixture}.json`));
}

test.beforeEach(async ({ page }) => {
  await page.goto('/comparison-drift.html');
});

test('a saved drift report is reproduced in the browser from private reports', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  await upload(page, 'Later comparison JSON', 'candidate');
  await upload(page, 'Earlier checked finding IDs', 'selection');
  await upload(page, 'Saved drift JSON to verify', 'expected');
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  await expect(page.getByRole('heading', { name: 'Comparison drift audit' })).toBeVisible();
  await expect(page.getByText('Imported audit independently reproduced')).toBeVisible();
  await expect(page.getByText('2 of 2 differences match filters.')).toBeVisible();
  await expect(page.getByText('Previously checked items requiring review')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Inspect evidence IDs' }).first()).toBeVisible();
});

test('filters preserve source-linked evidence and details', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  await upload(page, 'Later comparison JSON', 'candidate');
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  await page.getByLabel('Difference type').selectOption('changed_machine_conclusion');
  await expect(page.getByText('1 of 2 differences match filters.')).toBeVisible();
  await page.getByRole('button', { name: 'Inspect evidence IDs' }).first().click();
  await expect(page.getByText('Earlier finding IDs')).toBeVisible();
  await expect(page.getByText('Human review is required.')).toBeVisible();
  await page.getByLabel('Difference type').selectOption('all');
  await page.getByLabel('Search differences').fill('not-real-id');
  await expect(page.getByText('0 of 2 differences match filters.')).toBeVisible();
});

test('forged imported audits fail rather than rendering misleading metrics', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  await upload(page, 'Later comparison JSON', 'candidate');
  const expected = JSON.parse(await readFile(resolve(fixtures, 'expected.json'), 'utf-8'));
  expected.release_approved = true;
  await page.getByLabel('Saved drift JSON to verify').setInputFiles({
    name: 'forged.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(expected)),
  });
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Comparison drift audit' })).toHaveCount(0);
});

test('different document fingerprints are rejected before showing a result', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  const candidate = JSON.parse(await readFile(resolve(fixtures, 'candidate.json'), 'utf-8'));
  candidate.documents[0].sha256 = 'f'.repeat(64);
  await page.getByLabel('Later comparison JSON').setInputFiles({
    name: 'mismatch.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(candidate)),
  });
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Comparison drift audit' })).toHaveCount(0);
});

test('file changes invalidate earlier audit results', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  await upload(page, 'Later comparison JSON', 'candidate');
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  await expect(page.getByRole('heading', { name: 'Comparison drift audit' })).toBeVisible();
  await upload(page, 'Later comparison JSON', 'baseline');
  await expect(page.getByRole('heading', { name: 'Comparison drift audit' })).toHaveCount(0);
  await expect(page.getByText('Choose the earlier and later comparison exports')).toBeVisible();
});

test('safe summary download is separate from full private audit', async ({ page }) => {
  await upload(page, 'Earlier comparison JSON', 'baseline');
  await upload(page, 'Later comparison JSON', 'candidate');
  await page.getByRole('button', { name: 'Compare saved analyses' }).click();
  const transfer = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export quote-free summary' }).click();
  const file = await transfer;
  expect(file.suggestedFilename()).toBe('noticebridge-drift-summary.json');
});
