import { expect, test } from '@playwright/test';

test('trust pages navigate within the app base and explain distinct data paths', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  const api: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname.includes('/api/')) api.push(request.method() + ' ' + request.url());
  });
  await page.goto('./');
  const root = new URL('./', page.url());
  const footer = page.getByRole('contentinfo');
  const about = footer.getByRole('link', { name: 'About', exact: true });
  await expect(about).not.toHaveAttribute('target', '_blank');
  await expect(footer.getByRole('link', { name: 'Privacy & Data Handling', exact: true }))
    .not.toHaveAttribute('target', '_blank');
  await expect(footer.getByRole('link', { name: 'Terms of Use', exact: true }))
    .not.toHaveAttribute('target', '_blank');
  await about.click();
  await expect(page).toHaveURL(new URL('about.html', root).href);
  await expect(page.getByRole('heading', { name: 'About NoticeBridge AI', level: 1 })).toBeVisible();
  const skip = page.getByRole('link', { name: 'Skip to content' });
  await skip.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();
  await expect(page.getByRole('main')).toContainText('created and is maintained by Sanskar');
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex, nofollow');
  await expect(page.locator('link[rel="canonical"]')).toHaveCount(0);

  await page.getByRole('navigation', { name: 'Site information' })
    .getByRole('link', { name: 'Privacy & Data Handling' }).click();
  await expect(page).toHaveURL(new URL('privacy.html', root).href);
  await expect(page.getByRole('heading', { name: 'Privacy & Data Handling', level: 1 })).toBeVisible();
  await expect(page.getByRole('main')).toContainText('It has no upload form');
  await expect(page.getByRole('main')).toContainText('sends both selected PDFs');
  await expect(page.getByRole('main')).toContainText("backend's loopback address");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);

  const terms = page.getByRole('navigation', { name: 'Site information' })
    .getByRole('link', { name: 'Terms of Use', exact: true });
  await terms.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new URL('terms.html', root).href);
  await expect(page.getByRole('heading', { name: 'Terms of Use', level: 1 })).toBeVisible();
  await expect(page.getByRole('navigation', { name: 'Site information' })
    .getByRole('link', { name: 'Terms of Use', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('link', { name: 'Skip to content' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex, nofollow');
  expect(api).toEqual([]);

  await page.getByRole('link', { name: 'Back to NoticeBridge' }).click();
  await expect(page).toHaveURL(new URL('index.html', root).href);
});
