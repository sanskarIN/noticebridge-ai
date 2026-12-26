import { expect, test, type Page } from '@playwright/test';

const surfaces = {
  matchedChange: '.results .status.confirmed_change',
  noModel: '.results .chat-local-label',
  cautionMark: '.results .caution > span',
};

async function sample(page: Page) {
  return await page.evaluate(selectors => {
    function l(color: string) {
      const rgb = color.match(/[\d.]+/gu)?.map(Number) ?? [];
      if (rgb.length < 3 || (rgb.length > 3 && rgb[3] !== 1)) throw new Error(color);
      return rgb.slice(0, 3).reduce((sum, n, i) => {
        const v = n / 255;
        return sum + [.2126, .7152, .0722][i] * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
      }, 0);
    }
    return Object.fromEntries(Object.entries(selectors).map(([key, selector]) => {
      const node = document.querySelector(selector);
      if (!node) throw new Error(selector);
      const { color, backgroundColor } = getComputedStyle(node);
      const foreground = l(color), background = l(backgroundColor);
      const ratio = (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
      return [key, { color, backgroundColor, ratio }];
    }));
  }, surfaces);
}

test('qualification receipt: nested showcase computed contrast and reconstructed old custom colors', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('./');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  await expect(page.locator(surfaces.matchedChange).first()).toBeVisible();
  const paper = await sample(page);
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByLabel('Workspace theme').selectOption('contrast');
  const contrast = await sample(page);
  await page.getByLabel('Background', { exact: true }).fill('#14212a');
  await page.getByLabel('Text', { exact: true }).fill('#edf4ef');
  await page.getByLabel('Accent', { exact: true }).fill('#8fe7c5');
  await page.getByRole('button', { name: 'Apply custom theme' }).click();
  await expect(page.locator('.paper-workspace')).toHaveCSS('background-color', 'rgb(20, 33, 42)');
  const custom = await sample(page);
  for (const theme of [paper, contrast, custom]) {
    for (const color of Object.values(theme)) expect(color.ratio).toBeGreaterThanOrEqual(4.5);
  }

  // Recreate only the old fixed colors in this temporary browser page, not
  // a baseline rebuild. Production and checked-in test files are unaltered.
  await page.evaluate(selectors => {
    for (const key of ['matchedChange', 'noModel'] as const) {
      document.querySelector<HTMLElement>(selectors[key])?.style.setProperty('background-color', '#dfebdd', 'important');
    }
    document.querySelector<HTMLElement>(selectors.cautionMark)?.style.setProperty('color', '#fff', 'important');
  }, surfaces);
  const reconstructedOldCustom = await sample(page);
  for (const color of Object.values(reconstructedOldCustom)) expect(color.ratio).toBeLessThan(4.5);
  await test.info().attach('computed-colors', {
    body: Buffer.from(JSON.stringify({ paper, contrast, custom, reconstructedOldCustom })),
    contentType: 'application/json',
  });
});
