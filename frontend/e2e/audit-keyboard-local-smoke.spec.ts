import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { quotedExcerpt } from '../src/chat/language.ts';
import { MAX_CITATION_LENGTH } from '../src/chat/types.ts';

test('local audit shows a verified display excerpt without upgrading it to an exact quote', async ({ page }) => {
  const readFixture = (name: string) => readFile(
    new URL('../../devtools/chat-audit/' + name + '.json', import.meta.url), 'utf8',
  );
  const report = JSON.parse(await readFixture('report'));
  const transcript = JSON.parse(await readFixture('transcript'));
  const cited = transcript.exchanges[0].answer.citations[0];
  const raw = 'Application  deadline: 17 February 2027. ' + 'A'.repeat(850);
  report.findings[0][cited.document_id].text = raw;
  cited.text = quotedExcerpt(raw, MAX_CITATION_LENGTH);
  const nonLocal: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.origin !== 'http://127.0.0.1:5173' || url.pathname.startsWith('/api/')) {
      nonLocal.push(request.url());
    }
  });
  await page.goto('/chat-audit.html');
  await page.getByLabel(/Comparison report JSON/).setInputFiles({
    name: 'fictional-report.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(report)),
  });
  await page.getByLabel(/Exported chat transcript JSON/).setInputFiles({
    name: 'fictional-transcript.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(transcript)),
  });
  await page.getByRole('button', { name: 'Verify recorded citations' }).click();
  await expect(page.getByRole('heading', { name: '2. Citation verification results' })).toBeVisible();
  await expect(page.getByText('Saved-report display excerpt', { exact: true })).toBeVisible();
  await expect(page.getByText('Exact saved-report quotation', { exact: true })).toBeVisible();
  await page.getByLabel('Citation review status').selectOption('unsupported');
  await expect(page.getByText('Saved-report display excerpt', { exact: true })).toHaveCount(0);
  expect(nonLocal).toEqual([]);
});
