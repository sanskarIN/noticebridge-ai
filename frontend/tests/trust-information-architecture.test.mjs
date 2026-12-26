import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const pages = ['about', 'privacy', 'terms'];
const load = file => readFileSync(new URL('../' + file, import.meta.url), 'utf8');

test('trust page sections and jump links are complete and in the same order', () => {
  for (const page of pages) {
    const html = load(page + '.html');
    const toc = html.match(/<nav aria-label="On this page"[^>]*>([\s\S]+?)<\/nav>/u)?.[1];
    assert.ok(toc, page);
    const links = [...toc.matchAll(/href="#([a-z-]+)"/gu)].map(([, anchor]) => anchor);
    const sections = [...html.matchAll(
      /<section id="([a-z-]+)" tabindex="-1" aria-labelledby="([a-z-]+)" class="trust-section">\s*<h2 id="([a-z-]+)">/gu,
    )];
    assert.ok(sections.length >= 4, page);
    assert.deepEqual(links, sections.map(([, id]) => id), page);
    assert.equal(new Set(links).size, links.length);
    for (const [, id, label, heading] of sections) {
      assert.equal(label, id + '-heading');
      assert.equal(label, heading);
    }
    assert.match(html, /<body class="trust-page">/u);
    assert.equal([...html.matchAll(/href="\.\/index.html">Back to NoticeBridge/gu)].length, 1);
  }
});

test('trust pages use only local CSS, no fetch-capable embeds or per-page scripts', () => {
  for (const page of pages) {
    const html = load(page + '.html');
    assert.deepEqual([...html.matchAll(/<link rel="stylesheet" href="([^"]+)"/gu)].map(([, src]) => src),
      ['./src/trust-pages.css']);
    assert.doesNotMatch(html, /<(?:script|form|img|iframe|video|audio|embed)\b|\btarget="_blank"/u);
  }
  const style = load('src/trust-pages.css');
  assert.doesNotMatch(style, /@import|url\(/iu);
  for (const media of ['forced-colors: active', 'max-width: 48rem', '@supports selector(:has(*))']) {
    assert.ok(style.includes(media));
  }
});

test('plain-language help stays native and disclosures are separated by data path', () => {
  assert.equal([...load('about.html').matchAll(/<details><summary>[^<]+<\/summary>/gu)].length, 3);
  assert.match(load('about.html'), /github\.com\/sanskarIN">sanskarIN<\/a>/u);
  const privacy = load('privacy.html');
  assert.match(privacy, /Browser preview and text search/u);
  assert.match(privacy, /both selected PDFs and comparison options to the configured API/u);
  assert.match(privacy, /Do not assume a fixed deletion period/u);
  assert.match(privacy, /Clearing browser data does not delete saved downloads/u);
  assert.doesNotMatch(privacy, /never (?:stored|uploaded)|zero retention|HIPAA|GDPR/u);
});
// Core text and control colors must work on all three defined surfaces.
test('standalone light and dark text contrast clears WCAG AA text thresholds', () => {
  const style = load('src/trust-pages.css');
  const [dark, rest] = style.split('.trust-page:has(#trust-appearance-light:checked)');
  assert.ok(rest);
  const light = rest.split('.trust-page *')[0];
  assert.match(dark, /color-scheme: dark;/u);
  assert.match(light, /color-scheme: light;/u);
  const palettes = [dark, light];
  const relative = hex => {
    const [r, g, b] = [...hex.slice(1).matchAll(/../gu)].map(([pair]) => {
      const n = Number.parseInt(pair, 16) / 255;
      return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  for (const palette of palettes) {
    const vars = Object.fromEntries([...palette.matchAll(/--trust-([a-z-]+): (#[\da-f]{6});/gu)]
      .map(([, name, hex]) => [name, relative(hex)]));
    const contrast = (fg, bg) => (Math.max(vars[fg], vars[bg]) + 0.05) / (Math.min(vars[fg], vars[bg]) + 0.05);
    for (const surface of ['canvas', 'surface', 'emphasis']) {
      for (const text of ['text', 'muted', 'accent']) {
        assert.ok(contrast(text, surface) >= 4.5, text + ' on ' + surface);
      }
    }
    assert.ok(contrast('accent-text', 'accent') >= 4.5);
  }
});


test('fresh trust pages select dark unless the visitor uses the native page-only control', () => {
  for (const page of pages) {
    const html = load(page + '.html');
    assert.match(html, /<meta name="color-scheme" content="dark light"/u);
    assert.match(html, /<fieldset class="trust-appearance" aria-describedby="trust-appearance-note"/u);
    assert.match(html, /<legend>Page appearance<\/legend>/u);
    assert.match(html, /type="radio" value="dark" autocomplete="off" checked/u);
    assert.match(html, /type="radio" value="light" autocomplete="off" \/>/u);
    assert.match(html, /Does not change workspace settings/u);
    assert.equal([...html.matchAll(/name="trust-appearance" type="radio"/gu)].length, 2);
  }
  const css = load('src/trust-pages.css');
  assert.doesNotMatch(css, /prefers-color-scheme/u);
  assert.match(css, /label:has\(input:focus-visible\)/u);
});
