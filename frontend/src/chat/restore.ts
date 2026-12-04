/**
 * Safe, report-scoped restoration of a locally exported Q&A transcript.
 *
 * Imported answer text is deliberately ignored. Answers are recomputed from
 * the currently loaded and validated report, so a hand-edited JSON file can
 * never insert fake citations, fake official-verification labels, HTML, or
 * a response from a different comparison into the UI.
 */
import type { DocumentRole, Report } from '../comparison';
import { answerQuestion } from './answers.ts';
import { buildChatIndex } from './index.ts';
import { reportFingerprint } from './transcript.ts';
import { parseStrictJson } from '../independent-review/json.ts';
import type { ChatExchange } from './types.ts';
import { MAX_HISTORY_LENGTH, MAX_QUESTION_LENGTH } from './types.ts';

const MAX_IMPORT_BYTES = 256 * 1024;
const MAX_EXPORT_VERSION = 1;

export type ChatRestoreResult = {
  history: ChatExchange[];
  warnings: string[];
  originalExchangeCount: number;
  restoredExchangeCount: number;
};

export class ChatRestoreError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ChatRestoreError';
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function string(value: unknown): value is string {
  return typeof value === 'string';
}

function matchingDocument(document: unknown, role: DocumentRole, report: Report): boolean {
  if (!object(document)) return false;
  const expected = report.documents.find(item => item.id === role);
  return Boolean(expected && document.role === role &&
    document.filename === expected?.filename && document.sha256 === expected?.sha256);
}

function validateIdentity(payload: Record<string, unknown>, report: Report): void {
  if (!Array.isArray(payload.documents) || payload.documents.length !== 2) {
    throw new ChatRestoreError('Chat export must contain both source PDF fingerprints.');
  }
  if (!matchingDocument(payload.documents[0], 'original', report) ||
      !matchingDocument(payload.documents[1], 'revised', report)) {
    throw new ChatRestoreError('The exported conversation belongs to different PDFs or document filenames.');
  }
  if (typeof payload.report_fingerprint === 'string' &&
      payload.report_fingerprint !== reportFingerprint(report)) {
    throw new ChatRestoreError('The exported chat source fingerprints do not match this comparison.');
  }
}

/**
 * Questions are treated as plain text and never executed. An import that
 * contains answer fragments, forged status strings or HTML is still safe
 * because only its bounded questions are read into the new Q&A engine.
 */
export function restoreChatTranscript(report: Report, raw: string): ChatRestoreResult {
  if (!string(raw) || !raw.length || raw.length > MAX_IMPORT_BYTES) {
    throw new ChatRestoreError('Chat export must be nonempty and at most 256 KiB.');
  }
  let value: unknown;
  // Duplicate JSON members can make a shared transcript ambiguous even when
  // the browser would silently select the last value. Reuse the bounded,
  // depth-limited review JSON scanner before rebuilding any answers.
  try { value = parseStrictJson(raw); }
  catch { throw new ChatRestoreError('The selected chat export is not valid JSON or contains ambiguous fields.'); }
  if (!object(value) || value.schema_version !== MAX_EXPORT_VERSION ||
      value.source !== 'noticebridge-report-only-local-chat') {
    throw new ChatRestoreError('The selected file is not a supported NoticeBridge chat export.');
  }
  validateIdentity(value, report);
  if (!Array.isArray(value.exchanges) || value.exchanges.length < 1 ||
      value.exchanges.length > MAX_HISTORY_LENGTH) {
    throw new ChatRestoreError(`The chat export must include 1 to ${MAX_HISTORY_LENGTH} questions.`);
  }
  const questions: string[] = [];
  for (const row of value.exchanges) {
    if (!object(row) || !string(row.question) ||
        !row.question.trim() || row.question.trim().length > MAX_QUESTION_LENGTH) {
      throw new ChatRestoreError('The chat export contains a missing or oversized question.');
    }
    questions.push(row.question.trim());
  }
  const index = buildChatIndex(report);
  const history: ChatExchange[] = [];
  for (const question of questions) {
    const answer = answerQuestion(index, question, { previous: history.at(-1) ?? null });
    history.push({ id: history.length + 1, question, answer });
  }
  return {
    history,
    warnings: [
      'Answers and evidence citations were regenerated from the current comparison. Imported answer text was ignored.',
      'Matching PDF hashes do not prove which publication is official or whether this report uses the same OCR settings.',
    ],
    originalExchangeCount: value.exchanges.length,
    restoredExchangeCount: history.length,
  };
}

export async function restoreChatFile(report: Report, file: File): Promise<ChatRestoreResult> {
  if (!file.name.toLowerCase().endsWith('.json') || file.size < 1 || file.size > MAX_IMPORT_BYTES) {
    throw new ChatRestoreError('Select a NoticeBridge JSON export of at most 256 KiB.');
  }
  // No network upload. Reads only this locally selected user file.
  const text = await file.text();
  if (text.length > MAX_IMPORT_BYTES) {
    throw new ChatRestoreError('The selected JSON contains too much text.');
  }
  return restoreChatTranscript(report, text);
}
