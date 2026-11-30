/** Synthetic Python-derived assessment fixtures; not actual release evidence. */
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const home = dirname(fileURLToPath(import.meta.url));

export const clone = value => structuredClone(value);
export const before = () => JSON.parse(readFileSync(join(home, 'fictional-before.json'), 'utf8'));
export const after = () => JSON.parse(readFileSync(join(home, 'fictional-after.json'), 'utf8'));

export function fileLike(value, name = 'assessment.json') {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return { name, size: Buffer.byteLength(text), text: async () => text };
}

export function alteredAssessment(transform) {
  const result = after();
  transform(result);
  return result;
}

export function byName(value, name) {
  const entry = value.gates.find(gate => gate.gate === name);
  if (!entry) throw new Error(`Missing synthetic gate ${name}`);
  return entry;
}

export function reindexFailures(value) {
  value.failed_gates = value.gates.filter(gate => !gate.passed).map(gate => gate.gate);
  value.passed_engineering_gates = value.failed_gates.length === 0;
  return value;
}
