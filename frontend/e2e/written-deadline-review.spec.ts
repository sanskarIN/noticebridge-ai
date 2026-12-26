import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import type { Report } from '../src/comparison';
import { feePdf } from './fee-source-fixtures.mjs';

test('uploaded written dates retain exact citations and an alternate range stays uncertain', async ({ page }) => {
  const writtenClosing = 'On March 18, 2027, applications close.';
  const dateRange = 'Applications close on April 3-5, 2027.';
  const fixture = {
    title: 'Fictional Cedar Reach Training Notice',
    original: [writtenClosing, 'Applications close on March 21th, 2027.'],
    revised: [dateRange, 'On May 23, 2027, registration opens.'],
  };
  const files = (['original', 'revised'] as const).map(role => ({
    role, name: role + '-written-deadline.pdf', buffer: feePdf(fixture, role),
  }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=compare');
  for (const file of files) {
    await page.locator('#' + file.role).setInputFiles({
      name: file.name, mimeType: 'application/pdf', buffer: file.buffer,
    });
  }
  const responseReady = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/compare' && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Compare documents' }).click();
  const response = await responseReady;
  expect(response.ok()).toBe(true);
  const report: Report = await response.json();
  expect(report.semantic_assistance).toBe('not_requested');
  expect(report.automatic_ocr).toBe(false);
  expect(report.documents.map(value => [value.id, value.filename, value.sha256, value.page_count]))
    .toEqual(files.map(file => [file.role, file.name, createHash('sha256').update(file.buffer).digest('hex'), 1]));

  const requestsAfterCompare: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/')) requestsAfterCompare.push(request.url());
  });
  await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
  const input = page.getByRole('textbox', { name: 'Question about printed PDF text' });
  await expect(input).toBeFocused();
  const log = page.getByRole('log', { name: 'Local PDF text questions' });
  async function ask(question: string) {
    await input.fill(question);
    await input.press('Enter');
    const result = log.getByRole('article').filter({ hasText: question });
    await expect(result).toHaveCount(1);
    return result;
  }

  const original = await ask('What is the application deadline in the original notice?');
  await expect(original.locator('blockquote')).toHaveText([writtenClosing]);
  await expect(original).toContainText('Original · Page 1');
  await expect(original).not.toContainText('does not establish a single deadline');
  const source = original.getByRole('button', { name: 'Open source PDF page' });
  await expect(source).toHaveAccessibleDescription('Original · Page 1 original-written-deadline.pdf');
  const originalDescription = await source.evaluate(node => {
    const ids = (node.getAttribute('aria-describedby') ?? '').trim().split(/\s+/).filter(Boolean);
    return { ids, targets: ids.map(id => document.querySelectorAll('#' + CSS.escape(id)).length) };
  });
  expect(originalDescription.ids).toHaveLength(2);
  expect(new Set(originalDescription.ids).size).toBe(2);
  expect(originalDescription.targets).toEqual([1, 1]);
  await source.click();
  const dialog = page.getByRole('dialog', { name: 'original-written-deadline.pdf · Page 1' });
  await expect(dialog.locator('canvas')).toBeVisible();
  await expect(dialog.getByText('Source page shown without a verified highlight.')).toBeVisible();
  await expect(dialog.getByText(/No text was extracted from this page/)).toHaveCount(0);
  await expect(dialog.locator('.evidence-highlight')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(source).toBeFocused();

  const revised = await ask('What is the application deadline in the revised notice?');
  await expect(revised.locator('blockquote')).toHaveText([dateRange]);
  await expect(revised).toContainText('Revised · Page 1');
  await expect(revised).toContainText('does not establish a single deadline');
  await expect(revised.getByRole('button', { name: 'Open source PDF page' }))
    .toHaveAccessibleDescription('Revised · Page 1 revised-written-deadline.pdf');

  const unsupported = await ask('What is the intergalactic scholarship eligibility?');
  await expect(unsupported.getByRole('heading', { name: 'No matching source passage' })).toBeVisible();
  await expect(unsupported.locator('blockquote')).toHaveCount(0);

  const rangeWarning = revised.getByText(/does not establish a single deadline/);
  const verify = revised.locator('.chat-limitation');
  const checkContrast = async (label: string) => {
    for (const [name, locator] of [['range warning', rangeWarning], ['Verify note', verify]] as const) {
      await expect(locator).toBeVisible();
      const measurement = await locator.evaluate(element => {
        function rgb(color: string) {
          const values = color.match(/[\d.]+/gu)?.map(Number) ?? [];
          if (values.length !== 3) throw new Error('Expected opaque RGB: ' + color);
          return values;
        }
        function lum(color: string) {
          return rgb(color).reduce((sum, n, i) => {
            const c = n / 255;
            return sum + [.2126, .7152, .0722][i] *
              (c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
          }, 0);
        }
        const foreground = getComputedStyle(element).color;
        for (let current: Element | null = element; current; current = current.parentElement) {
          const style = getComputedStyle(current);
          if (style.backgroundImage !== 'none' || style.opacity !== '1') {
            throw new Error('Unexpected composited answer surface');
          }
          const background = style.backgroundColor;
          if (background === 'rgba(0, 0, 0, 0)') continue;
          const a = lum(foreground), b = lum(background);
          return { foreground, background, ratio: (Math.max(a, b) + .05) / (Math.min(a, b) + .05) };
        }
        throw new Error('No opaque answer surface');
      });
      console.log(JSON.stringify({ theme: label, text: name, ...measurement }));
      expect(measurement.ratio, label + ' ' + name).toBeGreaterThanOrEqual(4.5);
    }
  };
  await checkContrast('Dark Workspace');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await checkContrast('Paper');
  await page.getByLabel('Workspace theme').selectOption('contrast');
  await checkContrast('High contrast');
  for (const [label, background, text, accent] of [
    ['Custom dark', '#14212a', '#edf4ef', '#8fe7c5'],
    ['Custom light', '#fffbef', '#222d21', '#20483d'],
  ]) {
    await page.getByLabel('Background', { exact: true }).fill(background);
    await page.getByLabel('Text', { exact: true }).fill(text);
    await page.getByLabel('Accent', { exact: true }).fill(accent);
    const apply = page.getByRole('button', { name: 'Apply custom theme' });
    await expect(apply).toBeEnabled();
    await apply.click();
    await checkContrast(label);
  }

  const downloaded = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export text Q&A (JSON)' }).click();
  const transcript = JSON.parse(await readFile(await (await downloaded).path(), 'utf8'));
  expect(transcript).toMatchObject({
    source: 'noticebridge-browser-pdf-text-layer',
    exchanges: [
      { answer: { status: 'sources_found', citations: [
        { role: 'original', filename: files[0].name, page: 1, text: writtenClosing, source: 'browser_text_layer' },
      ] } },
      { answer: { status: 'incomplete', citations: [
        { role: 'revised', filename: files[1].name, page: 1, text: dateRange, source: 'browser_text_layer' },
      ] } },
      { answer: { status: 'not_found', citations: [] } },
    ],
  });
  expect(requestsAfterCompare).toEqual([]);
});
