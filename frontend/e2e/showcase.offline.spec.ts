import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';

test('static showcase opens the evidence and exports a labeled report without an API', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./');
  await expect(page.getByRole('button', { name: /Compare documents/ })).toHaveCount(0);
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  await expect(page.getByText('Saved comparison from the NoticeBridge engine · Fictional notices')).toBeVisible();
  await page.getByRole('button', { name: /Inspect finding: Deadline moved 6 days earlier/ }).click();
  const target = page.locator('#finding-f1');
  await expect(target).toBeFocused();
  await target.getByRole('button', { name: /Open PDF page/ }).last().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.locator('.evidence-highlight')).toBeInViewport({ ratio: 1 });
  await expect(dialog.getByRole('button', { name: /Close preview/ })).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Escape');
  await target.getByRole('button', { name: 'Compare source pages' }).click();
  await expect(dialog.locator('.evidence-highlight')).toHaveCount(2);
  await expect(dialog.locator('.preview-quote')).toHaveText([
    'Application deadline: 19 December 2026', 'Application deadline: 13 December 2026',
  ]);
  await page.keyboard.press('Escape');
  const fee = page.locator('#finding-f2');
  await fee.getByRole('button', { name: 'Compare source pages' }).click();
  await expect(dialog.locator('.preview-quote')).toHaveText([
    'Application fee: Rs. 500', 'Application fee: Rs. 350',
  ]);
  await page.keyboard.press('Escape');
  const interview = page.locator('#finding-f3');
  await expect(interview.locator('.value-outcome')).toHaveText('Date: Uncertain');
  await expect(interview.locator('mark')).toHaveCount(0);
  await target.getByRole('checkbox').check();
  const downloadReady = page.waitForEvent('download');
  await page.getByRole('button', { name: /Export evidence report/ }).click();
  const report = JSON.parse(await readFile(await (await downloadReady).path(), 'utf8'));
  expect(report.comparison_source).toBe('showcase');
  expect(report.automatic_ocr).toBe(false);
  expect(report.review).toEqual(['f1']);
  expect(report.documents).toHaveLength(2);
  expect(report.findings).toEqual(expect.arrayContaining([
    expect.objectContaining({ id: 'f2', field_changes: [expect.objectContaining({
      kind: 'amount', outcome: 'changed',
      original: expect.objectContaining({ canonical: 'INR 500.00' }),
      revised: expect.objectContaining({ canonical: 'INR 350.00' }),
    })] }),
    expect.objectContaining({ id: 'f3', field_changes: [expect.objectContaining({
      kind: 'date', outcome: 'uncertain',
      original: expect.objectContaining({ canonical: null, confidence: 'ambiguous' }),
      revised: expect.objectContaining({ canonical: null, confidence: 'ambiguous' }),
    })] }),
  ]));
  expect(apiCalls).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});

test('static GitHub Pages-style batch inspector reads a local partial index without an API', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./?view=batch');
  await expect(page.getByRole('heading', { name: 'Inspect a saved batch' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '1. Choose index.json' })).toBeVisible();

  const index = {
    format: 'noticebridge-batch-index',
    version: 1,
    manifest_sha256: 'a'.repeat(64),
    case_count: 1,
    completed_count: 0,
    complete: false,
    authority_verified: false,
    status_counts: {
      confirmed_change: 0, possible_change: 0, contradiction: 0, missing_information: 0,
    },
    cases: [],
  };
  await page.getByLabel('Batch index (up to 128 KiB)').setInputFiles({
    name: 'index.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(index)),
  });
  await expect(page.getByText(/Incomplete batch: the index records only a completed prefix/))
    .toBeVisible();
  await expect(page.getByText(/0 of 1 cases saved/)).toBeVisible();
  expect(apiCalls).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(321);

  await page.getByRole('link', { name: 'Return to comparison' }).click();
  await expect(page.getByRole('heading', { name: 'Know when a notice changes.' })).toBeVisible();
  expect(apiCalls).toEqual([]);
});
