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

test('trust pages start dark even when the OS asks for light', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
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

test('page-only appearance can select light and return to dark without scripts', async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, javaScriptEnabled: false, viewport: { width: 320, height: 740 } });
  try {
    await page.goto('./privacy.html');
    const group = page.getByRole('group', { name: 'Page appearance' });
    const dark = group.getByRole('radio', { name: 'Dark' });
    const light = group.getByRole('radio', { name: 'Light' });
    await expect(dark).toBeChecked();
    await dark.focus();
    await page.keyboard.press('ArrowRight');
    await expect(light).toBeFocused();
    await expect(light).toBeChecked();
    await expect(page.locator('body')).toHaveCSS('color-scheme', 'light');
    await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(247, 247, 243)');
    await page.keyboard.press('ArrowLeft');
    await expect(dark).toBeChecked();
    await expect(page.locator('body')).toHaveCSS('color-scheme', 'dark');
    await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(21, 22, 23)');
  } finally {
    await page.close();
  }
});

test('public showcase remains upload-free even if document chat is requested', async ({ page, baseURL }) => {
  test.skip(!baseURL || new URL(baseURL).pathname !== '/noticebridge/',
    'Requires the built showcase preview');
  await page.goto('./?view=document-chat');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.locator('input[type=file]')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Ask about a PDF', level: 1 })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Single-PDF chat', exact: true })).toHaveCount(0);
});
