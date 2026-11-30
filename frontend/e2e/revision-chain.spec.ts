/** Standalone local-only multi-revision source evidence explorer E2E coverage.
 *
 * Run from the complete repository via Playwright/Chromium. This suite does
 * not invoke a notice comparison backend or pretend the fixtures are real.
 */
import { test, expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';

const indexFixture = '../devtools/revision-chain/synthetic-index.json';
const auditFixture = '../devtools/revision-chain/synthetic-audit.json';

async function importFixture(page: Page, inputId: string, path: string) {
  await page.locator(`#${inputId}`).setInputFiles(path);
}

async function loadAudit(page: Page) {
  await page.goto('/revision-chain.html');
  await importFixture(page, 'noticebridge-revision-chain-audit', auditFixture);
  await expect(page.getByRole('heading', { name: 'Source review summary' })).toBeVisible();
}

test.describe('Private multi-revision explorer', () => {
  test('opens without the network API and requires an imported audit', async ({ page }) => {
    await page.goto('/revision-chain.html');
    await expect(page.getByRole('heading', { name: 'Explore a multi-revision notice chain' })).toBeVisible();
    await expect(page.getByText(/not an official notice reader/i)).toBeVisible();
    await expect(page.getByText(/begin with an offline revision-chain audit/i)).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Source review summary' })).not.toBeVisible();
  });

  test('imports the synthetic Python audit and labels reversal candidates', async ({ page }) => {
    await loadAudit(page);
    await expect(page.getByText('Human-mapped scopes')).toBeVisible();
    await expect(page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first()).toBeVisible();
    const reversal = page.locator('.rc-pattern-list > div')
      .filter({ hasText: 'Possible printed-value reversal' });
    await expect(reversal).toHaveCount(1);
    await expect(reversal.locator('strong')).toHaveText('1');
    await expect(page.getByText('Index not provided')).toBeVisible();
  });

  test('imports the matching index and checks adjacent source hashes', async ({ page }) => {
    await loadAudit(page);
    await importFixture(page, 'noticebridge-revision-chain-index', indexFixture);
    await expect(page.getByText('Matching index checked')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Ordered source fingerprints' })).toBeVisible();
    await expect(page.getByRole('row', { name: /Stage 1/ })).toBeVisible();
    await expect(page.getByRole('row', { name: /Stage 2/ })).toBeVisible();
  });

  test('opens a mapped source and shows printed values as unverified', async ({ page }) => {
    await loadAudit(page);
    await page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first().click();
    await expect(page.getByText(/Review-only interpretation:/)).toBeVisible();
    await expect(page.getByRole('table', { name: /source references/i })).toBeVisible();
    await expect(page.getByText('2026-12-20', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('No issuer authority established.')).toBeVisible();
  });

  test('source hashes are hidden until explicitly expanded', async ({ page }) => {
    await loadAudit(page);
    await page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first().click();
    const button = page.getByRole('button', { name: 'Show exact PDF fingerprints' });
    await expect(button).toHaveAttribute('aria-expanded', 'false');
    await button.click();
    await expect(page.getByRole('button', { name: 'Hide exact PDF fingerprints' }))
      .toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByText('Mapped stage 1')).toBeVisible();
  });

  test('source filters narrow and reset the review list', async ({ page }) => {
    await loadAudit(page);
    await page.getByRole('searchbox', { name: 'Search scope or finding' }).fill('none');
    await expect(page.getByText('No human-mapped source scopes match these filters.')).toBeVisible();
    await page.getByRole('searchbox', { name: 'Search scope or finding' }).fill('f1');
    await expect(page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first()).toBeVisible();
    await page.getByLabel('Source field type').selectOption('time');
    await expect(page.getByText('No human-mapped source scopes match these filters.')).toBeVisible();
    await page.getByRole('button', { name: 'Clear filters' }).click();
    await expect(page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first()).toBeVisible();
  });

  test('risk-first filter does not silently invent an uncertainty', async ({ page }) => {
    await loadAudit(page);
    await page.getByLabel('Only unresolved / uncertain').check();
    await expect(page.getByText('No human-mapped source scopes match these filters.')).toBeVisible();
    await page.getByLabel('Only unresolved / uncertain').uncheck();
    await expect(page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first()).toBeVisible();
  });

  test('filtered JSON export includes authority=false and excludes source quotations', async ({ page }) => {
    await loadAudit(page);
    const downloading = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export filtered JSON' }).click();
    const download = await downloading;
    expect(download.suggestedFilename()).toBe('noticebridge-revision-summary.json');
    const stream = await download.createReadStream();
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(Buffer.from(chunk));
    const source = Buffer.concat(chunks).toString('utf8');
    const value = JSON.parse(source) as Record<string, unknown>;
    expect(value.authority_verified).toBe(false);
    expect(value.release_approved).toBe(false);
    expect(value.official_change_established).toBe(false);
    expect(source).not.toContain('Prior original source quote');
  });

  test('a tampered index is rejected without changing loaded audit', async ({ page }) => {
    await loadAudit(page);
    const altered = readFileSync(indexFixture, 'utf8');
    const original = JSON.parse(altered) as Record<string, unknown>;
    original.chain_sha256 = 'b'.repeat(64);
    await page.locator('#noticebridge-revision-chain-index').setInputFiles({
      name: 'tampered.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(original)),
    });
    await expect(page.getByRole('alert')).toContainText('chain digest');
    await expect(page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first()).toBeVisible();
    await expect(page.getByText('Index not provided')).toBeVisible();
  });

  test('duplicate JSON keys cannot override a source authority flag', async ({ page }) => {
    await page.goto('/revision-chain.html');
    await page.locator('#noticebridge-revision-chain-audit').setInputFiles({
      name: 'fake.json', mimeType: 'application/json',
      buffer: Buffer.from('{"authority_verified":false,"authority_verified":true}'),
    });
    await expect(page.getByRole('alert')).toContainText('Duplicate object property');
    await expect(page.getByRole('heading', { name: 'Source review summary' })).not.toBeVisible();
  });

  test('an import larger than the safety budget is rejected locally', async ({ page }) => {
    await page.goto('/revision-chain.html');
    await page.locator('#noticebridge-revision-chain-audit').setInputFiles({
      name: 'oversized.json', mimeType: 'application/json',
      buffer: Buffer.alloc(8 * 1024 * 1024 + 1, 'x'),
    });
    await expect(page.getByRole('alert')).toContainText('no larger than 8 MiB');
  });

  test('reset discards both imported artifacts and their selected filters', async ({ page }) => {
    await loadAudit(page);
    await importFixture(page, 'noticebridge-revision-chain-index', indexFixture);
    await page.getByRole('searchbox', { name: 'Search scope or finding' }).fill('unknown');
    await page.getByRole('button', { name: 'Clear imported files' }).click();
    await expect(page.getByRole('heading', { name: 'Source review summary' })).not.toBeVisible();
    await expect(page.getByRole('heading', { name: 'Import private evidence' })).toBeVisible();
  });

  test('keyboard navigation reaches the import controls and export action', async ({ page }) => {
    await loadAudit(page);
    const scope = page.locator('.rc-scope summary').first();
    await scope.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByText(/Review-only interpretation:/)).toBeVisible();
    await page.getByRole('button', { name: 'Export text overview' }).focus();
    await expect(page.getByRole('button', { name: 'Export text overview' })).toBeFocused();
  });

  test('page never posts imported documents to the comparison backend', async ({ page }) => {
    const sent: string[] = [];
    page.on('request', request => {
      if (request.method() === 'POST') sent.push(request.url());
    });
    await loadAudit(page);
    await importFixture(page, 'noticebridge-revision-chain-index', indexFixture);
    await page.locator('.rc-scope > summary strong').filter({ hasText: 'registration.deadline' }).first().click();
    expect(sent).toEqual([]);
  });
});
