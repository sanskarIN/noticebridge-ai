import { mkdirSync, readdirSync } from 'node:fs';
import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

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
  const footer = page.getByRole('contentinfo');
  await expect(footer.getByText('Searches PDF text on this device. No trained model or OCR.')).toBeVisible();
  const links = footer.getByRole('navigation', { name: 'Site information' }).getByRole('link');
  await expect(links).toHaveCount(3);
  const footerRect = await footer.boundingBox();
  if (!footerRect) throw new Error('Expected the mobile privacy footer');
  expect(footerRect.height).toBeLessThan(110);
  for (const link of await links.all()) {
    const rect = await link.boundingBox();
    if (!rect) throw new Error('Expected each policy link to remain visible');
    expect(rect.height).toBeGreaterThanOrEqual(32);
  }
  const caveat = log.getByText('These excerpts from your PDF may help answer the question. Open a page to check the wording in context.');
  await caveat.scrollIntoViewIfNeeded();
  await expect(caveat).toBeInViewport({ ratio: 1 });
  const caveatRect = await caveat.boundingBox();
  const mobileComposerRect = await composer.boundingBox();
  if (!caveatRect || !mobileComposerRect) throw new Error('Expected a readable caveat above the composer');
  expect(caveatRect.y + caveatRect.height).toBeLessThanOrEqual(mobileComposerRect.y + 1);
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

async function delayNextDocumentRead(page: Page) {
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
}

test('reading completion clears the obsolete wait warning without sending the draft', async ({ page, context, baseURL }) => {
  const calls = unexpectedDocumentRequests(context, baseURL);
  await page.goto('/');
  const form = page.getByRole('form', { name: 'Document question' });
  const question = form.getByRole('textbox', { name: 'Your question' });
  const log = page.getByRole('log', { name: 'Document questions and answers' });
  const alert = form.getByRole('alert');
  await delayNextDocumentRead(page);
  await form.locator('input[type=file]').setInputFiles(documentFile(200, 'same-name.pdf'));
  await expect(form.getByRole('status')).toContainText('Reading this PDF');
  await expect.poll(() => page.evaluate(() => Boolean((window as Window & {
    releaseNoticeBridgeTestRead?: () => void;
  }).releaseNoticeBridgeTestRead))).toBe(true);
  await question.fill('What is the application fee?');
  await question.press('Enter');
  await expect(alert).toContainText('still being read');
  await expect(log.getByRole('article')).toHaveCount(0);
  await page.evaluate(() => (window as Window & { releaseNoticeBridgeTestRead?: () => void }).releaseNoticeBridgeTestRead?.());
  await expect(form.getByRole('status')).toContainText('pages have searchable text');
  await expect(alert).toHaveCount(0);
  await expect(question).toHaveValue('What is the application fee?');
  await expect(log.getByRole('article')).toHaveCount(0);
  await question.press('Enter');
  await expect(log.locator('blockquote')).toHaveText(['Application fee: Rs. 200']);
  expect(calls).toEqual([]);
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

  await delayNextDocumentRead(page);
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
  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  await expect(composer.getByText('Replace the unreadable PDF', { exact: false })).toBeVisible();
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
  await expect(composer.getByRole('alert')).toContainText(/PDF/i);
  const draft = composer.getByRole('textbox', { name: 'Your question' });
  await draft.fill('What is the application fee?');
  await draft.press('Enter');
  await expect(composer.getByText('Replace the unreadable PDF', { exact: false })).toBeVisible();
  await expect(draft).toHaveValue('What is the application fee?');
  await expect(page.getByRole('log', { name: 'Document questions and answers' }).getByRole('article')).toHaveCount(0);
});
