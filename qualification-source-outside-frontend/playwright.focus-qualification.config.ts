import { defineConfig } from '@playwright/test';
import current from './playwright.config.ts';

const output = process.env.FOCUS_QUAL_OUTPUT;
if (!Array.isArray(current.webServer) || current.webServer.length !== 2 ||
    (output !== 'dist-focus-red' && output !== 'dist-focus-green')) {
  throw new Error('Unexpected focus preview config');
}
export default defineConfig({
  ...current,
  webServer: [
    current.webServer[0],
    {
      ...current.webServer[1],
      command: `npm run preview -- --outDir ${output} --host 127.0.0.1 --port 5173 --strictPort`,
      reuseExistingServer: false,
    },
  ],
});
