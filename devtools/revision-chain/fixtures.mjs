import fs from 'node:fs';
const folder = new URL('./', import.meta.url);
export const originalAudit = JSON.parse(fs.readFileSync(new URL('synthetic-audit.json', folder), 'utf8'));
export const originalIndex = JSON.parse(fs.readFileSync(new URL('synthetic-index.json', folder), 'utf8'));
export const audit = () => structuredClone(originalAudit);
export const index = () => structuredClone(originalIndex);
export const body = data => JSON.stringify(data);
export const randomHash = char => char.repeat(64);
export const caught = callback => {
  try { callback(); return null; } catch (error) { return error; }
};
