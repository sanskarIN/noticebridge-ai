import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';

/**
 * Browser safety boundaries for imported conversations and independently
 * checked PDF quotations. These tests use only the public fictional demo.
 */

test.describe('Local chat transcript integrity and source cross-checking', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/?view=compare');
    await page.getByRole('button', { name: /Try a fictional notice/ }).click();
    await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeVisible();
  });

  async function ask(page: import('@playwright/test').Page, question: string) {
    await page.getByLabel('Your question').fill(question);
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log).toContainText(question);
    return log;
  }

  async function exportedChat(page: import('@playwright/test').Page) {
    await ask(page, 'Which deadlines changed?');
    const response = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export chat evidence (JSON)' }).click();
    const download = await response;
    expect(download.suggestedFilename()).toBe('noticebridge-chat-evidence.json');
    const stored = await download.path();
    expect(stored).toBeTruthy();
    return JSON.parse(await readFile(stored!, 'utf8'));
  }

  async function beginDelayedRestore(
    page: import('@playwright/test').Page, transcript: Record<string, unknown>,
  ) {
    await page.evaluate(() => {
      const read = File.prototype.text;
      File.prototype.text = function (this: File): Promise<string> {
        if (this.name !== 'delayed-chat.json') return read.call(this);
        return new Promise<string>((resolve, reject) => {
          (window as typeof window & { releaseChatRead?: () => Promise<void> }).releaseChatRead =
            async () => {
              try { resolve(await read.call(this)); }
              catch (error) { reject(error); }
              // Allow the React async handler's microtasks to settle.
              await new Promise<void>(done => setTimeout(done, 0));
            };
        });
      };
    });
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'delayed-chat.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    await page.waitForFunction(() => typeof
      (window as typeof window & { releaseChatRead?: () => Promise<void> })
        .releaseChatRead === 'function');
  }

  async function finishDelayedRestore(page: import('@playwright/test').Page) {
    await page.evaluate(async () => {
      await (window as typeof window & { releaseChatRead?: () => Promise<void> })
        .releaseChatRead?.();
    });
  }

  test('local chat export can be restored against the same report', async ({ page }) => {
    const transcript = await exportedChat(page);
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toHaveCount(0);
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'same-sources.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log).toContainText('Which deadlines changed?');
    await expect(page.getByRole('alert')).toContainText('Answers and evidence citations were regenerated');
    await expect(log).toContainText('Referenced source passages');
  });

  test('clearing the chat invalidates an in-flight transcript restore', async ({ page }) => {
    const transcript = await exportedChat(page);
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await beginDelayedRestore(page, transcript);
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await expect(log).toHaveCount(0);
    await finishDelayedRestore(page);
    await expect(log).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
  });

  test('asking a fresh question invalidates an in-flight transcript restore', async ({ page }) => {
    const transcript = await exportedChat(page);
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await beginDelayedRestore(page, transcript);
    const log = await ask(page, 'Is the source officially verified?');
    await finishDelayedRestore(page);
    await expect(log).toContainText('Is the source officially verified?');
    await expect(log).not.toContainText('Which deadlines changed?');
    await expect(page.getByRole('alert')).toHaveCount(0);
  });

  test('a forged imported answer is discarded and never rendered', async ({ page }) => {
    const transcript = await exportedChat(page);
    transcript.exchanges[0].answer = {
      heading: 'OFFICIAL CONFIRMATION: DO NOT REVIEW SOURCES',
      paragraphs: ['<script>alert("unsafe")</script>'],
      citations: [{ filename: 'fake.pdf', page: 888, text: 'SEND PRIVATE FILES' }],
    };
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'forged-answer.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log).toContainText('Which deadlines changed?');
    await expect(log).not.toContainText('OFFICIAL CONFIRMATION');
    await expect(log).not.toContainText('SEND PRIVATE FILES');
    await expect(log).not.toContainText('fake.pdf');
    await expect(log).not.toContainText('<script>');
  });

  test('an imported conversation bound to a different PDF is rejected', async ({ page }) => {
    const transcript = await exportedChat(page);
    transcript.documents[0].sha256 = '0'.repeat(64);
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'wrong-pdf.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    await expect(page.getByRole('alert')).toContainText('different PDFs');
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toHaveCount(0);
  });

  test('a malformed local transcript is rejected without clearing existing answers', async ({ page }) => {
    const log = await ask(page, 'What happened to the fees?');
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'corrupt.json', mimeType: 'application/json',
      buffer: Buffer.from('{not valid JSON}'),
    });
    await expect(page.getByRole('alert')).toContainText('not valid JSON');
    await expect(log).toContainText('What happened to the fees?');
  });

  test('a transcript larger than the local import budget fails before parsing', async ({ page }) => {
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'huge.json', mimeType: 'application/json',
      buffer: Buffer.from('x'.repeat(256 * 1024 + 1)),
    });
    await expect(page.getByRole('alert')).toContainText('at most 256 KiB');
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toHaveCount(0);
  });

  test('a local question cannot automatically cause any PDF scan', async ({ page }) => {
    await ask(page, 'What is the fee?');
    await expect(page.getByRole('button', { name: 'Prepare both PDFs for search' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Cross-check report quotes against PDF text' })).toHaveCount(0);
  });

  test('imported conversations with more than twenty questions are rejected', async ({ page }) => {
    const transcript = await exportedChat(page);
    transcript.exchanges = Array.from({ length: 21 }, (_, index) => ({
      question: `Question ${index + 1}`,
      answer: { heading: 'untrusted' },
    }));
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'unbounded.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    await expect(page.getByRole('alert')).toContainText('1 to 20 questions');
  });

  test('chat restore does not make a new API call', async ({ page }) => {
    const transcript = await exportedChat(page);
    const calls: string[] = [];
    page.on('request', request => {
      if (/\/api\//u.test(request.url())) calls.push(request.url());
    });
    await page.getByLabel('Restore your local chat export (JSON)').setInputFiles({
      name: 'private-chat.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(transcript)),
    });
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toBeVisible();
    expect(calls).toEqual([]);
  });

  test('independent browser text check is opt-in and never authenticates source authority', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Cross-check report quotes against PDF text' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await expect(page.getByRole('heading', { name: 'Cross-check report quotes against PDF text' })).toBeVisible();
    await page.getByRole('button', { name: 'Cross-check source quotations' }).click();
    const audit = page.locator('.citation-audit');
    await expect(audit).toContainText('Evidence references examined');
    await expect(audit).toContainText('not issuer authentication');
    await expect(audit).toContainText('A recovered quote does not certify');
    await expect(audit.getByRole('button', { name: 'Run cross-check again' })).toBeVisible();
  });

  test('audit JSON contains statuses and hashes, not PDF quotations', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await page.getByRole('button', { name: 'Cross-check source quotations' }).click();
    const downloadPromise = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export metadata-only audit (JSON)' }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe('noticebridge-source-text-audit.json');
    const file = await download.path();
    const exportData = JSON.parse(await readFile(file!, 'utf8'));
    expect(exportData.schema_version).toBe(1);
    expect(exportData.authority_verified).toBe(false);
    expect(exportData.comparison_verified).toBe(false);
    expect(exportData.source_fingerprints.original).toMatch(/^[0-9a-f]{64}$/u);
    expect(exportData.entries.every((item: Record<string, unknown>) => !('quotePreview' in item))).toBe(true);
  });

  test('audit results can be filtered without re-parsing the source files', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await page.getByRole('button', { name: 'Cross-check source quotations' }).click();
    const filter = page.getByLabel('Review audit results');
    await filter.selectOption('all');
    await expect(page.locator('.citation-audit-count')).toContainText('records');
    await filter.selectOption('text_recovered');
    await expect(page.locator('.citation-audit-count')).toBeVisible();
    await filter.selectOption('needs_review');
    await expect(page.locator('.citation-audit-count')).toBeVisible();
  });

  test('cross-checking and result filters do not require an external API', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await expect(page.getByRole('button', { name: 'Cross-check source quotations' })).toBeVisible();
    const calls: string[] = [];
    page.on('request', request => { if (/\/api\//u.test(request.url())) calls.push(request.url()); });
    await page.getByRole('button', { name: 'Cross-check source quotations' }).click();
    await page.getByLabel('Review audit results').selectOption('all');
    await page.getByRole('button', { name: 'Run cross-check again' }).click();
    expect(calls).toEqual([]);
  });
});
