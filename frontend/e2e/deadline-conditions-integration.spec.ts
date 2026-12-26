import { expect, test } from '@playwright/test';
import type { Report } from '../src/comparison';
import { feePdf } from './fee-source-fixtures.mjs';

test('comparison report and full PDF mode preserve the same local deadline condition', async ({ page }) => {
  const condition = 'The revised deadline applies only if the council approves.';
  const dates = { original: '10 February 2027', revised: '17 February 2027' };
  const fixture = { title: 'Fictional launch notices',
    original: [`Application deadline: ${dates.original}.`],
    revised: [`Application deadline: ${dates.revised}.`, condition],
  };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=compare');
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

  // A comparison may quote both notices, but a one-role question must not
  // render the opposite date or attribute its qualification to this role.
  for (const role of ['original', 'revised'] as const) {
    const opposite = role === 'original' ? 'revised' : 'original';
    const prompt = `What is the application deadline in the ${role} notice?`;
    await page.getByLabel('Your question').fill(prompt);
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const exchange = reportLog.locator('.chat-exchange').filter({ hasText: prompt });
    await expect(exchange).toHaveCount(1);
    const label = role === 'original' ? 'Original' : 'Revised';
    await expect(exchange).toContainText(`${label} passage:`);
    await expect(exchange).not.toContainText(dates[opposite]);
    await expect(exchange.locator('blockquote')).toHaveText(fixture[role]);
  }

  await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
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
