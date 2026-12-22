import { readdirSync } from 'node:fs';
import { expect, test, type BrowserContext } from '@playwright/test';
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
