import { expect, test, type Page } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

const fixture = {
  title: 'Fictional grant notice',
  original: ['Application fee: Rs. 500'],
  revised: ['Application fee: Rs. 350'],
};

async function compareOriginalPair(page: Page) {
  let requests = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare') requests += 1;
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=compare');
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: `kept-${role}.pdf`, mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  await page.getByRole('button', { name: 'Compare documents' }).click();
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toContainText('kept-original.pdf');
  await expect(sources).toContainText('kept-revised.pdf');
  expect(requests).toBe(1);
  return { sources, requestCount: () => requests };
}

test('rejecting a replacement keeps the reviewed comparison and explains the rejection at that input', async ({ page }) => {
  const { sources, requestCount } = await compareOriginalPair(page);
  const input = page.locator('#original');
  await input.setInputFiles({
    name: 'unsupported.txt', mimeType: 'text/plain', buffer: Buffer.from('Not a notice.'),
  });

  await expect(sources).toContainText('kept-original.pdf');
  await expect(page.locator('.upload-slot').filter({ has: input }).getByRole('alert'))
    .toHaveText(/Choose a nonempty PDF up to 10 MiB.*Previous selection kept/);
  await expect(input).toHaveAccessibleDescription(/Choose a nonempty PDF up to 10 MiB/);
  await expect(page.getByText('OCR comparison failed.', { exact: false })).toHaveCount(0);
  expect(requestCount()).toBe(1);

  await input.setInputFiles({
    name: 'accepted-original.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, 'original'),
  });
  await expect(page.locator('.upload-slot').filter({ has: input }).getByRole('alert')).toHaveCount(0);
  await expect(sources).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Compare documents' })).toBeEnabled();
  expect(requestCount()).toBe(1);
});

test('dropping two files reports the error at the correct input without pretending OCR failed', async ({ page }) => {
  const { sources, requestCount } = await compareOriginalPair(page);
  const input = page.locator('#revised');
  const slot = page.locator('.upload-slot').filter({ has: input });
  const drop = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['%PDF-1.4'], 'one.pdf', { type: 'application/pdf' }));
    transfer.items.add(new File(['%PDF-1.4'], 'two.pdf', { type: 'application/pdf' }));
    return transfer;
  });
  await slot.locator('.upload-card').dispatchEvent('drop', { dataTransfer: drop });
  await drop.dispose();

  await expect(sources).toContainText('kept-revised.pdf');
  await expect(slot.getByRole('alert')).toHaveText(/Drop exactly one PDF.*Previous selection kept/);
  await expect(input).toHaveAccessibleDescription(/Drop exactly one PDF/);
  await expect(page.getByText('OCR comparison failed.', { exact: false })).toHaveCount(0);
  expect(requestCount()).toBe(1);
});
