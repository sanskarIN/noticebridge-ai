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
    const intro = page.getByRole('list', { name: 'What you can do in the demo' });
    await expect(intro.getByRole('listitem')).toHaveCount(3);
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
    await expect(page.getByRole('heading', { name: 'Ask about the PDF text layers (optional)' })).toBeFocused();
    await shortcuts.getByRole('link', { name: /^Ask about changes/ }).click();
    await expect(page.getByRole('heading', { name: 'Ask about this comparison' })).toBeFocused();
    await page.getByRole('button', { name: 'Which deadlines changed?' }).click();
    await expect(page.getByRole('log', { name: 'Questions and evidence-grounded answers' })).toContainText('13 December 2026');
    expect(network).toEqual([]);
  });
}
