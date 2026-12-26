import { mkdirSync, readdirSync } from 'node:fs';
import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';
import * as gapFixture from './fictional-text-gaps.mjs';
import { citationPdf, filename as citationFilename, inquiry as citationInquiry,
  original as citationOriginal, replacement as citationReplacement } from './fictional-citation-sequence.mjs';

function documentFile(amount: number, name = 'fictional-notice.pdf') {
  return {
    name, mimeType: 'application/pdf',
    buffer: feePdf({
      title: 'Fictional Alder Creek Notice',
      original: ['Application fee: Rs. ' + amount, 'Submit the declaration on paper.'],
      revised: [],
    }, 'original'),
  };
}

const appSourcePaths = new Set(readdirSync(new URL('../src/', import.meta.url), { recursive: true })
  .filter(entry => /\.(css|tsx?|js|mjs|json)$/i.test(entry))
  .map(entry => '/src/' + entry.replaceAll('\\', '/')));

function unexpectedDocumentRequests(context: BrowserContext, baseURL: string | undefined) {
  if (!baseURL) throw new Error('Set the exact localhost base URL in the Playwright config');
  const origin = new URL(baseURL).origin;
  const unexpected: string[] = [];
  context.on('request', request => {
    const url = new URL(request.url());
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return;
    const isEntry = (url.pathname === '/' || url.pathname === '/index.html') &&
      (url.search === '' || url.search === '?view=compare');
    const devRuntime = ['/favicon.ico', '/@vite/client', '/@react-refresh', '/node_modules/vite/dist/client/env.mjs'].includes(url.pathname);
    const deps = /^\/node_modules\/\.vite\/deps\/(?:react(?:-dom)?(?:_[a-z_-]+)?|pdfjs-dist(?:_[a-z_-]+)?|chunk-[a-z0-9]+)\.js$/i.test(url.pathname);
    const worker = url.pathname === '/node_modules/pdfjs-dist/build/pdf.worker.min.mjs';
    const staticQuery = url.search === '' ||
      (deps && /^\?v=[a-f0-9]{8}$/i.test(url.search)) ||
      ((worker || appSourcePaths.has(url.pathname)) && ['?import', '?url', '?import&url', '?url&import'].includes(url.search));
    if (url.origin !== origin || !/^(GET|HEAD)$/.test(request.method()) || request.postData() !== null ||
        !(isEntry || (staticQuery && (devRuntime || deps || worker || appSourcePaths.has(url.pathname))))) {
      unexpected.push(request.method() + ' ' + url.href);
    }
  });
  return unexpected;
}

test('live root is dark document chat; unsupported empty submission keeps the typed question', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Ask about a PDF', level: 1 })).toBeVisible();
  await expect(page.locator('.document-chat-app')).toHaveAttribute('data-workspace-theme', 'dark');
  await expect(page.getByRole('region', { name: 'PDF comparison workspace' })).toHaveCount(0);
  const uploadInfo = 'One PDF with selectable text, up to 10 MiB and 80 pages. Scans and Word documents are not supported.';
  await expect(page.getByText(uploadInfo, { exact: false }).first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Attach PDF' })).toHaveAccessibleDescription(new RegExp(uploadInfo.replace(/\./g, '\\.')));
  const draft = page.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  const alert = page.getByRole('alert');
  await expect(alert).toContainText('Attach a supported document before asking a question.');
  await expect(alert).toContainText(uploadInfo);
  await expect(alert).toHaveAttribute('data-state', 'upload-required');
  await expect(page.getByRole('button', { name: 'Attach PDF' })).toHaveAccessibleDescription(/then send your question again/);
  await expect(draft).toHaveValue('What is the application fee?');
  await expect(draft).toBeFocused();
  await expect(page.getByRole('log', { name: 'Document questions and answers' }).getByRole('article')).toHaveCount(0);
  const send = page.getByRole('button', { name: 'Send', exact: true });
  await expect(send).toBeEnabled();
  await send.click();
  await expect(alert).toBeVisible();
  await expect(draft).toHaveValue('What is the application fee?');
  await expect(page.getByRole('log', { name: 'Document questions and answers' }).getByRole('article')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});

async function captureFictionalDocumentChat(
  page: Page, frame: 'desktop-idle' | 'desktop-answer' | 'mobile-answer',
) {
  if (!process.env.CI) return;
  const folder = 'test-results/noticebridge-visual-review';
  mkdirSync(folder, { recursive: true });
  await page.screenshot({ path: `${folder}/document-chat-${frame}.png`, animations: 'disabled', caret: 'hide' });
}

test('the empty composer is compact and keyboard-ready, then stays below the real document thread', async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 760 });
  await page.goto('/');
  const main = page.getByRole('main');
  const section = page.getByRole('region', { name: 'Ask about a PDF' });
  const composer = main.getByRole('form', { name: 'Document question' });
  const attach = composer.getByRole('button', { name: 'Attach PDF' });
  const send = composer.getByRole('button', { name: 'Send', exact: true });
  const question = composer.getByRole('textbox', { name: 'Your question' });
  const sample = main.getByRole('button', { name: 'Try a fictional PDF' });
  await expect(section).toHaveAttribute('data-has-exchanges', 'false');
  await expect(sample).toBeVisible();
  const outer = await main.boundingBox();
  const card = await composer.boundingBox();
  const actionLeft = await attach.boundingBox();
  const actionRight = await send.boundingBox();
  if (!outer || !card || !actionLeft || !actionRight) throw new Error('Expected visible chat composer controls');
  expect(card.width).toBeLessThan(outer.width);
  expect(Math.abs(card.x + card.width / 2 - outer.x - outer.width / 2)).toBeLessThan(3);
  expect(Math.abs(actionLeft.y - actionRight.y)).toBeLessThan(2);
  expect(actionLeft.height).toBeGreaterThanOrEqual(44);
  expect(actionRight.width).toBeGreaterThanOrEqual(44);
  expect(actionRight.height).toBeGreaterThanOrEqual(44);
  await captureFictionalDocumentChat(page, 'desktop-idle');

  await question.fill('First line');
  await question.press('End');
  await question.press('Shift+Enter');
  await question.press('End');
  await page.keyboard.type('Second line');
  await expect(question).toHaveValue('First line\nSecond line');
  await composer.locator('input[type=file]').setInputFiles(documentFile(450));
  await expect(composer.getByRole('status')).toContainText('pages have searchable text');
  await expect(sample).toHaveCount(0);
  const comparison = page.getByRole('navigation', { name: 'Primary navigation' })
    .getByRole('link', { name: 'Compare PDFs (opens in a new tab)' });
  await expect(comparison).toHaveAttribute('target', '_blank');
  await expect(comparison.locator('[aria-hidden=true]')).toBeVisible();
  await question.fill('What is the application fee?');
  await question.press('Enter');
  await expect(section).toHaveAttribute('data-has-exchanges', 'true');
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  await expect(log.getByText('Application fee: Rs. 450', { exact: true })).toHaveCount(1);
  await expect(log.getByRole('button', { name: 'Open source PDF page' })).toBeVisible();
  await expect(question).toBeFocused();
  await expect(send).toBeInViewport({ ratio: 1 });
  const threadAfter = await log.boundingBox();
  const composerAfter = await composer.boundingBox();
  if (!threadAfter || !composerAfter) throw new Error('Expected the bounded thread and composer');
  expect(threadAfter.y + threadAfter.height).toBeLessThanOrEqual(composerAfter.y + 1);
  await captureFictionalDocumentChat(page, 'desktop-answer');

  await page.setViewportSize({ width: 320, height: 720 });
  await expect(log.getByText('Application fee: Rs. 450', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  await send.scrollIntoViewIfNeeded();
  await expect(send).toBeInViewport({ ratio: 1 });
  await captureFictionalDocumentChat(page, 'mobile-answer');
});

test('plain document overview opens a verbatim page-one excerpt from a real attached PDF', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const composer = page.getByRole('form', { name: 'Document question' });
  const excerpt = 'Abstract: This plan describes how volunteers measure water quality in Alder Creek.';
  await composer.locator('input[type=file]').setInputFiles({
    name: 'fictional-alder-creek-plan.pdf',
    mimeType: 'application/pdf',
    buffer: feePdf({
      title: 'Fictional Alder Creek River Monitoring Plan',
      original: [excerpt, 'Volunteers record the readings after each visit.'],
      revised: [],
    }, 'original'),
  });
  await expect(composer.getByRole('status')).toContainText('pages have searchable text');
  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What inside this?');
  await draft.press('Enter');
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const answer = log.getByRole('article').first();
  await expect(answer.getByRole('heading', { name: 'Document overview' })).toBeVisible();
  await expect(answer).toContainText('not a full-document summary');
  const source = answer.getByRole('listitem').filter({ hasText: excerpt });
  await expect(source.locator('blockquote')).toHaveText(excerpt);
  await expect(source.getByText('Page 1', { exact: true })).toBeVisible();
  expect(calls).toEqual([]);
});

test('keyboard attachment and real local single-PDF answer can open a literal page and refuse an unrelated question', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const attach = page.getByRole('button', { name: 'Attach PDF' });
  await attach.focus();
  const chosen = page.waitForEvent('filechooser');
  await page.keyboard.press('Enter');
  const picker = await chosen;
  await picker.setFiles(documentFile(450));
  const composer = page.getByRole('form', { name: 'Document question' });
  await expect(composer.getByRole('status')).toContainText('pages have searchable text');
  await expect(composer).toContainText('fictional-notice.pdf');

  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const fee = log.getByRole('article').first();
  await expect(fee.getByRole('list', { name: 'Source passages' }).locator('blockquote')).toHaveText(['Application fee: Rs. 450']);
  const open = fee.getByRole('button', { name: 'Open source PDF page' });
  await expect(open).toHaveAccessibleDescription('Page 1 fictional-notice.pdf');
  await open.focus();
  await open.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'fictional-notice.pdf · Page 1' });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('canvas')).toBeVisible();
  await expect(dialog.locator('blockquote')).toHaveText('Application fee: Rs. 450');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(open).toBeFocused();

  await draft.fill('What is the intergalactic scholarship eligibility?');
  await composer.getByRole('button', { name: 'Send', exact: true }).click();
  const unsupported = log.getByRole('article').last();
  await expect(log.getByRole('article')).toHaveCount(2);
  await expect(unsupported.getByRole('heading', { name: 'No matching source passage' })).toBeVisible();
  await expect(unsupported.locator('[data-answer-state]')).toHaveAttribute('data-answer-state', 'not_found');
  await expect(unsupported).toContainText('Try asking about one detail');
  await expect(composer.getByRole('alert')).toHaveCount(0);
  await expect(unsupported.locator('blockquote')).toHaveCount(0);
  await expect(unsupported.getByRole('button', { name: 'Open source PDF page' })).toHaveCount(0);
  expect(calls).toEqual([]);

  // Moving to the separate comparison workspace keeps the active document
  // chat and its source citations in the original tab.
  const opened = page.waitForEvent('popup');
  await page.getByRole('navigation', { name: 'Primary navigation' })
    .getByRole('link', { name: 'Compare PDFs (opens in a new tab)' }).click();
  const compare = await opened;
  try {
    await expect(compare).toHaveURL(/\?view=compare$/);
    const upload = compare.getByRole('region', { name: 'PDF comparison workspace' });
    await expect(upload.locator('input[type=file]')).toHaveCount(2);
  } finally { await compare.close(); }
  await expect(fee).toContainText('Application fee: Rs. 450');
  await expect(open).toBeEnabled();
});

test('same-name pending replacement cannot revive stale citations after the new PDF is read', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const input = form.locator('input[type=file]');
  const question = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const ready = form.getByRole('status').filter({ hasText: 'pages have searchable text' });
  await input.setInputFiles(documentFile(100, 'same-name.pdf'));
  await expect(ready).toBeVisible();
  await question.fill('What is the application fee?');
  await question.press('Enter');
  await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 100']);

  // Delay only the next real File read. The native File is then passed back
  // to PDF.js unchanged. No worker result, backend response or quote is mocked.
  await page.evaluate(() => {
    const original = File.prototype.arrayBuffer;
    const w = window as Window & { releaseNoticeBridgeTestRead?: () => void };
    let delayed = false;
    Object.defineProperty(File.prototype, 'arrayBuffer', { configurable: true, value(this: File) {
      if (this.name === 'same-name.pdf' && !delayed) {
        delayed = true;
        return new Promise<ArrayBuffer>((resolve, reject) => {
          w.releaseNoticeBridgeTestRead = () => { original.call(this).then(resolve, reject); };
        });
      }
      return original.call(this);
    }});
  });
  await input.setInputFiles(documentFile(200, 'same-name.pdf'));
  await expect(form.getByRole('status')).toContainText('Reading this PDF');
  await expect(log.getByRole('article')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => Boolean((window as Window & {
    releaseNoticeBridgeTestRead?: () => void;
  }).releaseNoticeBridgeTestRead))).toBe(true);
  await question.fill('What is the application fee?');
  await question.press('Enter');
  await expect(form.getByRole('alert')).toContainText('still being read');
  await expect(question).toHaveValue('What is the application fee?');

  await input.setInputFiles(documentFile(300, 'same-name.pdf'));
  await expect(ready).toBeVisible();
  await page.evaluate(() => (window as Window & { releaseNoticeBridgeTestRead?: () => void }).releaseNoticeBridgeTestRead?.());
  await question.press('Enter');
  await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 300']);
  await expect(log).not.toContainText('Rs. 100');
  await expect(log).not.toContainText('Rs. 200');
  await form.getByRole('button', { name: 'Remove PDF' }).press('Enter');
  await expect(form.getByRole('button', { name: 'Attach PDF' })).toBeFocused();
  await expect(log.getByRole('article')).toHaveCount(0);
  expect(calls).toEqual([]);
});

test('reading alert clears when the current PDF is ready without sending its draft', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const input = form.locator('input[type=file]');
  const question = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  await page.evaluate(() => {
    const original = File.prototype.arrayBuffer;
    const w = window as Window & { releaseNoticeBridgeReadyAlertTestRead?: () => void };
    let delayed = false;
    Object.defineProperty(File.prototype, 'arrayBuffer', { configurable: true, value(this: File) {
      if (this.name === 'ready-alert-fictional.pdf' && !delayed) {
        delayed = true;
        return new Promise<ArrayBuffer>((resolve, reject) => {
          w.releaseNoticeBridgeReadyAlertTestRead = () => { original.call(this).then(resolve, reject); };
        });
      }
      return original.call(this);
    }});
  });
  await input.setInputFiles(documentFile(450, 'ready-alert-fictional.pdf'));
  await expect.poll(() => page.evaluate(() => Boolean((window as Window & {
    releaseNoticeBridgeReadyAlertTestRead?: () => void;
  }).releaseNoticeBridgeReadyAlertTestRead))).toBe(true);
  await question.fill('What is the application fee?');
  await question.press('Enter');
  await expect(form.getByRole('alert')).toContainText('still being read');
  await expect(log.getByRole('article')).toHaveCount(0);
  await page.evaluate(() => (window as Window & { releaseNoticeBridgeReadyAlertTestRead?: () => void })
    .releaseNoticeBridgeReadyAlertTestRead?.());
  await expect(form.getByRole('status').filter({ hasText: 'pages have searchable text' })).toBeVisible();
  await expect(form.getByRole('alert')).toHaveCount(0);
  await expect(question).toHaveValue('What is the application fee?');
  await expect(log.getByRole('article')).toHaveCount(0);
  await question.press('Enter');
  await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 450']);
  await log.getByRole('button', { name: 'Open source PDF page' }).press('Enter');
  await expect(page.getByRole('dialog')).toContainText('Page 1');
  expect(calls).toEqual([]);
});

function imageOnlyPdf(): Buffer {
  const drawing = 'q 0.25 0.45 0.55 rg 70 660 110 48 re f Q\n';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> /Contents 4 0 R >>',
    '<< /Length ' + Buffer.byteLength(drawing) + ' >>\nstream\n' + drawing + 'endstream',
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((object, index) => {
    const offset = Buffer.byteLength(pdf);
    pdf += String(index + 1) + ' 0 obj\n' + object + '\nendobj\n';
    return offset;
  });
  const xref = Buffer.byteLength(pdf);
  return Buffer.from(pdf + 'xref\n0 ' + (offsets.length + 1) + '\n0000000000 65535 f \n' +
    offsets.map(offset => String(offset).padStart(10, '0') + ' 00000 n \n').join('') +
    'trailer\n<< /Size ' + (offsets.length + 1) + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
}

test('a valid PDF with a visible drawing and no text is not answered using OCR or guessed content', async ({ page, context, baseURL }) => {
  const unexpected = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const composer = page.getByRole('form', { name: 'Document question' });
  await composer.locator('input[type=file]').setInputFiles({
    name: 'fictional-image-only.pdf', mimeType: 'application/pdf', buffer: imageOnlyPdf(),
  });
  await expect(composer.getByRole('alert')).toContainText('No selectable text was found.');
  await expect(composer.locator('[data-phase="failed"]')).toHaveAttribute('data-read-failure','no_selectable_text');
  await expect(composer.getByRole('alert')).toContainText('cannot read scans or run OCR');
  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  const replace = composer.getByRole('button', {name:'Replace PDF'});
  await expect(replace).toBeFocused();
  await expect(replace).toHaveAccessibleDescription(/No selectable text was found/);
  await expect(composer.getByRole('alert')).toHaveCount(1);
  await expect(draft).toHaveValue('What is the application fee?');
  await expect(page.getByRole('log', { name: 'Document questions and answers' }).getByRole('article')).toHaveCount(0);
  expect(unexpected).toEqual([]);
});

test('rejects unsupported or unreadable attachments without an answer', async ({ page }) => {
  await page.goto('/');
  const composer = page.getByRole('form', { name: 'Document question' });
  const input = composer.locator('input[type=file]');
  await input.setInputFiles({ name: 'example.docx', mimeType: 'application/msword', buffer: Buffer.from('fictional') });
  await expect(composer.getByRole('alert')).toContainText('Choose a nonempty PDF');
  await expect(composer.getByRole('button', { name: 'Attach PDF' })).toBeVisible();
  await input.setInputFiles({ name: 'invalid.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a PDF') });
  await expect(composer.getByRole('alert')).toContainText('This PDF could not be read.');
  await expect(composer.locator('[data-phase="failed"]')).toHaveAttribute('data-read-failure','unreadable_pdf');
  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  const replace = composer.getByRole('button', {name:'Replace PDF'});
  await expect(replace).toBeFocused();
  await expect(replace).toHaveAccessibleDescription(/This PDF could not be read/);
  await expect(composer.getByRole('alert')).toHaveCount(1);
  await expect(draft).toHaveValue('What is the application fee?');
  await expect(page.getByRole('log', { name: 'Document questions and answers' }).getByRole('article')).toHaveCount(0);
});


test('failed same-name replacement clears previous citation and keeps draft for recovery', async ({ page }) => {
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const input = form.locator('input[type=file]');
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  await input.setInputFiles(documentFile(450,'same-name.pdf'));
  await expect(form.getByRole('status')).toContainText('pages have searchable text');
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  await expect(log.getByRole('button', {name:'Open source PDF page'})).toBeVisible();
  await input.setInputFiles({ name:'same-name.pdf', mimeType:'application/pdf', buffer:imageOnlyPdf() });
  await expect(form.getByRole('alert')).toContainText('No selectable text was found.');
  await expect(log.getByRole('article')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  await expect(form.getByRole('button', {name:'Replace PDF'})).toBeFocused();
  await input.setInputFiles(documentFile(725,'same-name.pdf'));
  await expect(form.getByRole('status')).toContainText('pages have searchable text');
  await expect(form.getByRole('alert')).toHaveCount(0);
  await expect(draft).toHaveValue('What is the application fee?');
  await draft.press('Enter');
  await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 725']);
  await expect(log).not.toContainText('Rs. 450');
});

// Interaction fixtures intentionally reuse the same invented filename so a filename
// check alone cannot preserve an answer or source preview from the previous edition.
for (const inputMode of ['mouse', 'keyboard'] as const) {
  test(`one-PDF recovery via ${inputMode}: attach, cite, replace, abstain, remove`, async ({ page, context, baseURL }) => {
    const calls = unexpectedDocumentRequests(context, baseURL);
    await page.setViewportSize({ width: inputMode === 'keyboard' ? 320 : 1200, height: 760 });
    await page.goto('/');
    const form = page.getByRole('form', { name: 'Document question' });
    const draft = form.getByRole('textbox', { name: 'Your question' });
    const send = form.getByRole('button', { name: 'Send', exact: true });
    const log = page.getByRole('log', { name: 'Document questions and answers' });
    const alert = form.getByRole('alert');
    const ready = form.getByRole('status').filter({ hasText: 'pages have searchable text' });
    const attach = form.getByRole('button', { name: 'Attach PDF' });
    const replace = form.getByRole('button', { name: 'Replace PDF' });
    const feeQuestion = 'What is the application fee?';

    async function press(control: typeof send) {
      if (inputMode === 'mouse') await control.click();
      else { await control.focus(); await control.press('Enter'); }
    }
    async function select(control: typeof attach, amount: number) {
      const chosen = page.waitForEvent('filechooser');
      await press(control);
      await (await chosen).setFiles(documentFile(amount, 'fictional-recovery.pdf'));
      await expect(ready).toBeVisible();
    }
    async function ask(text: string) {
      await draft.fill(text);
      if (inputMode === 'mouse') await press(send);
      else await draft.press('Enter');
    }

    await ask(feeQuestion);
    await expect(alert).toHaveAttribute('data-state', 'upload-required');
    await expect(draft).toHaveValue(feeQuestion);
    await expect(log.getByRole('article')).toHaveCount(0);
    await select(attach, 410);
    await expect(alert).toHaveCount(0);
    await expect(draft).toHaveValue(feeQuestion);
    if (inputMode === 'keyboard') await expect(draft).toBeFocused();

    await ask(feeQuestion);
    const source = log.getByRole('button', { name: 'Open source PDF page' });
    await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 410']);
    await press(source);
    const preview = page.getByRole('dialog', { name: /^fictional-recovery\.pdf.*Page 1$/ });
    await expect(preview).toBeVisible();
    await expect(preview.locator('blockquote')).toHaveText('Application fee: Rs. 410');
    if (inputMode === 'keyboard') await page.keyboard.press('Escape');
    else await preview.getByRole('button', { name: 'Close preview' }).click();
    await expect(preview).toHaveCount(0);
    await expect(source).toBeFocused();

    await select(replace, 725);
    await expect(log.getByRole('article')).toHaveCount(0);
    await expect(log.getByRole('button', { name: 'Open source PDF page' })).toHaveCount(0);
    await expect(preview).toHaveCount(0);
    await ask('Where is the aquarium?');
    const noMatch = log.getByRole('article').last();
    await expect(noMatch.locator('[data-answer-state="not_found"]')).toBeVisible();
    await expect(noMatch).toContainText('Try asking about one detail');
    await expect(noMatch.getByRole('button', { name: 'Open source PDF page' })).toHaveCount(0);
    await expect(noMatch.locator('blockquote')).toHaveCount(0);
    await expect(alert).toHaveCount(0);
    await ask(feeQuestion);
    await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 725']);
    await expect(log).not.toContainText('Rs. 410');

    await press(form.getByRole('button', { name: 'Remove PDF' }));
    await expect(attach).toBeFocused();
    await expect(log.getByRole('article')).toHaveCount(0);
    await ask(feeQuestion);
    await expect(alert).toHaveAttribute('data-state', 'upload-required');
    await expect(draft).toHaveValue(feeQuestion);
    await expect(log.getByRole('article')).toHaveCount(0);
    expect(calls).toEqual([]);
  });
}

test('overview suggestion uses the new attachment and never submits or overwrites a draft', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const input = form.locator('input[type=file]');
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const send = form.getByRole('button', { name: 'Send', exact: true });
  const suggestion = page.getByRole('button', { name: 'Suggest an overview question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const first = 'Abstract: This document explains how moonflower lights are tested at the ferry dock.';
  const second = 'Purpose: This document describes how volunteers repaint the fictional park benches.';
  const filename = 'fictional-overview-replacement.pdf';
  const pdf = (line: string) => ({ name: filename, mimeType: 'application/pdf', buffer: feePdf({
    title: 'Fictional Orchard Ferry Notice', original: [line], revised: [],
  }, 'original') });
  const expectReady = () => expect(form.getByRole('status')).toContainText('pages have searchable text');
  await expect(suggestion).toHaveCount(0);
  await input.setInputFiles(pdf(first));
  await expectReady();
  await draft.fill('My own question');
  await expect(suggestion).toHaveCount(0);
  await expect(draft).toHaveValue('My own question');
  await draft.fill('');
  await send.focus();
  await page.keyboard.press('Tab');
  await expect(suggestion).toBeFocused();
  await suggestion.press('Enter');
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue('What is this PDF about?');
  await expect(log.getByRole('article')).toHaveCount(0);
  await draft.press('Enter');
  await expect(log.getByRole('heading', { name: 'Document overview' })).toBeVisible();
  const opening = log.getByRole('listitem').filter({ hasText: first });
  await expect(opening.locator('blockquote')).toHaveText(first);
  await expect(opening.getByRole('button', { name: 'Open source PDF page' })).toHaveAccessibleDescription('Page 1 ' + filename);
  await opening.getByRole('button', { name: 'Open source PDF page' }).click();
  const dialog = page.getByRole('dialog', { name: /fictional-overview-replacement.*Page 1/ });
  await expect(dialog.locator('canvas')).toBeVisible();
  await expect(dialog.locator('blockquote')).toHaveText(first);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);

  await input.setInputFiles(pdf(second));
  await expectReady();
  await expect(log.getByRole('article')).toHaveCount(0);
  await suggestion.click();
  await draft.press('Enter');
  await expect(log.getByText(first, { exact: true })).toHaveCount(0);
  const replacement = log.getByRole('listitem').filter({ hasText: second });
  await expect(replacement.locator('blockquote')).toHaveText(second);
  await expect(replacement.getByText('Page 1', { exact: true })).toBeVisible();

  await input.setInputFiles(pdf('Abstract: See the separate document for details.'));
  await expectReady();
  await suggestion.click();
  await draft.press('Enter');
  await expect(log.getByRole('heading', { name: 'No supported overview found' })).toBeVisible();
  await expect(log.locator('blockquote')).toHaveCount(0);

  await input.setInputFiles({ name: filename, mimeType: 'application/pdf', buffer: imageOnlyPdf() });
  await expect(form.getByRole('alert')).toContainText('No selectable text was found');
  await expect(suggestion).toHaveCount(0);
  await expect(log.getByRole('article')).toHaveCount(0);
  expect(calls).toEqual([]);
});

test('source review returns focus to the saved draft only by explicit keyboard action', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  await form.locator('input[type=file]').setInputFiles(documentFile(450));
  await expect(form.getByRole('status')).toContainText('pages have searchable text');
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const source = log.getByRole('button', { name: 'Open source PDF page' });
  await expect(source).toBeVisible();
  const question = 'Where should I send the receipt?';
  await draft.fill(question);
  const dialog = page.getByRole('dialog', { name: /^fictional-notice\.pdf.*Page 1$/ });
  const close = dialog.getByRole('button', { name: 'Close preview' });
  const back = dialog.getByRole('button', { name: 'Back to question' });
  await source.focus();
  await source.press('Enter');
  await expect(dialog.locator('blockquote')).toHaveText('Application fee: Rs. 450');
  await page.keyboard.press('Escape');
  await expect(source).toBeFocused();
  await source.press('Enter');
  await expect(close).toBeFocused();
  await close.press('Enter');
  await expect(source).toBeFocused();
  await source.press('Enter');
  await expect(close).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(back).toBeFocused();
  await back.press('Enter');
  await expect(dialog).toHaveCount(0);
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(question);
  await expect(log.getByRole('article')).toHaveCount(1);
  expect(calls).toEqual([]);
});

test('citation sequence stays with the current answer and same-name PDF replacement', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const dialog = page.getByRole('dialog');
  const previous = dialog.getByRole('button', { name: 'Previous citation' });
  const next = dialog.getByRole('button', { name: 'Next citation' });
  const status = dialog.getByRole('group', { name: 'Citations in this answer' }).getByRole('status');
  const openSource = (pos: number) => log.getByRole('button', { name: 'Open source PDF page' }).nth(pos);
  const attach = async (lines: string[]) => {
    await form.locator('input[type=file]').setInputFiles({
      name: citationFilename, mimeType: 'application/pdf', buffer: citationPdf(lines),
    });
    await expect(form.getByRole('status')).toContainText('2 of 2 pages have searchable text.');
    await expect(log.getByRole('article')).toHaveCount(0);
  };
  const ask = async (lines: string[]) => {
    await draft.fill(citationInquiry);
    await draft.press('Enter');
    await expect(log.getByRole('list', { name: 'Source passages' }).locator('blockquote')).toHaveText(lines);
  };
  await attach(citationOriginal);
  await ask(citationOriginal);
  await openSource(0).focus();
  await openSource(0).press('Enter');
  const verify = async (position: number, quote: string) => {
    await expect(status).toHaveText('Citation ' + position + ' of 2. Page ' + position + '.');
    await expect(dialog.locator('blockquote')).toHaveText(quote);
    await expect(dialog.getByRole('img', { name: 'Source PDF page ' + position })).toBeVisible();
    await expect(dialog.getByText('Rendering PDF page.', { exact: true })).toHaveCount(0);
    await expect(dialog.getByRole('alert')).toHaveCount(0);
  };
  await verify(1, citationOriginal[0]);
  // Native Tab reaches Back to question, Previous (boundary), then Next from Close.
  await expect(dialog.getByRole('button', { name: 'Close preview' })).toBeFocused();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(previous).toBeFocused();
  await expect(previous).toHaveAttribute('aria-disabled', 'true');
  await page.keyboard.press('Enter');
  await verify(1, citationOriginal[0]);
  await page.keyboard.press('Tab');
  await expect(next).toBeFocused();
  await page.keyboard.press('Enter');
  await verify(2, citationOriginal[1]);
  await expect(next).toBeFocused();
  await expect(next).toHaveAttribute('aria-disabled', 'true');
  await page.keyboard.press('Enter');
  await verify(2, citationOriginal[1]);
  await page.keyboard.press('Shift+Tab');
  await expect(previous).toBeFocused();
  await page.keyboard.press('Enter');
  await verify(1, citationOriginal[0]);
  await page.keyboard.press('Escape');
  await expect(openSource(0)).toBeFocused();

  await openSource(1).focus();
  await openSource(1).press('Enter');
  await verify(2, citationOriginal[1]);
  await page.keyboard.press('Escape');
  await expect(openSource(1)).toBeFocused();
  // Force a file-input replacement while the old modal is open to simulate a late
  // attachment event. The normal keyboard path keeps the background inert.
  await openSource(1).press('Enter');
  await verify(2, citationOriginal[1]);

  await attach(citationReplacement);
  await expect(dialog).toHaveCount(0);
  await ask(citationReplacement);
  await expect(log.getByText(citationOriginal[0], { exact: true })).toHaveCount(0);
  await expect(log.getByText(citationOriginal[1], { exact: true })).toHaveCount(0);
  await openSource(1).click();
  await verify(2, citationReplacement[1]);
  await previous.press('Enter');
  await verify(1, citationReplacement[0]);
  expect(calls).toEqual([]);
});

test('offline text gaps distinguish parser failure, visual review and same-name replacement', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  const { gapFilename, gapPdf, malformedPdf, originalText, replacementText, question } = gapFixture;
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const review = form.getByRole('button', { name: /Review pages? without searchable text/ });
  const dialog = page.getByRole('dialog');
  const attach = (buffer: Buffer) => form.locator('input[type=file]').setInputFiles({
    name: gapFilename, mimeType: 'application/pdf', buffer,
  });
  const viewport = async (physical: number) => {
    await expect(dialog.getByRole('img', { name: 'Source PDF page ' + physical })).toBeVisible();
    await expect(dialog.getByText('Rendering PDF page.', { exact: true })).toHaveCount(0);
    await expect(dialog.getByRole('alert')).toHaveCount(0);
    await expect(dialog.getByText(/not an answer citation/)).toBeVisible();
    await expect(dialog.locator('blockquote')).toHaveCount(0);
  };

  await attach(malformedPdf());
  await expect(form.getByRole('alert')).toContainText('This PDF could not be read.');
  await expect(review).toHaveCount(0);
  await draft.fill(question);
  await draft.press('Enter');
  await expect(form.getByRole('button', { name: 'Replace PDF' })).toBeFocused();
  await expect(draft).toHaveValue(question);
  await expect(log.getByRole('article')).toHaveCount(0);

  await attach(gapPdf(['blank']));
  await expect(form.getByRole('alert')).toContainText('The PDF opened');
  await expect(review).toHaveAccessibleDescription('No searchable text found on PDF page 1.');
  await review.focus();
  await review.press('Enter');
  await viewport(1);
  await page.keyboard.press('Escape');
  await expect(review).toBeFocused();
  await expect(draft).toHaveValue(question);

  await attach(gapPdf([originalText, 'bitmap', 'blank']));
  await expect(form.getByRole('status')).toContainText('1 of 3 pages have searchable text.');
  await expect(form.getByRole('alert')).toHaveCount(0);
  await expect(review).toHaveAccessibleDescription('No searchable text found on 2 PDF pages, starting at page 2.');
  await review.press('Enter');
  await viewport(2);
  const nav = dialog.getByRole('group', { name: 'PDF pages without searchable text' });
  await expect(nav.getByRole('status')).toHaveText('Text gap 1 of 2. Page 2.');
  await nav.getByRole('button', { name: 'Next text gap' }).press('Enter');
  await viewport(3);
  await dialog.getByRole('button', { name: 'Back to question' }).press('Enter');
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(question);
  await draft.press('Enter');
  await expect(log.getByRole('list', { name: 'Source passages' }).locator('blockquote')).toHaveText([originalText]);
  await expect(log.getByRole('button', { name: 'Open source PDF page' })).toHaveAccessibleDescription('Page 1 ' + gapFilename);

  await review.press('Enter');
  await viewport(2);
  await attach(gapPdf([replacementText]));
  await expect(form.getByRole('status')).toContainText('1 of 1 pages have searchable text.');
  await expect(dialog).toHaveCount(0);
  await expect(review).toHaveCount(0);
  await expect(log.getByRole('article')).toHaveCount(0);
  await draft.fill(question);
  await draft.press('Enter');
  await expect(log.getByRole('list', { name: 'Source passages' }).locator('blockquote')).toHaveText([replacementText]);
  expect(calls).toEqual([]);
});

test('local renderer recovery preserves citations and keyboard draft through PDF replacement', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  const { gapFilename, gapPdf, malformedPdf, originalText, replacementText, question } = gapFixture;
  await page.addInitScript(() => {
    const native = HTMLCanvasElement.prototype.getContext;
    let failOnce = true;
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
      configurable: true, writable: true,
      value(this: HTMLCanvasElement, ...args: unknown[]) {
        if (failOnce && args[0] === '2d' && this.closest('.document-chat-preview')) {
          failOnce = false;
          return null;
        }
        return Reflect.apply(native, this, args);
      },
    });
  });
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const attachments = form.locator('input[type=file]');
  const attach = (buffer: Buffer) => attachments.setInputFiles({ name: gapFilename, mimeType: 'application/pdf', buffer });
  const source = log.getByRole('button', { name: 'Open source PDF page' });
  const dialog = page.getByRole('dialog');
  const ready = form.getByRole('status');
  await attach(gapPdf([originalText]));
  await expect(ready).toContainText('1 of 1 pages have searchable text.');
  await draft.fill(question);
  await draft.press('Enter');
  const followUp = 'Keep this unsent follow-up';
  await draft.fill(followUp);
  await source.focus();
  await source.press('Enter');
  await expect(dialog.getByRole('alert')).toContainText('This affects only the preview.');
  await expect(dialog.getByRole('img')).toHaveCount(0);
  await expect(dialog.locator('blockquote')).toHaveText(originalText);
  await expect(dialog.getByText('Canvas rendering is unavailable.')).toHaveCount(0);
  const retry = dialog.getByRole('button', { name: 'Retry preview' });
  await retry.focus();
  await retry.press('Enter');
  await expect(dialog.getByRole('group', { name: 'PDF page display' })).toBeFocused();
  await expect(dialog.getByRole('img', { name: 'Source PDF page 1' })).toBeVisible();
  await expect(dialog.getByText('Rendering PDF page.', { exact: true })).toHaveCount(0);
  await expect(dialog.getByRole('alert')).toHaveCount(0);
  await expect(dialog.locator('blockquote')).toHaveText(originalText);
  await page.keyboard.press('Escape');
  await expect(source).toBeFocused();
  await expect(draft).toHaveValue(followUp);

  // A late file-selection event can arrive while the background is inert.
  await source.press('Enter');
  await expect(dialog.locator('blockquote')).toHaveText(originalText);
  await attach(malformedPdf());
  await expect(form.getByRole('alert')).toContainText('This PDF could not be read.');
  await expect(dialog).toHaveCount(0);
  await expect(log.getByRole('article')).toHaveCount(0);
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(followUp);
  await draft.press('Enter');
  await expect(form.getByRole('button', { name: 'Replace PDF' })).toBeFocused();
  await expect(draft).toHaveValue(followUp);
  await attach(gapPdf([replacementText]));
  await expect(ready).toContainText('1 of 1 pages have searchable text.');
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(followUp);
  await expect(log.getByRole('article')).toHaveCount(0);
  await draft.fill(question);
  await draft.press('Enter');
  await expect(log.locator('blockquote')).toHaveText([replacementText]);
  expect(calls).toEqual([]);
});

test('explicit Compare routes without sending the one-PDF draft or selected attachment', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  const form = page.getByRole('form', { name: 'Document question' });
  const draft = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  await page.goto('/');
  const ask = 'Compare the original and updated notices.';
  await draft.fill(ask);
  await draft.press('Enter');
  await expect(form.getByRole('alert')).toHaveAttribute('data-state', 'upload-required');
  await expect(draft).toHaveValue(ask);
  await form.locator('input[type=file]').setInputFiles(documentFile(450));
  await expect(form.getByRole('status')).toContainText('pages have searchable text.');
  await draft.press('Enter');
  const handoff = form.getByRole('alert');
  await expect(handoff).toHaveAttribute('data-state', 'compare-handoff');
  await expect(handoff).toContainText('configured comparison service');
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(ask);
  await expect(log.getByRole('article')).toHaveCount(0);
  expect(context.pages()).toHaveLength(1);
  const link = handoff.getByRole('link', { name: 'Open Compare PDFs (new tab)' });
  await expect(link).toHaveAttribute('rel', 'noopener');
  const nextPage = context.waitForEvent('page');
  await link.press('Enter');
  const compare = await nextPage;
  await expect(compare.getByRole('region', { name: 'PDF comparison workspace' })).toBeVisible();
  try {
    await expect(compare.locator('input[type=file]')).toHaveCount(2);
    expect(await compare.locator('input[type=file]').evaluateAll(inputs =>
      inputs.map(input => (input as HTMLInputElement).files?.length))).toEqual([0, 0]);
    await expect(draft).toHaveValue(ask);
    await expect(log.getByRole('article')).toHaveCount(0);
    expect(calls).toEqual([]);
  } finally {
    await compare.close();
  }
});
