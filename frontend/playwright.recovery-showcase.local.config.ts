import { defineConfig } from '@playwright/test';
import existing from './playwright.showcase.config.ts';

export default defineConfig({
  ...existing,
  testMatch: ['**/chat-recovery-showcase.local.spec.ts'],
  workers: 1,
});
