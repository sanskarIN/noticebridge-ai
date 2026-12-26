import current from './vite.config.ts';
import { defineConfig, type UserConfigFnObject } from 'vite';
export default defineConfig((env) => ({
  ...(current as UserConfigFnObject)(env),
  preview: { proxy: { '/api': 'http://127.0.0.1:18483' } },
}));
