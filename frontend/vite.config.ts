import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
  base: mode === 'showcase' ? './' : '/',
  plugins: [react()],
  build: {
    rollupOptions: {
      input: { main: 'index.html', independentReview: 'independent-review.html',
        readiness: 'readiness.html', revisionChain: 'revision-chain.html' },
    },
  },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}));
