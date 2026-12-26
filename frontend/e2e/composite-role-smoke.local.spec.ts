import { expect, test } from '@playwright/test';
import type { Report } from '../src/comparison';
import { feePdf } from './fee-source-fixtures.mjs';

test('role-scoped report answers and full PDF mode preserve precise local evidence', async ({ page }) => {
  const condition = 'The revised deadline applies only if the council approves.';
  const fixture = { title: 'Fictional launch notices',
    original: ['Application deadline: 10 February 2027.'],
    revised: ['Application deadline: 17 February 2027.', condition],
  };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: role + '-integration.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  const pending = page.waitForResponse(response =>
    response.url().endsWith('/api/compare') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Compare documents' }).click();
  const response = await pending;
  expect(response.ok()).toBe(true);
  // The app defaults to deterministic native text extraction. Fail this
  // regression if it ever depends on OCR, semantic pairing or issuer trust.
  const report: Report = await response.json();
  expect(report.semantic_assistance).toBe('not_requested');
  expect(report.automatic_ocr).toBe(false);
  const finding = report.findings.find(item => item.revised?.text === fixture.revised[0]);
  expect(finding).toMatchObject({
    category: 'deadline', match_method: 'deterministic', authority_verified: false,
    original: { text: fixture.original[0], document_id: 'original', page: 1 },
    supporting_evidence: [expect.objectContaining({
      text: condition, document_id: 'revised', page: 1, filename: 'revised-integration.pdf',
      extraction_method: 'native',
    })],
  });

  const postCompareApiCalls: string[] = [];
  page.on('request', request => { if (/\/api\//u.test(request.url())) postCompareApiCalls.push(request.url()); });
  await page.getByLabel('Your question').fill('Which application deadlines changed?');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  const reportLog = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
  await expect(reportLog).toContainText('10 February 2027');
  await expect(reportLog).toContainText('17 February 2027');
  await expect(reportLog).toContainText(condition);

  // Separate each exchange so a correct comparison cannot hide an
  // opposite-side value leaked into a single-source answer.
  for (const role of ['original', 'revised'] as const) {
    const opposite = role === 'original' ? 'revised' : 'original';
    const prompt = 'What is the application deadline in the ' + role + ' notice?';
    await page.getByLabel('Your question').fill(prompt);
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const answer = reportLog.locator('.chat-exchange').filter({ hasText: prompt });
    await expect(answer).toHaveCount(1);
    await expect(answer).toContainText(fixture[role][0]);
    await expect(answer).not.toContainText(fixture[opposite][0]);
    if (role === 'revised') await expect(answer).toContainText(condition);
    else await expect(answer).not.toContainText(condition);
  }

  await page.getByRole('button', { name: 'Index both PDF text layers' }).click();
  const question = page.getByLabel('Question about printed PDF text');
  await question.fill('Compare the application deadlines in the original and revised notices.');
  await question.press('Enter');
  const pdfLog = page.getByRole('log', { name: 'Local PDF text questions' });
  await expect(pdfLog).toContainText('The PDF text includes a deadline condition');
  await expect(pdfLog).toContainText(condition);
  await expect(pdfLog).toContainText('10 February 2027');
  await expect(pdfLog).toContainText('17 February 2027');
  expect(postCompareApiCalls).toEqual([]);
});
