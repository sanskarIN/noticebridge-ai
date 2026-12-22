import { defineConfig, loadEnv, type HtmlTagDescriptor } from 'vite';
import react from '@vitejs/plugin-react';
import { publicationMetadata, publicPreviewFields } from './public-metadata.ts';

export default defineConfig(({ mode }) => ({
  base: mode === 'showcase' ? './' : '/',
  plugins: [react(), {
    name: 'noticebridge-public-metadata',
    transformIndexHtml(html, context) {
      // Only a specifically configured showcase BUILD may be indexed. The
      // dev server must not become indexable even if run with showcase mode.
      const publishMode = context.server ? 'development' : mode;
      const filename = context.filename.split(/[/\\]/u).at(-1) ?? '';
      const publishBase = publishMode === 'showcase'
        ? loadEnv(mode, '.', 'NOTICEBRIDGE_PUBLIC_SHOWCASE_URL').NOTICEBRIDGE_PUBLIC_SHOWCASE_URL
        : undefined;
      const policy = publicationMetadata(publishMode, filename, publishBase);
      const tags: HtmlTagDescriptor[] = [
        { tag: 'meta', attrs: { name: 'robots', content: policy.robots } },
      ];
      if (publishMode === 'desktop') {
        tags.push({ tag: 'meta', attrs: { name: 'noticebridge-runtime', content: 'desktop' } });
      }
      if ('canonical' in policy) {
        const { title, description } = publicPreviewFields(html);
        tags.push(
          { tag: 'link', attrs: { rel: 'canonical', href: policy.canonical } },
          { tag: 'meta', attrs: { property: 'og:type', content: 'website' } },
          { tag: 'meta', attrs: { property: 'og:title', content: title } },
          { tag: 'meta', attrs: { property: 'og:description', content: description } },
          { tag: 'meta', attrs: { property: 'og:url', content: policy.canonical } },
        );
      }
      return { html: html.replace('<meta name="robots" content="noindex, nofollow" />', ''), tags };
    },
  }],
  build: {
    rollupOptions: {
      input: { main: 'index.html', about: 'about.html', privacy: 'privacy.html', terms: 'terms.html', independentReview: 'independent-review.html',
        readiness: 'readiness.html', revisionChain: 'revision-chain.html',
        noticeIntelligence: 'notice-intelligence.html',
        reviewJournal: 'review-journal.html', reviewRounds: 'review-rounds.html', traceability: 'traceability.html', reviewHandoff: 'review-handoff.html', sourceCorrections: 'source-corrections.html', sourceQuality: 'source-quality.html', uncertainty: 'uncertainty.html', quoteLocator: 'quote-locator.html', chatAudit: 'chat-audit.html', comparisonDrift: 'comparison-drift.html', runStability: 'run-stability.html', stabilityInspection: 'stability-inspection.html', stabilityAdjudication: 'stability-adjudication.html' },
    },
  },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}));
