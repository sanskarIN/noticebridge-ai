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
  const example = page.getByRole('article', { name: 'Application deadline' });
  await expect(example).toContainText('Moved 6 days earlier');
  await expect(example.locator('time')).toHaveText(['19 December 2026', '13 December 2026']);
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  await expect(page.getByRole('region', { name: 'Sources at a glance' })).toContainText('Saved fictional example');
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
  await expect(page.getByRole('heading', { name: 'Compare two versions of a notice.' })).toBeVisible();
  expect(apiCalls).toEqual([]);
});

test('desktop demo presents the sample and comparison action without scrolling', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('./');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Compare two versions of a notice.');
  await expect(page.getByRole('article', { name: 'Application deadline' })).toBeInViewport({ ratio: 1 });
  const open = page.getByRole('button', { name: 'Try a fictional notice' });
  await expect(open).toBeInViewport({ ratio: 1 });
  await page.screenshot({ path: testInfo.outputPath('noticebridge-desktop.png') });
  await open.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Findings', exact: true })).toBeFocused();
});

test('paper workspace carries the design through findings, PDF evidence, and report Q&A', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const findings = page.getByRole('heading', { name: 'Findings', exact: true });
  await expect(findings).toBeFocused();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Fictional notice comparison');
  await expect(page.locator('.showcase-opening')).toHaveCount(0);
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(246, 244, 237)');
  const review = page.getByRole('navigation', { name: 'Choose what to review' })
    .getByRole('link', { name: /^Review changes\b/ });
  await expect(review).toBeVisible();
  await expect(review).toHaveAttribute('href', '#review-heading');
  await review.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Review findings', exact: true })).toBeFocused();
  await page.screenshot({ path: testInfo.outputPath('noticebridge-review.png') });
  await page.getByRole('button', { name: /Inspect finding: Deadline moved 6 days earlier/ }).click();
  const finding = page.locator('#finding-f1');
  await expect(finding).toHaveCSS('background-color', 'rgb(255, 254, 251)');
  const sourceButton = finding.getByRole('button', { name: 'Compare source pages' });
  await sourceButton.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toHaveCSS('background-color', 'rgb(255, 254, 251)');
  await expect(dialog.locator('.evidence-highlight')).toHaveCount(2);
  await page.keyboard.press('Escape');
  await expect(sourceButton).toBeFocused();
  await page.getByLabel('Your question').fill('Which deadlines changed?');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('Which deadlines changed?');
  await expect(page.locator('.chat-workbench')).toHaveCSS('background-color', 'rgb(255, 254, 251)');
  expect(apiCalls).toEqual([]);
});

test('theme controls persist across comparison and batch and reject low contrast', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('./');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('contrast');
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await page.getByLabel('Text', { exact: true }).fill('#f6f4ed');
  await expect(page.getByRole('button', { name: 'Apply custom theme' })).toBeDisabled();
  await expect(page.getByText('Text and accent need more contrast', { exact: false })).toBeVisible();
  await page.getByLabel('Background', { exact: true }).fill('#faf4e8');
  await page.getByLabel('Text', { exact: true }).fill('#172018');
  await page.getByLabel('Accent', { exact: true }).fill('#293e77');
  await page.getByRole('button', { name: 'Apply custom theme' }).click();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  await page.getByRole('link', { name: 'Batch review', exact: true }).click();
  await expect(page.locator('.batch-panel').first()).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  await page.reload();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(246, 244, 237)');
});
