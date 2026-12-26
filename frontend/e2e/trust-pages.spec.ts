import { expect, test } from '@playwright/test';

test('trust pages navigate within the app base and explain distinct data paths', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto('./');
  const root = new URL('./', page.url());
  const footer = page.getByRole('contentinfo');
  const about = footer.getByRole('link', { name: 'About', exact: true });
  await expect(about).not.toHaveAttribute('target', '_blank');
  await expect(footer.getByRole('link', { name: 'Privacy & Data Handling', exact: true }))
    .not.toHaveAttribute('target', '_blank');
  await about.click();
  await expect(page).toHaveURL(new URL('about.html', root).href);
  await expect(page.getByRole('heading', { name: 'About NoticeBridge AI', level: 1 })).toBeVisible();
  const skip = page.getByRole('link', { name: 'Skip to content' });
  await skip.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();

  await page.getByRole('navigation', { name: 'Site information' })
    .getByRole('link', { name: 'Privacy & Data Handling' }).click();
  await expect(page).toHaveURL(new URL('privacy.html', root).href);
  await expect(page.getByRole('heading', { name: 'Privacy & Data Handling', level: 1 })).toBeVisible();
  await expect(page.getByRole('main')).toContainText('It has no upload form');
  await expect(page.getByRole('main')).toContainText('sends both selected PDFs');
  await expect(page.getByRole('main')).toContainText("backend's loopback address");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);

  await page.getByRole('link', { name: 'Back to NoticeBridge' }).click();
  await expect(page).toHaveURL(new URL('index.html', root).href);
});
