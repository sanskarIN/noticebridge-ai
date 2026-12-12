/** Defensive import for private local assessment JSON, matching Python schema. */
import {
  GATE_NAMES, type Assessment, type Gate,
  type ImportedAssessment, type PairMetrics,
} from './types.ts';

const MAX_IMPORT_BYTES = 2 * 1024 * 1024;
const HEX64 = /^[a-f0-9]{64}$/u;
const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/u;
const TOP_KEYS = [
  'kind', 'schema_version', 'plan_sha256', 'corpus_sha256',
  'candidate_reference', 'evaluated_review_batches', 'human_review_cases',
  'pair_metrics', 'gates', 'passed_engineering_gates', 'failed_gates',
  'release_approved', 'issuer_authority_verified',
  'independent_human_identity_verified', 'real_world_accuracy_established',
  'ci_results_independently_verified', 'restrictions',
] as const;
const PAIR_KEYS = [
  'evaluated', 'human_material_changes', 'machine_confirmed_changes',
  'true_positive', 'false_positive', 'false_negative', 'true_negative',
  'machine_abstentions', 'ambiguous_excluded', 'precision', 'recall',
  'reviewer_identity_verified', 'official_source_authenticated',
] as const;
const GATE_KEYS = ['gate', 'passed', 'observed', 'required', 'explanation'] as const;

export class ReadinessImportError extends Error {
  constructor(message: string) { super(message); this.name = 'ReadinessImportError'; }
}

function fail(message: string): never {
  throw new ReadinessImportError(message);
}
function assert(condition: unknown, message: string): asserts condition {
  if (!condition) fail(message);
}
function record(value: unknown): Record<string, unknown> {
  assert(value !== null && typeof value === 'object' && !Array.isArray(value),
    'A required assessment object is missing');
  return value as Record<string, unknown>;
}
function exactly(value: unknown, keys: readonly string[], label: string): Record<string, unknown> {
  const object = record(value);
  assert(Object.keys(object).length === keys.length &&
    keys.every(key => Object.prototype.hasOwnProperty.call(object, key)),
    `Unexpected or missing ${label} fields`);
  return object;
}
function flag(value: unknown, label: string): boolean {
  assert(typeof value === 'boolean', `Invalid ${label} flag`);
  return value;
}
function nonnegative(value: unknown, label: string, maximum = 200_000): number {
  assert(typeof value === 'number' && Number.isSafeInteger(value) &&
    value >= 0 && value <= maximum, `Invalid ${label} count`);
  return value;
}
function rate(value: unknown, label: string): number | null {
  assert(value === null || (typeof value === 'number' && Number.isFinite(value) &&
    value >= 0 && value <= 1), `Invalid ${label} rate`);
  return value;
}
function sha(value: unknown, label: string): string {
  assert(typeof value === 'string' && HEX64.test(value), `Invalid ${label} SHA-256`);
  return value;
}
function safeText(value: unknown, label: string, maximum: number): string {
  assert(typeof value === 'string' && value.length <= maximum &&
    !/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/u.test(value),
    `Invalid ${label} text`);
  return value;
}
function asRate(numerator: number, denominator: number): number | null {
  return denominator === 0 ? null : Number((numerator / denominator).toFixed(6));
}

/** Lightweight JSON structural scan for duplicate keys without external packages.
 * Track string escapes and depth, then delegate actual syntax to JSON.parse.
 * `JSON.parse` alone accepts duplicate object members with last-write wins.
 */
export function strictParse(input: string): unknown {
  assert(typeof input === 'string' && input.length > 0 &&
    new TextEncoder().encode(input).byteLength <= MAX_IMPORT_BYTES,
    'Assessment JSON exceeds the local import size limit');
  let position = 0;
  const source = input;
  const whitespace = () => { while (/\s/u.test(source[position] ?? '')) position++; };
  function stringToken(): string {
    const begin = position;
    assert(source[position] === '"', 'Expected quoted JSON property name');
    position++;
    let escaped = false;
    while (position < source.length) {
      const char = source[position++];
      if (escaped) { escaped = false; continue; }
      if (char === '\\') { escaped = true; continue; }
      if (char === '"') {
        const content = source.slice(begin, position);
        return JSON.parse(content) as string;
      }
    }
    return fail('Unterminated JSON quoted string');
  }
  function parseValue(depth: number): void {
    assert(depth <= 40, 'Assessment JSON nesting limit exceeded');
    whitespace();
    if (source[position] === '{') {
      position++;
      whitespace();
      const seen = new Set<string>();
      if (source[position] === '}') { position++; return; }
      while (position < source.length) {
        whitespace();
        const name = stringToken();
        assert(!seen.has(name), 'Duplicate JSON property in assessment');
        seen.add(name);
        whitespace();
        assert(source[position++] === ':', 'Expected JSON field separator');
        parseValue(depth + 1);
        whitespace();
        const separator = source[position++];
        if (separator === '}') return;
        assert(separator === ',', 'Expected next object member');
      }
    } else if (source[position] === '[') {
      position++;
      whitespace();
      if (source[position] === ']') { position++; return; }
      while (position < source.length) {
        parseValue(depth + 1);
        whitespace();
        const separator = source[position++];
        if (separator === ']') return;
        assert(separator === ',', 'Expected next list item');
      }
    } else if (source[position] === '"') {
      stringToken();
    } else {
      const start = position;
      while (position < source.length && !/[\s,\]}]/u.test(source[position])) position++;
      assert(position > start, 'Expected JSON scalar');
      const literal = source.slice(start, position);
      if (literal !== 'true' && literal !== 'false' && literal !== 'null') {
        assert(/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/u.test(literal) &&
          Number.isFinite(Number(literal)), 'JSON contains a nonfinite or invalid number');
      }
    }
  }
  parseValue(0);
  whitespace();
  assert(position === source.length, 'Unexpected characters after assessment JSON');
  try {
    return JSON.parse(source) as unknown;
  } catch {
    return fail('Assessment is not valid JSON');
  }
}

function metrics(source: unknown): PairMetrics {
  const row = exactly(source, PAIR_KEYS, 'confusion matrix');
  const countKeys = PAIR_KEYS.slice(0, 9);
  for (const key of countKeys) nonnegative(row[key], `pair metric ${key}`);
  const values = row as unknown as PairMetrics;
  assert(row.reviewer_identity_verified === false &&
    row.official_source_authenticated === false,
    'Review evaluation cannot authenticate reviewers or issuers');
  const sum = values.true_positive + values.false_positive +
    values.false_negative + values.true_negative;
  assert(values.evaluated === sum, 'Pair confusion matrix does not add up');
  assert(values.human_material_changes === values.true_positive + values.false_negative,
    'Human material-change count contradicts the confusion matrix');
  assert(values.machine_confirmed_changes === values.true_positive + values.false_positive,
    'Machine confirmed-change count contradicts the confusion matrix');
  assert(values.machine_abstentions <= values.evaluated,
    'Machine abstentions cannot exceed evaluated examples');
  const precision = rate(row.precision, 'pair precision');
  const recall = rate(row.recall, 'pair recall');
  const expectedPrecision = asRate(values.true_positive, values.true_positive + values.false_positive);
  const expectedRecall = asRate(values.true_positive, values.true_positive + values.false_negative);
  assert(precision === null ? expectedPrecision === null :
    expectedPrecision !== null && Math.abs(precision - expectedPrecision) <= 0.000001,
  'Pair precision disagrees with recorded labels');
  assert(recall === null ? expectedRecall === null :
    expectedRecall !== null && Math.abs(recall - expectedRecall) <= 0.000001,
  'Pair recall disagrees with recorded labels');
  return values;
}

function gate(value: unknown): Gate {
  const row = exactly(value, GATE_KEYS, 'gate');
  assert(typeof row.gate === 'string' && (GATE_NAMES as readonly string[]).includes(row.gate),
    'Unexpected acceptance-gate identifier');
  flag(row.passed, 'gate result');
  assert(row.observed === null || typeof row.observed === 'boolean' ||
    (typeof row.observed === 'number' && Number.isFinite(row.observed)),
    'Invalid observed acceptance-gate value');
  assert(typeof row.required === 'boolean' ||
    (typeof row.required === 'number' && Number.isFinite(row.required)),
    'Invalid required acceptance-gate value');
  safeText(row.explanation, 'acceptance-gate explanation', 800);
  return row as Gate;
}

export function validateAssessment(value: unknown): Assessment {
  const raw = exactly(value, TOP_KEYS, 'release assessment');
  assert(raw.kind === 'noticebridge-release-gate-assessment' && raw.schema_version === 1,
    'Unsupported release assessment format');
  sha(raw.plan_sha256, 'plan');
  sha(raw.corpus_sha256, 'corpus');
  assert(typeof raw.candidate_reference === 'string' &&
    NAME.test(raw.candidate_reference), 'Invalid candidate identifier');
  nonnegative(raw.evaluated_review_batches, 'review batch');
  nonnegative(raw.human_review_cases, 'review case');
  const pair = metrics(raw.pair_metrics);
  assert(pair.evaluated <= (raw.human_review_cases as number),
    'Evaluated cases exceed the reviewer cohort');
  assert(Array.isArray(raw.gates) && raw.gates.length === GATE_NAMES.length,
    'Release assessment is missing required engineering gates');
  const gates = raw.gates.map(gate);
  const names = gates.map(item => item.gate);
  assert(names.every((name, i) => name === GATE_NAMES[i]),
    'Release assessment gate order or membership differs from the Python engine');
  flag(raw.passed_engineering_gates, 'engineering gate summary');
  assert(Array.isArray(raw.failed_gates), 'Missing failed-gate identifiers');
  const failed = gates.filter(item => !item.passed).map(item => item.gate);
  assert(JSON.stringify(failed) === JSON.stringify(raw.failed_gates),
    'Reported failures disagree with individual acceptance gates');
  assert(raw.passed_engineering_gates === (failed.length === 0),
    'Engineering gate summary contradicts measured gates');
  for (const key of [
    'release_approved', 'issuer_authority_verified',
    'independent_human_identity_verified', 'real_world_accuracy_established',
    'ci_results_independently_verified',
  ]) assert(raw[key] === false, `Unsupported ${key} authority claim`);
  assert(Array.isArray(raw.restrictions) && raw.restrictions.length >= 3 &&
    raw.restrictions.length <= 10, 'Mandatory release limitations are absent');
  for (const restriction of raw.restrictions) safeText(restriction, 'release limitation', 500);
  return raw as Assessment;
}

export async function importAssessment(file: Pick<File, 'size' | 'name' | 'text'>): Promise<ImportedAssessment> {
  assert(file.size > 0 && file.size <= MAX_IMPORT_BYTES,
    'Select a bounded local JSON assessment file');
  assert(file.name.toLowerCase().endsWith('.json') && file.name.length <= 200,
    'Assessment file must end in .json');
  const raw = await file.text();
  const assessment = validateAssessment(strictParse(raw));
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw));
  const digest = [...new Uint8Array(hash)]
    .map(byte => byte.toString(16).padStart(2, '0')).join('');
  return { name: file.name, bytes: file.size, digest, assessment };
}
