import { mkdir, readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';

test('static showcase opens the evidence and exports a labeled report without an API', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./');
  await expect(page.getByRole('button', { name: /Compare documents/ })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'PDF comparison workspace' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Retry comparison' })).toHaveCount(0);
  const example = page.getByRole('article', { name: 'Application deadline' });
  await expect(example).toContainText('Moved 6 days earlier');
  await expect(example.locator('time')).toHaveText(['19 December 2026', '13 December 2026']);
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  await expect(page.getByText('Saved comparison from the NoticeBridge engine · Fictional notices')).toBeVisible();
  await page.getByRole('button', { name: /Inspect finding: Deadline moved 6 days earlier/ }).click();
  const target = page.locator('#finding-f1');
  await expect(target).toBeFocused();
  await target.getByRole('button', { name: /Open PDF page/ }).last().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.locator('.evidence-highlight')).toBeInViewport({ ratio: 1 });
  await expect(dialog.getByRole('button', { name: /Close preview/ })).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Escape');
  await target.getByRole('button', { name: 'Compare source pages' }).click();
  await expect(dialog.locator('.evidence-highlight')).toHaveCount(2);
  await expect(dialog.locator('.preview-quote')).toHaveText([
    'Application deadline: 19 December 2026', 'Application deadline: 13 December 2026',
  ]);
  await page.keyboard.press('Escape');
  await target.getByRole('checkbox').check();
  const downloadReady = page.waitForEvent('download');
  await page.getByRole('button', { name: /Export evidence report/ }).click();
  const report = JSON.parse(await readFile(await (await downloadReady).path(), 'utf8'));
  expect(report.comparison_source).toBe('showcase');
  expect(report.automatic_ocr).toBe(false);
  expect(report.review).toEqual(['f1']);
  expect(report.documents).toHaveLength(2);
  expect(apiCalls).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});

test('static GitHub Pages-style batch inspector reads a local partial index without an API', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./?view=batch');
  await expect(page.getByRole('heading', { name: 'Inspect a saved batch' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '1. Choose index.json' })).toBeVisible();

  const index = {
    format: 'noticebridge-batch-index',
    version: 1,
    manifest_sha256: 'a'.repeat(64),
    case_count: 1,
    completed_count: 0,
    complete: false,
    authority_verified: false,
    status_counts: {
      confirmed_change: 0, possible_change: 0, contradiction: 0, missing_information: 0,
    },
    cases: [],
  };
  await page.getByLabel('Batch index (up to 128 KiB)').setInputFiles({
    name: 'index.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(index)),
  });
  await expect(page.getByText(/Incomplete batch: the index records only a completed prefix/))
    .toBeVisible();
  await expect(page.getByText(/0 of 1 cases saved/)).toBeVisible();
  expect(apiCalls).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(321);

  await page.getByRole('link', { name: 'Return to comparison' }).click();
  await expect(page.getByRole('heading', { name: 'Compare two versions of a notice.' })).toBeVisible();
  expect(apiCalls).toEqual([]);
});

test('desktop demo presents the sample and comparison action without scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('./');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Compare two versions of a notice.');
  const rail = page.getByRole('banner');
  await expect(page.locator('.conversation-shell')).toHaveAttribute('data-workspace-theme', 'dark');
  await expect(page.locator('.conversation-shell')).toHaveCSS('background-color', 'rgb(21, 22, 23)');
  await expect(rail).toHaveCSS('background-color', 'rgb(28, 30, 32)');
  await expect(rail).toHaveCSS('position', 'sticky');
  const railBox = await rail.boundingBox();
  const mainBox = await page.getByRole('main').boundingBox();
  expect(railBox && mainBox && railBox.x === 0 && railBox.height === 900 &&
    railBox.width >= 220 && mainBox.x >= railBox.width).toBe(true);
  expect(await page.evaluate(() => [localStorage.getItem('noticebridge-workspace-theme-v1'),
    localStorage.getItem('noticebridge-workspace-theme-v2')])).toEqual([null, null]);
  await expect(page.getByRole('navigation', { name: 'Current comparison shortcuts' })).toHaveCount(0);
  const sample = page.getByRole('region', { name: 'Sample documents' });
  await expect(sample.getByRole('listitem')).toHaveCount(2);
  await expect(sample.getByText('Original notice', { exact: true })).toBeVisible();
  await expect(sample.getByText('Revised notice', { exact: true })).toBeVisible();
  await expect(sample).toContainText('No uploads or sign-in.');
  const preview = page.getByRole('article', { name: 'Application deadline' });
  await expect(preview).toBeInViewport({ ratio: 1 });
  await expect(preview).toContainText('19 December 2026');
  await expect(preview).toContainText('13 December 2026');
  const open = page.getByRole('button', { name: 'Try a fictional notice' });
  await expect(open).toBeInViewport({ ratio: 1 });
  await page.setViewportSize({ width: 1280, height: 900 });
  const visualDir = 'test-results/noticebridge-visual-review';
  await mkdir(visualDir, { recursive: true });
  await page.screenshot({ path: visualDir + '/opening-desktop.png', animations: 'disabled' });
  await page.setViewportSize({ width: 320, height: 720 });
  await expect(sample).toBeVisible();
  const header = page.getByRole('banner');
  const compactNav = header.getByRole('navigation', { name: 'Primary navigation' });
  await expect(header).not.toHaveCSS('position', 'sticky');
  const bounds = await header.boundingBox();
  expect(bounds?.height ?? Infinity).toBeLessThanOrEqual(160);
  const links = compactNav.getByRole('link');
  await expect(links).toHaveCount(3);
  for (const link of await links.all()) {
    await expect(link).toBeVisible();
    expect((await link.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  const appearance = compactNav.getByText('Appearance', { exact: true });
  await appearance.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('Workspace theme')).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('Workspace theme')).toBeHidden();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  await page.screenshot({ path: visualDir + '/opening-mobile.png', animations: 'disabled' });
  await page.setViewportSize({ width: 1280, height: 900 });
  await open.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Findings', exact: true })).toBeFocused();
});

test('dark workspace carries the design through findings, PDF evidence, and report Q&A', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const findings = page.getByRole('heading', { name: 'Findings', exact: true });
  await expect(findings).toBeFocused();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Fictional notice comparison');
  const shortcuts = page.getByRole('navigation', { name: 'Current comparison shortcuts' });
  const askFromRail = shortcuts.getByRole('link', { name: 'Ask a question' });
  await askFromRail.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeFocused();
  const chatBounds = await page.getByRole('heading', { name: 'Ask about this comparison' }).boundingBox();
  const deeperReview = await page.getByRole('heading', { name: 'Check changes against the source PDFs' }).boundingBox();
  expect(chatBounds && deeperReview && chatBounds.y < deeperReview.y).toBe(true);
  await expect(shortcuts.getByRole('link', { name: 'Findings list' })).toHaveAttribute('href', '#comparison-findings');
  await expect(shortcuts.getByRole('link', { name: 'Check source coverage' })).toHaveAttribute('href', '#review-source-coverage');
  await expect(page.locator('.showcase-opening')).toHaveCount(0);
  await expect(page.locator('.conversation-shell')).toHaveCSS('background-color', 'rgb(21, 22, 23)');
  const review = page.getByRole('link', { name: /^Review changes/ });
  await expect(review).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('noticebridge-review.png') });
  await page.getByRole('button', { name: /Inspect finding: Deadline moved 6 days earlier/ }).click();
  const finding = page.locator('#finding-f1');
  await expect(finding).toHaveCSS('background-color', 'rgb(28, 30, 32)');
  const sourceButton = finding.getByRole('button', { name: 'Compare source pages' });
  await sourceButton.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toHaveCSS('background-color', 'rgb(28, 30, 32)');
  await expect(dialog.locator('.evidence-highlight')).toHaveCount(2);
  await page.keyboard.press('Escape');
  await expect(sourceButton).toBeFocused();
  await page.getByLabel('Your question').fill('Which deadlines changed?');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('Which deadlines changed?');
  await expect(page.locator('.chat-workbench')).toHaveCSS('background-color', 'rgb(21, 22, 23)');
  const visualDir = 'test-results/noticebridge-visual-review';
  await mkdir(visualDir, { recursive: true });
  await expect(page.getByRole('log')).toContainText('Referenced source passages');
  const sourceCards = page.locator('.chat-sources .chat-citation');
  await expect(sourceCards).toHaveCount(4);
  await expect(sourceCards.nth(2)).toContainText('19 December 2026');
  await expect(sourceCards.nth(3)).toContainText('13 December 2026');
  const first = await sourceCards.nth(0).boundingBox();
  const second = await sourceCards.nth(1).boundingBox();
  expect(first && second && Math.abs(first.y - second.y) <= 1 && second.x > first.x).toBe(true);
  await page.setViewportSize({ width: 320, height: 720 });
  const firstMobile = await sourceCards.nth(0).boundingBox();
  const secondMobile = await sourceCards.nth(1).boundingBox();
  expect(firstMobile && secondMobile && Math.abs(firstMobile.x - secondMobile.x) <= 1 && secondMobile.y > firstMobile.y).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.locator('.chat-workbench').screenshot({ path: visualDir + '/fictional-chat.png', animations: 'disabled' });
  await page.setViewportSize({ width: 1280, height: 900 });
  const openingAbout = page.waitForEvent('popup');
  await page.getByRole('navigation', { name: 'Site information' }).getByRole('link', { name: /^About(?: \(opens in a new tab\))?$/ }).click();
  const about = await openingAbout;
  await about.setViewportSize({ width: 1280, height: 900 });
  await expect(about.getByRole('heading', { level: 1 })).toBeVisible();
  await about.screenshot({ path: visualDir + '/about-desktop.png', animations: 'disabled' });
  await about.close();
  expect(apiCalls).toEqual([]);
});

test('theme controls persist across comparison and batch and reject low contrast', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('./');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('contrast');
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await page.getByLabel('Text', { exact: true }).fill('#f6f4ed');
  await expect(page.getByRole('button', { name: 'Apply custom theme' })).toBeDisabled();
  await expect(page.getByText('Text and accent need more contrast', { exact: false })).toBeVisible();
  await page.getByLabel('Background', { exact: true }).fill('#faf4e8');
  await page.getByLabel('Text', { exact: true }).fill('#172018');
  await page.getByLabel('Accent', { exact: true }).fill('#293e77');
  await page.getByRole('button', { name: 'Apply custom theme' }).click();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  await page.getByRole('link', { name: 'Batch review', exact: true }).click();
  await expect(page.locator('.batch-panel').first()).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  await page.reload();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(250, 244, 232)');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(246, 244, 237)');
});


test('keeps a legacy Paper preference and persists a deliberate new choice', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('noticebridge-workspace-theme-v1', JSON.stringify({
      theme: 'paper', custom: { page: '#f6f4ed', text: '#222c25', accent: '#24493b' },
    }));
  });
  await page.goto('./');
  const shell = page.locator('.conversation-shell');
  await expect(shell).toHaveAttribute('data-workspace-theme', 'paper');
  await expect(shell).toHaveCSS('background-color', 'rgb(246, 244, 237)');
  expect(await page.evaluate(() => localStorage.getItem('noticebridge-workspace-theme-v2'))).toBeNull();
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('dark');
  await expect(shell).toHaveAttribute('data-workspace-theme', 'dark');
  await page.reload();
  await expect(shell).toHaveAttribute('data-workspace-theme', 'dark');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await page.reload();
  await expect(shell).toHaveAttribute('data-workspace-theme', 'paper');
});
test('notice-review status badges stay readable across dark, Paper, high contrast and custom palettes', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('./');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const badges = [
    page.locator('.results .status.confirmed_change').first(),
    page.locator('.results .chat-local-label'),
    page.locator('.results .caution > span').first(),
  ];

  async function assertContrast(theme: string) {
    for (const badge of badges) {
      await expect(badge).toBeVisible();
      const ratio = await badge.evaluate(element => {
        const style = getComputedStyle(element);
        function luminance(color: string) {
          const rgb = color.match(/[\d.]+/gu)?.map(Number) ?? [];
          if (rgb.length < 3 || (rgb.length > 3 && rgb[3] !== 1)) {
            throw new Error(`Unexpected badge color: ${color}`);
          }
          const weights = [.2126, .7152, .0722];
          return rgb.slice(0, 3).reduce((sum, channel, i) => {
            const value = channel / 255;
            const linear = value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
            return sum + linear * weights[i];
          }, 0);
        }
        const light = luminance(style.color);
        const dark = luminance(style.backgroundColor);
        return (Math.max(light, dark) + .05) / (Math.min(light, dark) + .05);
      });
      expect(ratio, theme + ': badge foreground/background contrast').toBeGreaterThanOrEqual(4.5);
    }
  }

  await assertContrast('Dark Workspace');
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('paper');
  await assertContrast('Paper');
  await page.getByLabel('Workspace theme').selectOption('contrast');
  await assertContrast('High contrast');
  await page.getByLabel('Background', { exact: true }).fill('#14212a');
  await page.getByLabel('Text', { exact: true }).fill('#edf4ef');
  await page.getByLabel('Accent', { exact: true }).fill('#8fe7c5');
  const apply = page.getByRole('button', { name: 'Apply custom theme' });
  await expect(apply).toBeEnabled();
  await apply.click();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(20, 33, 42)');
  await assertContrast('Dark custom');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});


test('typed topic question offers a PDF choice and opens an actual quoted page without API calls', async ({ page }) => {
  const apiCalls: string[] = [];
  await page.route('**/api/**', route => {
    apiCalls.push(route.request().url());
    return route.abort();
  });
  await page.goto('./');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const question = page.getByLabel('Your question', { exact: true });
  const exact = 'Can you tell me that what topic about that PDF?';
  await question.fill(exact);
  await question.press('Enter');
  const overview = page.getByRole('article', { name: 'What the PDF is about' });
  await expect(overview).toContainText('Which PDF do you mean?');
  await expect(overview.getByRole('list', { name: 'Quoted PDF text' })).toHaveCount(0);
  await expect(overview.getByRole('heading')).toBeFocused();
  await overview.getByRole('button', { name: 'Original PDF' }).click();
  await expect(overview.locator('blockquote')).toHaveText('Riverton Student Grant');
  await expect(overview).toContainText('original-fictional-notice.pdf');
  await overview.getByRole('button', { name: 'Open PDF page 1' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('original-fictional-notice.pdf');
  await page.keyboard.press('Escape');
  await overview.getByRole('button', { name: 'Updated PDF' }).click();
  await expect(overview.locator('blockquote')).toHaveText('Riverton Student Grant');
  await expect(overview).toContainText('revised-fictional-notice.pdf');

  await question.fill('Which deadlines changed?');
  await question.press('Enter');
  await expect(overview).toHaveCount(0);
  await expect(page.getByRole('log')).toContainText('19 December 2026');
  await expect(page.getByRole('log')).toContainText('13 December 2026');
  await question.fill('What topic is discussed in section 4 of the PDF?');
  await question.press('Enter');
  await expect(overview).toHaveCount(0);
  await expect(page.getByRole('log')).toContainText('What topic is discussed in section 4 of the PDF?');
  expect(apiCalls).toEqual([]);
});
