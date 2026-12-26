import { expect, test } from '@playwright/test';

test('report miss hands off to opt-in embedded PDF text search for an unchanged detail', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/?view=compare');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeVisible();
  // Live mode may request the initial comparison. The follow-up must stay local.
  const origin = new URL(page.url()).origin;
  const calls: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/') ||
        ((url.protocol === 'http:' || url.protocol === 'https:') && url.origin !== origin)) {
      calls.push(request.url());
    }
  });
  const reportInput = page.getByLabel('Your question', { exact: true });
  const findings = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
  const ask = page.getByRole('button', { name: 'Ask', exact: true });
  await reportInput.fill('photograph');
  await ask.click();
  await expect(findings.getByRole('heading', { name: 'This comparison does not answer that' })).toBeVisible();
  await expect(findings.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
  const handoff = findings.getByRole('link', { name: 'Search the PDFs' });
  await expect(handoff).toBeVisible();
  await expect(findings).toContainText('This answer does not tell you whether the detail is missing from the notices.');
  await expect(findings).toContainText('This searches selectable text only, not images or scans.');
  const textInput = page.getByLabel('Question about printed PDF text');
  await expect(textInput).toHaveCount(0);
  await expect(reportInput).toBeFocused();

  await handoff.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Search inside the PDFs' })).toBeFocused();
  await expect(textInput).toHaveCount(0);
  await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
  await expect(textInput).toBeFocused();
  const textLog = page.getByRole('log', { name: 'Local PDF text questions' });
  await expect(textLog.getByRole('article')).toHaveCount(0);
  await textInput.fill('photograph');
  await page.getByRole('button', { name: 'Search text' }).click();
  await expect(textLog).toContainText('Required documents: photograph and identity card');
  await expect(textLog).toContainText('Original · Page 1');
  await expect(textLog).toContainText('Revised · Page 1');
  expect(calls).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});

test('an answered report question does not keep a recovery link from the prior miss', async ({ page }) => {
  await page.goto('/?view=compare');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const input = page.getByLabel('Your question', { exact: true });
  const ask = page.getByRole('button', { name: 'Ask', exact: true });
  const findings = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
  await input.fill('photograph');
  await ask.click();
  const handoff = findings.getByRole('link', { name: 'Search the PDFs' });
  await expect(handoff).toHaveCount(1);

  await input.fill('Which deadlines changed?');
  await ask.click();
  await expect(findings.getByRole('heading', { name: 'Referenced source passages' })).toBeVisible();
  await expect(handoff).toHaveCount(0);
  await expect(page.getByLabel('Question about printed PDF text')).toHaveCount(0);
});
