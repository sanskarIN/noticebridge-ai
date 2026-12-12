import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
  JsonScanner, ReviewJsonError, parseStrictJson, sha256, unframeCanonicalJson,
} from '../../frontend/src/independent-review/json.ts';
import { fileFromBytes } from './fixtures.mjs';

const fixture = new URL('./synthetic-packet.json', import.meta.url);

test('strict JSON parser supports source quotations and escaped Unicode', () => {
  assert.deepEqual(parseStrictJson('{"date":"15 June","part":"नोटिस","ok":true}'),
    { date: '15 June', part: 'नोटिस', ok: true });
  assert.deepEqual(parseStrictJson('{"a":{"b":[1,2,null,{"c":"\\u0939"}]}}'),
    { a: { b: [1, 2, null, { c: 'ह' }] } });
});

test('duplicate keys in one or nested objects must fail before JSON.parse', () => {
  for (const sample of [
    '{"source":"a","source":"b"}',
    '{"original":{"sha256":"x","sha256":"y"}}',
    '[{"a":1},{"b":2,"b":3}]',
    '{"x":0,"\\u0078":1}',
    '{"a":1,"a":1}',
  ]) {
    assert.throws(() => parseStrictJson(sample), ReviewJsonError, sample);
  }
});

test('identical names in independent sibling objects are valid', () => {
  assert.deepEqual(parseStrictJson('[{"a":1},{"a":2}]'), [{a: 1}, {a: 2}]);
});

test('control characters, invalid escapes and malformed quote boundaries fail', () => {
  for (const sample of [
    '"raw\nline"', '"\\z"', '"\\u0x00"',
    '{"a":"text\x00"}', '{"a": "unterminated}',
    '{"a":"escaped\\"}', '"\\u12"',
  ]) {
    assert.throws(() => parseStrictJson(sample), ReviewJsonError, sample);
  }
});

test('quoted syntax and escaped backslashes do not affect container grammar', () => {
  const sample = '{"[]{}":"\\u007b\\u007d","colon":"a:b,c","slash":"a\\\\b"}';
  const parsed = parseStrictJson(sample);
  assert.equal(parsed['[]{}'], '{}');
  assert.equal(parsed.colon, 'a:b,c');
  assert.equal(parsed.slash, 'a\\b');
});

test('integer, float, exponent and negative JSON numbers are parsed correctly', () => {
  assert.deepEqual(parseStrictJson('[0,-1,12.5,1e3,-2.5E-2]'), [0,-1,12.5,1000,-.025]);
});

test('nonfinite exponents, legacy leading zeros and malformed numbers are rejected', () => {
  for (const sample of ['[1e400]', '[01]', '[-]', '[+1]', '[1.]', '[--2]', '[3e]',
    '[NaN]', '[Infinity]', '[.2]', '[12-3]']) {
    assert.throws(() => parseStrictJson(sample), ReviewJsonError);
  }
});

test('invalid container delimiters and trailing commas are rejected', () => {
  for (const sample of ['[1,]', '{"x":1,}', '[1}', '{"x":2]', '{,}', '[,,]',
    '[]{}', '{}true', '', ' ', '{"x":}', '[[1],]', '[true false]']) {
    assert.throws(() => parseStrictJson(sample), ReviewJsonError, sample);
  }
});

test('nesting and node budgets are bounded', () => {
  assert.throws(() => parseStrictJson('['.repeat(40) + '0' + ']'.repeat(40)),
    /nesting/i);
  assert.deepEqual(parseStrictJson('['.repeat(30) + '0' + ']'.repeat(30))
    .flat(Infinity), [0]);
  assert.throws(() => parseStrictJson('[' + '0,'.repeat(80000) + '0]'), /budget/i);
});

test('long source strings do not pass the bounds merely because the file is small', () => {
  assert.throws(() => parseStrictJson('"' + 'a'.repeat(8193) + '"'), /size limit/i);
  assert.equal(parseStrictJson('"' + 'a'.repeat(8192) + '"').length, 8192);
});

test('packet fixture is accepted by strict JSON parser', () => {
  const text = readFileSync(fixture, 'utf8');
  const packet = parseStrictJson(text);
  assert.equal(packet.kind, 'noticebridge-independent-review-packet');
  assert.equal(packet.cases.length, 5);
});

test('SHA-256 is computed from exact canonical bytes without a trailing LF', async () => {
  const bytes = new Uint8Array(readFileSync(fixture));
  const expected = readFileSync(fixture).subarray(0,-1);
  assert.equal(await sha256(unframeCanonicalJson(bytes)),
    await sha256(expected));
  assert.notEqual(await sha256(bytes), await sha256(expected));
});

test('trailing newline removal is exactly one byte, never a trim of source text', () => {
  assert.deepEqual(Array.from(unframeCanonicalJson(new Uint8Array([65, 32, 10]))), [65,32]);
  assert.deepEqual(Array.from(unframeCanonicalJson(new Uint8Array([65, 10, 10]))), [65,10]);
  assert.deepEqual(Array.from(unframeCanonicalJson(new Uint8Array([65,32]))), [65,32]);
});

test('empty canonical packet bytes are rejected', () => {
  assert.throws(() => unframeCanonicalJson(new Uint8Array([])), ReviewJsonError);
});

test('HTML-looking PDF source input remains inert string data', () => {
  const text = '<img src=x onerror=alert(1)>';
  assert.equal(parseStrictJson(JSON.stringify({quote: text})).quote, text);
});
