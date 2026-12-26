import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

const fixture = {
  title: 'Fictional grants notice',
  original: ['Application fee: Rs. 500'],
  revised: ['Application fee: Rs. 350'],
};

test('keyboard trust navigation keeps an active comparison and review in the original tab', async ({ page }) => {
  let comparisons = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare') comparisons += 1;
  });
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto('./?view=compare');
  const workspace = page.url();
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: role + '-trust-fixture.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  const siteInfo = page.getByRole('navigation', { name: 'Site information' });
  const pages = [
    { link: 'About', file: 'about.html', title: 'About NoticeBridge AI' },
    { link: 'Privacy & Data Handling', file: 'privacy.html', title: 'Privacy & Data Handling' },
    { link: 'Terms of Use', file: 'terms.html', title: 'Terms of Use' },
  ];
  for (const item of pages) {
    const link = siteInfo.getByRole('link', { name: item.link + ' (opens in a new tab)', exact: true });
    await expect(link).toHaveAttribute('target', '_blank');
    await expect(link).toHaveAttribute('rel', 'noopener');
  }
  await page.getByRole('button', { name: 'Compare documents' }).press('Enter');
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toBeVisible();
  const review = page.getByRole('checkbox', { name: /Verify the fee/ }).first();
  await review.check();

  for (const item of pages) {
    const opened = page.waitForEvent('popup');
    await siteInfo.getByRole('link', { name: item.link + ' (opens in a new tab)', exact: true }).press('Enter');
    const tab = await opened;
    try {
      await expect(tab).toHaveURL(new URL(item.file, workspace).href);
      await expect(tab.getByRole('heading', { name: item.title, level: 1 })).toBeVisible();
      await expect(tab.getByRole('link', { name: 'Back to NoticeBridge' })).not.toHaveAttribute('target', '_blank');
    } finally {
      await tab.close();
    }
    await expect(page).toHaveURL(workspace);
    await expect(sources).toContainText('original-trust-fixture.pdf');
    await expect(sources).toContainText('revised-trust-fixture.pdf');
    await expect(review).toBeChecked();
    expect(comparisons).toBe(1);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});
