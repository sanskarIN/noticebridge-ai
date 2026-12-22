import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';

/**
 * Browser integration for the on-device report Q&A and opt-in PDF text layer.
 * The existing fictional showcase avoids private documents and external AI.
 */

test.describe('Evidence-first document question answering', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/?view=compare');
    await page.getByRole('button', { name: /Try a fictional notice/ }).click();
    await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeVisible();
  });

  test('chat matches the readable Paper theme at a narrow viewport', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.setViewportSize({ width: 320, height: 720 });
    await page.getByText('Appearance', { exact: true }).click();
    await page.getByLabel('Workspace theme').selectOption('paper');
    await page.getByText('Appearance', { exact: true }).click();
    const chat = page.locator('.chat-workbench');
    await expect(chat).toHaveCSS('background-color', 'rgb(255, 254, 251)');
    await expect(chat).toHaveCSS('color', 'rgb(34, 44, 37)');
    await expect(page.getByRole('region', { name: 'Ask about this comparison' })
      .getByText('Runs on this device', { exact: true })).toBeVisible();
    await page.getByLabel('Your question').fill('Which deadlines changed?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' }))
      .toContainText('Referenced source passages');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  });


  test('comparison navigation reaches the composer and keeps a keyboard conversation continuous', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 720 });
    const nav = page.getByRole('navigation', { name: 'Comparison sections' });
    const shortcut = nav.getByRole('link', { name: 'Ask a question' });
    await shortcut.focus();
    await page.keyboard.press('Enter');

    const chat = page.getByRole('region', { name: 'Ask about this comparison' });
    await expect(chat.getByRole('heading', { name: 'Ask about this comparison' })).toBeFocused();
    await expect(chat.getByRole('group', { name: 'Try a question' })).toBeVisible();

    const input = chat.getByRole('textbox', { name: 'Your question', exact: true });
    await input.fill('Which deadlines changed?');
    await input.press('Enter');
    const history = chat.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(history).toContainText('Referenced source passages');
    await expect(input).toBeFocused();
    const answerBox = await history.boundingBox();
    const composerBox = await input.boundingBox();
    expect(answerBox && composerBox && answerBox.y + answerBox.height <= composerBox.y).toBe(true);
    const latest = chat.getByRole('button', { name: 'Go to latest comparison answer' });
    await latest.focus();
    await page.keyboard.press('Enter');
    await expect(history.locator('.chat-exchange').last()).toBeFocused();

    await input.fill('What is the intergalactic scholarship eligibility?');
    await input.press('Enter');
    await expect(history).toContainText('This comparison does not answer that');
    await expect(history.locator('.chat-exchange').last().getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
    await expect(input).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  });
  test('report chat is available without opting into PDF text indexing', async ({ page }) => {
    await expect(page.getByRole('region', { name: 'Ask about this comparison' })
      .getByText('Runs on this device', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Prepare both PDFs for search' })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Question about printed PDF text' })).toHaveCount(0);
    await expect(page.getByRole('textbox', { name: 'Your question', exact: true })).toBeEnabled();
  });

  test('suggested summary explains report counts without pretending to authenticate notices', async ({ page }) => {
    await page.getByLabel('Your question').fill('Summarize all recorded changes.');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'Comparison summary' })).toBeVisible();
    await expect(log).toContainText('not a verified official notice');
  });

  test('asking about a deadline displays source references and PDF page preview', async ({ page }) => {
    await page.getByLabel('Your question').fill('Which deadlines changed?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log).toContainText('Referenced source passages');
    const buttons = log.getByRole('button', { name: 'Open cited PDF page' });
    const citation = log.locator('.chat-citation').filter({ hasText: 'original-fictional-notice.pdf' })
      .getByRole('button', { name: 'Open cited PDF page' }).first();
    const revised = log.locator('.chat-citation').filter({ hasText: 'revised-fictional-notice.pdf' })
      .getByRole('button', { name: 'Open cited PDF page' }).first();
    await expect(citation).toBeEnabled();
    await expect(citation).toHaveAccessibleDescription(/Original · Page 1 original-fictional-notice\.pdf f\d/);
    await expect(revised).toHaveAccessibleDescription(/Revised · Page 1 revised-fictional-notice\.pdf f\d/);
    const sourceDescriptions = await buttons.evaluateAll(nodes => nodes.map(node => {
      const ids = (node.getAttribute('aria-describedby') ?? '').trim().split(/\s+/).filter(Boolean);
      return { ids, targets: ids.map(id => document.querySelectorAll('#' + CSS.escape(id)).length) };
    }));
    expect(sourceDescriptions.length).toBeGreaterThanOrEqual(2);
    for (const { ids, targets } of sourceDescriptions) {
      expect(ids).toHaveLength(3);
      expect(targets).toEqual([1, 1, 1]);
    }
    const allIds = sourceDescriptions.flatMap(source => source.ids);
    expect(new Set(allIds).size).toBe(allIds.length);
    await citation.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'original-fictional-notice.pdf · Page 1' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(citation).toBeFocused();

    // Removing a PDF clears the source-bound report; previously offered
    // citation controls and literal quotes must not survive the removal.
    const removeOriginal = page.getByRole('button', { name: 'Remove original notice' });
    await removeOriginal.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('#original')).toBeFocused();
    await expect(page.getByRole('button', { name: 'Remove updated notice' })).toBeVisible();
    await expect(log).toHaveCount(0);
    await expect(buttons).toHaveCount(0);
  });

  test('specific count provides report-backed citations instead of a category-wide total', async ({ page }) => {
    await page.getByLabel('Your question').fill('How many registration deadlines changed?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'Source-backed finding count' })).toBeVisible();
    await expect(log).toContainText('source-backed finding');
    await expect(log).toContainText('Referenced source passages');
    await expect(log.getByRole('button', { name: 'Open cited PDF page' }).first()).toBeEnabled();
  });

  test('an unsupported named-topic count abstains instead of claiming zero or another total', async ({ page }) => {
    await page.getByLabel('Your question').fill('How many nursing deadlines changed in 2027?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'This comparison does not answer that' })).toBeVisible();
    await expect(log.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
  });

  test('unsupported question does not fabricate evidence', async ({ page }) => {
    await page.getByLabel('Your question').fill('What is the intergalactic scholarship eligibility?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'This comparison does not answer that' })).toBeVisible();
    await expect(log.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
  });

  test('coverage question explains why a report might be incomplete', async ({ page }) => {
    await page.getByLabel('Your question').fill('Which PDF pages need checking?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'Document text coverage' })).toBeVisible();
    await expect(log).toContainText('cannot prove');
  });

  test('official-authenticity question is answered with a limitation, not a certificate', async ({ page }) => {
    await page.getByLabel('Your question').fill('Is this an official government verified notice?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const log = page.getByRole('log', { name: 'Questions and evidence-grounded answers' });
    await expect(log.getByRole('heading', { name: 'Official source verification' })).toBeVisible();
    await expect(log).toContainText('does not establish');
    await expect(log.getByRole('button', { name: 'Open cited PDF page' })).toHaveCount(0);
  });

  test('input length is bounded and keyboard submission works', async ({ page }) => {
    const input = page.getByLabel('Your question');
    await input.fill('Which deadlines changed?');
    await input.press('Enter');
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toContainText('Which deadlines changed?');
    await expect(input).toHaveValue('');
    await input.fill('x'.repeat(600));
    await expect(input).toHaveValue('x'.repeat(500));
  });

  test('Shift+Enter inserts a line without submitting', async ({ page }) => {
    const input = page.getByLabel('Your question');
    await input.fill('Which deadline');
    await input.press('Shift+Enter');
    await input.type('changed?');
    await expect(input).toHaveValue('Which deadline\nchanged?');
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toHaveCount(0);
  });

  test('export and clear are in-memory actions with no external chat request', async ({ page }) => {
    const calls: string[] = [];
    page.on('request', request => { if (/\/api\/(ask|chat|question)/u.test(request.url())) calls.push(request.url()); });
    await page.getByLabel('Your question').fill('Which fees changed?');
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    const downloadPromise = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export chat evidence (JSON)' }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe('noticebridge-chat-evidence.json');
    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toHaveCount(0);
    expect(calls).toEqual([]);
  });

  test('source text-layer indexing is user-initiated and reports page coverage', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await expect(page.getByLabel('Question about printed PDF text')).toBeVisible();
    await expect(page.getByText(/pages with browser-extracted text/)).toHaveCount(2);
    await page.getByLabel('Question about printed PDF text').fill('Which deadline changed?');
    await page.getByRole('button', { name: 'Search text' }).click();
    const log = page.getByRole('log', { name: 'Local PDF text questions' });
    await expect(log).toContainText('PDF text');
    await expect(log).toContainText('source excerpts');
  });

  test('fictional PDFs keep single-source comparison evidence incomplete', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    const input = page.getByLabel('Question about printed PDF text');
    await expect(input).toBeVisible();
    const calls: string[] = [];
    page.on('request', request => { if (/\/api\//u.test(request.url())) calls.push(request.url()); });

    await input.fill('Compare 500');
    await page.getByRole('button', { name: 'Search text' }).click();
    const log = page.getByRole('log', { name: 'Local PDF text questions' });
    await expect(log).toContainText('Matching excerpts are shown from only one document');
    await expect(log.getByRole('listitem')).toHaveCount(1);
    await expect(log.getByRole('listitem').first()).toContainText('Original · Page 1');
    await expect(log.getByRole('listitem').first()).toContainText('500');

    await input.fill('Compare application fee');
    await page.getByRole('button', { name: 'Search text' }).click();
    const second = log.getByRole('article').last();
    await expect(second).toContainText('Original · Page 1');
    await expect(second).toContainText('Revised · Page 1');

    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export text Q&A (JSON)' }).click();
    const download = await pending;
    const result = JSON.parse(await readFile(await download.path(), 'utf8'));
    expect(result.exchanges.map(({ answer }) => answer.status)).toEqual(['incomplete', 'sources_found']);
    expect(calls).toEqual([]);
  });

  test('PDF full-text search can open page, then return keyboard focus', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    const input = page.getByLabel('Question about printed PDF text');
    await expect(input).toBeVisible();
    await input.fill('deadline');
    await page.getByRole('button', { name: 'Search text' }).click();
    const citations = page.getByRole('log', { name: 'Local PDF text questions' });
    await expect(citations.getByRole('button', { name: 'Open source PDF page' }).first()).toBeVisible();
    await citations.getByRole('button', { name: 'Open source PDF page' }).first().click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByRole('button', { name: /Close preview/ }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
  });

  test('local source questions do not trigger chat HTTP calls', async ({ page }) => {
    await page.getByRole('button', { name: 'Prepare both PDFs for search' }).click();
    await expect(page.getByLabel('Question about printed PDF text')).toBeVisible();
    const calls: string[] = [];
    page.on('request', request => { if (/\/api\//u.test(request.url())) calls.push(request.url()); });
    await page.getByLabel('Question about printed PDF text').fill('fee');
    await page.getByRole('button', { name: 'Search text' }).click();
    await expect(page.getByRole('log', { name: 'Local PDF text questions' })).toBeVisible();
    expect(calls).toEqual([]);
  });
});
