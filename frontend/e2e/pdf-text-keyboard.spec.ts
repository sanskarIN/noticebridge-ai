import { expect, test, type Page } from '@playwright/test';

async function openExample(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const action = page.getByRole('button', { name: 'Prepare both PDFs for search' });
  await expect(action).toBeEnabled();
  return action;
}

test('desktop keyboard: index, search, return from cited page, and clear without losing focus', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const action = await openExample(page);
  await action.focus();
  await page.keyboard.press('Enter');

  const field = page.getByRole('textbox', { name: 'Question about printed PDF text' });
  await expect(field).toBeFocused();
  await expect(page.getByRole('status').filter({ hasText: 'Ready to search the printed text.' })).toBeVisible();
  const liveLog = page.getByRole('log', { name: 'Local PDF text questions' });
  await expect(liveLog).toBeAttached();
  await expect(liveLog.getByRole('article')).toHaveCount(0);

  await field.fill('Compare the application deadline in the original and revised notices.');
  await page.keyboard.press('Enter');
  await expect(liveLog.getByRole('article')).toHaveCount(1);
  const openPage = liveLog.getByRole('button', { name: 'Open source PDF page' }).first();
  await openPage.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(openPage).toBeFocused();

  const clear = page.getByRole('button', { name: 'Clear text Q&A' });
  await clear.focus();
  await page.keyboard.press('Enter');
  await expect(liveLog).toBeAttached();
  await expect(liveLog.getByRole('article')).toHaveCount(0);
  await expect(field).toBeFocused();
});

test('320px: indexing does not steal focus and the persistent shortcut enters text search', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  const action = await openExample(page);
  const reportQuestion = page.getByRole('textbox', { name: 'Your question', exact: true });
  const reportInput = await reportQuestion.elementHandle();
  if (!reportInput) throw new Error('Missing report question field');
  // Start indexing, then move to the other scope in the same event turn.
  // No assumption about PDF.js load time or network interception is needed.
  await action.evaluate((button, target) => {
    if (!(button instanceof HTMLButtonElement) || !(target instanceof HTMLTextAreaElement)) {
      throw new Error('Unexpected search control types');
    }
    button.focus();
    button.click();
    target.focus();
  }, reportInput);
  await reportInput.dispose();

  const shortcut = page.getByRole('button', { name: 'Go to PDF text search' });
  await expect(shortcut).toBeVisible();
  await expect(reportQuestion).toBeFocused();
  await shortcut.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('textbox', { name: 'Question about printed PDF text' })).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});
