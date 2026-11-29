import { test, expect, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { createServer, type Server } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { AddressInfo } from 'node:net';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../..');
const tool = join(root, 'tools', 'relocation-workbench');
const assets: Record<string, string> = {
  '/index.html': 'text/html; charset=utf-8',
  '/core.js': 'text/javascript; charset=utf-8',
  '/ui.js': 'text/javascript; charset=utf-8',
  '/style.css': 'text/css; charset=utf-8',
};
let server: Server;
let folder: string;
let origin: string;

async function openWorkbench(page: Page) {
  await page.goto(origin + '/index.html');
  await expect(page.getByRole('heading', { name: 'Review evidence across versions' })).toBeVisible();
  expect(await page.evaluate(() => isSecureContext && Boolean(crypto.subtle))).toBe(true);
  await page.locator('#plan-file').setInputFiles(join(folder, 'plan.json'));
  await page.locator('#left-file').setInputFiles(join(folder, 'left.json'));
  await page.locator('#right-file').setInputFiles(join(folder, 'right.json'));
  await page.locator('#load').click();
  await expect(page.locator('#message')).toContainText('Snapshot fingerprints and candidate coordinates checked');
  await expect(page.locator('#workspace')).toBeVisible();
}

test.beforeAll(async () => {
  folder = await mkdtemp(join(tmpdir(), 'nb-relocation-e2e-'));
  execFileSync(process.env.PYTHON || 'python', [join(tool, 'test_fixture.py'), folder], {
    cwd: root, env: { ...process.env, PYTHONPATH: join(root, 'backend') },
  });
  // Serve only the four known static assets. Reviewer files are selected by the
  // browser's local file input and are never uploaded to this server.
  server = createServer(async (request, response) => {
    const path = request.url || '';
    if (request.method !== 'GET' || !Object.hasOwn(assets, path)) {
      response.writeHead(404).end();
      return;
    }
    try {
      const body = await readFile(join(tool, path.slice(1)));
      response.writeHead(200, { 'Content-Type': assets[path], 'Cache-Control': 'no-store' }).end(body);
    } catch {
      response.writeHead(500).end();
    }
  });
  await new Promise<void>((resolveListen, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolveListen);
  });
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

test.afterAll(async () => {
  if (server) await new Promise<void>(resolveClose => server.close(() => resolveClose()));
  if (folder) await rm(folder, { recursive: true, force: true });
});

test('checks private files, literal candidates and decision collisions without network use', async ({ page }) => {
  const errors: string[] = [], external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (/^https?:/.test(request.url()) && !request.url().startsWith(origin + '/')) external.push(request.url());
  });
  await openWorkbench(page);
  const rows = page.locator('#rows .evidence');
  await expect(rows).toHaveCount(8);
  await expect(page.locator('#page-status')).toHaveText('1–8 of 8');
  await expect(page.locator('#warnings')).toContainText('2 rows share a unique target');
  await expect(page.locator('#warnings')).toContainText('1 rows have more candidates');
  await rows.nth(0).getByRole('radio').first().check();
  await expect(rows.nth(0)).toContainText('Queued for fresh review');
  await rows.nth(4).getByRole('radio').check();
  await expect(rows.nth(4)).toContainText('Queued for fresh review');
  await rows.nth(5).getByRole('radio').click();
  await expect(page.locator('#decision-message')).toContainText('already selected');
  await expect(rows.nth(5)).toContainText('Undecided');
  await rows.nth(3).getByRole('button', { name: 'Skip explicitly' }).click();
  await expect(rows.nth(3)).toContainText('Skipped');
  await page.locator('#decision').selectOption('queued');
  await expect(rows).toHaveCount(2);
  await page.locator('#decision').selectOption('all');
  await page.locator('#state').selectOption('ambiguous');
  await expect(rows).toHaveCount(2);
  await page.locator('#query').fill('Many');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('Showing 24 of 41 literal matches');
  await page.locator('#query').fill('');
  await page.locator('#state').selectOption('all');
  await expect(rows).toHaveCount(8);
  await page.locator('#pdf-file').setInputFiles({
    name: 'wrong.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.7\nWrong fixture'),
  });
  await expect(page.locator('#pdf-status')).toContainText('did not match');
  await page.setViewportSize({ width: 375, height: 820 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
});

test('downloads and restores exact Python-compatible selection without carrying approval', async ({ page }) => {
  page.on('dialog', dialog => dialog.accept());
  await openWorkbench(page);
  await page.locator('#selection-file').setInputFiles(join(folder, 'selection.json'));
  await page.locator('#restore').click();
  await expect(page.locator('#export-status')).toContainText('Selection restored');
  await page.locator('#decision').selectOption('queued');
  await expect(page.locator('#rows .evidence')).toHaveCount(2);
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#export').click()]);
  const path = join(folder, 'browser-selection.json');
  await download.saveAs(path);
  const actual = await readFile(path), expected = await readFile(join(folder, 'selection.json'));
  expect(actual.equals(expected)).toBe(true);
  const selection = JSON.parse(actual.toString('utf8'));
  expect(selection.authority_verified).toBe(false);
  expect(selection.decisions.every((row: { action: string }) => ['queue', 'skip'].includes(row.action))).toBe(true);
  expect(actual.toString('utf8')).not.toContain('Fictional fee');
  await page.locator('#clear').click();
  await expect(page.locator('#workspace')).toBeHidden();
  await expect(page.locator('#message')).toHaveText('Local session cleared.');
});

test('rejects forged plans and stale selections before enabling review controls', async ({ page }) => {
  await openWorkbench(page);
  const invalid = JSON.parse(await readFile(join(folder, 'plan.json'), 'utf8'));
  invalid.rows[0].candidate_count++;
  await page.locator('#plan-file').setInputFiles({ name: 'altered-plan.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(invalid)) });
  await expect(page.locator('#workspace')).toBeHidden();
  await page.locator('#load').click();
  await expect(page.locator('#message')).toContainText('Files could not be verified');
  await expect(page.locator('#workspace')).toBeHidden();
  await page.locator('#plan-file').setInputFiles(join(folder, 'plan.json'));
  await page.locator('#load').click();
  await expect(page.locator('#workspace')).toBeVisible();
  const stale = JSON.parse(await readFile(join(folder, 'selection.json'), 'utf8'));
  stale.plan_sha256 = '0'.repeat(64);
  await page.locator('#selection-file').setInputFiles({ name: 'stale.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(stale)) });
  await page.locator('#restore').click();
  await expect(page.locator('#export-status')).toContainText('Selection rejected');
  await page.locator('#decision').selectOption('pending');
  await expect(page.locator('#rows .evidence')).toHaveCount(8);
});
