import { test, expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';

const fixture = '../devtools/notice-intelligence/synthetic-report.json';

async function load(page: Page) {
  await page.goto('/notice-intelligence.html');
  await page.locator('#noticebridge-intelligence-report').setInputFiles(fixture);
  await expect(page.getByRole('heading', { name: 'Review summary' })).toBeVisible();
}

test.describe('Private notice intelligence workbench', () => {
  test('opens without imported evidence', async ({ page }) => {
    await page.goto('/notice-intelligence.html');
    await expect(page.getByRole('heading', {
      name: 'Notice lifecycle & policy intelligence',
    })).toBeVisible();
    await expect(page.getByText(/never authenticates the issuer/i)).toBeVisible();
  });

  test('imports bounded synthetic report and shows review queue', async ({ page }) => {
    await load(page);
    await expect(page.getByText('2', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Application Close date changed')).toBeVisible();
    await expect(page.getByText('Age Relaxation value changed')).toBeVisible();
  });

  test('displays fail-closed evidence boundary', async ({ page }) => {
    await load(page);
    await expect(page.getByText(/Authority verified: no/)).toBeVisible();
    await expect(page.getByText(/Eligibility determined: no/)).toBeVisible();
  });

  test('filters lifecycle and policy independently', async ({ page }) => {
    await load(page);
    await page.getByLabel('Source').selectOption('policy');
    await expect(page.getByText('Age Relaxation value changed')).toBeVisible();
    await expect(page.getByText('Application Close date changed')).not.toBeVisible();

    await page.getByLabel('Source').selectOption('lifecycle');
    await expect(page.getByText('Application Close date changed')).toBeVisible();
    await expect(page.getByText('Age Relaxation value changed')).not.toBeVisible();
  });

  test('risk filter is deterministic', async ({ page }) => {
    await load(page);
    await page.getByLabel('Risk').selectOption('high');
    await expect(page.getByText('Reservation value changed')).toBeVisible();
    await expect(page.getByText('Exam date changed')).not.toBeVisible();
  });

  test('search never broadens beyond imported report', async ({ page }) => {
    await load(page);
    await page.getByLabel('Search').fill('reservation');
    await expect(page.getByText('Reservation value changed')).toBeVisible();
    await expect(page.getByText('Age Relaxation value changed')).not.toBeVisible();
  });

  test('exports selected evidence without authority claims', async ({ page }) => {
    await load(page);
    await page.getByLabel('Source').selectOption('policy');
    const waitForDownload = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export filtered JSON' }).click();
    const download = await waitForDownload;
    const stream = await download.createReadStream();
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(Buffer.from(chunk));
    const value = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>;
    expect(value.authority_verified).toBe(false);
    expect(value.eligibility_determined).toBe(false);
    expect(value.selected_priorities).toHaveLength(2);
  });

  test('rejects duplicate-key JSON', async ({ page }) => {
    await page.goto('/notice-intelligence.html');
    await page.locator('#noticebridge-intelligence-report').setInputFiles({
      name: 'bad.json',
      mimeType: 'application/json',
      buffer: Buffer.from('{"kind":"noticebridge-notice-intelligence","kind":"x"}'),
    });
    await expect(page.getByRole('alert')).toBeVisible();
  });

  test('rejects reports that claim authority', async ({ page }) => {
    const raw = JSON.parse(readFileSync(fixture, 'utf8')) as Record<string, unknown>;
    raw.authority_verified = true;
    await page.goto('/notice-intelligence.html');
    await page.locator('#noticebridge-intelligence-report').setInputFiles({
      name: 'bad.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(raw)),
    });
    await expect(page.getByRole('alert')).toBeVisible();
  });

  test('clear imported report removes review data', async ({ page }) => {
    await load(page);
    await page.getByRole('button', { name: 'Clear imported report' }).click();
    await expect(page.getByRole('heading', { name: 'Review summary' })).not.toBeVisible();
  });
});
