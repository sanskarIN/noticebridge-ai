import { defineConfig } from '@playwright/test';
import current from './playwright.config.ts';
export default defineConfig({
  ...current,
  workers: 1,
  retries: 0,
  use: { ...current.use, baseURL: 'http://127.0.0.1:18484' },
  webServer: [
    { command: 'python -m uvicorn noticebridge.api:app --host 127.0.0.1 --port 18483', url: 'http://127.0.0.1:18483/api/health', reuseExistingServer: false, timeout: 40000 },
    { command: 'node ./node_modules/vite/bin/vite.js preview --config vite.priority38.config.ts --host 127.0.0.1 --port 18484 --strictPort', url: 'http://127.0.0.1:18484', reuseExistingServer: false, timeout: 40000 },
  ],
});
