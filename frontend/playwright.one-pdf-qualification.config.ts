import { defineConfig } from '@playwright/test';
import { join } from 'node:path';

const runnerTemp = process.env.RUNNER_TEMP;
if (process.env.GITHUB_ACTIONS !== 'true' || !runnerTemp) {
  throw new Error('This qualification configuration uses a disposable GitHub Actions runner.');
}

export default defineConfig({
  testDir: './e2e',
  testMatch: 'document-chat.spec.ts',
  grep: /one-PDF recovery via|overview suggestion uses|source review returns focus|citation sequence stays with|offline text gaps distinguish|local renderer recovery preserves|explicit Compare routes without sending/,
  timeout: 45_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  reporter: 'list',
  outputDir: join(runnerTemp, 'noticebridge-one-pdf-scratch'),
  use: {
    baseURL: 'http://127.0.0.1:4188',
    browserName: 'chromium',
    headless: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 4188 --strictPort',
    url: 'http://127.0.0.1:4188/',
    reuseExistingServer: false,
    timeout: 40_000,
  },
});
