import { defineConfig } from '@playwright/test';
import current from './playwright.showcase.config.ts';

if (!Array.isArray(current.testMatch)) throw new Error('Unexpected showcase spec discovery');
export default defineConfig({
  ...current,
  testMatch: [...current.testMatch, '**/theme-contrast-measurement.spec.ts'],
});
