import { expect, test } from '@playwright/test';

const key = 'noticebridge.appearance.v1';

test('uses OS preference, lets the user override it, and preserves the selection', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.goto('/');
  const selector = page.getByRole('combobox', { name: 'Theme' });
  const workspace = page.locator('.comparison-shell');
  await expect(selector).toHaveValue('system');
  await expect(workspace).toHaveCSS('background-color', 'rgb(16, 23, 39)');
  await selector.selectOption('light');
  await expect(workspace).toHaveCSS('background-color', 'rgb(244, 247, 251)');
  await page.reload();
  await expect(selector).toHaveValue('light');
  await selector.selectOption('dark');
  await expect(workspace).toHaveCSS('background-color', 'rgb(16, 23, 39)');
});

test('a custom theme has a controlled preview, contrast feedback, cancel and persistent save', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('/');
  const workspace = page.locator('.comparison-shell');
  await page.getByRole('button', { name: 'Customize', exact: true }).click();
  const editor = page.getByRole('group', { name: 'Create a custom theme' });
  const background = editor.getByRole('textbox', { name: 'Page background', exact: true });
  await expect(background).toBeFocused();
  await background.fill('#fff4e8');
  await expect(workspace).toHaveCSS('background-color', 'rgb(255, 244, 232)');
  await expect.poll(() => page.evaluate(name => localStorage.getItem(name), key)).toBeNull();
  const textColor = editor.getByRole('textbox', { name: 'Text', exact: true });
  await textColor.fill('#fff4e8');
  await expect(editor.getByText('Text needs more contrast against the background.')).toBeVisible();
  await expect(editor.getByRole('button', { name: 'Save custom theme' })).toBeDisabled();
  await editor.getByRole('button', { name: 'Cancel' }).click();
  await expect(workspace).toHaveCSS('background-color', 'rgb(244, 247, 251)');

  await page.getByRole('combobox', { name: 'Theme' }).selectOption('custom');
  await background.fill('#fff4e8');
  await editor.getByRole('textbox', { name: 'Links and buttons', exact: true }).fill('#8d1d50');
  await editor.getByRole('button', { name: 'Save custom theme' }).click();
  await page.reload();
  await expect(page.getByRole('combobox', { name: 'Theme' })).toHaveValue('custom');
  await expect(workspace).toHaveCSS('background-color', 'rgb(255, 244, 232)');
  const saved = await page.evaluate(name => JSON.parse(localStorage.getItem(name) ?? '{}'), key);
  expect(saved).toEqual({
    mode: 'custom',
    custom: { background: '#fff4e8', surface: '#ffffff', text: '#162540', accent: '#8d1d50' },
  });
});

test('invalid stored CSS does not get applied as a custom theme', async ({ page }) => {
  await page.addInitScript(name => localStorage.setItem(name, JSON.stringify({
    mode: 'custom',
    custom: { background: 'url(https://untrusted.invalid)', surface: '#ffffff', text: '#111111', accent: '#444444' },
  })), key);
  await page.goto('/');
  await expect(page.getByRole('combobox', { name: 'Theme' })).toHaveValue('system');
  await expect(page.locator('.comparison-shell')).not.toHaveAttribute('style', /untrusted/);
});
