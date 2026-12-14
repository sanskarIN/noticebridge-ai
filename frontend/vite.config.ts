import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
  base: mode === 'showcase' ? './' : '/',
  plugins: [react()],
  build: {
    rollupOptions: {
      input: { main: 'index.html', about: 'about.html', privacy: 'privacy.html', independentReview: 'independent-review.html',
        readiness: 'readiness.html', revisionChain: 'revision-chain.html',
        noticeIntelligence: 'notice-intelligence.html',
        reviewJournal: 'review-journal.html', reviewRounds: 'review-rounds.html', traceability: 'traceability.html', reviewHandoff: 'review-handoff.html', sourceCorrections: 'source-corrections.html', sourceQuality: 'source-quality.html', uncertainty: 'uncertainty.html', quoteLocator: 'quote-locator.html', chatAudit: 'chat-audit.html', comparisonDrift: 'comparison-drift.html', runStability: 'run-stability.html', stabilityInspection: 'stability-inspection.html', stabilityAdjudication: 'stability-adjudication.html' },
    },
  },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}));
