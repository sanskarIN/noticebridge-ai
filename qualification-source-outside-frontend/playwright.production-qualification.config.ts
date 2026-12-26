import { defineConfig } from '@playwright/test';
import current from './playwright.config.ts';

if (!Array.isArray(current.webServer) || current.webServer.length !== 2) {
  throw new Error('Unexpected standard live server configuration');
}
export default defineConfig({
  ...current,
  webServer: [
    current.webServer[0],
    {
      ...current.webServer[1],
      command: 'npm run preview -- --outDir dist --host 127.0.0.1 --port 5173 --strictPort',
      reuseExistingServer: false,
    },
  ],
});
