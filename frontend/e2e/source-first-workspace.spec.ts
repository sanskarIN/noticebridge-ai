import { expect, test } from '@playwright/test';

for (const width of [320, 768, 1440]) {
  test(`source-first demo is usable at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const network: string[] = [];
    page.on('request', request => {
      if (new URL(request.url()).pathname.startsWith('/api/')) network.push(request.url());
    });
    await page.goto('./');
    await expect(page.getByRole('navigation', { name: 'Primary navigation' })
      .getByRole('link', { name: 'Fictional demo' })).toBeVisible();
    const sample = page.getByRole('region', { name: 'Sample documents' });
    const sampleFiles = sample.getByRole('listitem');
    await expect(sampleFiles).toHaveCount(2);
    await expect(sampleFiles.nth(0)).toContainText('Original notice');
    await expect(sampleFiles.nth(0)).toContainText('Earlier version');
    await expect(sampleFiles.nth(1)).toContainText('Revised notice');
    await expect(sampleFiles.nth(1)).toContainText('Updated version');
    await expect(sample).toContainText('No uploads or sign-in.');
    await expect(page.getByRole('region', { name: 'PDF comparison workspace' })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    const example = page.getByRole('button', { name: 'Try a fictional notice' });
    await example.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { name: 'Findings', exact: true })).toBeFocused();
    const sources = page.getByRole('region', { name: 'Sources at a glance' });
    await expect(sources).toContainText('Saved fictional example');
    await expect(sources).toContainText('Text on every page');
    const pair = sources.getByRole('list', { name: 'Original and updated PDF sources' }).getByRole('listitem');
    await expect(pair.nth(0)).toContainText('original-fictional-notice.pdf');
    await expect(pair.nth(1)).toContainText('revised-fictional-notice.pdf');
    await expect(pair.nth(0)).toContainText('1 of 1 pages yielded text');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    await sources.screenshot({ path: info.outputPath('source-brief.png') });
    const shortcuts = sources.getByRole('navigation', { name: 'Choose what to review' });
    await shortcuts.getByRole('link', { name: /^Search inside the PDFs/ }).focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#fulltext-qa-heading$/);
    await expect(page.getByRole('heading', { name: 'Search inside the PDFs' })).toBeFocused();
    await shortcuts.getByRole('link', { name: /^Ask about changes/ }).click();
    await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeFocused();
    await page.getByRole('button', { name: 'Which deadlines changed?' }).click();
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toContainText('13 December 2026');
    expect(network).toEqual([]);
  });
}

test('numbers and unresolved dates stay understandable under the admitted dark palette', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('./');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const fee = page.locator('.finding').filter({ hasText: 'Rs. 500' }).filter({ hasText: 'Rs. 350' });
  const feeHighlights = fee.locator('.evidence-card mark');
  await expect(feeHighlights).toHaveCount(2);
  await expect(fee.locator('.value-changes')).toContainText('Rs. 500 → Rs. 350');
  const dates = page.locator('.finding').filter({ hasText: '01/02/2027' }).filter({ hasText: '02/01/2027' });
  await expect(dates.locator('.value-changes')).toContainText('Date: Uncertain');
  await expect(dates.locator('.value-changes')).toContainText('check the source');
  const disclosure = fee.getByText('How we matched the text', { exact: true });
  const score = fee.getByText(/similar wording score/);
  await expect(score).toBeHidden();
  await disclosure.focus();
  await page.keyboard.press('Enter');
  await expect(score).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(score).toBeHidden();
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Background', { exact: true }).fill('#14212a');
  await page.getByLabel('Text', { exact: true }).fill('#edf4ef');
  await page.getByLabel('Accent', { exact: true }).fill('#8fe7c5');
  const apply = page.getByRole('button', { name: 'Apply custom theme' });
  await expect(apply).toBeEnabled();
  await apply.click();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(20, 33, 42)');
  for (const mark of await feeHighlights.all()) {
    const ratio = await mark.evaluate(element => {
      const style = getComputedStyle(element);
      function luminance(color: string) {
        const rgb = color.match(/[\d.]+/gu)?.map(Number) ?? [];
        if (rgb.length !== 3) throw new Error(`Unexpected highlight color: ${color}`);
        return rgb.reduce((sum, channel, i) => {
          const c = channel / 255;
          return sum + [.2126, .7152, .0722][i] *
            (c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
        }, 0);
      }
      const a = luminance(style.color);
      const b = luminance(style.backgroundColor);
      return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    });
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});
