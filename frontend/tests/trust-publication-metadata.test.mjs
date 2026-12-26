import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { publicPages, publicationMetadata, publicPreviewFields } from '../public-metadata.ts';

const nested = 'https://noticebridge.example.org/demo/NoticeBridge/';
const read = page => readFileSync(new URL('../' + page, import.meta.url), 'utf8');

test('local, review and unconfigured showcase pages cannot opt themselves into indexing', () => {
  const privateResult = { robots: 'noindex, nofollow' };
  for (const mode of ['development', 'production', 'local']) {
    for (const page of Object.keys(publicPages)) {
      assert.deepEqual(publicationMetadata(mode, page, nested), privateResult);
    }
  }
  assert.deepEqual(publicationMetadata('showcase', 'index.html'), privateResult);
});

test('configured showcase advertises canonical static pages only, even under a nested base', () => {
  assert.deepEqual(publicationMetadata('showcase', 'index.html', nested),
    { robots: 'index, follow', canonical: nested });
  for (const page of ['about.html', 'privacy.html', 'terms.html']) {
    assert.deepEqual(publicationMetadata('showcase', page, nested),
      { robots: 'index, follow', canonical: nested + page });
  }
  assert.equal(publicationMetadata('showcase', 'index.html', 'https://noticebridge.example.org/').canonical,
    'https://noticebridge.example.org/');
  for (const page of ['revision-chain.html', 'notice-intelligence.html', 'review-journal.html',
    'readiness.html', 'unknown-private-filename.pdf', 'about.html?document=private', 'constructor']) {
    assert.deepEqual(publicationMetadata('showcase', page, nested), { robots: 'noindex, follow' });
  }
});

test('noncanonical bases are refused instead of silently normalized', () => {
  for (const bad of ['http://noticebridge.example.org/', 'https://localhost/',
    'https://noticebridge.local/', 'https://noticebridge.example.org/demo',
    'https://user@noticebridge.example.org/', 'https://noticebridge.example.org:443/',
    'https://noticebridge.example.org/?file=private.pdf', 'https://noticebridge.example.org/#fragment',
    'https://noticebridge.example.org/b%2Fd/', 'https://noticebridge.example.org/../',
    'https://noticebridge.example.org//', 'https://NOTICEBRIDGE.example.org/']) {
    assert.throws(() => publicationMetadata('showcase', 'index.html', bad), /Invalid public showcase base URL/);
  }
});

test('public metadata only uses meaningful titles and descriptions from fixed source', () => {
  const titles = new Set(), descriptions = new Set();
  for (const page of Object.keys(publicPages)) {
    const raw = read(page);
    assert.equal([...raw.matchAll(/<meta name="robots"/gu)].length, 1);
    assert.match(raw, /<meta name="robots" content="noindex, nofollow"\s*\/>/u);
    assert.doesNotMatch(raw, /rel="canonical"|property="og:url"/u);
    const { title, description } = publicPreviewFields(raw);
    assert.match(title, /NoticeBridge AI/u);
    assert.ok(description.length >= 40);
    assert.ok(!titles.has(title) && !descriptions.has(description));
    titles.add(title); descriptions.add(description);
  }
  assert.throws(() => publicPreviewFields('<title>No description</title>'), /Missing static preview/);
});

test('trust pages are static, accessible without scripts, and preserve mode boundaries', () => {
  for (const page of ['about.html', 'privacy.html', 'terms.html']) {
    const html = read(page);
    assert.match(html, /<html lang="en">/u);
    assert.match(html, /href="#content">Skip to content/u);
    assert.match(html, /<main id="content" tabindex="-1">/u);
    assert.equal([...html.matchAll(/<h1>/gu)].length, 1);
    assert.equal([...html.matchAll(/aria-current="page"/gu)].length, 1);
    assert.match(html, /default-src 'none'; style-src 'self'; base-uri 'none'; form-action 'none'/u);
    assert.doesNotMatch(html, /<script|<form|<iframe|name="file"/u);
    for (const target of ['index.html', 'about.html', 'privacy.html', 'terms.html']) {
      assert.ok(html.includes('href="./' + target + '"'));
    }
    assert.match(html, new RegExp('href="./' + page + '" aria-current="page"'));
  }
  assert.match(read('about.html'), /created and is maintained by Sanskar/u);
  assert.match(read('privacy.html'), /It has no upload\s+form/u);
  assert.match(read('privacy.html'), /sends both selected PDFs/u);
  assert.match(read('privacy.html'), /backend's loopback address/u);
  assert.match(read('terms.html'), /does not replace that license/u);
});
