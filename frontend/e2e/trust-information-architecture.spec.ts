import { expect, test } from '@playwright/test';

test('trust article navigation and native help work with the keyboard at 320px', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  const outgoing: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.includes('/api/')) outgoing.push(url.pathname);
  });
  await page.goto('./about.html');
  const sectionLink = page.getByRole('navigation', { name: 'On this page' })
    .getByRole('link', { name: 'Common questions' });
  await sectionLink.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#questions$/);
  const faq = page.getByRole('region', { name: 'Common questions' });
  await expect(faq).toBeFocused();
  const summary = faq.locator('summary').first();
  await summary.focus();
  await page.keyboard.press('Space');
  await expect(faq.locator('details').first()).toHaveAttribute('open', '');
  await expect(faq.getByText('Neither mode is a general document chatbot.', { exact: false })).toBeVisible();
  await page.keyboard.press('Space');
  await expect(faq.locator('details').first()).toHaveJSProperty('open', false);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  expect(outgoing).toEqual([]);
});

test('current-page and footer navigation remain explicit in dark preference', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 320, height: 740 });
  for (const [url, heading] of [
    ['about', 'About NoticeBridge AI'],
    ['privacy', 'Privacy & Data Handling'],
    ['terms', 'Terms of Use'],
  ]) {
    await page.goto('./' + url + '.html');
    await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Site information' }).locator('[aria-current=page]'))
      .toHaveAttribute('href', './' + url + '.html');
    expect(await page.evaluate(() => getComputedStyle(document.body).colorScheme)).toBe('dark');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    await expect(page.getByRole('link', { name: 'Back to NoticeBridge' })).toHaveAttribute('href', './index.html');
  }
});