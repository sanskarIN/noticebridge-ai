import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

test('uploaded PDF deadlines keep applicable page context in the UI and export', async ({ page }) => {
  const condition = 'The revised deadline applies only if the council approves.';
  const fixture = {
    title: 'Fictional scholarship notices',
    original: ['Application deadline: 10 January 2027.', 'Council approval is still pending.'],
    revised: ['Application deadline: 17 February 2027.', condition, 'The cycling club meets after class.'],
  };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=compare');
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: 'deadline-' + role + '.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  const pendingCompare = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/compare'));
  await page.getByRole('button', { name: 'Compare documents' }).click();
  expect((await pendingCompare).ok()).toBe(true);
  await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
  const input = page.getByLabel('Question about printed PDF text');
  await expect(input).toBeVisible();
  const apiCalls: string[] = [];
  page.on('request', request => { if (/\/api\//u.test(request.url())) apiCalls.push(request.url()); });
  await input.fill('What is the application deadline in the revised notice?');
  await input.press('Enter');
  const log = page.getByRole('log', { name: 'Local PDF text questions' });
  await expect(log).toContainText('The PDF text includes a deadline condition');
  await expect(log).toContainText('Nearby deadline wording on this page');
  await expect(log).toContainText(condition);
  await expect(log).not.toContainText('10 January 2027');
  await expect(log).not.toContainText('The cycling club');

  await input.fill('Compare the application deadlines in the original and revised notices.');
  await page.getByRole('button', { name: 'Search text' }).click();
  const comparison = log.getByRole('article').last();
  await expect(comparison).toContainText(fixture.original[0]);
  await expect(comparison).toContainText(fixture.revised[0]);
  await expect(comparison).not.toContainText(fixture.original[1]);
  await expect(comparison.getByText(condition, { exact: true })).toBeVisible();

  const pendingDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export text Q&A (JSON)' }).click();
  const content = JSON.parse(await readFile(await (await pendingDownload).path(), 'utf8'));
  expect(content.exchanges).toHaveLength(2);
  for (const exchange of content.exchanges) {
    expect(exchange.answer.status).toBe('incomplete');
    expect(exchange.answer.citations.find((c: { role: string }) => c.role === 'revised')).toMatchObject({
      page: 1, filename: 'deadline-revised.pdf', text: fixture.revised[0], conditionContext: [condition],
    });
  }
  expect(content.exchanges[1].answer.citations.find((c: { role: string }) => c.role === 'original').conditionContext)
    .toBeUndefined();

  await comparison.getByRole('listitem').filter({ hasText: condition })
    .getByRole('button', { name: 'Open source PDF page' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  expect(apiCalls).toEqual([]);
});
